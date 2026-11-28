# -*- coding: utf-8 -*-
"""One safe home for COM (Windows audio sessions, volume, loudness meter, WMI) - this is what stops the "access violation" crashes.

What was going wrong
--------------------
comtypes (used by pycaw for the volume, the audio sessions and the loudness meter) releases an interface in ``__del__``. Jarvis used to
CoInitialize / CoUninitialize around every single call on short-lived worker threads, and a few pointers were even released twice
(``ctypes.cast(iface, POINTER(X))`` makes a second owner of the same reference). Interface wrappers that were still alive in a reference cycle
(an exception traceback is enough) were finalised LATER, by whichever thread happened to run Python's garbage collector - the GUI thread inside
``psutil.cpu_percent()``, a worker inside ``json.load()`` or ``subprocess.run()`` - after the apartment they belonged to had been torn down.
Calling ``Release()`` on such a pointer is an access violation, and Windows ends the process without any Python traceback
(Data/Logs/crash.log: "comtypes ... unknwn.py in Release" with a random innocent frame below it).

What this module does instead
-----------------------------
* ONE long-lived worker thread ("com-worker") lives in the multithreaded apartment (MTA) and is never uninitialised, so that apartment outlives
  every interface pointer in the process. All COM work is sent to it with ``run(fn)``.
* Threads that need COM for a long loop (the loudness meter, the audio ducker) join the very same MTA with ``enter_thread()`` - and never
  uninitialise it either.
* An interface that gets finalised on any OTHER thread is handed to the worker to ``Release()`` (the patched ``__del__`` below); it is never
  released from a thread that does not own it.
* After every job the worker collects young garbage, so cycles never sit around waiting for somebody else's garbage collector.

Everything is a quiet no-op off Windows, so the tests and other platforms run the same code inline.
"""
import contextlib
import ctypes
import gc
import queue
import sys
import threading

from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
COINIT_MULTITHREADED = 0x0

_q = queue.SimpleQueue()                 # jobs and raw addresses to release (SimpleQueue.put is safe to call from __del__)
_lock = threading.Lock()
_thread = None
_worker_id = None
_ready = threading.Event()
_local = threading.local()
_stats = {"jobs": 0, "deferred": 0, "timeouts": 0}
_patched = False


class _Job:
    __slots__ = ("fn", "args", "kw", "done", "result", "exc", "abandoned")

    def __init__(self, fn, args, kw):
        self.fn, self.args, self.kw = fn, args, kw
        self.done = threading.Event()
        self.result = None
        self.exc = None
        self.abandoned = False


# ------------------------------------------------------------------------------------------------ apartments
def _co_init():
    """Join the multithreaded apartment of this thread. Never paired with CoUninitialize on purpose."""
    if not IS_WIN:
        return True
    try:
        hr = ctypes.WinDLL("ole32").CoInitializeEx(None, COINIT_MULTITHREADED)
        # S_OK (0) / S_FALSE (1: already initialised the same way) are fine. RPC_E_CHANGED_MODE means this thread is already a
        # single-threaded apartment (e.g. the GUI thread): COM still works there, we just do not change it.
        return (hr & 0xFFFFFFFF) in (0, 1)
    except Exception:
        log.debug("CoInitializeEx failed", exc_info=True)
        return False


def on_worker() -> bool:
    return _worker_id is not None and threading.get_ident() == _worker_id


def worker_alive() -> bool:
    t = _thread
    return t is not None and t.is_alive()


def start() -> bool:
    """Start the COM worker (idempotent). Returns True when it is running."""
    global _thread
    if worker_alive():
        return True
    with _lock:
        if worker_alive():
            return True
        _ready.clear()
        _thread = threading.Thread(target=_main, name="com-worker", daemon=True)
        _thread.start()
    _ready.wait(5.0)
    return worker_alive()


def _main():
    global _worker_id
    _worker_id = threading.get_ident()
    _co_init()
    _ready.set()
    while True:
        item = _q.get()
        try:
            if item is None:
                break
            if isinstance(item, _Job):
                _execute(item)
            else:
                _raw_release(item)
        except BaseException:                      # nothing may ever kill the one COM thread
            log.debug("com-worker item failed", exc_info=True)
        finally:
            item = None
            try:
                gc.collect(1)                      # young cycles die HERE, inside the apartment that owns them
            except Exception:
                pass


def _execute(job: _Job):
    if job.abandoned:
        job.fn = job.args = job.kw = None
        return
    try:
        job.result = job.fn(*job.args, **job.kw)
    except BaseException as e:                     # re-raised in the caller's thread
        log.debug("COM job %s raised %r", getattr(job.fn, "__name__", job.fn), e)
        job.exc = e.with_traceback(None)           # the traceback would keep this job's interface pointers alive in ANOTHER thread
    finally:
        _stats["jobs"] += 1
        job.fn = job.args = job.kw = None
        job.done.set()


