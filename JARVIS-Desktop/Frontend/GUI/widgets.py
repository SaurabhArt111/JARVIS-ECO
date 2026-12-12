# -*- coding: utf-8 -*-
"""Soft, rounded widgets: cards, the Aura orb, ring gauges, sparklines, waveform, switch, nav and icon buttons."""
import math
import random

from PyQt5.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtProperty, pyqtSignal
from PyQt5.QtGui import (QBrush, QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient)
from PyQt5.QtWidgets import (QAbstractButton, QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from Frontend.GUI.idle import gate
from Frontend.GUI import icons, theme
from Frontend.GUI.theme import col

_GRAVE = None


def discard(w):
    """Take a widget off the screen now and free it safely later.
    Never `setParent(None)`: that hands the widget to Python, which frees it at once - and if the click that asked for the refresh is
    still running inside that widget, Jarvis crashes (closes without a word on Windows). Parking it under a hidden holder keeps Qt
    the owner until deleteLater runs."""
    global _GRAVE
    if w is None:
        return
    try:
        if _GRAVE is None:
            _GRAVE = QWidget()
            _GRAVE.hide()
        w.hide()
        w.setParent(_GRAVE)
        w.deleteLater()
    except RuntimeError:                     # already gone
        pass


def tile_pixmap(name, color, size=24):
    """An icon tile (coloured rounded square, white icon) as a transparent pixmap - for QIcon / buttons."""
    from PyQt5.QtGui import QPixmap
    from PyQt5.QtWidgets import QApplication
    dpr = QApplication.instance().devicePixelRatio() if QApplication.instance() else 1.0
    pm = QPixmap(int(size * dpr), int(size * dpr)); pm.setDevicePixelRatio(dpr); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing)
    c = QColor(color)
    g = QLinearGradient(0, 0, 0, size); g.setColorAt(0, c.lighter(112)); g.setColorAt(1, c.darker(108))
    p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.28, size * 0.28)
    ic = int(size * 0.6)
    p.drawPixmap(int((size - ic) / 2), int((size - ic) / 2), icons.pixmap(name, "#FFFFFF", ic, 2.1))
    p.end()
    return pm


class IconTile(QWidget):
    """A small rounded square in a colour with a white icon - the coloured app-style tiles of the sidebar and settings lists."""

    def __init__(self, name, color, size=28, icon_size=None, parent=None):
        super().__init__(parent)
        self.name, self.color = name, QColor(color)
        self.setFixedSize(size, size)
        self._px = icons.pixmap(name, "#FFFFFF", icon_size or int(size * 0.58), 2.0)

    def set(self, name=None, color=None):
        if name:
            self.name = name
            self._px = icons.pixmap(name, "#FFFFFF", int(self.width() * 0.58), 2.0)
        if color:
            self.color = QColor(color)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        g = QLinearGradient(0, 0, 0, r.height())
        g.setColorAt(0, self.color.lighter(112)); g.setColorAt(1, self.color.darker(108))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(r, r.width() * 0.28, r.width() * 0.28)
        p.drawPixmap(int((r.width() - self._px.width() / self._px.devicePixelRatio()) / 2), int((r.height() - self._px.height() / self._px.devicePixelRatio()) / 2), self._px)


def clear_layout(lay):
    """Empty a layout (nested layouts too) with discard()."""
    while lay.count():
        it = lay.takeAt(0)
        if it.widget() is not None:
            discard(it.widget())
        elif it.layout() is not None:
            clear_layout(it.layout())


