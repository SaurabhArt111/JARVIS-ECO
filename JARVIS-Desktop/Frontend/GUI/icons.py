# -*- coding: utf-8 -*-
"""Feather ("Fi") icons rendered from SVG at any colour/size, HiDPI-aware and cached."""
import re
from functools import lru_cache

from PyQt5.QtCore import QByteArray, QRectF, Qt
from PyQt5.QtGui import QIcon, QImage, QPainter, QPixmap
from PyQt5.QtSvg import QSvgRenderer
from PyQt5.QtWidgets import QApplication

from Backend.core.Config import ICON_DIR


@lru_cache(maxsize=None)
def _svg(name: str) -> str:
    p = ICON_DIR / f"{name}.svg"
    if not p.exists():
        p = ICON_DIR / "help-circle.svg"
    return p.read_text(encoding="utf-8")


@lru_cache(maxsize=1024)
def _render(name: str, color: str, size: int, stroke: float, dpr: float) -> QPixmap:
    svg = _svg(name).replace("currentColor", color)
    svg = re.sub(r'stroke-width="[\d.]+"', f'stroke-width="{stroke}"', svg)
    px = int(size * dpr)
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, px, px))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    return pm


def pixmap(name: str, color: str = "#E8F3FF", size: int = 20, stroke: float = 2.0) -> QPixmap:
    scr = QApplication.primaryScreen()
    return _render(name, str(color), size, stroke, scr.devicePixelRatio() if scr else 1.0)


def icon(name: str, color: str = "#E8F3FF", size: int = 20, stroke: float = 2.0, active: str = None) -> QIcon:
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size, stroke), QIcon.Normal, QIcon.Off)
    if active:
        ic.addPixmap(pixmap(name, active, size, stroke), QIcon.Active, QIcon.Off)
        ic.addPixmap(pixmap(name, active, size, stroke), QIcon.Normal, QIcon.On)
    return ic


def exists(name: str) -> bool:
    return (ICON_DIR / f"{name}.svg").exists()
