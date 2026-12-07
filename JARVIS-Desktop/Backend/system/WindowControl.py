# -*- coding: utf-8 -*-
"""Multi-display aware window control (Windows, via ctypes - no extra packages).

Capabilities: list displays / windows, focus, minimise, maximise, restore, snap,
move to another display, show desktop, alt-tab, virtual desktops, graceful close.
There is intentionally NO delete/kill capability: closing sends WM_CLOSE, which
lets the app ask "save changes?" itself.
"""
import difflib
import os
import re
import sys
import time
from dataclasses import dataclass, field

IS_WIN = sys.platform == "win32"
UNSUPPORTED = "Window and display control currently works on Windows only."

if IS_WIN:
    import ctypes
    from ctypes import wintypes
    from Backend.core.Win32 import user32, window_text  # thread-aware: keeps the GIL on the GUI thread (see Backend/core/Win32.py)
    dwmapi = ctypes.windll.dwmapi
    kernel32 = ctypes.windll.kernel32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT), ("rcWork", RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", ctypes.c_wchar * 32)]

    SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE, SW_SHOWNOACTIVATE = 6, 3, 9, 4
    WM_CLOSE = 0x0010
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    DWMWA_CLOAKED = 14
    SWP_NOZORDER, SWP_NOACTIVATE = 0x0004, 0x0010
    VK_MENU, VK_LWIN, VK_CONTROL, VK_TAB, VK_D, VK_LEFT, VK_RIGHT = 0x12, 0x5B, 0x11, 0x09, 0x44, 0x25, 0x27
    KEYUP = 0x0002

# Titles that are never offered/controlled (shell + this app's own windows)
_IGNORE_TITLES = {"program manager", "windows input experience",
                  "microsoft text input application"}
_OWN_MARKERS = ("jarvis hud", "jarvis island")


@dataclass
class Monitor:
    index: int           # 1-based, left-to-right
    name: str
    x: int
    y: int
    w: int
    h: int
    wx: int              # work area (excludes taskbar)
    wy: int
    ww: int
    wh: int
    primary: bool = False
    scale: int = 100
    hz: int = 0

    def label(self):
        return f"Display {self.index}" + (" (main)" if self.primary else "")


@dataclass
class Win:
    hwnd: int
    title: str
    process: str
    pid: int
    monitor: int = 1
    minimized: bool = False
    maximized: bool = False
    active: bool = False
    rect: tuple = field(default_factory=tuple)
    exe: str = ""
    cls: str = ""


# ---------------------------------------------------------------- displays
if IS_WIN:
    class DEVMODEW(ctypes.Structure):
        _fields_ = [("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", wintypes.WORD), ("dmDriverVersion", wintypes.WORD),
                    ("dmSize", wintypes.WORD), ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                    ("dmPositionX", ctypes.c_long), ("dmPositionY", ctypes.c_long), ("dmDisplayOrientation", wintypes.DWORD),
                    ("dmDisplayFixedOutput", wintypes.DWORD), ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                    ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short), ("dmCollate", ctypes.c_short),
                    ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                    ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD), ("dmDisplayFlags", wintypes.DWORD),
                    ("dmDisplayFrequency", wintypes.DWORD), ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
                    ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD), ("dmReserved1", wintypes.DWORD),
                    ("dmReserved2", wintypes.DWORD), ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]

_hz_cache = {}                 # display device -> (time, hertz): the refresh rate does not change while Jarvis runs
_mon_cache = {"t": 0.0, "v": []}
MON_TTL = 2.0                  # seconds a monitor list is reused (list_windows / video detection ask every second)


def _refresh_rate(device):
    hit = _hz_cache.get(device)
    if hit and time.time() - hit[0] < 120:
        return hit[1]
    hz = 0
    try:
        dm = DEVMODEW(); dm.dmSize = ctypes.sizeof(dm)
        if ctypes.sizeof(dm) == 220 and user32.EnumDisplaySettingsW(device, -1, ctypes.byref(dm)):
            hz = int(dm.dmDisplayFrequency)
    except Exception:
        hz = 0
    _hz_cache[device] = (time.time(), hz)
    return hz