# ================================================================ cards
class Card(QFrame):
    """Rounded surface with a soft shadow and an optional title row."""

    def __init__(self, title="", icon_name=None, parent=None, chamfer=0, radius=18):
        super().__init__(parent)
        self._r = radius
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 18)
        root.setSpacing(10)
        self.header = QHBoxLayout()
        self.header.setSpacing(9)
        self._icon = QLabel()
        self._title = QLabel(title)
        self._title.setFont(theme.font(11, True))
        self._icon_name = icon_name
        if icon_name:
            self._icon.setPixmap(icons.pixmap(icon_name, theme.C["accent"], 17))
            self.header.addWidget(self._icon)
        self.header.addWidget(self._title)
        self.header.addStretch()
        if title:
            root.addLayout(self.header)
        self.body = QVBoxLayout()
        self.body.setSpacing(8)
        root.addLayout(self.body, 1)

    def set_title(self, t):
        self._title.setText(t)

    def refresh(self):
        if self._icon_name:
            self._icon.setPixmap(icons.pixmap(self._icon_name, theme.C["accent"], 17))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 4, -5, -6)
        sh = col("shadow")
        for i in range(7, 0, -1):               # soft shadow
            a = int((16 if theme.dark else 9) * (1 - i / 8) ** 2) + 1
            p.setPen(Qt.NoPen); p.setBrush(QColor(sh.red(), sh.green(), sh.blue(), a))
            p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i + 2), self._r + i, self._r + i)
        p.setBrush(col("panel")); p.setPen(QPen(col("border"), 1))
        p.drawRoundedRect(r, self._r, self._r)


HudPanel = Card       # backwards-compatible name


class Divider(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)

    def paintEvent(self, _):
        QPainter(self).fillRect(self.rect(), col("border"))


# ================================================================ buttons
class IconButton(QToolButton):
    def __init__(self, name, tip="", size=20, color=None, active=None, parent=None, box=36, danger=False):
        super().__init__(parent)
        self._name, self._size, self._color, self._active, self._danger = name, size, color, active, danger
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(box, box)
        self.setAutoRaise(True)
        self.setStyleSheet("QToolButton{background:transparent; border:none;}")
        self._hover = False
        self.refresh()

    def set_name(self, name):
        if name != self._name:
            self._name = name
            self.refresh()

    def refresh(self):
        c = self._color or theme.C["muted"]
        a = self._active or (theme.C["err"] if self._danger else theme.C["accent"])
        self.setIcon(icons.icon(self._name, c, self._size, active=a))
        self.setIconSize(QSize(self._size, self._size))
        self.update()

    def enterEvent(self, e):
        self._hover = True; self.update(); super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False; self.update(); super().leaveEvent(e)

    def paintEvent(self, e):
        if self._hover or self.isChecked():
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing)
            c = col("err", 40) if self._danger else (col("accent", 38) if self.isChecked() else col("hover"))
            p.setBrush(c); p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 10, 10)
        super().paintEvent(e)


