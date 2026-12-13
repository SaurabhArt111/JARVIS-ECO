"""v5.9.7 - "Nearby" over Bluetooth Low Energy (the Continuity-style part that works between Windows and Android).

The paired phone advertises a tiny BLE packet (manufacturer data 0xFFFF, b"J" + 8 bytes). The 8 bytes are
HMAC-SHA256(link key, "JL1-BLE" + 10-minute window) - they change every 10 minutes and only this PC (which holds the pairing key) can
recognise them, so nobody else can follow the phone around by its signal. The PC listens now and then (a few seconds every 20 s).

What it is used for:
* the Phone page shows "nearby (Bluetooth)" even without Wi-Fi;
* Walk-away lock (opt-in, Settings > Phone & server): when the phone has been out of Bluetooth range for N minutes, Windows locks itself.
  It only ever LOCKS - nothing is ever unlocked by proximity.

Needs the optional package bleak (pip install bleak) and Bluetooth on the PC. Without them this does nothing and says why in the log.
"""
import ctypes
import hashlib
import hmac
import struct
import sys
import threading
import time

from Backend.core import Config
from Backend.core.Config import log

COMPANY = 0xFFFF
WINDOW = 600

_state = {"seen": {}, "running": False, "error": "", "armed": False, "locked_for": 0.0}


def token(key: bytes, window: int) -> bytes:
    return hmac.new(key, b"JL1-BLE" + struct.pack(">q", window), hashlib.sha256).digest()[:8]


def last_seen(peer_id: str = "") -> float:
    """When a paired phone was last heard over Bluetooth (0 = never). Without peer_id: any paired phone."""
    seen = _state["seen"]
    return seen.get(peer_id, 0.0) if peer_id else max(seen.values(), default=0.0)


def status() -> str:
    if _state["error"]:
        return _state["error"]
    t = last_seen()
    if not _state["running"]:
        return "off"
    if not t:
        return "listening - not heard yet"
    s = int(time.time() - t)
    return "nearby" if s < 60 else f"last heard {s // 60} min ago"


def _expected(store) -> dict:
    """token -> peer id, for the current and the previous window (clocks can differ a little)."""
    out = {}
    w = int(time.time() // WINDOW)
    for p in store.peers():
        k = store.key_for(p["id"])
        if not k:
            continue
        for ww in (w - 1, w, w + 1):
            out[token(k, ww)] = p["id"]
    return out


def _lock_windows():
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.LockWorkStation()
            return True
        except Exception:
            log.exception("LockWorkStation failed")
    return False


def _walk_away_check(engine=None):
    if not Config.flag("WalkAwayLock", False):
        return
    try:
        minutes = max(1.0, float(Config.get("WalkAwayMinutes", "2") or 2))
    except ValueError:
        minutes = 2.0
    t = last_seen()
    if not t:
        return                                            # never heard: never lock (the phone may just not advertise)
    gone = time.time() - t
    if gone < 25:
        _state["armed"] = True                            # it is here: the next absence may lock
        return
    if _state["armed"] and gone > minutes * 60:
        _state["armed"] = False
        if _lock_windows():
            log.warning("Walk-away lock: the phone has been out of Bluetooth range for %.0f min - Windows locked", gone / 60)
            try:
                if engine is not None:
                    engine.notify.emit("info", "Locked", "Your phone walked away, so Windows was locked.")
            except Exception:
                pass


def _run(store, engine):
    try:
        import asyncio
        from bleak import BleakScanner
    except ImportError:
        _state["error"] = "needs the bleak package (pip install bleak)"
        log.info("Nearby (Bluetooth) is off: %s", _state["error"])
        return
    _state["running"] = True

    async def loop():
        while Config.flag("BleNearby", False):
            expected = _expected(store)

            def seen(_dev, adv):
                data = (adv.manufacturer_data or {}).get(COMPANY)
                if data and len(data) >= 9 and data[0:1] == b"J":
                    pid = expected.get(bytes(data[1:9]))
                    if pid:
                        _state["seen"][pid] = time.time()
            try:
                async with BleakScanner(detection_callback=seen):
                    await asyncio.sleep(5)
                _state["error"] = ""
            except Exception as e:
                _state["error"] = f"Bluetooth isn't available ({type(e).__name__})"
                log.debug("BLE scan failed", exc_info=True)
            _walk_away_check(engine)
            await asyncio.sleep(15 if Config.flag("WalkAwayLock", False) else 25)

    try:
        asyncio.run(loop())
    finally:
        _state["running"] = False


def start(store, engine=None):
    if not Config.flag("BleNearby", False) or _state["running"]:
        return
    threading.Thread(target=_run, args=(store, engine), daemon=True, name="ble-nearby").start()
