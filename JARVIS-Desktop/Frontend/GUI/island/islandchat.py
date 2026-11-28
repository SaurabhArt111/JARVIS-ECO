# -*- coding: utf-8 -*-
"""The chat that lives inside the Dynamic Island.

Tap the pill: a one-line input bar appears (or, when you were chatting a moment ago, the whole conversation above it). Send a message: the
latest messages show above the bar and the panel grows as new ones arrive, up to a fixed maximum height (then the list scrolls). A header
(voice on/off, open the full chat, "input bar only", close) appears once there is a conversation. "Input bar only" folds the conversation
away without losing it; a new message (or the little chat button next to the input) brings it back. The island folds back into the pill
after a period of inactivity (see island.py) - the panel itself only reports activity (typing, hovering, scrolling) so that timer can wait.

Design after the supplied reference, improved: timestamps sit under the text instead of overlapping it, a typing indicator shows
what Jarvis is doing right now ("Opening Chrome…"), and rich answers (weather, music, calendar, ...) appear inline as cards.
"""
import html
import datetime as dt
import math

from PyQt5.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from Backend.core import Config
from Frontend.GUI.visuals import cards
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import IconButton

MAX_LIST = 262          # the fixed maximum height of the message list; longer conversations scroll
HEADER_H = 34
INPUT_H = 56


def _mix(a, b, t):
    return theme.mix(QColor(a), QColor(b), t)


class MiniBubble(QWidget):
    """One message. Assistant: soft grey on the left. You: accent blue on the right."""

    def __init__(self, role, text, ts, pal, max_w, card=None, auto_card=True):
        super().__init__()
        self.role, self.pal = role, pal
        user = role == "user"
        self.setMaximumWidth(max_w)
        v = QVBoxLayout(self)
        v.setContentsMargins(14, 9, 14, 7) if not card else v.setContentsMargins(10, 8, 10, 6)
        v.setSpacing(4)
        from Frontend.GUI.markdown import plain, to_html
        self.label = QLabel(to_html(text, pal) if not user else html.escape(text).replace("\n", "<br>"))
        self.label.setTextFormat(Qt.RichText)
        self.label.setOpenExternalLinks(True)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        self.label.setFont(theme.font(11))
        self.label.setStyleSheet(f"color: {'#FFFFFF' if user else pal['text']}; background: transparent;")
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        if text:
            # grow toward the maximum width before wrapping (a QLabel on its own wraps far too early)
            avail = max(60, max_w - 28)
            br = QFontMetrics(self.label.font()).boundingRect(0, 0, avail, 100000, int(Qt.TextWordWrap), plain(text) + ("  " if not user else ""))
            self.label.setFixedWidth(min(avail, br.width() + 8))
            v.addWidget(self.label)
        self.card_widget = None
        if card:
            cw = cards.build(card, pal=pal, auto=auto_card, bare=False)
            if cw is not None:
                self.card_widget = cw
                holder = QFrame()
                holder.setObjectName("mb_card")
                holder.setStyleSheet("QFrame#mb_card{background: transparent;}")
                hl = QVBoxLayout(holder)
                hl.setContentsMargins(0, 2, 0, 0)
                hl.addWidget(cw)
                v.addWidget(holder)
        try:
            stamp = dt.datetime.fromisoformat(ts).strftime("%I:%M %p").lstrip("0") if ts else dt.datetime.now().strftime("%I:%M %p").lstrip("0")
        except ValueError:
            stamp = ""
        t = QLabel(stamp)
        t.setFont(theme.font(8))
        t.setAlignment(Qt.AlignRight)
        t.setStyleSheet(f"color: {'rgba(255,255,255,170)' if user else pal['muted']}; background: transparent;")
        v.addWidget(t)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        user = self.role == "user"
        acc = QColor(self.pal["accent"])
        c = _mix(acc, "#000000", 0.24) if user else QColor(self.pal.get("bubble", "#333336"))
        p.setPen(Qt.NoPen)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(self.rect()), 17, 17)


