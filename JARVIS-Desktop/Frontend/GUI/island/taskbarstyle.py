# -*- coding: utf-8 -*-
"""What the Windows taskbar looks like right now, so the Taskbar island can blend into it.

Two sources, best first:
  * the real pixels of the taskbar just next to the island (GetPixel on the screen: this includes the acrylic / Mica tint, the user's accent colour and
    whatever the wallpaper adds), averaged over a few points so an icon or a notification badge cannot skew it;
  * Windows' own settings (light / dark taskbar, transparency, "show accent colour on Start and taskbar") when the pixels cannot be read.
Everything returns None / plain defaults off Windows.
"""
import sys

IS_WIN = sys.platform == "win32"

DARK_RGB = (32, 32, 32)               # the Windows 11 dark taskbar
LIGHT_RGB = (243, 243, 243)           # ... and the light one
TRANSLUCENT_ALPHA = 226               # "a bit transparent": the island lets a little of what is behind show through


def lightness(rgb) -> float:
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


def registry_style() -> dict:
    """{"light", "transparency", "rgb"} from the personalisation settings (defaults: dark, transparent)."""
    out = {"light": False, "transparency": True, "rgb": DARK_RGB}
    if not IS_WIN:
        return out
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            def val(name, default):
                try:
                    return winreg.QueryValueEx(k, name)[0]
                except OSError:
                    return default
            out["light"] = bool(val("SystemUsesLightTheme", 0))
            out["transparency"] = bool(val("EnableTransparency", 1))
            prevalence = bool(val("ColorPrevalence", 0))
        out["rgb"] = LIGHT_RGB if out["light"] else DARK_RGB
        if prevalence and not out["light"]:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\DWM") as k:
                abgr = int(winreg.QueryValueEx(k, "AccentColor")[0]) & 0xFFFFFFFF
            out["rgb"] = (abgr & 0xFF, (abgr >> 8) & 0xFF, (abgr >> 16) & 0xFF)
    except Exception:
        pass
    return out


def sample_pixels(points):
    """Average colour of the screen at these PHYSICAL pixel positions, or None when it cannot be read."""
    if not IS_WIN or not points:
        return None
    try:
        import ctypes
        gdi, user = ctypes.WinDLL("gdi32"), ctypes.WinDLL("user32")
        user.GetDC.argtypes, user.GetDC.restype = [ctypes.c_void_p], ctypes.c_void_p
        user.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi.GetPixel.argtypes, gdi.GetPixel.restype = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int], ctypes.c_uint
        dc = user.GetDC(None)
        if not dc:
            return None
        got = []
        try:
            for x, y in points:
                c = gdi.GetPixel(dc, int(x), int(y))
                if c != 0xFFFFFFFF:                                      # CLR_INVALID
                    got.append((c & 0xFF, (c >> 8) & 0xFF, (c >> 16) & 0xFF))
        finally:
            user.ReleaseDC(None, dc)
        if not got:
            return None
        return tuple(int(sum(c[i] for c in got) / len(got)) for i in range(3))
    except Exception:
        return None


def current(points=None) -> dict:
    """{"rgb": (r, g, b), "alpha": 0-255, "light": bool, "sampled": bool} - the colour the island should be filled with to look like the taskbar."""
    reg = registry_style()
    rgb = sample_pixels(points) if points else None
    sampled = rgb is not None
    if not sampled:
        rgb = reg["rgb"]
    return {"rgb": rgb, "alpha": TRANSLUCENT_ALPHA if reg["transparency"] else 255, "light": lightness(rgb) > 150, "sampled": sampled}


def probe_points(cx: int, y: int):
    """Where to look: a few spots in a row just inside the top edge of the taskbar, around the island's centre (clear of the icons)."""
    return [(cx + dx, y) for dx in (-170, -110, -60, 60, 110, 170)]
