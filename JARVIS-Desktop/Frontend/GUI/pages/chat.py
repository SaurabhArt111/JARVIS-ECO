# -*- coding: utf-8 -*-
"""Chat bubbles, typing indicator, scrollable chat view and toast notifications."""
import datetime
import html
import re

from PyQt5.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPen
from PyQt5.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy,
                             QVBoxLayout, QWidget)

from Backend.core import Config
from Backend.ai import LLM
from Frontend.GUI.idle import gate
from Frontend.GUI.visuals import cards
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import IconButton, Spinner


def rich(text: str) -> str:
    """Chat answers are shown with light formatting: bold, lists, steps, code, links (Frontend/GUI/markdown.py)."""
    from Frontend.GUI.markdown import to_html
    return to_html(text, theme.C)


class Avatar(QLabel):
    """Assistant = small gradient orb; user = initial on a soft circle; problems = tinted icon."""

    def __init__(self, kind, letter="", icon=None, key="accent"):
        super().__init__()
        self.setFixedSize(34, 34)
        self.kind, self.letter, self.icon, self.key = kind, letter, icon, key

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(1, 1, 32, 32)
        if self.kind == "assistant":
            g = QLinearGradient(0, 0, 34, 34); g.setColorAt(0, QColor(theme.C["accent"])); g.setColorAt(1, QColor(theme.C["accent2"]))
            p.setBrush(g); p.setPen(Qt.NoPen); p.drawEllipse(r)
            p.drawPixmap(8, 8, icons.pixmap("cpu", "#FFFFFF", 18, 2.0))
        elif self.kind == "issue":
            c = QColor(theme.C[self.key])
            p.setBrush(QColor(c.red(), c.green(), c.blue(), 40)); p.setPen(Qt.NoPen); p.drawEllipse(r)
            p.drawPixmap(8, 8, icons.pixmap(self.icon or "alert-triangle", theme.C[self.key], 18))
        else:
            p.setBrush(QColor(theme.C["user"])); p.setPen(Qt.NoPen); p.drawEllipse(r)
            p.setPen(QColor(theme.C["accent"])); p.setFont(theme.font(12, True)); p.drawText(r, Qt.AlignCenter, (self.letter or "?")[:1].upper())


