# -*- coding: utf-8 -*-
r"""Start Jarvis with Windows.

One value in the current user's Run key (HKCU\Software\Microsoft\Windows\CurrentVersion\Run) - no admin rights, no scheduled task, nothing outside
the user's own profile. Turned on/off by the Settings switch "StartWithWindows" (or by voice) and re-checked at every launch (`sync`), so a moved
folder / new .exe location repairs itself and a switch that is Off removes the entry again.

Jarvis starts with `--startup`: straight into the tray (no window, no spoken greeting), after waiting for the desktop to be ready, and at a lower
priority for the first minute so logging in stays quick.
"""
import os
import sys
import time

IS_WIN = sys.platform == "win32"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"     # Task Manager > Startup apps writes here
VALUE = "Jarvis"
FLAG = "--startup"


def _pythonw() -> str:
    """The windowless interpreter of the environment Jarvis runs in (no console flashing up at login)."""
    exe = sys.executable
    d, n = os.path.split(exe)
    w = os.path.join(d, "pythonw.exe")
    return w if n.lower() == "python.exe" and os.path.exists(w) else exe


def command() -> str:
    """The exact command line registered for login."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" {FLAG}'
    main = os.path.abspath(sys.argv[0]) if sys.argv and sys.argv[0].lower().endswith("main.py") else os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "main.py")
    return f'"{_pythonw()}" "{main}" {FLAG}'


def _winreg():
    if not IS_WIN:
        return None
    try:
        import winreg
        return winreg
    except ImportError:
        return None


def registered() -> str:
    """The command currently registered for login ('' = none)."""
    reg = _winreg()
    if reg is None:
        return ""
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_READ) as k:
            return str(reg.QueryValueEx(k, VALUE)[0])
    except OSError:
        return ""


def _approved() -> bool:
    """False when the user switched Jarvis off in Task Manager > Startup apps (Windows then ignores the Run entry)."""
    reg = _winreg()
    if reg is None:
        return True
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, APPROVED_KEY, 0, reg.KEY_READ) as k:
            data = reg.QueryValueEx(k, VALUE)[0]
            return not (isinstance(data, (bytes, bytearray)) and data and data[0] & 1)
    except OSError:
        return True


def _approve(on: bool):
    reg = _winreg()
    if reg is None:
        return
    try:
        with reg.CreateKey(reg.HKEY_CURRENT_USER, APPROVED_KEY) as k:
            if on:
                try:
                    reg.DeleteValue(k, VALUE)                  # no entry = enabled
                except OSError:
                    pass
            else:
                reg.SetValueEx(k, VALUE, 0, reg.REG_BINARY, bytes([3]) + bytes(11))
    except OSError:
        pass


def is_enabled() -> bool:
    cmd = registered()
    return bool(cmd) and _approved()


def enable() -> tuple:
    reg = _winreg()
    if reg is None:
        return False, "Starting with Windows only works on Windows."
    try:
        with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY) as k:
            reg.SetValueEx(k, VALUE, 0, reg.REG_SZ, command())
        _approve(True)
        return True, "Jarvis will now start with Windows, quietly in the tray."
    except OSError as e:
        return False, f"I couldn't set that up ({e})."


def disable() -> tuple:
    reg = _winreg()
    if reg is None:
        return False, "Starting with Windows only works on Windows."
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as k:
            reg.DeleteValue(k, VALUE)
    except FileNotFoundError:
        pass
    except OSError as e:
        return False, f"I couldn't turn that off ({e})."
    return True, "Jarvis will no longer start with Windows."


def set_enabled(on: bool) -> tuple:
    """Switch it and remember the choice in the settings."""
    from Backend.core import Config
    ok, msg = enable() if on else disable()
    if ok:
        Config.save({"StartWithWindows": "On" if on else "Off"})
    return ok, msg


def sync() -> None:
    """At launch: make Windows agree with the setting (and repair an entry that points at an old location). Never raises."""
    if not IS_WIN:
        return
    try:
        from Backend.core import Config
        if Config.flag("StartWithWindows", True):
            if registered() != command():
                enable()
        elif registered():
            disable()
    except Exception:
        pass


# ----------------------------------------------------------------------------------------- the quiet login start
def wait_for_desktop(max_s: float = 25.0, settle_s: float = 3.0) -> bool:
    """At login the Run entry fires while Windows is still building the desktop. Wait (windowless, nobody sees it) until the taskbar exists, then
    give the shell a moment to settle. True when the taskbar was found."""
    if not IS_WIN:
        return True
    try:
        import ctypes
        find = ctypes.windll.user32.FindWindowW
        t0 = time.monotonic()
        while time.monotonic() - t0 < max_s:
            if find("Shell_TrayWnd", None):
                time.sleep(settle_s)
                return True
            time.sleep(0.5)
    except Exception:
        pass
    return False
