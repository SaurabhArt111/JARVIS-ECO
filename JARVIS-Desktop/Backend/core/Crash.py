# -*- coding: utf-8 -*-
"""Crash and error reports.

* Every unhandled error (any thread), every native crash the watchdog sees (Backend/core/Watchdog.py) and every "Report a problem" from
  Settings is written to Data/Logs/crashes/<time>-<kind>.json - readable by you, kept to the last 50.
* When a JARVIS Server is set (Settings > Phone link > Server address) and "Send crash reports" is on, the queued reports are sent to its
  /api/report endpoint, where the super-admin panel shows them. Reports contain the error, the stack, the last log lines, the app version and
  Windows version - never your settings, keys, chats or files. The same error is sent once per session, however often it happens.
"""
import hashlib
import json
import os
import platform
import re
import threading
import time
import traceback
import uuid
from pathlib import Path

from Backend.core import Config
from Backend.core.Config import LOG_DIR, log

VERSION = "5.6.0"
APP = "desktop"
KEEP = 50
_sent_this_session = set()
_lock = threading.Lock()


def safe_mode() -> int:
    """0 = normal. After a crash the watchdog restarts Jarvis in safe mode, turning off the native add-ons most likely to crash it:
    1 = audio ducking, the loudness meter and the Windows media-session reader (pycaw / comtypes / winrt);
    2 = also the microphone listener (use the hotkey or type; PortAudio). If Jarvis still crashes at level 2, the culprit is elsewhere
    (graphics driver / Qt) - which the reports then show."""
    try:
        return max(0, min(2, int(os.environ.get("JARVIS_SAFE_MODE", "0") or 0)))
    except ValueError:
        return 0


SAFE_MODE_OFF = {1: "audio ducking, loudness meter, media-session reader", 2: "audio ducking, loudness meter, media-session reader, microphone listener"}


def crash_dir() -> Path:
    d = LOG_DIR / "crashes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def install_id() -> str:
    v = Config.get("InstallId", "")
    if not v:
        v = uuid.uuid4().hex[:16]
        try:
            Config.save({"InstallId": v})
        except Exception:
            pass
    return v


_SECRET = re.compile(r"(?i)(api[_-]?key|token|password|secret|authorization|bearer)\s*[:=]\s*\S+|\b(sk|gsk|AIza|xox[bp])[-_A-Za-z0-9]{12,}")


def scrub(text: str) -> str:
    """Remove anything that looks like a key or password, and the user's home folder name, before a report leaves the PC."""
    text = _SECRET.sub(lambda m: (m.group(1) + "=***") if m.group(1) else "***", text or "")
    try:
        home = str(Path.home())
        if home and len(home) > 3:
            text = text.replace(home, "~")
    except Exception:
        pass
    return text


def tail(path: Path, lines: int = 120) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 64_000))
            data = f.read().decode("utf-8", "replace")
        return "\n".join(data.splitlines()[-lines:])
    except OSError:
        return ""


def device() -> str:
    try:
        return f"{platform.system()} {platform.release()} ({platform.machine()})"
    except Exception:
        return "Windows"


def signature(kind: str, title: str, stack: str) -> str:
    first = next((l.strip() for l in reversed((stack or "").splitlines()) if l.strip().startswith("File ")), "")
    return hashlib.sha1(f"{kind}|{title}|{first}".encode("utf-8", "replace")).hexdigest()[:16]


def report(kind: str, title: str, message: str = "", stack: str = "", note: str = "", with_logs: bool = True, send: bool = True) -> Path:
    """Write a report (and send it in the background when a server is configured). kind: crash | error | issue | restart."""
    rec = {"app": APP, "kind": kind, "title": scrub(title)[:200], "message": scrub(message)[:4000], "stack": scrub(stack)[:16000],
           "note": scrub(note)[:2000], "version": VERSION, "safe_mode": safe_mode(), "device": device(), "os": platform.platform(terse=True), "install": install_id(),
           "at": int(time.time() * 1000)}
    if with_logs:
        rec["logs"] = scrub(tail(LOG_DIR / "jarvis.log"))[:20000]
    sig = signature(kind, rec["title"], rec["stack"])
    rec["sig"] = sig
    with _lock:
        path = crash_dir() / f"{time.strftime('%Y%m%d-%H%M%S')}-{kind}-{sig[:6]}.json"
        path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
        files = sorted(crash_dir().glob("*.json"))
        for old in files[:-KEEP]:
            try:
                old.unlink()
            except OSError:
                pass
    if send and kind != "issue" and sig in _sent_this_session:
        return path
    _sent_this_session.add(sig)
    if send:
        threading.Thread(target=upload_pending, daemon=True, name="crash-upload").start()
    return path


def report_exception(exc_type, exc, tb, where: str = "") -> None:
    try:
        stack = "".join(traceback.format_exception(exc_type, exc, tb))
        report("error", f"{exc_type.__name__}: {str(exc)[:150]}" + (f" ({where})" if where else ""), str(exc), stack)
    except Exception:
        pass


def server_url() -> str:
    """http(s)://host:port/api/report from the Link server address (ws://host:port/ws), or ''."""
    if Config.get("CrashReports", "On").lower() in ("off", "false", "0", "no"):
        return ""
    url = (Config.get("CrashReportURL", "") or Config.get("LinkRelayURL", "")).strip()
    if not url:
        return ""
    url = re.sub(r"^ws", "http", url)
    url = re.sub(r"/ws/?$", "", url).rstrip("/")
    return url + "/api/report" if not url.endswith("/api/report") else url


def pending() -> list:
    return [p for p in sorted(crash_dir().glob("*.json")) if not p.with_suffix(".sent").exists()]


def upload_pending() -> int:
    """Send queued reports to the JARVIS Server. Returns how many were accepted (0 when no server is set / it is unreachable)."""
    url = server_url()
    if not url:
        return 0
    todo = pending()[-20:]
    if not todo:
        return 0
    reports = []
    for p in todo:
        try:
            reports.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            p.with_suffix(".sent").write_text("bad", encoding="utf-8")
    try:
        import requests
        headers = {"Content-Type": "application/json"}
        tok = Config.get("CrashReportToken", "")
        if tok:
            headers["X-Jarvis-Token"] = tok
        r = requests.post(url, data=json.dumps({"reports": reports}), headers=headers, timeout=10)
        if r.status_code != 200:
            log.info("crash reports not accepted by %s (%s)", url, r.status_code)
            return 0
        for p in todo:
            p.with_suffix(".sent").write_text(str(int(time.time())), encoding="utf-8")
        for s in crash_dir().glob("*.sent"):
            if not s.with_suffix(".json").exists():
                s.unlink(missing_ok=True)
        return len(todo)
    except Exception as e:
        log.info("crash reports could not be sent (%s); they stay queued", e.__class__.__name__)
        return 0


def install_hooks() -> None:
    """Route unhandled errors (main thread, worker threads, asyncio) into reports, next to the log entry main.py already writes."""
    import sys
    import threading as th
    prev_sys, prev_th = sys.excepthook, th.excepthook

    def sys_hook(t, v, tb):
        prev_sys(t, v, tb)
        if not issubclass(t, KeyboardInterrupt):
            report_exception(t, v, tb, "main thread")

    def th_hook(args):
        prev_th(args)
        report_exception(args.exc_type, args.exc_value, args.exc_traceback, getattr(args.thread, "name", "thread"))

    sys.excepthook, th.excepthook = sys_hook, th_hook
