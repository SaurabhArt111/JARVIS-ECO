# -*- coding: utf-8 -*-
"""Audio ducking: while Jarvis speaks, every OTHER app's sound (music, videos, calls, games) is faded down so the voice is
clear, and faded smoothly back to exactly where it was when Jarvis has finished.

How it works (Windows): each app has its own volume in the Windows mixer (WASAPI audio sessions, the same thing the
"Volume mixer" shows). A dedicated worker thread - which owns the COM objects for its whole life, as COM requires -
remembers each app's volume, ramps it down to `DuckLevel` percent of itself, keeps watching for apps that start making
sound meanwhile, and ramps everything back up afterwards. The master volume is never touched.

Safety nets
* Jarvis's own sound (and helper processes it started, e.g. the PowerShell speech fallback) is never ducked.
* The original volumes are written to Data/duck_recovery.json while ducked, so if Jarvis is killed mid-sentence the next
  start puts your apps back where they were (see `recover()`).
* A short hold after speech ends keeps the music from "pumping" between two replies in a row.
* Everything degrades quietly: not Windows / no pycaw / no permission -> nothing happens.
"""
import json
import math
import os
import sys
import threading
import time

from Backend.core import Config
from Backend.core.Config import DATA_DIR, log

IS_WIN = sys.platform == "win32"
RECOVERY = DATA_DIR / "duck_recovery.json"
HOLD = 0.45                      # seconds to wait after the last speaker stops before fading back up
RESCAN = 2.0                     # while ducked, look for new audio apps this often (each scan makes new COM objects: not too often)
STEP = 0.025


# ------------------------------------------------------------------------------ session back-ends
class Session:
    """One app's audio stream. `key` is stable across scans, `name` is the process name (for the recovery file)."""
    key = ""
    name = ""
    pid = 0
    own = False

    def get(self) -> float:
        raise NotImplementedError

    def set(self, v: float):
        raise NotImplementedError


OWN_NAMES = {"python.exe", "pythonw.exe", "python3.exe", "py.exe", "jarvis.exe", "pythonservice.exe"}


def own_identity():
    """What counts as 'Jarvis' for audio: this process, everything it started, everything that started it (a venv python.exe shim, run_jarvis.bat's
    cmd, a terminal or IDE), and the interpreter's executable. Windows can attribute Jarvis's voice to ANY of these, not just os.getpid()."""
    pids, exes = {os.getpid()}, set()
    for e in (sys.executable, getattr(sys, "base_executable", ""), getattr(sys, "_base_executable", "")):
        if e:
            exes.add(os.path.normcase(os.path.abspath(e)))
    try:
        import psutil
        me = psutil.Process()
        pids |= {p.pid for p in me.parents()}
        pids |= {c.pid for c in me.children(recursive=True)}
    except Exception:
        pass
    return pids, exes


def is_own_process(pid, name, exe, own_pids, own_exes) -> bool:
    """True when this audio session belongs to Jarvis and must NEVER be ducked (ducking it would make Jarvis's own voice quieter)."""
    if pid in (0, None) or pid in own_pids:
        return True
    n = (name or "").lower()
    if n in OWN_NAMES:
        return True
    return bool(exe) and os.path.normcase(os.path.abspath(exe)) in own_exes


class PycawBackend:
    """Reads / writes per-app volumes through pycaw. Lives on (and must be used from) the ducker's thread."""

    def sessions(self, include_own=False):
        """Other apps' audio sessions (and, with include_own, Jarvis's own, marked .own) on the default output device."""
        from pycaw.pycaw import AudioUtilities
        own_pids, own_exes = own_identity()
        out = []
        for s in AudioUtilities.GetAllSessions():
            try:
                pid = s.ProcessId
                proc = s.Process
                name = proc.name().lower() if proc is not None else ""
                try:
                    exe = proc.exe() if proc is not None else ""
                except Exception:
                    exe = ""
                own = is_own_process(pid, name, exe, own_pids, own_exes)
                if (own and not include_own) or (proc is None and not own):
                    continue
                try:
                    if int(s.State) == 2:                 # AudioSessionStateExpired: the stream is gone, its COM object is about to die
                        continue
                except Exception:
                    pass
                vol = s.SimpleAudioVolume
                if vol is None:
                    continue
                try:
                    inst = s.InstanceIdentifier or ""
                except Exception:
                    inst = ""
                se = _PycawSession(f"{pid}:{inst}", name or "system", pid, vol)
                se.own = own
                out.append(se)
            except Exception:
                continue
        return out


