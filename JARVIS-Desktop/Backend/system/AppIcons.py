# -*- coding: utf-8 -*-
"""App icons and friendly names for programs, read straight from their .exe (v5.9.1) - for the phone's "Windows on your PC" list.

icon_png(exe, size) -> PNG bytes (RGBA, transparent background) or b"" ; friendly_name(exe) -> "Google Chrome" (the file's description).
Pure ctypes (shell32 / user32 / gdi32 / version.dll), no Qt, so it is safe on the link's worker thread. Both are cached per path.
"""
import ctypes
import struct
import sys
import zlib
from ctypes import wintypes

IS_WIN = sys.platform == "win32"
_icons, _names = {}, {}


def _png(rgba: bytes, w: int, h: int) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 9))
            + chunk(b"IEND", b""))


class _ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class _BMIH(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


def _bits(gdi32, hdc, hbm, size):
    bmi = _BMIH()
    bmi.biSize, bmi.biWidth, bmi.biHeight, bmi.biPlanes, bmi.biBitCount = ctypes.sizeof(_BMIH), size, -size, 1, 32
    buf = ctypes.create_string_buffer(size * size * 4)
    # buffer is bigger than BITMAPINFO needs for 32 bpp (no colour table)
    n = gdi32.GetDIBits(hdc, hbm, 0, size, buf, ctypes.byref(bmi), 0)
    return buf.raw if n else b""


_libs = None


def _dlls():
    """Private user32 / gdi32 handles with 64-bit-safe signatures (they don't change the shared ctypes.windll ones)."""
    global _libs
    if _libs is None:
        u, g = ctypes.WinDLL("user32"), ctypes.WinDLL("gdi32")
        u.PrivateExtractIconsW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.HICON),
                                           ctypes.c_void_p, wintypes.UINT, wintypes.UINT]
        u.PrivateExtractIconsW.restype = wintypes.UINT
        u.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(_ICONINFO)]
        u.DestroyIcon.argtypes = [wintypes.HICON]
        g.CreateCompatibleDC.argtypes = [wintypes.HDC]
        g.CreateCompatibleDC.restype = wintypes.HDC
        g.DeleteDC.argtypes = [wintypes.HDC]
        g.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        g.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
        _libs = (u, g)
    return _libs


def icon_png(exe: str, size: int = 32) -> bytes:
    """The program's own icon as a PNG (size x size), or b"" when it has none / this isn't Windows."""
    if not IS_WIN or not exe:
        return b""
    key = (exe.lower(), size)
    if key in _icons:
        return _icons[key]
    out = b""
    user32, gdi32 = _dlls()
    hicon = wintypes.HICON()
    try:
        got = user32.PrivateExtractIconsW(exe, 0, size, size, ctypes.byref(hicon), None, 1, 0)
        if got and got != 0xFFFFFFFF and hicon.value:
            info = _ICONINFO()
            if user32.GetIconInfo(hicon, ctypes.byref(info)):
                hdc = gdi32.CreateCompatibleDC(None)
                try:
                    col = _bits(gdi32, hdc, info.hbmColor, size) if info.hbmColor else b""
                    if col:
                        px = bytearray(col)
                        if not any(px[3::4]):                          # an old icon without alpha: the mask says what is transparent
                            mask = _bits(gdi32, hdc, info.hbmMask, size) if info.hbmMask else b""
                            for i in range(0, len(px), 4):
                                px[i + 3] = 0 if (mask and mask[i]) else 255
                        for i in range(0, len(px), 4):                 # BGRA -> RGBA, and un-premultiply nothing: icons are straight alpha
                            px[i], px[i + 2] = px[i + 2], px[i]
                        out = _png(bytes(px), size, size)
                finally:
                    gdi32.DeleteDC(hdc)
                    if info.hbmColor:
                        gdi32.DeleteObject(info.hbmColor)
                    if info.hbmMask:
                        gdi32.DeleteObject(info.hbmMask)
    except Exception:
        out = b""
    finally:
        if hicon.value:
            try:
                user32.DestroyIcon(hicon)
            except Exception:
                pass
    if len(_icons) > 300:
        _icons.clear()
    _icons[key] = out
    return out


def friendly_name(exe: str) -> str:
    """The "File description" of the program ("Google Chrome", "Visual Studio Code"), or "" when it has none."""
    if not IS_WIN or not exe:
        return ""
    k = exe.lower()
    if k in _names:
        return _names[k]
    name = ""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(exe, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if ver.GetFileVersionInfoW(exe, 0, size, buf):
                p, n = ctypes.c_void_p(), wintypes.UINT()
                langs = []
                if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(p), ctypes.byref(n)) and n.value >= 4:
                    arr = (ctypes.c_ushort * (n.value // 2)).from_address(p.value)
                    langs = [(arr[i], arr[i + 1]) for i in range(0, len(arr) - 1, 2)]
                for lang, cp in langs + [(0x0409, 0x04B0), (0x0409, 0x04E4)]:
                    sub = f"\\StringFileInfo\\{lang:04x}{cp:04x}\\FileDescription"
                    if ver.VerQueryValueW(buf, sub, ctypes.byref(p), ctypes.byref(n)) and n.value > 1:
                        name = ctypes.wstring_at(p.value, n.value - 1).strip()
                        if name:
                            break
    except Exception:
        name = ""
    _names[k] = name[:40]
    return _names[k]