def list_monitors(fresh: bool = False):
    """The displays, left to right (index 1, 2 ...). Reused for MON_TTL seconds unless `fresh`."""
    if not IS_WIN:
        return []
    if not fresh and _mon_cache["v"] and time.time() - _mon_cache["t"] < MON_TTL:
        return list(_mon_cache["v"])
    found = []

    MonitorEnumProc = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                                         ctypes.POINTER(RECT), wintypes.LPARAM)

    def cb(hmon, hdc, lprc, lparam):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        user32.GetMonitorInfoW(hmon, ctypes.byref(info))
        m, w = info.rcMonitor, info.rcWork
        mon = Monitor(0, info.szDevice, m.left, m.top, m.right - m.left, m.bottom - m.top,
                      w.left, w.top, w.right - w.left, w.bottom - w.top, bool(info.dwFlags & 1))
        try:
            dx, dy = wintypes.UINT(), wintypes.UINT()
            if ctypes.windll.shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                mon.scale = int(round(dx.value / 96 * 100))
        except Exception:
            pass
        mon.hz = _refresh_rate(info.szDevice)
        found.append(mon)
        return 1

    user32.EnumDisplayMonitors(0, 0, MonitorEnumProc(cb), 0)
    found.sort(key=lambda m: (m.x, m.y))
    for i, m in enumerate(found, 1):
        m.index = i
    if found:
        _mon_cache["t"], _mon_cache["v"] = time.time(), list(found)
    return found


