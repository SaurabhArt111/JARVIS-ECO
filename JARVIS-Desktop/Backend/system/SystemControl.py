# -*- coding: utf-8 -*-
"""System control: volume, brightness, media keys, screenshots, power-safe actions.

Nothing here deletes or shuts anything down. Lock and sleep are the only power
actions. All functions return (ok: bool, message: str).
"""
import contextlib
import datetime
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil

from Backend.core import ComSafe
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
if IS_WIN:
    import ctypes
    from Backend.core.Win32 import user32

VK = {"mute": 0xAD, "down": 0xAE, "up": 0xAF, "next": 0xB0, "prev": 0xB1, "stop": 0xB2, "playpause": 0xB3}


def _key(vk, times=1):
    for _ in range(times):
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)


def _need_win():
    return False, "That system control is available on Windows only."


# ------------------------------------------------------------------ COM safety
@contextlib.contextmanager
def _com():
    """Make COM usable on THIS thread, for a long-running loop (the audio ducker, the loudness meter).

    The thread joins the shared multithreaded apartment that Backend.core.ComSafe keeps alive for the whole process, and it is never
    uninitialised again: the old CoInitialize / CoUninitialize pair around every call left interface pointers behind that were released
    later - by a different thread, after their apartment was gone - which is the access violation in Data/Logs/crash.log.
    One-shot calls (volume, mute, brightness, audio sessions) do not need this: they run on the COM worker through ComSafe.run().
    """
    ComSafe.enter_thread()
    try:
        yield
    finally:
        ComSafe.leave_thread()


def _endpoint():
    """The speaker's IAudioEndpointVolume - works with both old and new pycaw (new ones wrap the device). Call it on the COM worker only."""
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    dev = AudioUtilities.GetSpeakers()
    ev = getattr(dev, "EndpointVolume", None)           # pycaw >= 2024: AudioDevice wrapper
    if ev is not None:
        return ev
    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    # QueryInterface gives us our OWN reference. (ctypes.cast() made a second owner of the same reference: it was released twice.)
    return iface.QueryInterface(IAudioEndpointVolume)


# ------------------------------------------------------------------ volume
def _read_volume():
    ep = _endpoint()
    try:
        return round(ep.GetMasterVolumeLevelScalar() * 100)
    finally:
        del ep


def get_volume():
    """Return 0-100 or None."""
    if not IS_WIN:
        return None
    try:
        return ComSafe.run(_read_volume, timeout=3.0)
    except Exception:
        return None


def _pycaw_missing():
    try:
        import pycaw.pycaw  # noqa: F401
        return False
    except Exception:
        return True


def _write_volume(level):
    ep = _endpoint()
    try:
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(level / 100.0, None)
    finally:
        del ep


