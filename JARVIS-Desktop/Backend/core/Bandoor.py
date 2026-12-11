# -*- coding: utf-8 -*-
"""Barndoor protocol: the paired phone (or a voice command on the PC) seals the whole PC behind a full-screen lock that stays on top of
everything until it is opened again with the Barndoor PIN (Ctrl+Shift+Alt+D on the PC) or from the phone.

This module is the state and the PIN; the screen itself is Frontend/GUI/bandoor.py and the phone's messages arrive through JARVIS Link.

* The state survives restarts (Data/bandoor.json): Jarvis starts with Windows and the watchdog brings it back, so the lock comes back too.
* PIN: its own 4-8 digit PIN (setting BandoorPin, salted PBKDF2, never stored in clear). Without one, Jarvis' security PIN is used.
  With neither set, the PC refuses to lock (otherwise only the phone could open it again) unless `allow_without_pin`.
* Wrong PINs: 5 tries, then a pause that doubles each time (30 s, 60 s, 120 s ... at most 15 minutes). Every attempt is logged.
* Honest limit: Ctrl+Alt+Del is handled by Windows itself and cannot be blocked by any app. Jarvis covers what appears afterwards
  (it takes the top again within a quarter of a second), and the lock is still there after the user returns.
"""
import hashlib
import hmac
import json
import os
import threading
import time

from Backend.core import Config, Pin
from Backend.core.Config import DATA_DIR, log

STATE_PATH = DATA_DIR / "bandoor.json"
ITER = 120_000
MAX_TRIES = 5

_lock = threading.RLock()
_state = {"locked": False, "since": 0.0, "by": "", "fails": 0, "until": 0.0, "pause": 30.0, "wrong": 0}   # wrong: all wrong PINs this lock
listeners = []          # callbacks(state_dict) - called on every change, from any thread


def _load():
    try:
        d = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        _state.update(locked=bool(d.get("locked")), since=float(d.get("since", 0)), by=str(d.get("by", "")))
    except (OSError, ValueError):
        pass



def _save():
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps({"locked": _state["locked"], "since": _state["since"], "by": _state["by"]}), encoding="utf-8")
        os.replace(tmp, STATE_PATH)
    except OSError:
        log.exception("could not save the Barndoor state")


_load()


def state() -> dict:
    with _lock:
        return {"locked": _state["locked"], "since": int(_state["since"] * 1000), "by": _state["by"], "wait": wait_s(), "has_pin": has_pin(),
                "left": max(0, MAX_TRIES - _state["fails"]), "max_tries": MAX_TRIES, "wrong": _state.get("wrong", 0)}


def _notify():
    s = state()
    for cb in list(listeners):
        try:
            cb(s)
        except Exception:
            log.exception("Barndoor listener failed")


# ------------------------------------------------------------------------------------------------ PIN
def _hash(pin: str, salt: bytes, it: int = ITER) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, it).hex()


def has_own_pin() -> bool:
    return Config.get("BandoorPin", "").startswith("pbkdf2$")


def has_pin() -> bool:
    return has_own_pin() or Pin.is_set()


def set_pin(new: str, current: str = "") -> tuple:
    """(ok, message). Changing an existing Barndoor PIN needs the current one; it can't be changed while locked."""
    if locked():
        return False, "The PC is locked by Barndoor. Unlock it first."
    if has_own_pin() and not _check(current):
        return False, "The current Barndoor PIN isn't right."
    if new == "":
        Config.save({"BandoorPin": ""})
        return True, "The Barndoor PIN is removed; Jarvis' security PIN is used instead." if Pin.is_set() else "The Barndoor PIN is removed."
    if not Pin.valid(new):
        return False, "Use 4 to 8 digits."
    salt = os.urandom(16)
    Config.save({"BandoorPin": f"pbkdf2${ITER}${salt.hex()}${_hash(new, salt)}"})
    return True, "Barndoor PIN saved."


def _check(answer: str) -> bool:
    d = Pin.digits(answer)
    if has_own_pin():
        _, it, salt, h = Config.get("BandoorPin").split("$")
        return hmac.compare_digest(_hash(d, bytes.fromhex(salt), int(it)), h)
    if Pin.is_set():
        _, it, salt, h = Config.get("SecurityPin").split("$")
        return hmac.compare_digest(Pin._hash(d, bytes.fromhex(salt), int(it)), h)
    return False


def wait_s() -> int:
    return max(0, int(_state["until"] - time.time() + 0.999))


# ------------------------------------------------------------------------------------------------ lock / unlock
def locked() -> bool:
    return _state["locked"]


def lock(by: str = "this PC", allow_without_pin: bool = False) -> tuple:
    """(ok, message)."""
    with _lock:
        if _state["locked"]:
            return True, "Barndoor protocol is already active."
        if not has_pin() and not allow_without_pin:
            return False, "Set a Barndoor PIN on the PC first (Settings > Security), so the PC can be opened again."
        _state.update(locked=True, since=time.time(), by=by, fails=0, until=0.0, pause=30.0, wrong=0)
        _save()
    log.warning("BARNDOOR PROTOCOL ACTIVE (by %s)", by)
    _notify()
    return True, "Barndoor protocol active. Barndoor mode is on: every display is covered."


def unlock_with_pin(answer: str) -> tuple:
    """(ok, message) for a PIN typed on the PC."""
    with _lock:
        if not _state["locked"]:
            return True, "The PC isn't locked."
        w = wait_s()
        if w:
            return False, f"Too many wrong PINs. Try again in {w} seconds."
        if _check(answer):
            _state.update(locked=False, fails=0, until=0.0, pause=30.0, by="")
            _save()
            ok = True
        else:
            _state["fails"] += 1
            _state["wrong"] = _state.get("wrong", 0) + 1       # the phone is told from the 3rd wrong PIN on (see Android AndroidLinkHost)
            left = MAX_TRIES - _state["fails"]
            if left <= 0:
                _state.update(fails=0, until=time.time() + _state["pause"], pause=min(900.0, _state["pause"] * 2))
            ok = False
    if ok:
        log.warning("Barndoor protocol ended with the PIN on the PC")
        _notify()
        return True, "Unlocked."
    log.warning("Barndoor: wrong PIN on the PC")
    _notify()
    w = wait_s()
    return False, (f"Wrong PIN. Locked for {w} seconds." if w else f"Wrong PIN. {MAX_TRIES - _state['fails']} tries left.")


def unlock_remote(by: str) -> tuple:
    """The paired phone (already authenticated over the encrypted link, and confirmed on the phone) opens the PC."""
    with _lock:
        if not _state["locked"]:
            return True, "The PC isn't locked."
        _state.update(locked=False, fails=0, until=0.0, pause=30.0, by="")
        _save()
    log.warning("Barndoor protocol ended from %s", by)
    _notify()
    return True, "Unlocked from your phone."


# v5.9.3 safety: never come back sealed when there is no PIN at all (Barndoor PIN or Jarvis's security PIN) to open it with - that would lock the
# owner out of their own PC for good.
try:
    if _state["locked"] and not has_pin():
        _state["locked"] = False
        log.warning("Barndoor was on, but no PIN is set - starting unlocked")
except Exception:
    pass
