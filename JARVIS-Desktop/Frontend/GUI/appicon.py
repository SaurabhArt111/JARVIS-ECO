# -*- coding: utf-8 -*-
"""The Jarvis application icon - drawn from the same orb designs as the Home page, in your accent colour.

Styles : Orb (follows the Home orb) | Glass | Reactor | Particles | Aura | Classic (the original icon) | Custom (your own image)
Shapes : Round | Square (rounded corners)

`qicon()` is what the window, taskbar, tray and title bar use.  `export()` also writes a real multi-size .ico so a desktop
shortcut can carry the icon too (Windows shortcuts need an .ico file, not a PNG).

Files are only ever ADDED: a custom image is copied into Data/Icons under a new name, never over an older one.
"""
import datetime as dt
import math
import random
import struct
import subprocess
import sys
from pathlib import Path

from PyQt5.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PyQt5.QtGui import (QBrush, QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient)

from Backend.core import Config
from Backend.core.Config import DATA_DIR, GRAPHICS_DIR, ROOT, log

APPICON_DIR = DATA_DIR / "Icons"
STYLES = ["Orb", "Glass", "Reactor", "Particles", "Aura", "Phosphor", "Classic", "Custom"]
SHAPES = ["Round", "Square"]
SIZES = (16, 20, 24, 32, 48, 64, 128, 256)
_BASE = 512
_cache = {}


# ------------------------------------------------------------------------------------------------ colours
def _accent():
    from Frontend.GUI import theme
    if Config.flag("AppIconFollowAccent", True):
        d, _l, a2 = theme.ACCENTS.get(Config.get("Accent", "Blue"), theme.ACCENTS["Blue"])
        return QColor(d), QColor(a2)
    return QColor("#4C9BFF"), QColor("#8B7BFF")


def _a(c, alpha):
    q = QColor(c)
    q.setAlpha(alpha)
    return q


def _mix(c, white):
    """Lighten (white>0) or darken (white<0) a colour by that fraction."""
    q = QColor(c)
    t = 255 if white > 0 else 0
    f = abs(white)
    return QColor(int(q.red() + (t - q.red()) * f), int(q.green() + (t - q.green()) * f), int(q.blue() + (t - q.blue()) * f), q.alpha())


# ------------------------------------------------------------------------------------------------ pieces
def _shape_path(S, shape, inset=0.03):
    path = QPainterPath()
    r = QRectF(S * inset, S * inset, S * (1 - 2 * inset), S * (1 - 2 * inset))
    if shape == "Round":
        path.addEllipse(r)
    else:
        path.addRoundedRect(r, S * 0.22, S * 0.22)
    return path


def _tile(p, S, shape):
    path = _shape_path(S, shape)
    g = QLinearGradient(0, 0, 0, S)
    g.setColorAt(0, QColor("#1D2646")); g.setColorAt(1, QColor("#070A14"))
    p.fillPath(path, QBrush(g))
    p.save(); p.setClipPath(path)                                  # a soft sheen on the upper half
    sh = QLinearGradient(0, 0, 0, S * 0.55)
    sh.setColorAt(0, QColor(255, 255, 255, 34)); sh.setColorAt(1, QColor(255, 255, 255, 0))
    p.fillRect(QRectF(0, 0, S, S * 0.55), QBrush(sh))
    p.restore()
    p.setPen(QPen(QColor(255, 255, 255, 46), S * 0.012)); p.setBrush(Qt.NoBrush); p.drawPath(path)


def _glass(p, S, a, b):
    c, r = QPointF(S / 2, S / 2), S * 0.295
    g = QRadialGradient(c, r * 1.75); g.setColorAt(0.5, _a(a, 105)); g.setColorAt(1, _a(a, 0))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, r * 1.75, r * 1.75)
    body = QRadialGradient(QPointF(c.x() - r * 0.38, c.y() - r * 0.42), r * 1.6)
    body.setColorAt(0, _mix(a, 0.72)); body.setColorAt(0.42, a); body.setColorAt(1, _mix(b, -0.45))
    p.setBrush(body); p.drawEllipse(c, r, r)
    clip = QPainterPath(); clip.addEllipse(c, r, r)
    p.save(); p.setClipPath(clip)
    band = QPainterPath(QPointF(c.x() - r * 1.05, c.y() + r * 0.38))
    band.cubicTo(QPointF(c.x() - r * 0.45, c.y() - r * 0.62), QPointF(c.x() + r * 0.25, c.y() + r * 0.8), QPointF(c.x() + r * 1.05, c.y() - r * 0.28))
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(QColor(255, 255, 255, 60), r * 0.62, Qt.SolidLine, Qt.RoundCap)); p.drawPath(band)
    p.setPen(QPen(QColor(255, 255, 255, 215), r * 0.2, Qt.SolidLine, Qt.RoundCap)); p.drawPath(band)
    p.restore()
    p.setPen(Qt.NoPen); p.setBrush(QColor(255, 255, 255, 215)); p.drawEllipse(QPointF(c.x() - r * 0.46, c.y() - r * 0.52), r * 0.17, r * 0.1)
    p.setBrush(Qt.NoBrush); p.setPen(QPen(QColor(255, 255, 255, 95), S * 0.008)); p.drawEllipse(c, r, r)


