# -*- coding: utf-8 -*-
"""Keeps Jarvis in touch with JARVIS Server: crash reports, the admin panel, remote commands and the relay work without anyone typing a URL.

* Uses ONE configured server URL like an API base (Backend/core/Server.py): JARVIS_SERVER_URL in the development .env, or Settings >
  Phone & server > Server URL. No discovery on the network (only if ServerAutoDiscover is switched on by hand).
* Says hello every 5 minutes (POST /api/hello): version, safe mode, phone link state, queued reports, results of earlier commands.
  The answer (JARVIS Server 3) can carry:
    commands      message / sync_now / upload_logs / safe_mode / restart, queued by the super-admin; acknowledged in the next hello
    announcement  shown once as a notification
    latest        "update available" (once per version)
    server        the public address (adopted when "Use the server's public address" is on and nothing else is set)
* Sends queued crash / bug reports in small gzip batches (see Crash.upload_pending).
* test() is the "Test server" button: address -> DNS -> TCP -> /api/info -> token -> report endpoint, each step in plain words.

Setting ServerAutoDiscover (On). Nothing runs when CrashReports is Off and no server is set.
"""
import json
import platform
import socket
import threading
import time
from urllib.parse import urlparse

from Backend.core import Config
from Backend.core.Config import LOG_DIR, log

INTERVAL = 300.0
_started = False
_wake = threading.Event()
_state = {"last_hello": 0.0, "last_ok": False, "last_error": "", "adopted": "", "server_version": "", "announcement": "", "latest": {}}
_acks = []
_seen = set()             # command ids already run (a lost ack must not run a command twice)
_notify = None
_restart = None


def base_url() -> str:
    """THE server address as an API base (http(s)://host:port), see Backend/core/Server.py. '' when reports are switched off or none is set."""
    from Backend.core import Server
    if Config.get("CrashReports", "On").lower() in ("off", "false", "0", "no"):
        return ""
    return Server.http_base()


def status() -> dict:
    from Backend.core import Crash
    return {"server": base_url(), **_state, "upload": dict(Crash.last_upload), "pending": len(Crash.pending())}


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


def _headers() -> dict:
    from Backend.core import Crash
    h = {"Content-Type": "application/json", "User-Agent": f"JARVIS-Desktop/{Crash.VERSION}"}
    from Backend.core import Server
    tok = Server.report_token()
    if tok:
        h["X-Jarvis-Token"] = tok
    return h


def _say(level, title, text):
    if _notify:
        try:
            _notify(level, title, text)
        except Exception:
            pass


def hello() -> bool:
    url = base_url()
    if not url:
        return False
    from Backend.core import Crash
    try:
        import psutil
        mem = int(psutil.Process().memory_info().rss / 1048576)
    except Exception:
        mem = 0
    acks, _acks[:] = list(_acks), []
    body = {"app": "desktop", "install": Crash.install_id(), "name": platform.node()[:80], "device": Crash.device()[:160],
            "os": platform.platform(terse=True)[:120], "version": Crash.VERSION, "safeMode": Crash.safe_mode(), "link": _link_info(),
            "pending": len(Crash.pending()), "acks": acks, "mem": mem}
    try:
        import requests
        r = requests.post(url + "/api/hello", data=json.dumps(body), headers=_headers(), timeout=8)
        ok = r.status_code == 200
        _state.update(last_hello=time.time(), last_ok=ok, last_error="" if ok else {401: "token needed", 403: "this PC is blocked"}.get(r.status_code, f"HTTP {r.status_code}"))
        if not ok:
            _acks[:0] = acks
            return False
        try:
            _handle_answer(r.json())
        except Exception:
            log.debug("server answer not understood", exc_info=True)
        return True
    except Exception as e:
        _acks[:0] = acks
        _state.update(last_hello=time.time(), last_ok=False, last_error=e.__class__.__name__)
        return False