class _PycawSession(Session):
    def __init__(self, key, name, pid, vol):
        self.key, self.name, self.pid, self._vol = key, name, pid, vol

    def get(self):
        return float(self._vol.GetMasterVolume())

    def set(self, v):
        self._vol.SetMasterVolume(max(0.0, min(1.0, float(v))), None)


# ----------------------------------------------------------------------------------------- the ducker
class Ducker:
    def __init__(self, backend_factory=None, com=None):
        self._factory = backend_factory
        self._com = com
        self._lock = threading.Lock()
        self._tokens = set()
        self._wake = threading.Event()
        self._thread = None
        self._stop = False
        self._release_at = None            # when the last token went away (for the hold)
        self.factor = 1.0                  # current ducking factor applied (1.0 = untouched)
        self._held = {}                    # key -> [session, original]
        self.active = False
        self._warned_empty = False

    # ------------------------------------------------------------------ config
    @staticmethod
    def enabled() -> bool:
        return Config.flag("DuckEnabled", True)

    @staticmethod
    def level() -> float:
        try:
            return max(0.0, min(0.9, int(Config.get("DuckLevel", "20")) / 100.0))
        except ValueError:
            return 0.2

    @staticmethod
    def fade() -> float:
        try:
            return max(0.05, min(3.0, int(Config.get("DuckFadeMs", "350")) / 1000.0))
        except ValueError:
            return 0.35

    # ------------------------------------------------------------------ public
    def begin(self, token="speech"):
        """Jarvis (or something else) starts making a sound: duck everything else. Pair with end(token)."""
        if not self.enabled() or not (IS_WIN or self._factory):
            return
        if self._factory is None and _safe_mode() >= 1:          # restarted after a crash: no COM audio sessions this run
            return
        with self._lock:
            self._tokens.add(token)
            self._release_at = None
            self._ensure_thread()
        self._wake.set()

    def end(self, token="speech"):
        with self._lock:
            self._tokens.discard(token)
            if not self._tokens:
                self._release_at = time.time() + HOLD
        self._wake.set()

    def restore_now(self):
        """Put everything back immediately (used on shutdown)."""
        with self._lock:
            self._tokens.clear()
            self._release_at = time.time()
        self._wake.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=1.5)

    def shutdown(self):
        self.restore_now()
        self._stop = True
        self._wake.set()

    def is_ducked(self) -> bool:
        return self.factor < 0.999

    # ------------------------------------------------------------------ worker
    def _ensure_thread(self):
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._run, daemon=True, name="ducker")
            self._thread.start()

    def _run(self):
        try:
            if self._com is not None:
                with self._com():
                    self._loop()
            elif IS_WIN:
                from Backend.system import SystemControl as SC
                with SC._com():
                    self._loop()
            else:
                self._loop()
        except Exception:
            log.exception("audio ducker crashed")
            self._held.clear()
            self.factor = 1.0

    def _backend(self):
        return self._factory() if self._factory else PycawBackend()

    def _loop(self):
        backend = self._backend()
        last_scan = 0.0
        while not self._stop:
            with self._lock:
                want_duck = bool(self._tokens) or (self._release_at is not None and time.time() < self._release_at)
                idle = not self._tokens and self._release_at is None
            if idle and not self._held:
                self._wake.wait(timeout=30)           # nothing to do: sleep until begin() wakes us
                self._wake.clear()
                if self._stop:
                    return
                continue
            target = self.level() if want_duck else 1.0
            now = time.time()
            if want_duck and now - last_scan >= RESCAN:
                self._scan(backend)
                last_scan = now
            self._ramp(target)
            if not want_duck and self.factor >= 0.999:
                self._finish()
                with self._lock:
                    self._release_at = None
                continue
            time.sleep(STEP)

    def _scan(self, backend):
        """Find audio apps we are not holding yet and remember their volume before touching it."""
        try:
            sessions = backend.sessions()
        except Exception as e:
            log.info("ducking: could not read audio sessions: %s", e)
            return
        added = False
        newly = []
        for s in sessions:
            if s.key in self._held:
                self._held[s.key][0] = s                  # fresh COM object for the same stream
                continue
            newly.append(s.name)
            try:
                orig = s.get()
            except Exception:
                continue
            # a stream that is ALREADY quiet because of an earlier crash must not be remembered as "normal"
            self._held[s.key] = [s, self._recovered_volume(s, orig)]
            added = True
        if added:
            self._write_recovery()
            log.info("ducking: lowering %s to %d%% (Jarvis's own audio is left alone)", ", ".join(sorted(set(newly))), int(self.level() * 100))
        elif not sessions and not self._held and not self._warned_empty:
            self._warned_empty = True                      # once per run: the most useful clue when ducking 'does nothing'
            log.info("ducking: no other app is playing sound on the default output device right now")

    def _ramp(self, target):
        """Move the shared factor toward `target` using the configured fade time, then apply it to every held stream."""
        span = max(0.0, 1.0 - self.level())
        step = (STEP / self.fade()) * (span if span > 0 else 1.0)
        if abs(self.factor - target) <= step:
            self.factor = target
        else:
            self.factor += step if target > self.factor else -step
        eased = self.factor
        for key, (s, orig) in list(self._held.items()):
            try:
                s.set(orig * eased)
            except Exception:
                self._held.pop(key, None)                # the app closed: nothing to restore
        self.active = self.factor < 0.999

    def _finish(self):
        for key, (s, orig) in list(self._held.items()):
            try:
                s.set(orig)
            except Exception:
                pass
        self._held.clear()
        self.factor = 1.0
        self.active = False
        self._write_recovery(clear=True)

    # ------------------------------------------------------------------ crash recovery
    def _write_recovery(self, clear=False):
        try:
            data = {} if clear else {s.name + "|" + k: o for k, (s, o) in self._held.items()}
            tmp = str(RECOVERY) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, RECOVERY)
        except Exception:
            pass

    def _recovered_volume(self, s, current):
        """If a previous run died while ducked, trust the saved original over the (still lowered) current value."""
        try:
            if RECOVERY.exists() and not self._held:
                with open(RECOVERY, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                for k, o in saved.items():
                    if k.split("|", 1)[0] == s.name and o > current + 0.02:
                        return float(o)
        except Exception:
            pass
        return current


def _safe_mode() -> int:
    try:
        from Backend.core import Crash
        return Crash.safe_mode()
    except Exception:
        return 0


_default = Ducker()


def begin(token="speech"):
    _default.begin(token)


def end(token="speech"):
    _default.end(token)


def is_ducked() -> bool:
    return _default.is_ducked()


def shutdown():
    _default.shutdown()


def diagnose():
    """What the ducker sees right now (for Settings > Test ducking and the log): [{'name', 'pid', 'volume', 'own'}]. Windows only."""
    if not IS_WIN:
        return []
    try:
        from Backend.core import ComSafe

        def read():
            sessions = PycawBackend().sessions(include_own=True)
            try:
                return [{"name": s.name, "pid": s.pid, "volume": round(s.get(), 2), "own": s.own} for s in sessions]
            finally:
                del sessions
        rows = ComSafe.run(read, timeout=6.0)
        log.info("ducking diagnose: %s", rows)
        return rows
    except Exception as e:
        log.warning("ducking diagnose failed: %s", e)
        return []


def recover():
    """Call once at start-up: if the last run died while ducked, give every app its normal volume back."""
    if not IS_WIN:
        return
    try:
        if not RECOVERY.exists():
            return
        with open(RECOVERY, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if not saved:
            return
        from Backend.core import ComSafe

        def restore():
            sessions = PycawBackend().sessions()
            try:
                for s in sessions:
                    for k, o in saved.items():
                        if k.split("|", 1)[0] == s.name:
                            try:
                                if s.get() < o - 0.02:
                                    s.set(o)
                            except Exception:
                                pass
            finally:
                del sessions
        ComSafe.run(restore, timeout=6.0)
        with open(RECOVERY, "w", encoding="utf-8") as f:
            f.write("{}")
        log.info("restored app volumes left lowered by a previous run")
    except Exception as e:
        log.info("duck recovery skipped: %s", e)
