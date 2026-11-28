# -*- coding: utf-8 -*-
"""Real application icons (from the .exe) with a tidy letter-badge fallback."""
import os

from PyQt5.QtCore import QFileInfo, QRectF, Qt
from PyQt5.QtGui import QColor, QFont, QPainter, QPixmap
from PyQt5.QtWidgets import QApplication, QFileIconProvider

from Frontend.GUI import theme

_provider = None
_OWN_ICON = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "Frontend", "Graphics", "Jarvis.ico")
_cache = {}
_FRIENDLY = {"code": "VS Code", "msedge": "Edge", "chrome": "Chrome", "explorer": "File Explorer", "applicationframehost": "App",
             "windowsterminal": "Terminal", "winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint", "photoshop": "Photoshop",
             "notepad": "Notepad", "spotify": "Spotify", "whatsapp": "WhatsApp", "firefox": "Firefox", "brave": "Brave",
             "taskmgr": "Task Manager", "systemsettings": "Settings", "calculatorapp": "Calculator", "mspaint": "Paint"}
_BADGE = ["#5B8DEF", "#8E7CF0", "#34B6A6", "#EE8B4F", "#E26A8D", "#4FB0E8", "#7BB661", "#D6A23C"]


def friendly(process: str, title: str = "") -> str:
    base = os.path.splitext(process or "")[0]
    if base.lower() in _FRIENDLY:
        return _FRIENDLY[base.lower()]
    if base:
        return base.replace("_", " ").replace("-", " ").title() if base.islower() else base
    return (title.split(" - ")[-1] if title else "App")[:18]


def pixmap(exe: str, name: str = "?", size: int = 40) -> QPixmap:
    global _provider
    dpr = QApplication.primaryScreen().devicePixelRatio() if QApplication.primaryScreen() else 1.0
    key = (exe, name, size, dpr)
    if key in _cache:
        return _cache[key]
    px = int(size * dpr)
    pm = None
    if os.path.splitext(name or "")[0].upper() == "JARVIS" and os.path.exists(_OWN_ICON):     # Jarvis's own window: its own icon, not Python's
        from PyQt5.QtGui import QIcon
        cand = QIcon(_OWN_ICON).pixmap(px, px)
        if not cand.isNull():
            pm = cand.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    if pm is None and exe and os.path.exists(exe):
        try:
            _provider = _provider or QFileIconProvider()
            ic = _provider.icon(QFileInfo(exe))
            cand = ic.pixmap(px, px)
            if not cand.isNull() and cand.width() > 8:
                pm = cand.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        except Exception:
            pm = None
    if pm is None:                                    # letter badge
        pm = QPixmap(px, px); pm.fill(Qt.transparent)
        p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(_BADGE[sum(map(ord, name)) % len(_BADGE)])); p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(0, 0, px, px), px * 0.24, px * 0.24)
        f = QFont(); f.setFamilies(["Segoe UI", "Arial"]); f.setPixelSize(int(px * 0.5)); f.setWeight(QFont.DemiBold); p.setFont(f)
        p.setPen(QColor("white")); p.drawText(QRectF(0, 0, px, px), Qt.AlignCenter, (name or "?")[:1].upper())
        p.end()
    pm.setDevicePixelRatio(dpr)
    _cache[key] = pm
    return pm