def _handle_answer(a: dict):
    ann = a.get("announcement") or {}
    text = (ann.get("text") or "").strip()
    if text and text != Config.get("ServerAnnouncementSeen", ""):
        Config.save({"ServerAnnouncementSeen": text})
        _state["announcement"] = text
        _say("warn" if ann.get("level") in ("warning", "critical") else "info", "JARVIS Server", text)
    latest = a.get("latest") or {}
    if latest.get("version"):
        _state["latest"] = latest
        try:
            from Backend.core.Crash import VERSION
            newer = _cmp(latest["version"], VERSION) > 0
        except Exception:
            newer = False
        if newer and latest["version"] != Config.get("UpdateNoticeSeen", ""):
            Config.save({"UpdateNoticeSeen": latest["version"]})
            _say("info", f"JARVIS {latest['version']} is available", (latest.get("notes") or "A new version is ready.") + (f"  Download: {latest['url']}" if latest.get("url") else ""))
    req = a.get("updateRequired") or {}
    if req.get("min"):
        _state["update_required"] = req["min"]
    pub = (a.get("server") or "").strip()
    from Backend.core import Server
    if pub and Config.flag("UseServerPublicUrl", False) and not Server.locked() and Server.http_base(pub) != Server.http_base():
        Config.save({"ServerURL": Server.http_base(pub)})
        log.info("JARVIS Server says its public address is %s - using it", pub)
        try:
            from Backend import link
            m = link.manager()
            if m is not None:
                m.refresh_relays(); m.push_cfg()
        except Exception:
            pass
    for c in a.get("commands") or []:
        _run_command(c)


def _cmp(a, b) -> int:
    pa = [int(x) if x.isdigit() else 0 for x in str(a).replace("-", ".").split(".")]
    pb = [int(x) if x.isdigit() else 0 for x in str(b).replace("-", ".").split(".")]
    for i in range(max(len(pa), len(pb))):
        d = (pa[i] if i < len(pa) else 0) - (pb[i] if i < len(pb) else 0)
        if d:
            return 1 if d > 0 else -1
    return 0


def _run_command(c: dict):
    cid, kind, args = str(c.get("id", ""))[:24], c.get("type", ""), c.get("args") or {}
    if not cid or cid in _seen:
        if cid:
            _acks.append({"id": cid, "ok": True, "text": "already done"})
        return
    _seen.add(cid)
    from Backend.core import Crash
    ok, text = True, ""
    try:
        if kind == "message":
            _say("info", (args.get("title") or "JARVIS Server")[:80], (args.get("text") or "")[:500])
            text = "shown"
        elif kind == "sync_now":
            n = Crash.upload_pending()
            text = f"sent {n} report(s)"
        elif kind == "upload_logs":
            Crash.report("issue", "Log requested by the server admin", note="Sent by a remote command from the JARVIS Server panel.", with_logs=True)
            text = "log sent"
        elif kind in ("safe_mode", "restart"):
            from Backend.core import Watchdog
            if not Watchdog.watched():
                ok, text = False, "the watchdog is off (Settings > Crashes & restarts), so Jarvis cannot restart itself"
            else:
                if kind == "safe_mode":
                    (LOG_DIR / "safe_mode_request").write_text(str(int(args.get("level", 1))), encoding="ascii")
                text = "restarting"
                _acks.append({"id": cid, "ok": True, "text": text})
                hello()                                   # deliver the ack before going down
                _say("warn", "JARVIS Server", "Restarting Jarvis" + (" in safe mode" if kind == "safe_mode" else "") + " (requested by the server admin).")
                if _restart:
                    threading.Timer(3.0, _restart).start()
                return
        else:
            ok, text = False, f"unknown command {kind}"
    except Exception as e:
        ok, text = False, f"{e.__class__.__name__}: {e}"[:200]
    log.info("server command %s -> %s", kind, text)
    _acks.append({"id": cid, "ok": ok, "text": text})


def migrate_url():
    """v5.9: the old ws://…/ws relay setting becomes the one ServerURL (an API base)."""
    from Backend.core import Server
    if not Config.get("ServerURL", "").strip() and Config.get("LinkRelayURL", "").strip():
        b = Server.http_base(Config.get("LinkRelayURL", ""))
        if b:
            Config.save({"ServerURL": b})
            log.info("server address moved to ServerURL: %s", b)


def adopt_from_lan(notify=None) -> str:
    """Only when ServerAutoDiscover is switched ON (off by default since 5.9: the apps use the configured URL, like an API).
    Saves a JARVIS Server heard on the Wi-Fi when none is set. Returns the adopted URL or ''."""
    from Backend.core import Server
    if Server.raw() or not Config.flag("ServerAutoDiscover", False):
        return ""
    try:
        from Backend import link
        m = link.manager()
        found = m.discovery.found_relays() if m is not None else []
    except Exception:
        found = []
    if not found:
        return ""
    url = Server.http_base(found[0])
    Config.save({"ServerURL": url})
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
    _say("success", "JARVIS Server found", f"Using {url} for the phone link away from home, crash reports and live location.")
    return url