def _reactor(p, S, a, b):
    c = QPointF(S / 2, S / 2)
    g = QRadialGradient(c, S * 0.46); g.setColorAt(0.3, _a(a, 90)); g.setColorAt(1, _a(a, 0))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, S * 0.46, S * 0.46)
    p.setBrush(Qt.NoBrush)
    p.setPen(QPen(a, S * 0.03)); p.drawEllipse(c, S * 0.335, S * 0.335)
    for i in range(36):                                            # tick marks
        ang = math.radians(i * 10)
        r1, r2 = S * 0.375, S * (0.425 if i % 3 == 0 else 0.402)
        p.setPen(QPen(_a(a, 235 if i % 3 == 0 else 120), S * (0.014 if i % 3 == 0 else 0.009), Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(c.x() + r1 * math.cos(ang), c.y() + r1 * math.sin(ang)), QPointF(c.x() + r2 * math.cos(ang), c.y() + r2 * math.sin(ang)))
    p.setPen(QPen(b, S * 0.034, Qt.SolidLine, Qt.RoundCap))
    ring = QRectF(c.x() - S * 0.235, c.y() - S * 0.235, S * 0.47, S * 0.47)
    for k in range(3):
        p.drawArc(ring, int((k * 120 + 12) * 16), 84 * 16)
    core = QRadialGradient(c, S * 0.15); core.setColorAt(0, QColor(255, 255, 255, 255)); core.setColorAt(0.45, _mix(a, 0.5)); core.setColorAt(1, _a(a, 40))
    p.setPen(Qt.NoPen); p.setBrush(core); p.drawEllipse(c, S * 0.15, S * 0.15)


def _particles(p, S, a, b):
    c = QPointF(S / 2, S / 2)
    g = QRadialGradient(c, S * 0.42); g.setColorAt(0.2, _a(a, 80)); g.setColorAt(1, _a(a, 0))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, S * 0.42, S * 0.42)
    n, R, tilt = 170, S * 0.3, 0.5
    pts = []
    for i in range(n):                                             # fibonacci sphere, tilted a little
        y = 1 - 2 * (i + 0.5) / n
        rad = math.sqrt(1 - y * y)
        th = i * math.pi * (3 - math.sqrt(5))
        x, z = rad * math.cos(th), rad * math.sin(th)
        y2, z2 = y * math.cos(tilt) - z * math.sin(tilt), y * math.sin(tilt) + z * math.cos(tilt)
        pts.append((z2, x, y2))
    for z, x, y in sorted(pts):
        depth = (z + 1) / 2
        col = _mix(a, 0.15 + 0.5 * depth) if (x + y) > 0 else _mix(b, 0.1 + 0.4 * depth)
        col.setAlpha(int(70 + 185 * depth))
        rr = S * (0.007 + 0.014 * depth)
        p.setBrush(col); p.drawEllipse(QPointF(c.x() + x * R, c.y() + y * R), rr, rr)
    core = QRadialGradient(c, S * 0.09); core.setColorAt(0, QColor(255, 255, 255, 230)); core.setColorAt(1, _a(a, 0))
    p.setBrush(core); p.drawEllipse(c, S * 0.09, S * 0.09)