_NO_DEFAULT = object()


def run(fn, *args, timeout: float = 6.0, default=_NO_DEFAULT, **kw):
    """Run ``fn(*args, **kw)`` on the COM worker and return its result (exceptions are re-raised here).
    Inline when we already are the worker, or when COM does not exist (not Windows). When the worker does not answer within `timeout`
    seconds the call returns `default` (or raises TimeoutError) - the job is dropped if it has not started yet."""
    if not IS_WIN or on_worker():
        return fn(*args, **kw)
    if not start():
        if default is not _NO_DEFAULT:
            return default
        raise RuntimeError("COM worker is not available")
    job = _Job(fn, args, kw)
    _q.put(job)
    if not job.done.wait(timeout):
        job.abandoned = True
        _stats["timeouts"] += 1
        log.info("COM call %s timed out after %.1fs", getattr(fn, "__name__", fn), timeout)
        if default is not _NO_DEFAULT:
            return default
        raise TimeoutError(f"COM call timed out ({getattr(fn, '__name__', fn)})")
    if job.exc is not None:
        exc, job.exc = job.exc, None
        raise exc
    res, job.result = job.result, None
    return res


def enter_thread():
    """Make COM usable on the CALLING thread for a long-running loop (same multithreaded apartment as the worker). Cheap after the first call."""
    if not IS_WIN:
        return
    start()                                        # the worker keeps the apartment alive even after this thread ends
    if not getattr(_local, "joined", False):
        _co_init()
        _local.joined = True


def leave_thread():
    """Call when a COM loop ends: drop young garbage while the apartment is still alive. Nothing is uninitialised."""
    if not IS_WIN:
        return
    try:
        gc.collect(1)
    except Exception:
        pass


@contextlib.contextmanager
def thread_scope():
    enter_thread()
    try:
        yield
    finally:
        leave_thread()


# ------------------------------------------------------------------------------------------- safe __del__
def _raw_release(addr):
    """IUnknown::Release on a raw interface pointer (vtable slot 2), without any Python wrapper."""
    if not IS_WIN or not addr:
        return
    try:
        word = ctypes.sizeof(ctypes.c_void_p)
        vtbl = ctypes.c_void_p.from_address(addr).value
        fn = ctypes.c_void_p.from_address(vtbl + 2 * word).value
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(fn)(addr)
    except Exception:
        log.debug("raw release failed", exc_info=True)


def _addr_of(ptr):
    try:
        return ctypes.c_void_p.value.__get__(ptr, type(ptr))
    except Exception:
        return None


def _wrap_del(orig):
    """The finaliser every comtypes interface pointer gets: release on the COM worker, never from a foreign thread."""
    def __del__(self, _orig=orig):
        try:
            if _worker_id is None or on_worker():
                return _orig(self)                  # the worker never started (or this IS the worker): comtypes' own behaviour
            if getattr(type(self), "_com_shutting_down", False):
                return None                         # the process is exiting: releasing now is exactly the crash we avoid
            addr = _addr_of(self)
            if not addr:
                return None
            if not worker_alive():
                return None                         # nothing safe to hand it to: leaking one pointer beats an access violation
            _stats["deferred"] += 1
            _q.put(addr)
        except Exception:
            pass
        return None
    __del__._comsafe = True
    return __del__


def patch_class(base) -> bool:
    """Replace `base.__del__` (comtypes' _compointer_base) with the safe finaliser. Idempotent."""
    orig = base.__dict__.get("__del__")
    if orig is None:
        return False
    if getattr(orig, "_comsafe", False):
        return True
    base.__del__ = _wrap_del(orig)
    return True


def _find_pointer_base():
    for modname in ("comtypes._post_coinit.unknwn", "comtypes"):
        try:
            mod = __import__(modname, fromlist=["_compointer_base"])
            base = getattr(mod, "_compointer_base", None)
            if base is not None:
                return base
        except Exception:
            continue
    return None


def install() -> bool:
    """Call once, early, on the main thread (main.py): import comtypes where the GUI's apartment rules apply, start the worker and make every
    comtypes pointer release safely. Returns True when the safe finaliser is active."""
    global _patched
    if not IS_WIN:
        return False
    try:
        import comtypes                            # noqa: F401  (its import initialises COM for THIS thread; keep that on the main thread)
    except Exception as e:
        log.info("comtypes not installed (%s): volume / audio-session features are off", e)
        return False
    start()
    base = _find_pointer_base()
    if base is None:
        log.info("comtypes layout not recognised; COM calls still run on the safe worker")
        return False
    try:
        _patched = patch_class(base)
    except Exception:
        log.debug("could not patch comtypes finaliser", exc_info=True)
        _patched = False
    log.debug("ComSafe installed (safe finaliser: %s)", _patched)
    return _patched


def stats() -> dict:
    return dict(_stats, worker=worker_alive(), patched=_patched)