def monitor_for_rect(l, t, r, b, monitors=None):
    monitors = monitors or list_monitors()
    if not monitors:
        return None
    cx, cy = (l + r) // 2, (t + b) // 2
    for m in monitors:
        if m.x <= cx < m.x + m.w and m.y <= cy < m.y + m.h:
            return m
    return min(monitors, key=lambda m: abs(m.x + m.w // 2 - cx) + abs(m.y + m.h // 2 - cy))


# ----------------------------------------------------------------- windows
if IS_WIN:
    class WINDOWPLACEMENT(ctypes.Structure):
        _fields_ = [("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                    ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT), ("rcNormalPosition", RECT)]
    DWMWA_EXTENDED_FRAME_BOUNDS = 9


def _title(hwnd):
    # InternalGetWindowText reads the title without sending WM_GETTEXT: listing windows from a background thread no longer makes Jarvis's
    # own GUI thread run code (one of the causes of the 0xC0000005 crashes) and a hung app can no longer freeze the caller.
    return window_text(hwnd)


def _class(hwnd):
    if not IS_WIN:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, buf, 256)
        return buf.value
    except Exception:
        return ""


_proc_cache = {}


def _proc(pid):
    if pid == os.getpid():                 # Jarvis itself: started from source it is "pythonw.exe" - show it under its own name
        return "JARVIS.exe"
    hit = _proc_cache.get(pid)
    if hit and time.time() - hit[0] < 8.0:
        return hit[1]
    try:
        import psutil
        name = psutil.Process(pid).name()
    except Exception:
        name = ""
    if len(_proc_cache) > 400:
        _proc_cache.clear()
    _proc_cache[pid] = (time.time(), name)
    return name


def _real_process(hwnd, pid):
    """UWP apps (Calculator, Settings, Photos...) live inside ApplicationFrameHost.exe - find the real app."""
    name = _proc(pid)
    if name.lower() != "applicationframehost.exe":
        return name, pid
    found = []
    Enum = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(h, lp):
        p = wintypes.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value and p.value != pid:
            found.append(p.value)
        return True

    try:
        user32.EnumChildWindows(hwnd, Enum(cb), 0)
    except Exception:
        pass
    return (_proc(found[0]), found[0]) if found else (name, pid)


_exe_cache = {}


def _exe(pid):
    if pid not in _exe_cache:
        try:
            import psutil
            _exe_cache[pid] = psutil.Process(pid).exe()
        except Exception:
            _exe_cache[pid] = ""
    return _exe_cache[pid]


def visible_rect(hwnd):
    """Rect of what you actually SEE (without the invisible resize borders) - used for screenshots."""
    l, t, r, b = _rect(hwnd)
    il, it, ir, ib = _insets(hwnd)
    return l + il, t + it, r - ir, b - ib


def _cloaked(hwnd):
    v = wintypes.DWORD(0)
    try:
        dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    except Exception:
        return False
    return bool(v.value)


def _rect(hwnd):
    """Window rect that is also correct for MINIMISED windows (their real rect is at -32000,-32000)."""
    if user32.IsIconic(hwnd):
        wp = WINDOWPLACEMENT(); wp.length = ctypes.sizeof(wp)
        user32.GetWindowPlacement(hwnd, ctypes.byref(wp))
        r = wp.rcNormalPosition
    else:
        r = RECT(); user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right, r.bottom


def _insets(hwnd):
    """Invisible resize-border sizes (Win10/11 windows are drawn ~7px inside their rect)."""
    try:
        w = RECT(); user32.GetWindowRect(hwnd, ctypes.byref(w))
        e = RECT()
        if dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(e), ctypes.sizeof(e)) == 0:
            return max(0, e.left - w.left), max(0, e.top - w.top), max(0, w.right - e.right), max(0, w.bottom - e.bottom)
    except Exception:
        pass
    return 0, 0, 0, 0


def list_windows(include_minimized=True):
    if not IS_WIN:
        return []
    monitors = list_monitors()
    fg = user32.GetForegroundWindow()
    out = []
    EnumProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = _title(hwnd)
            if not title or title.lower() in _IGNORE_TITLES or any(t in title.lower() for t in _OWN_MARKERS):
                return True
            if user32.GetWindow(hwnd, 4) or user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW or _cloaked(hwnd):
                return True
            mini = bool(user32.IsIconic(hwnd))
            if mini and not include_minimized:
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            proc, rpid = _real_process(hwnd, pid.value)
            l, t, r, b = _rect(hwnd)
            mon = monitor_for_rect(l, t, r, b, monitors)
            out.append(Win(hwnd, title, proc, rpid, mon.index if mon else 1, mini, bool(user32.IsZoomed(hwnd)), hwnd == fg, (l, t, r, b), _exe(rpid), _class(hwnd)))
        except Exception:
            pass
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return out


def active_window():
    if not IS_WIN:
        return None
    h = user32.GetForegroundWindow()
    for w in list_windows():
        if w.hwnd == h:
            return w
    return None


_ALIASES = {
    "chrome": ["chrome", "google chrome"], "edge": ["msedge", "edge", "microsoft edge"], "microsoft edge": ["msedge"],
    "firefox": ["firefox"], "brave": ["brave"], "opera": ["opera"], "code": ["code", "visual studio code", "vscode"], "vscode": ["code", "visual studio code"],
    "vs code": ["code", "visual studio code"], "visual studio code": ["code"], "notepad": ["notepad"], "explorer": ["explorer", "file explorer"],
    "files": ["explorer", "file explorer"], "file explorer": ["explorer"], "terminal": ["windowsterminal", "cmd", "powershell"],
    "spotify": ["spotify"], "whatsapp": ["whatsapp"], "telegram": ["telegram"], "word": ["winword", "word"],
    "excel": ["excel"], "powerpoint": ["powerpnt", "powerpoint"], "discord": ["discord"], "teams": ["teams", "ms-teams"],
    "slack": ["slack"], "vlc": ["vlc"], "settings": ["systemsettings", "settings"], "calculator": ["calculator", "calculatorapp", "calc"],
    "task manager": ["taskmgr"], "paint": ["mspaint", "paint"], "photos": ["photos"], "outlook": ["outlook"], "zoom": ["zoom"],
}
_STOP = {"the", "a", "an", "this", "that", "it", "my", "window", "app", "application", "program", "please", "me", "to", "of", "on", "in"}


def clean_query(q):
    words = [w for w in re.findall(r"[\w\-\.\+]+", (q or "").lower()) if w not in _STOP]
    return " ".join(words)


def find_window(query, windows=None):
    """Fuzzy-match a spoken name to a window (title or process name)."""
    windows = windows if windows is not None else list_windows()
    q = clean_query(query)
    if not q:
        return None
    needles = _ALIASES.get(q, [q])
    for n in needles:                      # 1) process name, 2) title
        for w in windows:
            if n == w.process.lower().replace(".exe", "") or n in w.process.lower().replace(".exe", ""):
                return w
    for n in needles:
        for w in windows:
            if n in w.title.lower():
                return w
    best, score = None, 0.0
    for w in windows:
        for cand in (w.process.lower().replace(".exe", ""), w.title.lower()):
            sc = difflib.SequenceMatcher(None, q, cand).ratio()
            if sc > score:
                best, score = w, sc
    return best if score >= 0.62 else None


def wait_for_window(query, timeout=8.0):
    """Poll until an app's window appears (used after launching an app)."""
    end = time.time() + timeout
    while time.time() < end:
        w = find_window(query)
        if w:
            return w
        time.sleep(0.4)
    return None


def _tap(vk, up=True):
    user32.keybd_event(vk, 0, 0, 0)
    if up:
        user32.keybd_event(vk, 0, KEYUP, 0)


def focus(hwnd):
    """Bring a window to the foreground reliably (no Alt-key tap, which can open app menus)."""
    if not IS_WIN:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    cur = kernel32.GetCurrentThreadId()
    fg = user32.GetForegroundWindow()
    tgt = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    attached = False
    try:
        if tgt and tgt != cur:
            attached = bool(user32.AttachThreadInput(cur, tgt, True))
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(cur, tgt, False)
    if user32.GetForegroundWindow() == hwnd:
        return True
    try:
        user32.SwitchToThisWindow(hwnd, True)           # works when SetForegroundWindow is blocked
    except Exception:
        pass
    time.sleep(0.05)
    if user32.GetForegroundWindow() == hwnd:
        return True
    user32.ShowWindow(hwnd, SW_MINIMIZE); user32.ShowWindow(hwnd, SW_RESTORE)   # last resort
    time.sleep(0.05)
    return user32.GetForegroundWindow() == hwnd


def minimize(hwnd):
    return bool(user32.ShowWindow(hwnd, SW_MINIMIZE)) if IS_WIN else False


def maximize(hwnd):
    return bool(user32.ShowWindow(hwnd, SW_MAXIMIZE)) if IS_WIN else False


def restore(hwnd):
    return bool(user32.ShowWindow(hwnd, SW_RESTORE)) if IS_WIN else False


def window_info(hwnd):
    """(process, exe, class, pid, title) of ONE window without listing every window (used by the safety checks)."""
    if not IS_WIN or not hwnd:
        return "", "", "", 0, ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    proc, rpid = _real_process(hwnd, pid.value)
    return proc, _exe(rpid), _class(hwnd), rpid, _title(hwnd)


def close_block_reason(hwnd):
    """Why this window must not be closed (terminal, Jarvis itself, Windows system) - or None."""
    from Backend.core import Safety
    proc, exe, cls, pid, title = window_info(hwnd)
    return Safety.protected_reason(proc, exe, cls, pid, title)


def foreground_block_reason():
    """Why keystrokes must not be sent right now (a terminal has the focus) - or None."""
    if not IS_WIN:
        return None
    from Backend.core import Safety
    proc, exe, *_ = window_info(user32.GetForegroundWindow())
    return Safety.typing_blocked_reason(proc, exe)


def close_window(hwnd):
    """Graceful close (WM_CLOSE). The app may still ask to save first. Terminals, Jarvis itself and Windows system
    windows are refused (returns False) - see Backend.core.Safety.protected_reason."""
    if not IS_WIN:
        return False
    if close_block_reason(hwnd):
        return False
    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    return True


def _window_monitor(hwnd):
    return monitor_for_rect(*_rect(hwnd))


def _place(hwnd, x, y, w, h):
    """SetWindowPos that survives per-monitor-DPI resizing: set, let Windows react, set again, verify."""
    flags = SWP_NOZORDER | SWP_NOACTIVATE
    for _ in range(3):
        user32.SetWindowPos(hwnd, 0, int(x), int(y), int(w), int(h), flags)
        time.sleep(0.06)
        r = RECT(); user32.GetWindowRect(hwnd, ctypes.byref(r))
        if abs(r.left - x) <= 2 and abs(r.top - y) <= 2 and abs((r.right - r.left) - w) <= 3 and abs((r.bottom - r.top) - h) <= 3:
            return True
    return False


def move_to_monitor(hwnd, index, keep_maximized=True):
    if not IS_WIN:
        return False, UNSUPPORTED
    mons = list_monitors()
    if not mons:
        return False, "I couldn't read your display layout."
    if index < 1 or index > len(mons):
        return False, f"You only have {len(mons)} display{'s' if len(mons) != 1 else ''}."
    dst = mons[index - 1]
    src = _window_monitor(hwnd) or dst
    was_max = bool(user32.IsZoomed(hwnd))
    if user32.IsIconic(hwnd) or was_max:
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.08)
    l, t, r_, b = _rect(hwnd)
    w, h = r_ - l, b - t
    if src.index == dst.index and not was_max:
        return True, dst.label()
    rx, ry = (l - src.wx) / max(src.ww, 1), (t - src.wy) / max(src.wh, 1)
    sx, sy = dst.ww / max(src.ww, 1), dst.wh / max(src.wh, 1)
    nw, nh = min(max(int(w * sx), 320), dst.ww), min(max(int(h * sy), 240), dst.wh)
    nx = dst.wx + max(0, min(int(rx * dst.ww), dst.ww - nw))
    ny = dst.wy + max(0, min(int(ry * dst.wh), dst.wh - nh))
    # first only move (keeps the old size so DPI scaling can't distort it), then apply the final size
    user32.SetWindowPos(hwnd, 0, nx, ny, 0, 0, SWP_NOZORDER | SWP_NOACTIVATE | 0x0001)
    time.sleep(0.12)
    ok = _place(hwnd, nx, ny, nw, nh)
    if was_max and keep_maximized:
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
    return True, dst.label()


def snap(hwnd, where):
    """where: left, right, top, bottom, full, top-left, top-right, bottom-left, bottom-right, center."""
    if not IS_WIN:
        return False, UNSUPPORTED
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)       # restore FIRST so we read the real monitor
        time.sleep(0.08)
    mon = _window_monitor(hwnd)
    if not mon:
        return False, "I couldn't find which display the window is on."
    X, Y, W, H = mon.wx, mon.wy, mon.ww, mon.wh
    hw, hh = W // 2, H // 2
    table = {
        "left": (X, Y, hw, H), "right": (X + hw, Y, W - hw, H), "top": (X, Y, W, hh), "bottom": (X, Y + hh, W, H - hh),
        "top-left": (X, Y, hw, hh), "top-right": (X + hw, Y, W - hw, hh),
        "bottom-left": (X, Y + hh, hw, H - hh), "bottom-right": (X + hw, Y + hh, W - hw, H - hh),
        "center": (X + W // 6, Y + H // 8, W * 2 // 3, H * 3 // 4),
    }
    if where == "full":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        return True, "full screen"
    if where not in table:
        return False, "I can snap left, right, top, bottom, a corner, center or full."
    x, y, w, h = table[where]
    il, it, ir, ib = _insets(hwnd)                  # compensate the invisible borders so snapped windows line up
    _place(hwnd, x - il, y - it, w + il + ir, h + it + ib)
    return True, where


def float_window(hwnd, on: bool = True):
    """A small always-on-top window in the bottom-right corner of its display (like a phone's floating window); on=False puts it back to normal."""
    if not IS_WIN:
        return False, UNSUPPORTED
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    if not on:
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE)
        return True, "normal"
    if user32.IsIconic(hwnd) or user32.IsZoomed(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.08)
    mon = _window_monitor(hwnd)
    if not mon:
        return False, "I couldn't find which display the window is on."
    w, h = max(480, mon.ww * 34 // 100), max(320, mon.wh * 38 // 100)
    x, y = mon.wx + mon.ww - w - 24, mon.wy + mon.wh - h - 24
    il, it, ir, ib = _insets(hwnd)
    _place(hwnd, x - il, y - it, w + il + ir, h + it + ib)
    user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, 0x0001 | 0x0002 | SWP_NOACTIVATE)
    return True, "floating"


