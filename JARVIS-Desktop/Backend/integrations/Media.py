# -*- coding: utf-8 -*-
"""What is playing right now - and getting out of its way.

Used by "play <song>": Jarvis first looks at which apps are actually making sound (Windows audio sessions, the same
mechanism the volume mixer uses), then either
  1. reuses the YouTube tab that is already open in a browser window (so no extra tab piles up and the old video stops), or
  2. pauses whatever is playing (browser tab, Spotify, VLC ...) with the media key and only then starts the new thing.

Everything degrades quietly: no pycaw / not Windows / no permission -> nothing is detected and nothing is pressed.
"""
import os
import sys
import threading
import time

from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
_OWN = {"python.exe", "pythonw.exe", "jarvis.exe"}          # Jarvis's own voice must never count as "music"
_PRETTY = {"chrome": "Chrome", "msedge": "Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera", "vivaldi": "Vivaldi",
           "spotify": "Spotify", "vlc": "VLC", "wmplayer": "Windows Media Player", "musicbee": "MusicBee", "itunes": "iTunes"}
BROWSER_EXES = {"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "arc"}


def pretty(proc: str) -> str:
    base = proc.lower().replace(".exe", "")
    return _PRETTY.get(base, base.title())


_scan_cache = {"t": 0.0, "v": []}
_scan_lock = threading.Lock()


def _scan_sessions():
    """Runs on the COM worker (Backend.core.ComSafe): which processes have an ACTIVE audio session that is really making sound."""
    from pycaw.pycaw import AudioUtilities
    try:
        from pycaw.api.endpointvolume import IAudioMeterInformation
    except Exception:
        IAudioMeterInformation = None
    out = set()
    sessions = AudioUtilities.GetAllSessions()
    try:
        for s in sessions:
            try:
                proc = s.Process
                if proc is None or s.ProcessId == os.getpid():
                    continue
                name = proc.name().lower()
                if name in _OWN or s.State != 1:          # 1 = active stream
                    continue
                peak = 1.0
                if IAudioMeterInformation is not None:
                    try:
                        peak = s._ctl.QueryInterface(IAudioMeterInformation).GetPeakValue()
                    except Exception:
                        peak = 1.0
                if peak > 0.001:
                    out.add(name)
            except Exception:
                continue
    finally:
        del sessions
    return sorted(out)


def playing_processes(max_age: float = 0.0):
    """Names of processes (e.g. 'chrome.exe') that are producing sound right now. `max_age` > 0 accepts an answer that many seconds old
    (the now-playing watcher asks every second; the audio engine does not need to be asked that often)."""
    if not IS_WIN:
        return []
    with _scan_lock:
        if max_age > 0 and time.time() - _scan_cache["t"] < max_age:
            return list(_scan_cache["v"])
        try:
            from Backend.core import ComSafe
            found = ComSafe.run(_scan_sessions, timeout=4.0)
        except Exception as e:
            log.info("could not read audio sessions: %s", e)
            found = []
        _scan_cache["t"], _scan_cache["v"] = time.time(), list(found)
        return list(found)


def pause_playing(settle: float = 0.7):
    """Pause what is playing (one media-key press, then re-check). Returns (paused: bool, names_that_were_playing)."""
    before = playing_processes()
    if not before:
        return False, []
    try:
        from Backend.system import SystemControl as SC
        SC.media("playpause")
    except Exception as e:
        log.info("media key failed: %s", e)
        return False, before
    time.sleep(settle)
    after = playing_processes()
    return (len(after) < len(before)), before


def youtube_window(browser_exe: str = ""):
    """A browser window whose ACTIVE tab is a YouTube page (the window title shows the active tab). None if there isn't one.
    `browser_exe` ('brave', 'chrome' ...) limits the search to that browser."""
    if not IS_WIN:
        return None
    try:
        from Backend.system import WindowControl as WC
        for w in WC.list_windows(include_minimized=False):
            base = w.process.lower().replace(".exe", "")
            if base not in BROWSER_EXES or "youtube" not in w.title.lower():
                continue
            if browser_exe and browser_exe not in base:
                continue
            return w
    except Exception as e:
        log.info("window scan failed: %s", e)
    return None


def navigate(win, url: str) -> bool:
    """Load `url` in the tab that is active in `win` (focus, Ctrl+L, type, Enter). Refuses if focus didn't land on that window,
    so keystrokes can never go into the wrong app."""
    try:
        from Backend.system import SystemControl as SC, WindowControl as WC
        WC.focus(win.hwnd)
        time.sleep(0.4)
        active = WC.active_window()
        if not active or active.hwnd != win.hwnd:
            return False
        SC.hotkey("ctrl", "l")
        time.sleep(0.2)
        SC.type_text(url)
        time.sleep(0.1)
        SC.press_key("enter")
        return True
    except Exception as e:
        log.info("navigate failed: %s", e)
        return False
