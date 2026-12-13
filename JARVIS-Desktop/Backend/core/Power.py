"""v5.9.7 - use less power while nobody is looking.

Windows 11 "Efficiency mode" (EcoQoS): when Jarvis is idle and its window is minimised or hidden, the process asks Windows to run it on the
efficient cores at a lower clock - Task Manager shows the green leaf. The moment Jarvis listens, thinks, speaks or its window is shown again,
it runs at full speed. Windows 10 ignores the request harmlessly. Settings key EfficiencyMode (default on).
"""
import ctypes
import sys
import threading

from Backend.core import Config
from Backend.core.Config import log

_lock = threading.Lock()
_state = {"busy": False, "visible": True, "applied": None}

PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
ProcessPowerThrottling = 4
IDLE_PRIORITY_CLASS, BELOW_NORMAL_PRIORITY_CLASS, NORMAL_PRIORITY_CLASS = 0x40, 0x4000, 0x20


class _Throttle(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_ulong), ("ControlMask", ctypes.c_ulong), ("StateMask", ctypes.c_ulong)]


def _apply(efficient: bool):
    if sys.platform != "win32" or _state["applied"] == efficient:
        return
    try:
        k32 = ctypes.windll.kernel32
        h = k32.GetCurrentProcess()
        t = _Throttle(PROCESS_POWER_THROTTLING_CURRENT_VERSION, PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
                      PROCESS_POWER_THROTTLING_EXECUTION_SPEED if efficient else 0)
        k32.SetProcessInformation(h, ProcessPowerThrottling, ctypes.byref(t), ctypes.sizeof(t))
        # below-normal priority while efficient: games and work get the CPU first (the wake word still runs, just politely)
        k32.SetPriorityClass(h, BELOW_NORMAL_PRIORITY_CLASS if efficient else NORMAL_PRIORITY_CLASS)
        _state["applied"] = efficient
        log.info("Efficiency mode %s", "on" if efficient else "off")
    except Exception:
        log.debug("efficiency mode not available", exc_info=True)


def _update():
    with _lock:
        _apply(Config.flag("EfficiencyMode", True) and not _state["busy"] and not _state["visible"])


def set_busy(state: str):
    """From Engine.stateChanged: idle | listening | thinking | speaking | error."""
    _state["busy"] = state in ("listening", "thinking", "speaking")
    _update()


def set_window_visible(visible: bool):
    _state["visible"] = bool(visible)
    _update()
