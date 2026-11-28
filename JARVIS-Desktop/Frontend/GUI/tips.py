# -*- coding: utf-8 -*-
"""Rich tooltips: hover any control to see a small card with a title and a one-line description.

Usage:  widget.setToolTip("Title\nDescription")  - first line is the title, the rest is the description.
Installed once on QApplication; works for the main window AND the Dynamic Island.
"""
from PyQt5.QtCore import QEvent, QObject, QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget

from Frontend.GUI import theme


class _Bubble(QWidget):
    def __init__(self):
        super().__init__(None, Qt.ToolTip | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 10, 14, 11); lay.setSpacing(2)
        self.t = QLabel(); self.d = QLabel()
        self.d.setWordWrap(True); self.d.setMaximumWidth(280)
        lay.addWidget(self.t); lay.addWidget(self.d)

    def set(self, text):
        title, _, desc = text.partition("\n")
        self.t.setText(title); self.t.setFont(theme.font(10, True))
        self.t.setStyleSheet(f"color:{theme.C['text']}; background:transparent;")
        self.d.setText(desc); self.d.setVisible(bool(desc))
        self.d.setFont(theme.font(9.5)); self.d.setStyleSheet(f"color:{theme.C['muted']}; background:transparent;")
        self.adjustSize()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(theme.C["panel"])); p.setPen(QPen(QColor(theme.C["border"]), 1))
        p.drawRoundedRect(r, 10, 10)


class TooltipManager(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.bubble = _Bubble()
        self._timer = QTimer(self); self._timer.setSingleShot(True); self._timer.timeout.connect(self._show)
        self._text = ""
        app.installEventFilter(self)

    def _show(self):
        if not self._text:
            return
        self.bubble.set(self._text)
        pos = QCursor.pos() + QPoint(14, 20)
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        x = min(pos.x(), g.right() - self.bubble.width() - 8)
        y = pos.y() if pos.y() + self.bubble.height() < g.bottom() else QCursor.pos().y() - self.bubble.height() - 12
        self.bubble.move(max(g.left() + 4, x), y)
        self.bubble.show()

    def eventFilter(self, obj, ev):
        try:
            return self._filter(obj, ev)
        except RuntimeError:           # Qt objects already destroyed during shutdown
            return False

    def _filter(self, obj, ev):
        t = ev.type()
        if t == QEvent.ToolTip and isinstance(obj, QWidget):
            text = obj.toolTip()
            if text:
                self._text = text
                self._timer.start(350)
                return True                       # swallow the native tooltip
        elif t in (QEvent.Leave, QEvent.MouseButtonPress, QEvent.KeyPress, QEvent.Wheel, QEvent.WindowDeactivate):
            self._timer.stop()
            if self.bubble.isVisible():
                self.bubble.hide()
        elif t == QEvent.MouseMove and self.bubble.isVisible() and isinstance(obj, QWidget) and not obj.toolTip():
            self.bubble.hide()
        return False
