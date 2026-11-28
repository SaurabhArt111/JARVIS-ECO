# -*- coding: utf-8 -*-
"""Low power, low memory, no lag.

What Jarvis does so it costs next to nothing while you are doing something else:

  * background mode - when no Jarvis window is open and nothing is happening, Windows is told the process is background work ("EcoQoS": the
    threads move to the efficient cores at a low clock). The moment you talk, type or open a window it is full speed again;
  * memory - Python's garbage collector runs rarely (fewer pauses) but is run once when Jarvis goes quiet, and the working set (the RAM the
    process really holds) is handed back to Windows when it goes to the background and every few minutes after;
  * start-up - the first minute after logging in Jarvis runs at a lower priority so Windows finishes starting up first.

Everything here is optional and fails silently: it can never stop Jarvis from running. Off-switch: Settings > General > "Save power and RAM".
"""
import gc
import sys
import threading

IS_WIN = sys.platform == "win32"
BELOW_NORMAL, NORMAL = 0x00004000, 0x00000020
_PROCESS_POWER_THROTTLING = 4
_state = {"background": False, "tuned": False}


def _k32():
    import ctypes
    return ctypes.windll.kernel32


def tune_gc() -> None:
    """Fewer, cheaper garbage collections: the default (every 700 allocations) interrupts the interface far more often than needed."""
    if _state["tuned"]:
        return
    _state["tuned"] = True
    gc.collect()
    try:
        gc.freeze()                                    # everything built during start-up is long-lived: never scan it again
    except AttributeError:
        pass
    gc.set_threshold(20000, 20, 20)


def trim_memory() -> bool:
    """Collect garbage, then give the unused part of the process' RAM back to Windows (it is paged back in on demand)."""
    gc.collect()
    if not IS_WIN:
        return False
    try:
        k = _k32()
        return bool(k.SetProcessWorkingSetSize(k.GetCurrentProcess(), -1, -1))
    except Exception:
        return False


def set_background(on: bool) -> bool:
    """EcoQoS on/off for this process (Windows 10 1709+; ignored where unsupported)."""
    _state["background"] = bool(on)
    if not IS_WIN:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class THROTTLE(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]
        k = _k32()
        st = THROTTLE(1, 1, 1 if on else 0)
        return bool(k.SetProcessInformation(k.GetCurrentProcess(), _PROCESS_POWER_THROTTLING, ctypes.byref(st), ctypes.sizeof(st)))
    except Exception:
        return False


def set_priority(below_normal: bool) -> bool:
    if not IS_WIN:
        return False
    try:
        k = _k32()
        return bool(k.SetPriorityClass(k.GetCurrentProcess(), BELOW_NORMAL if below_normal else NORMAL))
    except Exception:
        return False


def gentle_start(seconds: float = 60.0) -> None:
    """Right after login: lower priority for a minute so the desktop and other start-up programs are not slowed down by Jarvis."""
    if set_priority(True):
        t = threading.Timer(seconds, set_priority, args=(False,))
        t.daemon = True
        t.start()


def is_background() -> bool:
    return _state["background"]


def should_be_background(window_visible: bool, island_busy: bool, engine_busy: bool, idle_s: float, after_s: float = 20.0) -> bool:
    """Pure decision: background only when nothing at all is going on for a while."""
    return not window_visible and not island_busy and not engine_busy and idle_s >= after_s
