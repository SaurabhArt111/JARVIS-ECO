# -*- coding: utf-8 -*-
"""CHAT page: conversation, suggestion chips, text + voice input."""
import random

from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QPainter, QPen
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from Backend.ai import Chatbot
from Backend.core import Config
from Frontend.GUI import icons, theme
from Frontend.GUI.flow import FlowLayout
from Frontend.GUI.visuals.virtualchat import VirtualChatView
from Frontend.GUI.theme import col
from Frontend.GUI.widgets import Card, IconButton, Waveform

# The first chips are the everyday "what do I have" questions; the rest rotate each time you open Jarvis so you discover more.
CORE_SUGGESTIONS = ["What are my reminders?", "What's on my notes?", "Which song is playing?", "Tell me about my PC"]
MORE_SUGGESTIONS = ["What's the weather?", "Set a timer for 10 minutes", "List my windows", "Take a screenshot", "Put Chrome and Edge side by side",
                    "Remind me to drink water at 5 pm", "Make a note: buy milk", "Generate an image of a sunset over the sea", "Pause the music", "Set the volume to 40"]
SUGGESTIONS = CORE_SUGGESTIONS + random.sample(MORE_SUGGESTIONS, 2)


class InputBar(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(62)
        lay = QHBoxLayout(self); lay.setContentsMargins(20, 8, 10, 8); lay.setSpacing(8)
        self.edit = QLineEdit(); self.edit.setPlaceholderText(f"Message {Config.assistant_name()}…")
        self.edit.setStyleSheet("QLineEdit{background:transparent; border:none; font-size:15px; padding:4px;}")
        self.edit.setToolTip("Type a command or question\nPress Enter to send. Try: “move Chrome to display 2”.")
        self.wave = Waveform(18, "accent"); self.wave.setFixedHeight(26); self.wave.hide()
        self.mic = IconButton("mic", "Talk\nStart listening for one command.", 22, box=42); self.mic.setCheckable(False)
        self.send = QPushButton(); self.send.setCursor(Qt.PointingHandCursor); self.send.setFixedSize(42, 42)
        self.send.setToolTip("Send\nSend your message (Enter).")
        self.refresh()
        lay.addWidget(self.edit, 1); lay.addWidget(self.wave); lay.addWidget(self.mic); lay.addWidget(self.send)

    def refresh(self):
        self.send.setIcon(icons.icon("arrow-up", "#FFFFFF", 20, 2.4)); self.send.setIconSize(self.send.size() * 0.5)
        self.send.setStyleSheet(f"QPushButton{{background:{theme.C['accent']}; border:none; border-radius:21px;}} QPushButton:hover{{background:{theme.C['accent2']};}}")
        self.mic.refresh()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        focus = self.edit.hasFocus()
        sh = col("shadow")
        for i in range(5, 0, -1):
            p.setPen(Qt.NoPen); p.setBrush(type(sh)(sh.red(), sh.green(), sh.blue(), 7 if not theme.dark else 14))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(2 - i, 3 - i, i - 2, i), 31 + i, 31 + i)
        p.setBrush(col("panel")); p.setPen(QPen(col("accent") if focus else col("border"), 1.6 if focus else 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(2, 2, -2, -4), 29, 29)


class ChatPage(QWidget):
    sendRequested = pyqtSignal(str)
    micClicked = pyqtSignal()

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 20); root.setSpacing(12)
        head = QHBoxLayout()
        col_ = QVBoxLayout(); col_.setSpacing(2)
        t = QLabel("Chat"); t.setProperty("role", "h1")
        self.sub = QLabel("Type or talk - I understand both. Everything we said is kept here."); self.sub.setProperty("role", "muted")
        col_.addWidget(t); col_.addWidget(self.sub); head.addLayout(col_); head.addStretch()
        self.count = QLabel(""); self.count.setProperty("role", "muted")
        self.search = QLineEdit(); self.search.setPlaceholderText("Search messages…"); self.search.setClearButtonEnabled(True); self.search.setFixedWidth(230)
        self.search.addAction(icons.icon("search", theme.C["muted"], 15), QLineEdit.LeadingPosition)
        self.search.setToolTip("Search the whole conversation\nShows only matching messages; clear it to see everything again.")
        self._search_timer = QTimer(self); self._search_timer.setSingleShot(True); self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(lambda: self.view.set_filter(self.search.text()))
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        head.addWidget(self.count, 0, Qt.AlignVCenter); head.addSpacing(10); head.addWidget(self.search, 0, Qt.AlignVCenter)
        root.addLayout(head)
        panel = Card(); panel.layout().setContentsMargins(6, 6, 6, 6)
        self.view = VirtualChatView(); panel.body.addWidget(self.view)
        self.view.countChanged.connect(self._count_changed)
        root.addWidget(panel, 1)
        self.chips = FlowLayout(spacing=8)                       # wraps onto a second row on narrow windows instead of clipping
        for s in SUGGESTIONS:
            b = QPushButton(s); b.setProperty("kind", "chip"); b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"Run this\nSends “{s}” as a message.")
            b.clicked.connect(lambda _=False, x=s: self.sendRequested.emit(x))
            self.chips.addWidget(b)
        root.addLayout(self.chips)
        self.bar = InputBar()
        self.bar.edit.returnPressed.connect(self._send)
        self.bar.send.clicked.connect(self._send)
        self.bar.mic.clicked.connect(self.micClicked.emit)
        self.bar.edit.installEventFilter(self)
        root.addWidget(self.bar)
        self.view.retryRequested.connect(lambda t: t and self.sendRequested.emit(t))
        self._mic = "standby"
        self._load_history()

    def eventFilter(self, o, e):
        if o is self.bar.edit and e.type() in (e.FocusIn, e.FocusOut):
            self.bar.update()
        return False

    def _send(self):
        t = self.bar.edit.text().strip()
        if t:
            self.bar.edit.clear()
            self.sendRequested.emit(t)

    def _count_changed(self, shown, total):
        if self.search.text().strip():
            self.count.setText(f"{shown:,} of {total:,} messages")
        else:
            self.count.setText(f"{total:,} message{'s' if total != 1 else ''}" if total else "")

    def _load_history(self):
        """Every message ever exchanged (not just the last few) - the list is virtualized, so thousands are instant."""
        hist = Chatbot.all_messages()
        if not hist:
            self.view.add("assistant", f"Hi {Config.username()}, I'm {Config.assistant_name()}. Talk to me, or type below. "
                          "I can open and control apps and windows across your displays, set timers, take screenshots, "
                          "check the weather, search the web and more. I never delete anything.")
            return
        self.view.load(hist)

    # ---- engine hooks
    def on_user(self, text, source):
        self.view.add("user", text)

    def on_result(self, r, auto=True):
        self.view.add("assistant", r.extra.get("display_text", r.text), icon=r.icon, ok=r.ok, card=r.card, kind=r.kind, retryable=(not r.ok and r.kind == "error"),
                      provider=r.extra.get("provider"), fallback=r.extra.get("fallback", False), auto=auto)

    def on_state(self, s):
        if s == "thinking":
            self.view.show_typing("Thinking")
        elif s in ("idle", "error"):
            self.view.hide_typing()
        self.sub.setText({"listening": "Listening…", "thinking": "Thinking…", "speaking": "Speaking…"}.get(s, "Type or talk - I understand both."))

    def on_mic(self, state):
        """Single source of truth: the AudioHub's state."""
        self._mic = state
        self.bar.wave.setVisible(state == "listening")
        self.bar.mic.set_name("mic-off" if state in ("off", "error") else "mic")
        self.bar.mic.setToolTip({"off": "Microphone is off\nClick to turn it on and talk.", "error": "Microphone problem\nClick to retry.",
                                 "listening": "Listening…\nClick to stop."}.get(state, "Talk\nStart listening for one command."))

    def on_level(self, v):
        self.bar.wave.level = max(self.bar.wave.level, v)

    def focus_input(self):
        self.bar.edit.setFocus()

    def refresh_theme(self):
        self.bar.refresh()
