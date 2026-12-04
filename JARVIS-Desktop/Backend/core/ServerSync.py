# -*- coding: utf-8 -*-
"""Keeps Jarvis in touch with JARVIS Server, so crash reports, the admin panel and the relay work without anyone typing a URL.

* Finds the server by itself: a JARVIS Server on the same Wi-Fi announces itself on UDP 47801 (on by default since server 2.1). When no
  server is set yet, the first one heard is saved as LinkRelayURL (crash reports and live location use the same address).
* Says hello every 5 minutes (POST /api/hello): version, safe mode, whether the phone link is up, how many reports are still queued. That is
  what the admin panel's Devices page shows.
* Sends queued crash / bug reports every 5 minutes too (not only at start), so a report written while offline goes out later.
* The phone gets the server address from the PC over the encrypted link (message "cfg"), so it has to be set only once.

Setting ServerAutoDiscover (On). Nothing runs when CrashReports is Off and no server is set.
"""
import json
import platform
import threading
import time

from Backend.core import Config
from Backend.core.Config import log

INTERVAL = 300.0
_started = False
_state = {"last_hello": 0.0, "last_ok": False, "last_error": "", "adopted": ""}


def base_url() -> str:
    from Backend.core import Crash
    u = Crash.server_url()
    return u[: -len("/api/report")] if u.endswith("/api/report") else u


def status() -> dict:
    return {"server": base_url(), **_state}


def _link_info() -> dict:
    try:
        from Backend import link
        m = link.manager()
        if m is None:
            return {"paired": False, "connected": False}
        st = m.status()
        peers = st.get("peers") or []
        on = [p for p in peers if p.get("online")]
        return {"paired": bool(peers), "connected": bool(on), "route": (on[0].get("route") if on else ""), "peer": ((on or peers or [{}])[0].get("name") or "")}
    except Exception:
        return {"paired": False, "connected": False}


def hello() -> bool:
    url = base_url()
    if not url:
        return False
    from Backend.core import Crash
    body = {"app": "desktop", "install": Crash.install_id(), "name": platform.node()[:80], "device": Crash.device()[:160],
            "os": platform.platform(terse=True)[:120], "version": Crash.VERSION, "safeMode": Crash.safe_mode(), "link": _link_info(),
            "pending": len(Crash.pending())}
    try:
        import requests
        h = {"Content-Type": "application/json"}
        tok = Config.get("CrashReportToken", "")
        if tok:
            h["X-Jarvis-Token"] = tok
        r = requests.post(url + "/api/hello", data=json.dumps(body), headers=h, timeout=8)
        _state.update(last_hello=time.time(), last_ok=r.status_code == 200, last_error="" if r.status_code == 200 else f"HTTP {r.status_code}")
        return r.status_code == 200
    except Exception as e:
        _state.update(last_hello=time.time(), last_ok=False, last_error=e.__class__.__name__)
        return False


def adopt_from_lan(notify=None) -> str:
    """Save a JARVIS Server heard on the Wi-Fi when none is set. Returns the adopted URL or ''."""
    if Config.get("LinkRelayURL", "").strip() or not Config.flag("ServerAutoDiscover", True):
        return ""
    try:
        from Backend import link
        m = link.manager()
        found = m.discovery.found_relays() if m is not None else []
    except Exception:
        found = []
    if not found:
        return ""
    url = found[0]
    Config.save({"LinkRelayURL": url})
    _state["adopted"] = url
    log.info("found JARVIS Server on this Wi-Fi: %s (saved as the server address)", url)
    try:
        from Backend import link
        m = link.manager()
        if m is not None:
            m.refresh_relays()
            m.push_cfg()
    except Exception:
        pass
    if notify:
        try:
            notify("success", "JARVIS Server found", f"Using {url} for the phone link away from home, crash reports and live location.")
        except Exception:
            pass
    return url


def start(notify=None):
    """Background loop (daemon thread)."""
    global _started
    if _started:
        return
    _started = True

    def loop():
        time.sleep(15)
        n = 0
        while True:
            try:
                adopt_from_lan(notify)
                hello()
                from Backend.core import Crash
                Crash.upload_pending()
            except Exception:
                log.debug("server sync failed", exc_info=True)
            n += 1
            # look for a server every 20 s while none is set, otherwise wait the normal interval
            time.sleep(20 if not Config.get("LinkRelayURL", "").strip() else INTERVAL)
    threading.Thread(target=loop, daemon=True, name="server-sync").start()
