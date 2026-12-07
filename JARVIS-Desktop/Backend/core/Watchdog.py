# -*- coding: utf-8 -*-
"""Auto-restart for JARVIS Desktop.

main.py calls `Watchdog.supervise()` first thing. Unless this process already is the watched one (env JARVIS_WATCHED=1), it becomes a tiny parent
that starts the real Jarvis as a child and:

* restarts it after a crash (any non-zero exit: a Python error that escaped, an access violation in a driver, Windows killing it ...),
  with back-off and at most 5 restarts in 10 minutes (then it gives up and leaves a report, instead of looping forever);
* restarts it when it hangs: the child touches a heartbeat file from the Qt main thread every 5 s; no heartbeat for 90 s = frozen;
* files a crash report each time (Backend/core/Crash.py) with the last lines of crash.log and jarvis.log;
* exits with the child when it quits normally (exit code 0). Exit code 3 = "restart me" (Settings uses it after big changes).

Switch it off with AutoRestart=Off in Settings, or start with --no-watchdog (developers). The parent loads no Qt and almost no Python, ~15 MB.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

RESTART_CODE = 3
HEARTBEAT_EVERY = 5.0
HANG_AFTER = 90.0
MAX_RESTARTS, WINDOW = 5, 600


def _child_cmd() -> list:
    args = [a for a in sys.argv[1:] if a != "--no-watchdog"]
    if getattr(sys, "frozen", False):
        return [sys.executable] + args
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe"):
        w = exe[:-10] + "pythonw.exe"
        exe = w if os.path.exists(w) else exe
    return [exe, os.path.abspath(sys.argv[0])] + args


def heartbeat_path() -> Path:
    from Backend.core.Config import LOG_DIR
    return LOG_DIR / "heartbeat"


def beat() -> None:
    """Called by the child (from a Qt timer on the main thread, so a frozen UI stops it)."""
    p = os.environ.get("JARVIS_HEARTBEAT")
    if p:
        _write_beat(Path(p))


def _write_beat(p: Path) -> None:
    """v5.9.1: write-then-rename, so the watchdog never reads a half-written (empty) file. An empty read used to count as "no heartbeat
    since 1970" and the watchdog killed a healthy Jarvis ("stopped responding for 1796588513 s")."""
    tmp = p.with_name(p.name + ".tmp")
    try:
        tmp.write_text(str(time.time()), encoding="ascii")
        os.replace(tmp, p)
    except OSError:
        try:
            p.write_text(str(time.time()), encoding="ascii")
        except OSError:
            pass


def _read_age(p: Path, last_age: float) -> float:
    """Seconds since the last heartbeat; an unreadable, empty or nonsense value keeps the previous answer instead of meaning "frozen"."""
    try:
        t = float(p.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return last_age
    if t <= 0 or t > time.time() + 60:
        return last_age
    return time.time() - t


def watched() -> bool:
    return os.environ.get("JARVIS_WATCHED") == "1"


def _enabled() -> bool:
    if "--no-watchdog" in sys.argv or os.environ.get("JARVIS_NO_WATCHDOG") == "1":
        return False
    try:
        from Backend.core import Config
        return Config.get("AutoRestart", "On").lower() not in ("off", "false", "0", "no")
    except Exception:
        return True


def supervise() -> None:
    """Returns at once in the child (or when switched off). In the parent it never returns: it runs the child until it quits, then exits."""
    if watched() or not _enabled():
        return
    from Backend.core.Config import LOG_DIR, log
    hb = heartbeat_path()
    restarts = []
    delay = 2.0
    env = {**os.environ, "JARVIS_WATCHED": "1", "JARVIS_HEARTBEAT": str(hb)}
    flags = 0x08000000 if sys.platform == "win32" else 0          # CREATE_NO_WINDOW
    while True:
        _write_beat(hb)
        started = time.time()
        env["JARVIS_RESTARTS"] = str(len(restarts))
        # after a crash, the next run starts in safe mode (Backend/core/Crash.py safe_mode): first without the COM audio add-ons, then also
        # without the microphone listener - so the next report tells which part was crashing
        env["JARVIS_SAFE_MODE"] = str(min(2, len([t for t in restarts if time.time() - t < WINDOW])))
        req = LOG_DIR / "safe_mode_request"            # v5.8: the server admin (remote command) or Settings asked for a safe-mode start
        try:
            env["JARVIS_SAFE_MODE"] = str(max(0, min(2, int(req.read_text(encoding="ascii").strip() or 0))))
            req.unlink()
        except (OSError, ValueError):
            pass
        try:
            child = subprocess.Popen(_child_cmd(), env=env, creationflags=flags)
        except Exception as e:
            log.error("watchdog could not start Jarvis (%s); running it directly", e)
            os.environ["JARVIS_WATCHED"] = "1"
            return
        hung = False
        age, misses, tick = 0.0, 0, time.monotonic()
        while child.poll() is None:
            time.sleep(2.0)
            now_m = time.monotonic()
            if now_m - tick > 20:                       # the PC slept or hibernated: the child could not beat either - start counting again
                _write_beat(hb)
                misses = 0
            tick = now_m
            age = _read_age(hb, age)
            misses = misses + 1 if age > HANG_AFTER else 0
            # three checks in a row (6 s apart from the first) must agree before a kill, and never a value bigger than the whole run
            if misses >= 3 and HANG_AFTER < age < (time.time() - started) + 30 and time.time() - started > HANG_AFTER:
                hung = True
                log.error("watchdog: Jarvis stopped responding for %.0f s - restarting it", age)
                child.kill()
                child.wait(10)
                break
        code = child.returncode
        if code == 0 and not hung:
            sys.exit(0)
        if code == RESTART_CODE and not hung:
            log.info("watchdog: restart requested")
            continue
        now = time.time()
        restarts = [t for t in restarts if now - t < WINDOW] + [now]
        what = "stopped responding" if hung else f"crashed (exit code {code if code is None or code >= 0 else code & 0xFFFFFFFF:#x})"
        session, where = "", ""
        try:
            from Backend.core import NativeCrash
            from Backend.core.Crash import tail as _tail
            session = NativeCrash.last_session(_tail(LOG_DIR / "crash.log", 400))
            where = NativeCrash.culprit(session)
        except Exception:
            pass
        if where and not hung:
            what += f" in {where}"
        level = env.get("JARVIS_SAFE_MODE", "0")
        try:
            from Backend.core import Crash
            from Backend.core.Crash import tail
            Crash.report("crash", f"Jarvis {what}", f"Restart #{len(restarts)} after {now - started:.0f} s of running (this run's safe mode: {level}).",
                         session or tail(LOG_DIR / "crash.log", 60), with_logs=True)
        except Exception:
            log.exception("watchdog: could not write the crash report")
        if len(restarts) > MAX_RESTARTS:
            log.error("watchdog: Jarvis crashed %d times in 10 minutes - not restarting again. See Data/Logs/crashes.", len(restarts))
            _tell_user(f"Jarvis crashed {len(restarts)} times in a few minutes, so it was not restarted again.\n\nThe reports are in:\n{LOG_DIR / 'crashes'}")
            sys.exit(1)
        if now - started > 300:
            delay = 2.0
        log.warning("watchdog: Jarvis %s - restarting in %.0f s", what, delay)
        time.sleep(delay)
        delay = min(delay * 2, 30.0)


def _tell_user(text: str) -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, text, "JARVIS", 0x30)
        except Exception:
            pass