def set_volume(level):
    if not IS_WIN:
        return _need_win()
    level = max(0, min(100, int(level)))
    last = None
    for _ in range(2):                                   # one quiet retry: the audio service sometimes answers late
        try:
            ComSafe.run(_write_volume, level, timeout=4.0)
            return True, f"Volume set to {level} percent."
        except Exception as e:
            last = e
            time.sleep(0.08)
    log.warning("set_volume(%s) failed: %r", level, last)
    if _pycaw_missing():
        # Only without pycaw we cannot read the volume, so the one way left is the media keys. Each press is 2%.
        # (It used to do this on ANY error, which made the volume sweep down to 0 and climb back up.)
        _key(VK["down"], 50)
        _key(VK["up"], level // 2)
        return True, f"Volume set to about {level} percent."
    return False, "I couldn't change the volume right now."


def change_volume(delta):
    if not IS_WIN:
        return _need_win()
    cur = get_volume()
    if cur is not None:
        return set_volume(cur + delta)
    _key(VK["up"] if delta > 0 else VK["down"], max(1, abs(delta) // 2))
    return True, "Volume turned up." if delta > 0 else "Volume turned down."


def _read_mute():
    ep = _endpoint()
    try:
        return bool(ep.GetMute())
    finally:
        del ep


def get_mute():
    """True/False, or None if unknown."""
    if not IS_WIN:
        return None
    try:
        return ComSafe.run(_read_mute, timeout=3.0)
    except Exception:
        return None


def _write_mute(muted):
    ep = _endpoint()
    try:
        ep.SetMute(1 if muted else 0, None)
    finally:
        del ep


def set_mute(muted: bool):
    if not IS_WIN:
        return _need_win()
    try:
        ComSafe.run(_write_mute, bool(muted), timeout=4.0)
        return True, "Muted." if muted else "Unmuted."
    except Exception:
        cur = get_mute()
        if cur is None or cur != muted:      # without pycaw we can only toggle
            _key(VK["mute"])
        return True, "Muted." if muted else "Unmuted."


def toggle_mute():
    if not IS_WIN:
        return _need_win()
    cur = get_mute()
    if cur is None:
        _key(VK["mute"])
        return True, "Mute toggled."
    return set_mute(not cur)


# -------------------------------------------------------------- brightness
def _wmi():
    import wmi
    return wmi.WMI(namespace="wmi")


def _wmi_read_brightness():
    c = _wmi()
    try:
        return int(c.WmiMonitorBrightness()[0].CurrentBrightness)
    finally:
        del c


def _wmi_write_brightness(level):
    c = _wmi()
    try:
        c.WmiMonitorBrightnessMethods()[0].WmiSetBrightness(level, 0)
    finally:
        del c


def get_brightness():
    try:
        import screen_brightness_control as sbc
        v = sbc.get_brightness()
        return int(v[0] if isinstance(v, list) else v)
    except Exception:
        pass
    if IS_WIN:
        try:
            return ComSafe.run(_wmi_read_brightness, timeout=5.0)
        except Exception:
            return None
    return None


def set_brightness(level):
    level = max(0, min(100, int(level)))
    try:
        import screen_brightness_control as sbc
        sbc.set_brightness(level)
        return True, f"Brightness set to {level} percent."
    except Exception:
        pass
    if IS_WIN:
        try:
            ComSafe.run(_wmi_write_brightness, level, timeout=5.0)
            return True, f"Brightness set to {level} percent."
        except Exception as e:
            log.info("brightness failed: %s", e)
    return False, "I couldn't change the brightness. External monitors may need the screen-brightness-control package."


def change_brightness(delta):
    cur = get_brightness()
    if cur is None:
        return False, "I couldn't read the current brightness."
    return set_brightness(cur + delta)


class LevelApplier:
    """Applies slider values on ONE long-lived worker thread.

    While you drag a slider dozens of values arrive per second; hardware calls (WMI / the audio endpoint) take
    50-300 ms each. This keeps only the newest value, so the system follows your finger without piling up threads.
    (The COM part itself runs on the shared COM worker - see Backend.core.ComSafe.)
    """

    def __init__(self, kind):
        self.kind = kind                          # "volume" | "brightness"
        self._want = None
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._stop = False
        self._th = threading.Thread(target=self._run, name=f"apply-{kind}", daemon=True)
        self._th.start()

    def set(self, value):
        with self._lock:
            self._want = int(max(0, min(100, value)))
        self._ev.set()

    def close(self):
        self._stop = True
        self._ev.set()

    def _run(self):
        while not self._stop:
            self._ev.wait()
            self._ev.clear()
            with self._lock:
                v, self._want = self._want, None
            if v is None or self._stop:
                continue
            try:
                (set_volume if self.kind == "volume" else set_brightness)(v)
            except Exception as e:
                log.info("%s slider failed: %s", self.kind, e)
            time.sleep(0.03)


_appliers = {}


def apply_level(kind, value):
    """Set the volume / brightness from a slider: queued on one shared LevelApplier per kind, the newest value wins."""
    ap = _appliers.get(kind)
    if ap is None:
        ap = _appliers[kind] = LevelApplier(kind)
    ap.set(value)


# ------------------------------------------------------------------- media
def media(action):
    if not IS_WIN:
        return _need_win()
    names = {"playpause": "Play/pause sent.", "next": "Skipped to the next track.",
             "prev": "Back to the previous track.", "stop": "Media stopped."}
    _key(VK[action])
    return True, names[action]


# ----------------------------------------------------------------- screens
def screenshot(target="all", display=None, hwnd=None):
    """Save a NEW screenshot (never overwrites). target: all | display | window.
    Returns (ok, message, path)."""
    try:
        from PIL import ImageGrab
    except Exception:
        return False, "Screenshots need the Pillow package (pip install Pillow).", None
    tag, bbox = "", None
    try:
        from Backend.system import WindowControl as WC
        if target == "display" and display:
            mons = WC.list_monitors()
            if not mons or display > len(mons):
                return False, f"You only have {len(mons)} display{'s' if len(mons) != 1 else ''}.", None
            m = mons[display - 1]
            bbox, tag = (m.x, m.y, m.x + m.w, m.y + m.h), f"_display{display}"
        elif target == "window" and hwnd:
            bbox, tag = WC.visible_rect(hwnd), "_window"
    except Exception as e:
        log.info("screenshot target failed: %s", e)
    try:
        img = ImageGrab.grab(bbox=bbox, all_screens=True) if bbox else ImageGrab.grab(all_screens=True)
    except Exception as e:
        return False, f"I couldn't capture the screen: {e}", None
    folder = Path.home() / "Pictures" / "Screenshots"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"jarvis_{datetime.datetime.now():%Y%m%d_%H%M%S}{tag}.png"
    img.save(path)
    return True, f"Screenshot saved to {path}", str(path)


def get_clipboard_text():
    if IS_WIN:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"], capture_output=True, text=True,
                               timeout=5, creationflags=0x08000000)
            return r.stdout.strip()
        except Exception:
            return None
    return None


def network_status():
    """(online, latency_ms, local_ip)"""
    import socket, requests
    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("8.8.8.8", 80)); ip = s.getsockname()[0]; s.close()
    except Exception:
        pass
    t0 = time.time()
    try:
        ok = requests.get("https://www.google.com/generate_204", timeout=4).status_code in (200, 204)
        return ok, int((time.time() - t0) * 1000), ip
    except Exception:
        return False, 0, ip


def lock():
    if IS_WIN:
        user32.LockWorkStation()
        return True, "Locking your PC."
    return _need_win()


def sleep_pc():
    if IS_WIN:
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return True, "Putting the PC to sleep."
    return _need_win()


def open_settings(page):
    if not IS_WIN:
        return _need_win()
    os.startfile(f"ms-settings:{page}")
    return True, f"Opened {page} settings."


# ------------------------------------------------------------------- status
def battery():
    b = psutil.sensors_battery()
    if not b:
        return None
    return {"percent": round(b.percent), "plugged": bool(b.power_plugged), "secs": b.secsleft}


def stats():
    vm = psutil.virtual_memory()
    try:
        disk = psutil.disk_usage(os.path.abspath(os.sep))
        d = disk.percent
    except Exception:
        d = 0
    return {"cpu": psutil.cpu_percent(), "ram": vm.percent, "disk": d, "battery": battery()}


_gpu = {"v": None, "retry": 0.0, "busy": False, "asked": 0.0, "mode": None}
_gpu_lock = threading.Lock()


def _run_quiet(cmd, timeout):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=0x08000000 if IS_WIN else 0, stdin=subprocess.DEVNULL)