class TypingDots(QWidget):
    """Three bouncing dots + the live status text."""

    def __init__(self, pal):
        super().__init__()
        self.pal, self._t, self.text = pal, 0.0, ""
        self.setFixedHeight(30)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def showEvent(self, e):
        self._timer.start(40)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _tick(self):
        self._t += 0.12
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 3, 62, 24)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.pal.get("bubble", "#333336")))
        p.drawRoundedRect(r, 12, 12)
        acc = QColor(self.pal["accent"])
        for i in range(3):
            k = 0.5 + 0.5 * math.sin(self._t - i * 0.8)
            c = QColor(acc)
            c.setAlpha(int(90 + 165 * k))
            p.setBrush(c)
            p.drawEllipse(QPointF(18 + i * 13, 15 - 2.5 * k), 3.2, 3.2)
        if self.text:
            p.setPen(QColor(self.pal["muted"]))
            p.setFont(theme.font(9))
            p.drawText(QRectF(72, 0, self.width() - 76, 30), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(self.text, Qt.ElideRight, self.width() - 80))


class _Glyph(QLabel):
    """The round search button on the left of the input row."""

    def __init__(self, pal):
        super().__init__()
        self.setFixedSize(36, 36)
        self.setAlignment(Qt.AlignCenter)
        c = QColor(pal["accent"])
        self.setStyleSheet(f"background: rgba({c.red()},{c.green()},{c.blue()},46); border-radius: 18px;")
        self.setPixmap(icons.pixmap("search", pal["accent"], 20, 2.2))