def _aura(p, S, a, b):
    c = QPointF(S / 2, S / 2)
    p.setPen(Qt.NoPen)
    for off, col, rad, al in ((QPointF(-0.1, -0.06), a, 0.34, 215), (QPointF(0.11, 0.07), b, 0.31, 190), (QPointF(0.0, 0.12), _mix(a, 0.25), 0.22, 150)):
        ctr = QPointF(c.x() + off.x() * S, c.y() + off.y() * S)
        g = QRadialGradient(ctr, S * rad); g.setColorAt(0, _a(col, al)); g.setColorAt(0.6, _a(col, int(al * 0.35))); g.setColorAt(1, _a(col, 0))
        p.setBrush(g); p.drawEllipse(ctr, S * rad, S * rad)
    g = QRadialGradient(c, S * 0.12); g.setColorAt(0, QColor(255, 255, 255, 235)); g.setColorAt(1, QColor(255, 255, 255, 0))
    p.setBrush(g); p.drawEllipse(c, S * 0.12, S * 0.12)


def _phosphor(p, S, a, b):
    """Two warm / cool crescents of light on a faint ring (the Phosphor orb)."""
    from PyQt5.QtGui import QConicalGradient, QPen
    c = QPointF(S / 2, S / 2)
    R = S * 0.3
    g = QRadialGradient(c, R * 1.3); g.setColorAt(0.6, QColor(0, 0, 0, 0)); g.setColorAt(0.82, QColor(90, 150, 220, 90)); g.setColorAt(1, QColor(0, 0, 0, 0))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, R * 1.3, R * 1.3)
    for ang, tint in ((40, QColor(255, 205, 140)), (220, QColor(200, 240, 255))):
        cg = QConicalGradient(c, ang)
        cg.setColorAt(0.0, QColor(tint.red(), tint.green(), tint.blue(), 250)); cg.setColorAt(0.2, QColor(tint.red(), tint.green(), tint.blue(), 70))
        cg.setColorAt(0.32, QColor(0, 0, 0, 0)); cg.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(QPen(cg, S * 0.07, Qt.SolidLine, Qt.RoundCap)); p.setBrush(Qt.NoBrush); p.drawEllipse(c, R, R)


_ORB_FN = {"Glass": _glass, "Reactor": _reactor, "Particles": _particles, "Aura": _aura, "Phosphor": _phosphor}


def custom_path() -> Path:
    name = Config.get("AppIconFile", "")
    return APPICON_DIR / name if name else Path("")


def resolved_style(style=None) -> str:
    style = style or Config.get("AppIcon", "Orb")
    if style == "Orb":
        style = (Config.get("OrbStyle", "Glass") or "Glass").title()
    if style == "Custom" and not (custom_path().is_file()):
        style = "Glass"
    if style == "Classic" and not (GRAPHICS_DIR / "Jarvis_classic.png").is_file():
        style = "Glass"
    return style if style in _ORB_FN or style in ("Classic", "Custom") else "Glass"


