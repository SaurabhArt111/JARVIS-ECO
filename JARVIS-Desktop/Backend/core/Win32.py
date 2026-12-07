# -*- coding: utf-8 -*-
"""Crash-safe access to user32 for the whole app (v5.8).

Why this exists - the 0xC0000005 crashes in python313.dll+0x89b14 (every dump in Data/Logs/crashes since 5.5):
    the GUI (Qt) thread called user32 through ctypes.windll (SetWindowPos for the island's "stay on top" timer, SetForegroundWindow for
    Barndoor, GetWindowText while listing windows ...). ctypes RELEASES the GIL for every such call. Those functions send window messages
    to Jarvis's own Qt windows synchronously, so Qt runs Python code (paint / move / resize handlers, queued signals) *inside* the ctypes
    call, re-entering the interpreter on a thread that has just given the GIL away. On Python 3.13 with PyQt5 that corrupts the frame
    stack ("Current thread ... <invalid frame>") and the process dies a few seconds to a few minutes later - with or without safe mode.

The fix:
  * `user32` below is a drop-in for ctypes.windll.user32. On the GUI (main) thread it calls through a GIL-HOLDING handle (ctypes.PyDLL,
    valid for stdcall APIs on 64-bit Windows where there is only one calling convention), so a re-entrant Qt callback runs exactly like any
    other PyQt callback. On every other thread it uses the normal GIL-releasing handle, so background threads never block the app.
  * `window_text()` uses InternalGetWindowText, which reads the title WITHOUT sending WM_GETTEXT, so listing windows from a background
    thread never makes the GUI thread run code, and a hung window can never freeze the caller.
"""
import sys
import threading

IS_WIN = sys.platform == "win32"
IS_64 = sys.maxsize > 2 ** 32


class _ThreadAwareDLL:
    """Attribute access returns the function from the GIL-holding handle on the main thread, the normal one elsewhere."""

    def __init__(self, name: str):
        import ctypes
        self._name = name
        self._free = ctypes.WinDLL(name)
        # PyDLL keeps the GIL during the call. stdcall == cdecl on x64; on 32-bit Python we cannot use it safely and keep the old behaviour.
        self._held = ctypes.PyDLL(name) if IS_64 else self._free
        self._main = threading.main_thread()

    def __getattr__(self, attr):
        lib = self._held if threading.current_thread() is self._main else self._free
        return getattr(lib, attr)

    @property
    def releasing(self):
        """The plain GIL-releasing handle, for calls that may block for a long time (never from the GUI thread with own windows)."""
        return self._free


if IS_WIN:
    user32 = _ThreadAwareDLL("user32")
else:  # pragma: no cover - other platforms never import the Windows paths
    user32 = None


def window_text(hwnd) -> str:
    """Title of any window without sending it a message (InternalGetWindowText): safe from any thread, never hangs, never re-enters Qt."""
    if not IS_WIN:
        return ""
    import ctypes
    buf = ctypes.create_unicode_buffer(512)
    try:
        n = user32.InternalGetWindowText(hwnd, buf, 512)
    except Exception:
        return ""
    return buf.value[:n] if n > 0 else ""


def on_gui_thread() -> bool:
    return threading.current_thread() is threading.main_thread()