# ----------------------------------------------------------- desktop keys
def show_desktop():
    if not IS_WIN:
        return False
    user32.keybd_event(VK_LWIN, 0, 0, 0); _tap(VK_D); user32.keybd_event(VK_LWIN, 0, KEYUP, 0)
    return True


def alt_tab():
    if not IS_WIN:
        return False
    user32.keybd_event(VK_MENU, 0, 0, 0); _tap(VK_TAB); user32.keybd_event(VK_MENU, 0, KEYUP, 0)
    return True


def virtual_desktop(direction="right"):
    if not IS_WIN:
        return False
    vk = VK_RIGHT if direction == "right" else VK_LEFT
    for k in (VK_LWIN, VK_CONTROL):
        user32.keybd_event(k, 0, 0, 0)
    _tap(vk)
    for k in (VK_CONTROL, VK_LWIN):
        user32.keybd_event(k, 0, KEYUP, 0)
    return True


_WINKEYS = {"start": None, "search": 0x53, "quick settings": 0x41, "notifications": 0x4E, "clipboard history": 0x56, "emoji": 0xBE,
            "run": 0x52, "widgets": 0x57, "task view": 0x09, "snap layouts": 0x5A, "game bar": 0x47, "project": 0x50}


def win_hotkey(name):
    """Open a Windows shell surface (Start, Search, Quick settings, Project/duplicate-extend displays ...)."""
    if not IS_WIN or name not in _WINKEYS:
        return False
    vk = _WINKEYS[name]
    user32.keybd_event(VK_LWIN, 0, 0, 0)
    if vk:
        _tap(vk)
    user32.keybd_event(VK_LWIN, 0, KEYUP, 0)
    return True


