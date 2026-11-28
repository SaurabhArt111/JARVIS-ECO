# -*- coding: utf-8 -*-
"""Safety layer: this assistant can NOT delete anything - with ONE narrow exception, "clean my temp files" (see TempClean.py): it only touches
the user's own %TEMP% folder, never forces anything that is open or in use, and a request that names anything else is refused as usual.

Two independent guards:
 1. `is_delete_request(text)`  - catches user requests (typed or spoken).
 2. `is_blocked_command(cmd)`  - catches anything an LLM decision might emit.
In addition, no code path in this project deletes user files, folders,
applications, history or data. Existing files are never overwritten either
(new files get a timestamp suffix).
"""
import re

REFUSALS = [
    "I'm not able to delete anything. That capability is deliberately switched off.",
    "Deleting isn't something I can do. I can open, move or organise things, but never remove them.",
    "I don't have permission to delete or erase anything, so I'll leave that one for you to do manually.",
]

_HARD = r"(delete|erase|wipe|shred|destroy|uninstall|rmdir|purge|trash|obliterate|annihilate|format\s+(?:the\s+)?(?:drive|disk|disc|usb|partition)|rm\s+-?r?f?|del\s+/|remove-item|empty\s+(?:the\s+)?(?:recycle\s*bin|trash|bin))"
_SOFT_VERB = r"(remove|clear|get\s+rid\s+of|throw\s+away|discard|drop)"
_SOFT_OBJ = (r"(file|files|folder|folders|directory|document|documents|photo|photos|picture|pictures|"
             r"image|images|video|videos|app|apps|application|program|software|history|log|logs|chat|"
             r"chats|data|cache|recycle|bin|download|downloads|everything|all|memory|notes?|reminders?|"
             r"conversation|messages?|it|them|that|this)")

_HARD_RE = re.compile(rf"\b{_HARD}\b", re.I)
_SOFT_RE = re.compile(rf"\b{_SOFT_VERB}\b(?:\s+\w+){{0,3}}?\s+\b{_SOFT_OBJ}\b", re.I)
# benign phrases that merely contain a soft verb
_ALLOW = re.compile(r"\b(remove|clear)\s+(?:the\s+)?(?:background\s+noise|noise|distractions?|focus|filter)\b", re.I)


def is_delete_request(text: str) -> bool:
    if not text:
        return False
    t = text.strip()
    if _HARD_RE.search(t):
        return True
    if _ALLOW.search(t):
        return False
    return bool(_SOFT_RE.search(t))


def is_temp_cleanup_request(text: str) -> bool:
    """The one deletion request that is allowed: a request that is ONLY about the temporary files (checked strictly in TempClean)."""
    try:
        from Backend.core import TempClean
        return TempClean.is_temp_cleanup_request(text)
    except Exception:
        return False


def is_blocked_command(cmd: str) -> bool:
    """Used on LLM-produced decisions before they are executed."""
    c = (cmd or "").strip().lower()
    if c.startswith("blocked"):
        return True
    return is_delete_request(c)


def refusal(seed: str = "") -> str:
    return REFUSALS[sum(map(ord, seed)) % len(REFUSALS)] if seed else REFUSALS[0]


# ======================================================================================================
# System protection: terminals, Jarvis itself and anything inside the Windows folder are never closed,
# typed into or searched.  (Closing "the terminal" can kill the shell Jarvis was started from, and
# anything under C:\Windows / System32 belongs to the operating system, not to the user.)
# ======================================================================================================
import os
import sys
from pathlib import PureWindowsPath

IS_WIN = sys.platform == "win32"

TERMINALS = {"cmd", "powershell", "powershell_ise", "pwsh", "windowsterminal", "wt", "conhost", "openconsole", "wsl", "wslhost", "bash",
             "mintty", "alacritty", "wezterm-gui", "kitty", "terminal", "gnome-terminal", "konsole", "xterm", "iterm2"}
# shell / session / security processes that must never be asked to close
SYSTEM_PROCS = {"explorer_shell", "dwm", "winlogon", "csrss", "wininit", "services", "svchost", "lsass", "smss", "sihost", "fontdrvhost",
                "taskhostw", "runtimebroker", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost", "ctfmon",
                "securityhealthsystray", "msmpeng", "registry", "system", "idle", "audiodg", "spoolsv", "regedit", "mmc", "taskmgr",
                "systemsettings_system", "lockapp", "logonui", "consent", "werfault"}