def _square_crop(img: QImage) -> QImage:
    s = min(img.width(), img.height())
    return img.copy((img.width() - s) // 2, (img.height() - s) // 2, s, s)


def render(style=None, shape=None, size=_BASE) -> QImage:
    """The icon as a transparent ARGB image of `size` x `size`."""
    style, shape = resolved_style(style), (shape or Config.get("AppIconShape", "Square"))
    shape = shape if shape in SHAPES else "Square"
    a, b = _accent()
    key = (style, shape, a.name(), b.name(), size, str(custom_path()) if style == "Custom" else "")
    if key in _cache:
        return _cache[key]
    S = _BASE
    img = QImage(S, S, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.HighQualityAntialiasing)
    try:
        if style == "Custom":
            src = QImage(str(custom_path()))
            path = _shape_path(S, shape, 0.02)
            p.setClipPath(path)
            p.drawImage(QRectF(S * 0.02, S * 0.02, S * 0.96, S * 0.96), _square_crop(src))
            p.setClipping(False)
        elif style == "Classic":                                      # the original icon, clipped to the chosen shape
            src = QImage(str(GRAPHICS_DIR / "Jarvis_classic.png"))
            p.setClipPath(_shape_path(S, shape, 0.02))
            p.drawImage(QRectF(S * 0.02, S * 0.02, S * 0.96, S * 0.96), src)
            p.setClipping(False)
        else:
            _tile(p, S, shape)
            _ORB_FN[style](p, S, a, b)
    finally:
        p.end()
    out = img if size == S else img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if len(_cache) > 60:
        _cache.clear()
    _cache[key] = out
    return out


def pixmap(size=32, style=None, shape=None) -> QPixmap:
    return QPixmap.fromImage(render(style, shape, max(size * 2, 64))).scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def qicon(style=None, shape=None) -> QIcon:
    ic = QIcon()
    for sz in SIZES:
        ic.addPixmap(QPixmap.fromImage(render(style, shape, sz)))
    return ic


# ------------------------------------------------------------------------------------------------ files
def _png_bytes(img: QImage) -> bytes:
    ba = QByteArray(); buf = QBuffer(ba); buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG"); buf.close()
    return bytes(ba)


def write_ico(path: Path, style=None, shape=None) -> Path:
    """A Windows .ico holding 16-256 px PNG frames."""
    frames = [(sz, _png_bytes(render(style, shape, sz))) for sz in (16, 24, 32, 48, 64, 128, 256)]
    head = struct.pack("<HHH", 0, 1, len(frames))
    offset = 6 + 16 * len(frames)
    entries, blobs = b"", b""
    for sz, data in frames:
        entries += struct.pack("<BBBBHHII", sz % 256, sz % 256, 0, 0, 1, 32, len(data), offset + len(blobs))
        blobs += data
    Path(path).write_bytes(head + entries + blobs)
    return Path(path)


def export(style=None, shape=None):
    """Write the current icon to Data/Icons (app_icon.png + app_icon.ico). These two files are the app's own output, refreshed on change."""
    APPICON_DIR.mkdir(parents=True, exist_ok=True)
    png = APPICON_DIR / "app_icon.png"
    render(style, shape, 512).save(str(png), "PNG")
    ico = write_ico(APPICON_DIR / "app_icon.ico", style, shape)
    return png, ico


def import_custom(src_path: str) -> bool:
    """Use the user's own picture: centre-cropped to a square and copied into Data/Icons under a NEW name."""
    img = QImage(src_path)
    if img.isNull():
        return False
    APPICON_DIR.mkdir(parents=True, exist_ok=True)
    name = f"custom_{dt.datetime.now():%Y%m%d_%H%M%S}.png"
    _square_crop(img).scaled(512, 512, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(APPICON_DIR / name), "PNG")
    Config.save({"AppIconFile": name, "AppIcon": "Custom"})
    _cache.clear()
    return True


def create_shortcut():
    """A Jarvis shortcut on the Desktop that carries the icon (Windows). Returns (ok, message). Never replaces an existing shortcut."""
    if sys.platform != "win32":
        return False, "Desktop shortcuts are only created on Windows."
    try:
        _png, ico = export()
        from Backend.core.Launcher import windowless_python
        venv = ROOT / ".venv" / "Scripts" / "pythonw.exe"
        target = Path(windowless_python())
        if venv.exists() and target.parent != venv.parent:          # started some other way: still point the shortcut at the .venv
            target = venv.with_name("JARVIS.exe") if venv.with_name("JARVIS.exe").exists() else venv
        script = (
            "$d=[Environment]::GetFolderPath('Desktop'); $p=Join-Path $d 'Jarvis.lnk'; $i=2;"
            "while(Test-Path $p){$p=Join-Path $d ('Jarvis ('+$i+').lnk'); $i++};"
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
            "$s.TargetPath=$args[0]; $s.Arguments='\"'+$args[1]+'\"'; $s.WorkingDirectory=$args[2]; $s.IconLocation=$args[3]; $s.Description='Jarvis assistant'; $s.Save(); Write-Output $p")
        if getattr(sys, "frozen", False):                            # the one-file .exe: the shortcut starts the .exe itself, no script argument
            target, arg, work = Path(sys.executable), "-", Path(sys.executable).parent      # "-": an empty argument would be dropped by PowerShell
            script = script.replace("$s.Arguments='\"'+$args[1]+'\"';", "")
        else:
            arg, work = str(ROOT / "main.py"), ROOT
        r = subprocess.run(["powershell", "-NoProfile", "-Command", script, str(target), arg, str(work), str(ico)],
                           capture_output=True, text=True, timeout=25, creationflags=0x08000000)
        if r.returncode == 0 and r.stdout.strip():
            return True, f"Shortcut created: {r.stdout.strip()}"
        return False, (r.stderr.strip() or "PowerShell could not create the shortcut.")[:160]
    except Exception as e:
        log.exception("shortcut failed")
        return False, f"Couldn't create the shortcut: {e}"


def apply_everywhere(app, tray=None, window=None):
    """Push the current icon to the application, tray and main window. Safe to call repeatedly."""
    ic = qicon()
    app.setWindowIcon(ic)
    if tray is not None:
        tray.setIcon(ic)
    if window is not None:
        window.setWindowIcon(ic)
    try:
        export()                                                     # keeps Data/Icons/app_icon.ico fresh for shortcuts
    except Exception:
        log.exception("could not export icon files")
    return ic