class Bubble(QFrame):
    retry = pyqtSignal()

    def __init__(self, role, text, icon="cpu", ok=True, card=None, kind="chat", retryable=False, ts=None, provider=None, fallback=False, auto=True, animate=True):
        super().__init__()
        user = role == "user"
        err = not ok and not user
        blocked = kind == "blocked"
        self._user, self._issue = user, (err or blocked)
        key = "err" if err else ("warn" if blocked else "accent")
        self._key = key
        outer = QHBoxLayout(self); outer.setContentsMargins(6, 8, 6, 8); outer.setSpacing(10)      # 8 px = how far the bubble background paints beyond its text
        name = Config.username() if user else Config.assistant_name()
        av = Avatar("user", name) if user else (Avatar("issue", icon=icon, key=key) if self._issue else Avatar("assistant"))
        body = QVBoxLayout(); body.setSpacing(4)
        when = "" if ts is False else (ts or datetime.datetime.now()).strftime("%I:%M %p").lstrip("0")          # ts=False: an old message with no recorded time
        head = QLabel(f"<b>{html.escape(name)}</b>  <span style='color:{theme.C['muted']}'>{when}</span>")
        head.setFont(theme.font(9)); head.setStyleSheet(f"color:{theme.C['text']}; background:transparent;")
        self.msg = QLabel(rich(text))
        self.msg.setTextFormat(Qt.RichText); self.msg.setWordWrap(True)
        self.msg.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.msg.setOpenExternalLinks(True)
        self.msg.setFont(theme.font()); self.msg.setStyleSheet("background: transparent;")
        body.addWidget(head); body.addWidget(self.msg)
        cw = cards.build(card, auto=auto) if card else None
        if cw:
            holder = QFrame(); holder.setObjectName("cardholder")
            holder.setStyleSheet(f"QFrame#cardholder{{background:{theme.C['bg2'] if theme.dark else theme.C['panel2']}; border:1px solid {theme.C['border']}; border-radius:12px;}}")
            hl = QVBoxLayout(holder); hl.setContentsMargins(14, 12, 14, 12); hl.addWidget(cw)
            body.addWidget(holder)
        if provider and not user and kind == "chat":
            cap = QLabel(f"via {LLM.NAMES.get(provider, provider)}" + ("  ·  backup" if fallback else ""))
            cap.setFont(theme.font(8)); cap.setStyleSheet(f"color:{theme.C['warn'] if fallback else theme.C['muted']}; background:transparent;")
            cap.setToolTip("Which AI answered\nIf this says 'backup', your first-choice AI failed and another one took over.")
            body.addWidget(cap)
        if retryable:
            b = QPushButton("  Try again"); b.setProperty("kind", "ghost"); b.setCursor(Qt.PointingHandCursor)
            b.setIcon(icons.icon("refresh-cw", theme.C["accent"], 14)); b.clicked.connect(self.retry.emit); b.setFixedWidth(120)
            b.setToolTip("Try again\nSend your last message again.")
            rb = QPushButton("  Report"); rb.setProperty("kind", "ghost"); rb.setCursor(Qt.PointingHandCursor)
            rb.setIcon(icons.icon("upload-cloud", theme.C["muted"], 14)); rb.setFixedWidth(110)
            rb.setToolTip("Report\nSend this error, with the recent log, to your JARVIS Server.")

            def _report(_=False, t=text):
                from Frontend.GUI.report_dialog import ReportDialog
                ReportDialog(self.window(), f"Jarvis answered with an error: {t[:300]}\n\nWhat I asked: ").exec_()
            rb.clicked.connect(_report)
            br = QHBoxLayout(); br.setContentsMargins(0, 0, 0, 0); br.setSpacing(6); br.addWidget(b); br.addWidget(rb); br.addStretch(1)
            body.addLayout(br)
        wrap = QWidget(); wl = QVBoxLayout(wrap); wl.setContentsMargins(0, 0, 0, 0); wl.addLayout(body)
        self.copy_btn = IconButton("copy", "Copy\nCopy this message to the clipboard.", 14, box=26)
        self.copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(text))
        self.copy_btn.hide()
        if user:
            outer.addStretch(1); outer.addWidget(self.copy_btn, 0, Qt.AlignTop); outer.addWidget(wrap, 0); outer.addWidget(av, 0, Qt.AlignTop)
            wrap.setMaximumWidth(620)
        else:
            outer.addWidget(av, 0, Qt.AlignTop); outer.addWidget(wrap, 0); outer.addWidget(self.copy_btn, 0, Qt.AlignTop); outer.addStretch(1)
            wrap.setMaximumWidth(780)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self._wrap = wrap
        wrap.setMinimumWidth(min(400, 60 + 8 * max(len(text), 24)))
        if animate:                                       # (messages that come back into view while scrolling appear instantly)
            fx = QGraphicsOpacityEffect(self); fx.setOpacity(0); self.setGraphicsEffect(fx)
            a = QPropertyAnimation(fx, b"opacity", self); a.setDuration(240); a.setStartValue(0); a.setEndValue(1)
            a.setEasingCurve(QEasingCurve.OutCubic); a.finished.connect(lambda: self.setGraphicsEffect(None)); a.start()
            self._anim = a

    def enterEvent(self, e):
        self.copy_btn.show(); super().enterEvent(e)

    def leaveEvent(self, e):
        self.copy_btn.hide(); super().leaveEvent(e)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self._wrap.geometry()).adjusted(-14, -8, 14, 8)
        if self._user:
            p.setBrush(QColor(theme.C["user"])); p.setPen(Qt.NoPen)
        else:
            p.setBrush(QColor(theme.C["panel"]))
            c = QColor(theme.C[self._key]) if self._issue else QColor(theme.C["border"])
            p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 150 if self._issue else 255), 1))
        p.drawRoundedRect(r, 16, 16)


class Typing(QFrame):
    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self); lay.setContentsMargins(6, 4, 6, 4); lay.setSpacing(10)
        lay.addWidget(Avatar("assistant"), 0, Qt.AlignTop)
        self.spin = Spinner(17, "accent", auto_hide=False); self.spin.start()          # the loader: turns while Jarvis works
        self.lbl = QLabel("Thinking"); self.lbl.setFont(theme.font(10)); self.lbl.setStyleSheet(f"color:{theme.C['muted']}; background:transparent;")
        lay.addSpacing(2); lay.addWidget(self.spin, 0, Qt.AlignVCenter); lay.addWidget(self.lbl, 0, Qt.AlignVCenter); lay.addStretch()
        self._n, self._base = 0, "Thinking"
        self._t = QTimer(self); self._t.timeout.connect(self._tick); self._t.start(380); gate(self, self._t)

    def set_text(self, text):
        self._base = text

    def _tick(self):
        self._n = (self._n + 1) % 4
        self.lbl.setText(self._base + "." * self._n)