# harmless built-in apps that live in System32 but are fine to close (a normal window with "save?" protection)
SAFE_SYSTEM_APPS = {"notepad", "calc", "mspaint", "snippingtool", "screenclippinghost", "wordpad", "write", "charmap", "mspaint", "magnify",
                    "systemsettings", "calculatorapp", "calculator", "applicationframehost"}
FOLDER_WINDOW_CLASSES = {"CabinetWClass", "ExploreWClass"}      # File Explorer folder windows (the taskbar / desktop are not listed)


def _base(name: str) -> str:
    n = (name or "").strip().lower().replace("\\", "/").rsplit("/", 1)[-1]
    return n[:-4] if n.endswith(".exe") else n


def windows_dir() -> str:
    return os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows"


def is_protected_path(path: str) -> bool:
    """True for anything inside the Windows folder (System32, SysWOW64, WinSxS ...), the recycle bin or System Volume Information."""
    if not path:
        return False
    raw = str(path).strip().strip('"').replace("/", "\\")
    raw = os.path.expandvars(raw)
    p = raw.lower().rstrip("\\")
    win = windows_dir().lower().rstrip("\\").replace("/", "\\")
    drive_win = win if len(win) > 2 else r"c:\windows"
    if p == drive_win or p.startswith(drive_win + "\\"):
        return True
    if re_path_has(p, r"\system32") or re_path_has(p, r"\syswow64") or re_path_has(p, r"\winsxs"):
        return True
    if re_path_has(p, r"\$recycle.bin") or re_path_has(p, r"\system volume information"):
        return True
    # a bare relative "windows\..." / "\windows\..." as the user may say it
    return p.startswith(("\\windows\\", "windows\\")) or p in ("\\windows", "windows")


def re_path_has(p: str, part: str) -> bool:
    return (part + "\\") in (p + "\\")


def _own_process_names() -> set:
    """Jarvis itself and every process it was started from (python, run_jarvis.bat's cmd, the terminal hosting it)."""
    names, pids = set(), set()
    try:
        import psutil
        me = psutil.Process()
        pids.add(me.pid)
        names.add(_base(me.name()))
        for par in me.parents():
            names.add(_base(par.name()))
            pids.add(par.pid)
    except Exception:
        pass
    names |= {"python", "pythonw", "jarvis"}
    return names, pids


def _own_names_and_pids():
    return _own_process_names()


def protected_reason(process: str = "", exe: str = "", cls: str = "", pid: int = 0, title: str = ""):
    """Why a window must NOT be closed / typed into - or None when it is fine. Pure function (no OS calls except Jarvis's own ancestry)."""
    base = _base(process or exe)
    if base in TERMINALS:
        return ("That's a terminal. Closing it could stop Jarvis (or whatever is running inside it), so I leave terminals alone - "
                "please close it yourself.")
    own_names, own_pids = _own_names_and_pids()
    if (pid and pid in own_pids) or base in own_names:
        return "That's Jarvis itself (or what started it), so I won't close it. Use the tray icon's Quit instead."
    if base == "explorer":
        if cls in FOLDER_WINDOW_CLASSES or (cls == "" and title and title.lower() not in ("program manager", "")):
            return None                                          # a folder window is fine to close; the shell never shows up here
        return "That's the Windows shell (taskbar / desktop), so I won't close it."
    if base in SYSTEM_PROCS:
        return "That's a Windows system process, so I won't close it."
    if exe and is_protected_path(exe) and base not in SAFE_SYSTEM_APPS:
        return "That app lives inside the Windows folder (System32). I stay out of it so nothing important breaks."
    return None


def is_terminal_process(process: str) -> bool:
    return _base(process) in TERMINALS


def typing_blocked_reason(process: str = "", exe: str = ""):
    """Keystrokes sent into a terminal could run commands, so typing / key presses are refused there."""
    if is_terminal_process(process or exe):
        return "A terminal is in front, and typing there could run commands. I won't type or press keys into terminals."
    return None


def protected_path_reason(path: str):
    if is_protected_path(path):
        return "That's inside the Windows folder (System32). I don't open, search or change anything there."
    return None