def screen_off():
    """Turn the display(s) off (they wake on any input). Nothing is closed or lost."""
    if not IS_WIN:
        return False
    user32.PostMessageW(0xFFFF, 0x0112, 0xF170, 2)          # v5.9.1: Post - a broadcast Send waits for every window and can freeze Jarvis
    return True


if IS_WIN:
    _u32 = ctypes.WinDLL("user32", use_last_error=True)             # a private copy: exact argument types, no clash with other modules
    _u32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    _u32.GetWindowRect.restype = wintypes.BOOL
    _u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    _u32.SetWindowPos.restype = wintypes.BOOL


def window_rect(hwnd):
    """(left, top, right, bottom) of a window in physical pixels, or None."""
    if not IS_WIN or not hwnd:
        return None
    r = RECT()
    try:
        if _u32.GetWindowRect(hwnd, ctypes.byref(r)):
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


def move_window(hwnd, x, y, topmost=True):
    """Move a window (physical pixels) without resizing or activating it; topmost keeps it above full-screen apps and the taskbar."""
    if not IS_WIN or not hwnd:
        return False
    flags = 0x0001 | 0x0010 | 0x0040                                  # NOSIZE | NOACTIVATE | SHOWWINDOW
    try:
        return bool(_u32.SetWindowPos(hwnd, -1 if topmost else 0, int(x), int(y), 0, 0, flags))
    except Exception:
        return False