def _gpu_read():
    """Real GPU load: NVIDIA via nvidia-smi, any other GPU on Windows through the performance counters. None = unknown (no fake data).
    Remembers which of the two works so the slow one is never tried on an NVIDIA machine (and vice versa)."""
    if _gpu["mode"] in (None, "nvidia"):
        try:
            out = _run_quiet(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"], 2)
            if out.returncode == 0 and out.stdout.strip():
                _gpu["mode"] = "nvidia"
                return float(out.stdout.strip().splitlines()[0])
        except Exception:
            pass
        if _gpu["mode"] == "nvidia":
            return None
    if IS_WIN:
        try:
            ps = ("(Get-Counter '\\GPU Engine(*)\\Utilization Percentage' -ErrorAction Stop).CounterSamples | "
                  "Where-Object { $_.InstanceName -like '*engtype_3D*' } | Measure-Object CookedValue -Sum | Select-Object -ExpandProperty Sum")
            out = _run_quiet(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], 6)
            if out.returncode == 0 and out.stdout.strip():
                _gpu["mode"] = "counter"
                return max(0.0, min(100.0, float(out.stdout.strip().replace(",", "."))))
        except Exception:
            pass
    return None


def _gpu_loop():
    """The one GPU poller: reads every few seconds while somebody still asks for the value, then goes back to sleep for good."""
    try:
        while time.time() - _gpu["asked"] < 12.0:
            v = _gpu_read()
            _gpu["v"] = v
            if v is None:                                  # no readable GPU: stop, and don't ask again for a minute (each try can take seconds)
                _gpu["retry"] = time.time() + 60
                break
            time.sleep(2.0 if _gpu["mode"] == "nvidia" else 4.0)
    finally:
        _gpu["busy"] = False


def _gpu_touch():
    _gpu["asked"] = time.time()
    with _gpu_lock:
        if _gpu["busy"] or time.time() < _gpu["retry"]:
            return
        _gpu["busy"] = True
    threading.Thread(target=_gpu_loop, daemon=True, name="gpu-read").start()


def gpu_percent_cached():
    """Never blocks: the last known value, refreshed in the background (for widgets that repaint every second)."""
    _gpu_touch()
    return _gpu["v"]


def gpu_percent():
    """GPU utilisation for tools ("how is my system"): waits (briefly) for the first reading, then answers from the poller."""
    _gpu_touch()
    end = time.time() + 7.0
    while _gpu["v"] is None and _gpu["busy"] and time.time() < end:
        time.sleep(0.05)
    return _gpu["v"]


# ------------------------------------------------------------ input helpers
def _typing_guard():
    """Typing / key presses are refused while a terminal has the focus: they could run commands."""
    try:
        from Backend.system import WindowControl as WC
        return WC.foreground_block_reason()
    except Exception:
        return None


def type_text(text):
    why = _typing_guard()
    if why:
        return False, why
    import pyautogui
    pyautogui.FAILSAFE = True
    pyautogui.write(text, interval=0.01)
    return True, f"Typed: {text}"


_KEYMAP = {"enter": "enter", "return": "enter", "escape": "esc", "esc": "esc", "tab": "tab", "space": "space",
           "backspace": "backspace", "up": "up", "down": "down", "left": "left", "right": "right",
           "home": "home", "end": "end", "page up": "pageup", "page down": "pagedown"}


def press_key(name):
    why = _typing_guard()
    if why:
        return False, why
    import pyautogui
    k = _KEYMAP.get(name.lower().strip())
    if not k:
        return False, f"I don't know the key '{name}'."
    pyautogui.press(k)
    return True, f"Pressed {k}."


def hotkey(*keys):
    why = _typing_guard()
    if why:
        return False, why
    import pyautogui
    pyautogui.hotkey(*keys)
    return True, "Done."


def scroll(direction, amount=600):
    import pyautogui
    pyautogui.scroll(amount if direction == "up" else -amount)
    return True, f"Scrolled {direction}."
