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

VERSION = "5.9.0"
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
        try:                                    # the sync loop sends it (one sender at a time; none running in the watchdog process)
            from Backend.core import ServerSync
            if ServerSync._started:
                ServerSync.sync_now()
                return path
        except Exception:
            pass
        threading.Thread(target=upload_pending, daemon=True, name="crash-upload").start()
    return path


def report_exception(exc_type, exc, tb, where: str = "") -> None:
    try:
        stack = "".join(traceback.format_exception(exc_type, exc, tb))
        report("error", f"{exc_type.__name__}: {str(exc)[:150]}" + (f" ({where})" if where else ""), str(exc), stack)
    except Exception:
        pass


def server_url() -> str:
    """<server>/api/report from THE server URL (Backend/core/Server.py: JARVIS_SERVER_URL in .env, or Settings), or ''."""
    if Config.get("CrashReports", "On").lower() in ("off", "false", "0", "no"):
        return ""
    custom = Config.get("CrashReportURL", "").strip()
    if custom:
        url = re.sub(r"^ws", "http", custom)
        url = re.sub(r"/ws/?$", "", url).rstrip("/")
        return url if url.endswith("/api/report") else url + "/api/report"
    from Backend.core import Server
    base = Server.http_base()
    return base + "/api/report" if base else ""


def pending() -> list:
    return [p for p in sorted(crash_dir().glob("*.json")) if not p.with_suffix(".sent").exists()]


# v5.8: what happened the last time reports were sent (shown in Settings > Crashes & restarts, "Test server")
last_upload = {"at": 0.0, "ok": None, "sent": 0, "left": 0, "error": ""}
BATCH_BYTES = 600_000          # JSON per request before gzip (JARVIS Server 3 takes 4 MB; v2 servers only 96 KB, see _shrink)
BATCH_MAX = 10


def _headers() -> dict:
    h = {"Content-Type": "application/json", "Content-Encoding": "gzip", "User-Agent": f"JARVIS-Desktop/{VERSION}"}
    from Backend.core import Server
    tok = Server.report_token()
    if tok:
        h["X-Jarvis-Token"] = tok
    return h


def _shrink(rec: dict, limit: int) -> dict:
    """Make one report fit `limit` bytes of JSON: the log and the stack are trimmed from the top (their END is what matters)."""
    r = dict(rec)
    for key, keep in (("logs", 12000), ("stack", 12000), ("logs", 4000), ("stack", 4000), ("logs", 0), ("message", 1000)):
        if len(json.dumps(r)) <= limit:
            break
        v = r.get(key) or ""
        r[key] = ("…" + v[-keep:]) if keep and len(v) > keep else ("" if not keep else v)
    return r


def upload_pending() -> int:
    """Send queued reports to the JARVIS Server in small gzip batches. Returns how many were accepted.

    v5.7 sent up to 20 reports with their logs in ONE request (~700 KB); JARVIS Server 2.x refused anything over 96 KB by cutting the
    connection, so every upload failed with a ConnectionError and the queue only grew. Now: batches of <= 600 KB / 10 reports, gzip, and a
    batch the server still finds too large (HTTP 413) is split, then shrunk, so one huge report can never block the queue again."""
    url = server_url()
    if not url:
        return 0
    todo = pending()[-60:]
    if not todo:
        last_upload.update(at=time.time(), ok=True, sent=0, left=0, error="")
        return 0
    items = []
    for p in todo:
        try:
            items.append((p, json.loads(p.read_text(encoding="utf-8"))))
        except Exception:
            p.with_suffix(".sent").write_text("bad", encoding="utf-8")
    try:
        import gzip
        import requests
    except Exception:
        return 0
    sent = 0
    error = ""

    def post(batch) -> int:
        body = gzip.compress(json.dumps({"reports": [r for _, r in batch]}).encode("utf-8"))
        r = requests.post(url, data=body, headers=_headers(), timeout=20)
        return r.status_code

    queue = []
    cur, size = [], 0
    for it in items:
        n = len(json.dumps(it[1]))
        if cur and (size + n > BATCH_BYTES or len(cur) >= BATCH_MAX):
            queue.append(cur); cur, size = [], 0
        cur.append(it); size += n
    if cur:
        queue.append(cur)
    while queue:
        batch = queue.pop(0)
        try:
            code = post(batch)
        except Exception as e:
            error = e.__class__.__name__
            log.info("crash reports could not be sent to %s (%s); they stay queued", url, error)
            break
        if code == 200:
            for p, _ in batch:
                p.with_suffix(".sent").write_text(str(int(time.time())), encoding="utf-8")
            sent += len(batch)
            continue
        if code == 413:
            if len(batch) > 1:
                half = len(batch) // 2
                queue[:0] = [batch[:half], batch[half:]]
                continue
            p, rec = batch[0]
            small = _shrink(rec, 80_000)              # also fits a JARVIS Server 2.x (96 KB)
            if small != rec:
                queue.insert(0, [(p, small)])
                continue
            p.with_suffix(".sent").write_text("too large", encoding="utf-8")
            continue
        error = {401: "the server wants a report token (Settings > Phone link)", 403: "this PC is blocked on the server",
                 429: "the server asked to slow down", 503: "the server is not accepting reports right now"}.get(code, f"HTTP {code}")
        log.info("crash reports not accepted by %s: %s", url, error)
        break
    for s in crash_dir().glob("*.sent"):
        if not s.with_suffix(".json").exists():
            s.unlink(missing_ok=True)
    last_upload.update(at=time.time(), ok=not error, sent=sent, left=len(pending()), error=error)
    return sent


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