class ChatView(QScrollArea):
    retryRequested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.host = QWidget(); self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.lay = QVBoxLayout(self.host); self.lay.setContentsMargins(10, 14, 10, 14); self.lay.setSpacing(8)
        self.lay.addStretch(1)
        self.setWidget(self.host)
        self._typing = None
        self.last_user = ""
        self.empty = QLabel("Say “Jarvis …” or type a command below.")
        self.empty.setAlignment(Qt.AlignCenter); self.empty.setProperty("role", "muted")
        self.lay.insertWidget(0, self.empty)
        self.verticalScrollBar().rangeChanged.connect(lambda *_: self._stick())
        self._stick_pending = False

    def _stick(self):
        if self._stick_pending:
            sb = self.verticalScrollBar(); sb.setValue(sb.maximum())

    def add(self, role, text, **kw):
        self.hide_typing()
        if self.empty:
            self.empty.hide(); self.empty.deleteLater(); self.empty = None
        if role == "user":
            self.last_user = text
        b = Bubble(role, text, **kw)
        b.retry.connect(lambda: self.retryRequested.emit(self.last_user))
        self.lay.insertWidget(self.lay.count() - 1, b)
        self._stick_pending = True
        QTimer.singleShot(30, self._stick)
        QTimer.singleShot(500, lambda: setattr(self, "_stick_pending", False))
        return b

    def show_typing(self, text="Thinking"):
        if self._typing is None:
            self._typing = Typing(); self.lay.insertWidget(self.lay.count() - 1, self._typing)
        self._typing.set_text(text)
        self._stick_pending = True
        QTimer.singleShot(30, self._stick)

    def hide_typing(self):
        if self._typing is not None:
            self._typing.hide(); self._typing.deleteLater(); self._typing = None


# ================================================================ toasts
class Toast(QFrame):
    def __init__(self, level, title, msg, parent):
        super().__init__(parent)
        key = {"info": "accent", "success": "ok", "warn": "warn", "error": "err"}.get(level, "accent")
        ic = {"info": "info", "success": "check-circle", "warn": "alert-triangle", "error": "alert-octagon"}.get(level, "info")
        c = theme.C[key]
        self.setObjectName("toast"); self.setFixedWidth(360)
        self.setStyleSheet(f"QFrame#toast{{background:{theme.C['panel']}; border:1px solid {theme.C['border']}; border-radius:14px;}}")
        lay = QHBoxLayout(self); lay.setContentsMargins(14, 12, 16, 12); lay.setSpacing(12)
        i = QLabel(); i.setPixmap(icons.pixmap(ic, c, 22)); i.setStyleSheet("background:transparent; border:none;")
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel(title); t.setFont(theme.font(10.5, True)); t.setStyleSheet("background:transparent; border:none;")
        m = QLabel(msg); m.setWordWrap(True); m.setFont(theme.font(9.5)); m.setStyleSheet(f"color:{theme.C['muted']}; background:transparent; border:none;")
        col.addWidget(t); col.addWidget(m)
        lay.addWidget(i, 0, Qt.AlignTop); lay.addLayout(col, 1)
        self.adjustSize()


class ToastHost(QWidget):
    """Stacks toasts at the bottom-right of its parent window."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._items = []
        parent.installEventFilter(self)

    def eventFilter(self, o, e):
        if o is self.parent() and e.type() == e.Resize:
            self._layout()
        return False

    def show_toast(self, level, title, msg, ms=5500):
        for t, _ in self._items:
            if getattr(t, "_key", None) == (title, msg):
                return
        t = Toast(level, title, msg, self.parent())
        t._key = (title, msg)
        t.show(); t.raise_()
        fx = QGraphicsOpacityEffect(t); t.setGraphicsEffect(fx)
        a = QPropertyAnimation(fx, b"opacity", t); a.setDuration(220); a.setStartValue(0); a.setEndValue(1); a.start()
        self._items.append((t, a))
        self._layout()
        QTimer.singleShot(ms, lambda: self._dismiss(t))

    def _dismiss(self, t):
        fx = t.graphicsEffect()
        if fx is None:
            return
        a = QPropertyAnimation(fx, b"opacity", t); a.setDuration(260); a.setStartValue(1); a.setEndValue(0)
        a.finished.connect(lambda: self._remove(t)); a.start(); t._out = a

    def _remove(self, t):
        self._items = [(x, a) for x, a in self._items if x is not t]
        t.hide(); t.deleteLater(); self._layout()

    def _layout(self):
        p = self.parent()
        y = p.height() - 24
        for t, _ in reversed(self._items):
            t.adjustSize()
            y -= t.height()
            t.move(p.width() - t.width() - 24, y)
            y -= 10