def cursor_monitor():
    if not IS_WIN:
        return None
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return monitor_for_rect(pt.x, pt.y, pt.x, pt.y)


# ------------------------------------------------------------ full-screen detection
_SHELL_CLASSES = {"progman", "workerw", "shell_traywnd", "shell_secondarytraywnd", "windows.ui.core.corewindow", "xamlexplorerhostislandwindow"}


def covers_monitor(rect, mon, tol=2):
    """True when a window rectangle (physical pixels) covers a whole display - the test for 'this window is full screen'."""
    l, t, r, b = rect
    return l <= mon.x + tol and t <= mon.y + tol and r >= mon.x + mon.w - tol and b >= mon.y + mon.h - tol


def foreground_fullscreen(monitors=None):
    """The display (a Monitor) that the window in front fills completely - a full-screen video, game or presentation - or None.
    The desktop, the taskbar and Jarvis' own windows never count. Cheap enough for a 2 s tick: one foreground-window query and one rectangle."""
    if not IS_WIN:
        return None
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return None
        if _class(hwnd).lower() in _SHELL_CLASSES:
            return None
        title = _title(hwnd).lower()
        if any(m in title for m in _OWN_MARKERS):
            return None
        r = window_rect(hwnd)
        if r is None:
            return None
        mons = monitors or list_monitors()
        mon = monitor_for_rect(*r, monitors=mons)
        return mon if mon is not None and covers_monitor(r, mon) else None
    except Exception:
        return None