class NavButton(QAbstractButton):
    """Sidebar item: icon with a small label, soft highlighted pill when active."""

    def __init__(self, name, label, tip, parent=None):
        super().__init__(parent)
        self._name, self._label = name, label
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(68, 56)
        self._hover = False

    def enterEvent(self, e):
        self._hover = True; self.update()

    def leaveEvent(self, e):
        self._hover = False; self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        r = QRectF(self.rect()).adjusted(6, 3, -6, -3)
        if on:
            p.setBrush(col("accent", 36)); p.setPen(Qt.NoPen); p.drawRoundedRect(r, 14, 14)
        elif self._hover:
            p.setBrush(col("hover")); p.setPen(Qt.NoPen); p.drawRoundedRect(r, 14, 14)
        c = theme.C["accent"] if on else (theme.C["text"] if self._hover else theme.C["muted"])
        p.drawPixmap((self.width() - 22) // 2, 8, icons.pixmap(self._name, c, 22, 2.0 if not on else 2.2))
        p.setPen(QColor(c)); p.setFont(theme.font(8.5, on))
        p.drawText(QRectF(0, 32, self.width(), 18), Qt.AlignCenter, self._label)


class SideNavButton(QAbstractButton):
    """Sidebar item in the settings-app style: a coloured icon tile and the page name; a soft highlight when active.
    compact=True draws the tile alone (narrow windows)."""

    def __init__(self, name, label, tip, color, parent=None):
        super().__init__(parent)
        self._name, self._label, self._color = name, label, QColor(color)
        self.setCheckable(True)
        self.setToolTip(tip)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False
        self.compact = False
        self.setFixedHeight(40)
        self.badge = ""

    def set_compact(self, on):
        self.compact = on
        self.setFixedWidth(56 if on else 204)
        self.update()

    def enterEvent(self, e):
        self._hover = True; self.update()

    def leaveEvent(self, e):
        self._hover = False; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if on:
            p.setBrush(col("accent", 34)); p.setPen(Qt.NoPen); p.drawRoundedRect(r, 11, 11)
        elif self._hover:
            p.setBrush(col("hover")); p.setPen(Qt.NoPen); p.drawRoundedRect(r, 11, 11)
        t = 26
        x = (self.width() - t) / 2 if self.compact else 10
        tile = QRectF(x, (self.height() - t) / 2, t, t)
        g = QLinearGradient(0, tile.top(), 0, tile.bottom())
        g.setColorAt(0, self._color.lighter(112)); g.setColorAt(1, self._color.darker(108))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(tile, 7.5, 7.5)
        p.drawPixmap(int(tile.x() + 5), int(tile.y() + 5), icons.pixmap(self._name, "#FFFFFF", 16, 2.1))
        if not self.compact:
            p.setPen(QColor(theme.C["text"])); p.setFont(theme.font(10.5, on))
            p.drawText(QRectF(x + t + 12, 0, self.width() - x - t - 20, self.height()), Qt.AlignVCenter | Qt.AlignLeft, self._label)
            if self.badge:
                p.setPen(QColor(theme.C["muted"])); p.setFont(theme.font(8.5, True))
                p.drawText(QRectF(0, 0, self.width() - 12, self.height()), Qt.AlignVCenter | Qt.AlignRight, self.badge)


class Switch(QAbstractButton):
    """Animated on/off switch."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self.setFixedSize(44, 26)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._go)

    def _go(self, on):
        self._anim.stop(); self._anim.setStartValue(self._pos); self._anim.setEndValue(1.0 if on else 0.0); self._anim.start()

    def _get(self):
        return self._pos

    def _set(self, v):
        self._pos = v; self.update()

    pos = pyqtProperty(float, _get, _set)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        track = theme.mix(col("border"), col("accent"), self._pos)
        p.setBrush(track); p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(0, 1, 44, 24), 12, 12)
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QPointF(13 + 18 * self._pos, 13), 10, 10)


# ============================================================ the Aura orb
_STATE_LABEL = {"idle": "Ready", "listening": "Listening", "thinking": "Thinking", "speaking": "Speaking", "error": "Needs attention"}
_STATE_KEY = {"idle": "accent", "listening": "accent", "thinking": "accent2", "speaking": "accent", "error": "err"}


# The orbs (Glass lives in glass.py; Aura / Reactor / Particles + make_orb in orbs.py) are re-exported here for older imports.
from Frontend.GUI.visuals.orbs import AuraOrb, Orb, ParticleOrb, ReactorOrb, make_orb          # noqa: E402,F401


# ============================================================ data widgets
class Gauge(QWidget):
    """Thin ring gauge with value, label and optional sub-label."""

    def __init__(self, label, color="accent", unit="%", parent=None):
        super().__init__(parent)
        self.label, self.colorkey, self.unit = label, color, unit
        self.value, self._shown, self.sub, self.na = 0.0, 0.0, "", False
        self.compact = False
        self.setMinimumSize(70, 84)
        self._t = QTimer(self); self._t.timeout.connect(self._anim); self._t.start(40); gate(self, self._t)

    def set_value(self, v, sub=""):
        self.na = v is None
        self.value = 0 if v is None else max(0, min(100, v))
        self.sub = sub

    def _anim(self):
        d = self.value - self._shown
        if abs(d) > 0.1 and self.isVisible():
            self._shown += d * 0.2
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = min(self.width(), self.height() - 22) - 8
        r = QRectF((self.width() - s) / 2, 4, s, s)
        p.setPen(QPen(col("border"), 7, Qt.SolidLine, Qt.RoundCap)); p.setBrush(Qt.NoBrush)
        p.drawArc(r, 90 * 16, -360 * 16)
        if not self.na and self._shown > 0.3:
            c = col("err") if self._shown > 90 else (col("warn") if self._shown > 75 else col(self.colorkey))
            p.setPen(QPen(c, 7, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(r, 90 * 16, int(-360 * 16 * self._shown / 100))
        p.setPen(col("text")); p.setFont(theme.font(10.5 if self.compact else 13, True))
        p.drawText(r.adjusted(0, -5 if (self.sub and not self.compact) else 0, 0, 0), Qt.AlignCenter, "N/A" if self.na else f"{self._shown:.0f}{self.unit}")
        if self.sub and not self.compact:
            p.setPen(col("muted")); p.setFont(theme.font(7.5))
            p.drawText(QRectF(r.x(), r.center().y() + 7, r.width(), 14), Qt.AlignCenter, self.sub)
        p.setPen(col("muted")); p.setFont(theme.font(9, True))
        p.drawText(QRectF(0, self.height() - 20, self.width(), 18), Qt.AlignCenter, self.label)


class Sparkline(QWidget):
    def __init__(self, color="accent", maxlen=60, parent=None):
        super().__init__(parent)
        self.colorkey, self.data, self.maxlen = color, [0.0] * maxlen, maxlen
        self.peak = 1.0
        self.setMinimumHeight(48)

    def push(self, v):
        self.data.append(float(v)); self.data = self.data[-self.maxlen:]
        self.peak = max(max(self.data), 1.0)
        if self.isVisible():
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height() - 4
        c = col(self.colorkey)
        pts = [QPointF(i * w / (len(self.data) - 1), h - (v / self.peak) * (h - 6) + 2) for i, v in enumerate(self.data)]
        path = QPainterPath(pts[0])
        for a, b in zip(pts, pts[1:]):                 # smooth curve
            mid = (a.x() + b.x()) / 2
            path.cubicTo(mid, a.y(), mid, b.y(), b.x(), b.y())
        fill = QPainterPath(path); fill.lineTo(w, h + 2); fill.lineTo(0, h + 2); fill.closeSubpath()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0, QColor(c.red(), c.green(), c.blue(), 70)); g.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0))
        p.fillPath(fill, g)
        p.setPen(QPen(c, 2)); p.setBrush(Qt.NoBrush); p.drawPath(path)


class Waveform(QWidget):
    """Rounded equaliser bars driven by `level` (0-1) or a gentle idle animation (`mode='idle'`)."""

    def __init__(self, bars=14, color="accent", parent=None, bar_w=3, gap=3, pal=None):
        super().__init__(parent)
        self.n, self.colorkey, self.bw, self.gap, self.pal = bars, color, bar_w, gap, pal
        self.level, self.mode = 0.0, "level"
        self._v = [0.1] * bars
        self._t = 0.0
        self.setFixedWidth(bars * (bar_w + gap))
        self._timer = QTimer(self); self._timer.timeout.connect(self._tick); self._timer.start(40); gate(self, self._timer)

    def _tick(self):
        if not self.isVisible():
            return
        self._t += 0.04
        for i in range(self.n):
            if self.mode == "level":
                tgt = 0.12 + self.level * (0.5 + 0.5 * math.sin(self._t * 9 + i)) * 0.9 + random.random() * 0.06 * self.level
            else:
                tgt = 0.2 + 0.5 * abs(math.sin(self._t * 5 + i * 0.6)) * abs(math.sin(self._t * 1.7 + i * 0.3))
            self._v[i] += (tgt - self._v[i]) * 0.35
        self.level *= 0.9
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = col(self.colorkey, pal=self.pal)
        h = self.height()
        p.setBrush(c); p.setPen(Qt.NoPen)
        for i, v in enumerate(self._v):
            bh = max(3, min(h, v * h))
            p.drawRoundedRect(QRectF(i * (self.bw + self.gap), (h - bh) / 2, self.bw, bh), self.bw / 2, self.bw / 2)


class StatusDot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(10, 10)
        self.key = "muted"

    def set_key(self, k):
        self.key = k; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        c = col(self.key)
        p.setBrush(QColor(c.red(), c.green(), c.blue(), 55)); p.setPen(Qt.NoPen); p.drawEllipse(0, 0, 10, 10)
        p.setBrush(c); p.drawEllipse(2, 2, 6, 6)


class Spinner(QWidget):
    """Small rotating-arc loader. `start()` shows and animates it, `stop()` hides it again (the timer only runs while it is
    visible, so an idle spinner costs nothing).  Use `busy(spinner, widget)` for the common "disable a button while it works" case."""

    def __init__(self, size=18, colorkey="accent", pal=None, parent=None, auto_hide=True, width=2.4):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.colorkey, self.pal, self.auto_hide, self.pen_w = colorkey, pal, auto_hide, width
        self._a = 0
        self._t = QTimer(self); self._t.setInterval(30); self._t.timeout.connect(self._tick)
        if auto_hide:
            self.hide()

    def start(self):
        if not self._t.isActive():
            self._t.start()
        if self.auto_hide:
            self.show()

    def stop(self):
        self._t.stop()
        if self.auto_hide:
            self.hide()

    def running(self):
        return self._t.isActive()

    def _tick(self):
        self._a = (self._a + 12) % 360
        if self.isVisible():
            self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        c = col(self.colorkey, pal=self.pal)
        m = self.pen_w / 2 + 1
        r = QRectF(self.rect()).adjusted(m, m, -m, -m)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 55), self.pen_w))
        p.drawEllipse(r)
        p.setPen(QPen(c, self.pen_w, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, int(-self._a * 16), 100 * 16)


class Pill(QFrame):
    """Status chip: dot + text. Clickable when a tooltip/handler is attached."""
    clicked = pyqtSignal()

    def __init__(self, text="", key="muted", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self); lay.setContentsMargins(11, 5, 13, 5); lay.setSpacing(7)
        self.dot = StatusDot(); self.label = QLabel(text)
        self.label.setFont(theme.font(9.5, True))
        lay.addWidget(self.dot); lay.addWidget(self.label)
        self._key = key
        self.setCursor(Qt.PointingHandCursor)
        self.set(text, key)

    def set(self, text, key):
        self.label.setText(text); self.dot.set_key(key); self._key = key
        self.label.setStyleSheet(f"color:{theme.C['text']}; background:transparent;")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        c = col(self._key)
        p.setBrush(QColor(c.red(), c.green(), c.blue(), 28)); p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 90), 1))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), self.height() / 2, self.height() / 2)


def tip_html(tip: str, max_px: int = 380) -> str:
    """v5.9.5: a tooltip that wraps at [max_px] and grows downwards (Qt shows plain text on one endless line). A first line followed by
    more lines is the title (bold)."""
    import html as _h
    lines = tip.strip().split("\n")
    body = "<br>".join(_h.escape(x) for x in lines)
    if len(lines) > 1 and len(lines[0]) <= 60:
        body = f"<b>{_h.escape(lines[0])}</b><br>" + "<br>".join(_h.escape(x) for x in lines[1:])
    if len(tip) <= 55:
        return f"<span style='white-space:nowrap'>{body}</span>"
    return f"<table width='{max_px}' cellspacing='0' cellpadding='1'><tr><td>{body}</td></tr></table>"


def install_auto_tips(app):
    """v5.9.5: every tooltip wraps at a maximum width (height grows as needed), and icon-only buttons without a tooltip show what they do
    (their accessible name)."""
    from PyQt5.QtCore import QEvent, QObject, Qt
    from PyQt5.QtWidgets import QAbstractButton, QToolTip, QWidget

    class _F(QObject):
        def eventFilter(self, obj, ev):
            try:
                if ev.type() != QEvent.ToolTip or not isinstance(obj, QWidget):
                    return False
                tip = obj.toolTip()
                if not tip and isinstance(obj, QAbstractButton):
                    tip = obj.accessibleName() or obj.accessibleDescription()
                    if not tip and not obj.text().strip() and obj.objectName() and not obj.objectName().startswith("qt_"):
                        tip = obj.objectName().replace("_", " ").strip()
                if not tip or Qt.mightBeRichText(tip):
                    return False
                QToolTip.showText(ev.globalPos(), tip_html(tip), obj)
                return True
            except Exception:
                return False

    f = _F(app)
    app.installEventFilter(f)
    return f