def sync_now():
    """Wake the loop: hello + send reports right away (Settings button, new report)."""
    _wake.set()


def test(url: str = "") -> list:
    """The "Test server" button. Returns [(ok, text)] for each step, stopping at the first failure."""
    out = []
    from Backend.core import Server
    raw = (url or Server.raw() or "").strip()
    bad = Server.problem(raw)
    if bad:
        return [(False, bad)]
    u = urlparse(Server.http_base(raw))
    secure = u.scheme == "https"
    port = u.port or (443 if secure else 80)
    http_base = Server.http_base(raw)
    out.append((True, f"Server URL: {http_base}" + ("  (from .env)" if Server.locked() and not url else "")))
    if u.hostname in ("localhost", "127.0.0.1"):
        out.append((True, "localhost = this PC. The phone can't use it: set this PC's LAN address or your domain if the phone should use the server too (a phone ignores localhost)."))
    try:
        ip = socket.getaddrinfo(u.hostname, port, proto=socket.IPPROTO_TCP)[0][4][0]
        out.append((True, f"{u.hostname} is {ip}"))
    except Exception:
        return out + [(False, f"The name {u.hostname} could not be found (DNS). Check the spelling or the internet connection.")]
    try:
        with socket.create_connection((u.hostname, port), timeout=5):
            out.append((True, f"Port {port} accepts connections"))
    except Exception as e:
        return out + [(False, f"Nothing answers on port {port} ({e.__class__.__name__}). Is JARVIS Server running? On the server PC allow Node.js "
                              f"through the Windows firewall (private networks), and start it with --interface lan.")]
    try:
        import requests
        r = requests.get(http_base + "/api/info", timeout=8)
        if r.status_code == 404:
            r2 = requests.get(http_base + "/health", timeout=8)
            if r2.ok:
                out.append((True, f"JARVIS Server {r2.json().get('version', '')} (an older version: update it for remote commands and big reports)"))
            else:
                return out + [(False, f"The address answers, but it is not a JARVIS Server (HTTP {r.status_code}).")]
        else:
            info = r.json()
            out.append((True, f"JARVIS Server {info.get('version', '')}" + (" · maintenance mode" if info.get("maintenance") else "")))
            if info.get("reportTokenRequired") and not Config.get("CrashReportToken", ""):
                out.append((False, "The server needs a report token: copy it from the admin panel (Server settings) into the Report token field."))
            if info.get("relayTokenRequired") and not Config.get("LinkRelayToken", ""):
                out.append((False, "The server needs a relay token: copy it from the admin panel into the Relay token field."))
        h = requests.post(http_base + "/api/hello", data=json.dumps({"app": "desktop", "install": __import__("Backend.core.Crash", fromlist=["x"]).install_id(),
                                                                       "name": platform.node()[:80], "version": __import__("Backend.core.Crash", fromlist=["x"]).VERSION}),
                          headers=_headers(), timeout=8)
        if h.status_code == 200:
            out.append((True, "Check-in accepted - this PC shows on the server's Devices page"))
        elif h.status_code == 401:
            out.append((False, "Check-in refused: wrong or missing report token."))
        elif h.status_code == 403:
            out.append((False, "This PC is blocked in the server's admin panel."))
        else:
            out.append((False, f"Check-in failed (HTTP {h.status_code})."))
    except Exception as e:
        msg = "certificate problem - use the domain name the certificate is for" if "SSL" in e.__class__.__name__ else e.__class__.__name__
        out.append((False, f"The server did not answer properly ({msg})."))
    return out


def start(notify=None, restart=None):
    """Background loop (daemon thread)."""
    global _started, _notify, _restart
    _notify, _restart = notify, restart
    if _started:
        return
    _started = True

    def loop():
        try:
            migrate_url()
        except Exception:
            pass
        _wake.wait(15)
        while True:
            _wake.clear()
            try:
                adopt_from_lan()
                hello()
                from Backend.core import Crash
                Crash.upload_pending()
                if _acks:
                    hello()                             # report command results right away
            except Exception:
                log.debug("server sync failed", exc_info=True)
            # the normal interval (or right away when woken: new report, Settings saved, Test passed)
            from Backend.core import Server
            _wake.wait(INTERVAL if Server.raw() else 60)
    threading.Thread(target=loop, daemon=True, name="server-sync").start()