class ChatPanel(QWidget):
    submitted = pyqtSignal(str)
    micClicked = pyqtSignal()
    openAppClicked = pyqtSignal()
    closeClicked = pyqtSignal()
    voiceToggled = pyqtSignal(bool)          # True = allow speaking
    activity = pyqtSignal()                  # typing / hovering / scrolling: the island restarts its inactivity timer
    sizeChanged = pyqtSignal()               # the wanted height changed (a message arrived ...)
    compactChanged = pyqtSignal(bool)        # the conversation was folded away to the input bar (True) or shown again (False)

    def __init__(self, pal, width, history=None, parent=None, compact=False):
        super().__init__(parent)
        self.pal = pal
        self._compact = bool(compact)
        self._loading = True
        self.setFixedWidth(width)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet("background: transparent;")
        self._inner_w = width - 8
        self._items = []                    # [(role, text, ts, card)]
        self._busy = False
        self._voice = False
        self._voice_muted_all = False
        self._list_h = 0
        self.setMouseTracking(True)

        v = QVBoxLayout(self)
        v.setContentsMargins(4, 2, 4, 2)
        v.setSpacing(4)

        # ---- header (only once there is a conversation)
        self.header = QWidget()
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(6, 0, 0, 0)
        hl.setSpacing(6)
        self.name = QLabel(Config.assistant_name())
        self.name.setFont(theme.font(10, True))
        self.name.setStyleSheet(f"color: {pal['text']}; background: transparent;")
        self.status = QLabel("")
        self.status.setFont(theme.font(9))
        self.status.setStyleSheet(f"color: {pal['muted']}; background: transparent;")
        hl.addWidget(self.name)
        hl.addWidget(self.status, 1)
        self.open_btn = IconButton("maximize-2", "Open the full chat\nContinue this conversation in the Jarvis window.", 15, color=pal["muted"], box=30)
        self.open_btn.clicked.connect(self.openAppClicked.emit)
        self.min_btn = IconButton("chevron-down", "Input bar only\nFold the conversation away and keep just the input bar. It stays in this session.", 17, color=pal["muted"], box=30)
        self.min_btn.clicked.connect(lambda: self.set_compact(True))
        self.close_btn = IconButton("x", "Close\nFold the island back into the pill. Tap the pill any time to reopen.", 16, color=pal["muted"], box=30)
        self.close_btn.clicked.connect(self.closeClicked.emit)
        for b in (self.min_btn, self.open_btn, self.close_btn):
            hl.addWidget(b)
        self.header.setFixedHeight(HEADER_H)
        self.header.hide()
        v.addWidget(self.header)

        # ---- message list
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setStyleSheet("QScrollArea{background:transparent; border:none;}"
                                  "QScrollBar:vertical{background:transparent; width:6px; margin:2px 0;}"
                                  "QScrollBar::handle:vertical{background:rgba(255,255,255,60); border-radius:3px; min-height:24px;}"
                                  "QScrollBar::handle:vertical:hover{background:rgba(255,255,255,110);}"
                                  "QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;} QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:transparent;}")
        self.inner = QWidget()
        self.inner.setAttribute(Qt.WA_TranslucentBackground)
        self.inner.setStyleSheet("background: transparent;")
        self.list = QVBoxLayout(self.inner)
        self.list.setContentsMargins(4, 4, 8, 4)
        self.list.setSpacing(7)
        self.typing = TypingDots(pal)
        self.typing.hide()
        self.list.addWidget(self.typing)
        self.scroll.setWidget(self.inner)
        self.scroll.hide()
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self.activity.emit())
        v.addWidget(self.scroll)

        # ---- input row (as in the reference)
        row = QWidget()
        row.setFixedHeight(INPUT_H)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(8, 4, 6, 4)
        rl.setSpacing(8)
        rl.addWidget(_Glyph(pal))
        self.expand_btn = IconButton("message-square", "Show the conversation\nBring the chat above the input bar back.", 18, color=pal["accent"], box=34)
        self.expand_btn.clicked.connect(lambda: self.set_compact(False))
        self.expand_btn.hide()
        rl.addWidget(self.expand_btn)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText(f"Ask {Config.assistant_name()} anything…")
        self.edit.setStyleSheet(f"QLineEdit{{background:transparent; border:none; color:{pal['text']}; font-size:15px; padding:6px;}}")
        self.edit.returnPressed.connect(self._send)
        self.edit.textChanged.connect(self._text_changed)
        self.edit.installEventFilter(self)
        rl.addWidget(self.edit, 1)
        self.mic = IconButton("mic", "Speak\nTalk instead of typing.", 19, color=pal["muted"], box=34)
        self.mic.clicked.connect(self.micClicked.emit)
        self.voice_btn2 = IconButton("volume-x", "", 19, color=pal["muted"], active=pal["accent"], box=34)
        self.voice_btn2.clicked.connect(self._toggle_voice)
        self.send = IconButton("arrow-up-circle", "Send\nSend your message (Enter).", 25, color=pal["accent"], box=38)
        self.send.clicked.connect(self._send)
        for b in (self.mic, self.voice_btn2, self.send):
            rl.addWidget(b)
        self.row = row
        v.addWidget(row)
        self._text_changed("")
        self.set_voice(False, False)
        for it in (history or []):
            self.add_message(*it, animate=False)
        self._loading = False
        self._relayout()

    # ------------------------------------------------------------------ public
    def has_messages(self):
        return bool(self._items)

    def messages(self):
        return list(self._items)

    def is_compact(self):
        return self._compact

    def set_compact(self, on: bool):
        """Fold the conversation away to the input bar (keeping it), or bring it back."""
        on = bool(on) and bool(self._items)
        if on == self._compact:
            return
        self._compact = on
        if not on:
            self._reveal_list()
        self._relayout()
        self._to_bottom()
        self.compactChanged.emit(on)
        if not on:
            self.edit.setFocus()

    def _uncompact(self):
        """A message arrived / Jarvis is working: the conversation must be visible."""
        if self._compact and not self._loading:
            self._compact = False
            self.compactChanged.emit(False)

    def text_empty(self):
        return not self.edit.text().strip()

    def hovered(self):
        return self.underMouse()

    def focus_input(self):
        self.edit.setFocus()

    def set_busy(self, busy: bool, status: str = ""):
        self._busy = busy
        if busy:
            self._uncompact()
        self.typing.text = status if busy else ""
        self.typing.setVisible(busy)
        self.status.setText(status if busy else "")
        if busy:
            self._reveal_list()
        self._relayout()
        self._to_bottom()

    def set_status(self, text):
        self.typing.text = text
        self.status.setText(text)
        self.typing.update()

    def set_voice(self, allow: bool, muted_everywhere: bool):
        """allow: Jarvis speaks the answers here. muted_everywhere: the global mute is on (title bar)."""
        self._voice, self._voice_muted_all = allow, muted_everywhere
        on = allow and not muted_everywhere
        for b in (self.voice_btn2,):
            b.set_name("volume-2" if on else "volume-x")
            b.setToolTip(("Jarvis speaks the answers\nClick to keep replies silent." if on else
                          ("Jarvis is muted everywhere\nClick to let Jarvis speak again." if muted_everywhere else
                           "Replies are silent\nClick to let Jarvis speak the answers.")))
            b.refresh()
            b._color = self.pal["accent"] if on else self.pal["muted"]
            b.refresh()

    def add_message(self, role, text, ts=None, card=None, animate=True):
        ts = ts or dt.datetime.now().isoformat(timespec="seconds")
        self._items.append((role, text, ts, card))
        self._uncompact()
        row = QWidget()
        row.setStyleSheet("background: transparent;")
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        big = bool(card) and card.get("type") in ("music", "calendar", "system", "weather", "generating", "images")
        max_w = int(self._inner_w * 0.80) - 14 if (not card or big) else self._inner_w - 14
        b = MiniBubble(role, text, ts, self.pal, max_w, None if big else card, auto_card=True)
        if role == "user":
            h.addStretch(1)
            h.addWidget(b)
        else:
            h.addWidget(b)
            h.addStretch(1)
        self.list.insertWidget(self.list.count() - 1, row)            # always above the typing indicator
        if big:                                                       # designed widgets / pictures sit under the text on their own, full width
            cw = cards.build(card, pal=self.pal, auto=True, bare=False)
            if cw is not None:
                crow = QWidget(); crow.setStyleSheet("background: transparent;")
                cl = QHBoxLayout(crow); cl.setContentsMargins(0, 0, 0, 0); cl.addWidget(cw); cl.addStretch(1)
                self.list.insertWidget(self.list.count() - 1, crow)
                if hasattr(cw, "finished"):
                    cw.finished.connect(lambda *_: (self._relayout(), self._to_bottom()))
        self._reveal_list()
        if b.card_widget is not None and hasattr(b.card_widget, "finished"):
            b.card_widget.finished.connect(lambda *_: self._relayout())
        self._relayout()
        QTimer.singleShot(0, self._relayout)
        QTimer.singleShot(30, self._to_bottom)
        self.activity.emit()

    # ------------------------------------------------------------------ internals
    def _reveal_list(self):
        if (self._items or self._busy) and not self._compact:
            self.header.show()
            self.scroll.show()

    def _content_height(self):
        self.inner.setFixedWidth(self._inner_w - 4)
        self.list.activate()
        h = self.list.totalHeightForWidth(self.inner.width()) if hasattr(self.list, "totalHeightForWidth") else self.list.sizeHint().height()
        return max(h, self.list.sizeHint().height())

    def _relayout(self):
        self.expand_btn.setVisible(self._compact and bool(self._items))
        if not (self._items or self._busy) or self._compact:
            self._list_h = 0
            self.scroll.hide()
            self.header.hide()
            self.sizeChanged.emit()
            return
        self._reveal_list()
        ch = self._content_height()
        self.inner.setFixedSize(self._inner_w - 4, ch)
        self._list_h = min(MAX_LIST, ch + 2)
        self.scroll.setFixedHeight(self._list_h)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded if ch > MAX_LIST else Qt.ScrollBarAlwaysOff)
        self.sizeChanged.emit()

    def desired_height(self):
        """Total height the island should give this panel."""
        h = 4 + INPUT_H
        if self._list_h > 0 and not self._compact:
            h += HEADER_H + 4 + self._list_h + 4
        return h

    def _to_bottom(self):
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _text_changed(self, t):
        has = bool(t.strip())
        self.send.setEnabled(has)
        self.send.setStyleSheet("QToolButton{background:transparent; border:none;}" + ("" if has else "QToolButton{opacity:0.4;}"))
        self.send.setCursor(Qt.PointingHandCursor if has else Qt.ArrowCursor)
        self.send._color = self.pal["accent"] if has else self.pal["muted"]
        self.send.refresh()
        self.activity.emit()

    def _send(self):
        t = self.edit.text().strip()
        if not t:
            return
        self.edit.clear()
        self.submitted.emit(t)

    def _toggle_voice(self):
        on = self._voice and not self._voice_muted_all
        self.voiceToggled.emit(not on)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.KeyPress, QEvent.MouseMove):
            self.activity.emit()
        return super().eventFilter(obj, ev)

    def enterEvent(self, e):
        self.activity.emit()
        super().enterEvent(e)

    def wheelEvent(self, e):
        self.activity.emit()
        super().wheelEvent(e)
