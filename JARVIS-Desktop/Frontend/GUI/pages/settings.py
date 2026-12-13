# -*- coding: utf-8 -*-
"""SETTINGS: searchable sections, rows with descriptions, live theme preview, unsaved-changes bar,
AI brain (where AI runs, Jarvis AI, Groq, other clouds, optional Ollama) with live health counters, mic & voice tests, browser preferences."""
import os
import subprocess
import sys
import threading
import webbrowser

import psutil
from PyQt5.QtCore import QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (QAbstractButton, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QProgressBar,
                             QMessageBox, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from Backend.voice import Audio, TextToSpeech
from Backend.integrations import Browsers
from Backend.core import Config, Health
from Backend.system import DeviceInfo
from Backend.ai import LLM
from Backend.core.Config import CONTENT_DIR, DATA_DIR, LOG_DIR, PICTURES_DIR, log
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import Card, IconButton, Pill, Spinner, Switch

VOICES = ["en-GB-RyanNeural", "en-GB-SoniaNeural", "en-US-GuyNeural", "en-US-JennyNeural", "en-US-AriaNeural", "en-IN-PrabhatNeural",
          "en-IN-NeerjaNeural", "en-AU-WilliamNeural", "en-CA-LiamNeural"]
SECTIONS = [("general", "General", "user"), ("ai", "AI", "cpu"), ("voice", "Voice & mic", "mic"), ("audio", "Audio ducking", "volume-2"),
            ("images", "Images", "image"), ("island", "Island & browser", "maximize"), ("look", "Appearance", "sun"), ("brain", "Memory", "database"),
            ("link", "Phone & server", "smartphone"), ("reliability", "Crash reports", "activity"), ("safety", "Security & data", "shield")]
# v5.8: each section is its own page (no more one endless scroll), with a heading that says what is on it
SECTION_INFO = {
    "general": ("General", "Your name, wake words and shortcuts, startup and the greeting."),
    "ai": ("AI", "Where the AI runs, which services it may use, and a full check of all of them."),
    "voice": ("Voice & microphone", "The microphone, the wake word, speech recognition and the voice Jarvis answers with."),
    "audio": ("Audio ducking", "Other sound fades down while Jarvis talks and comes back afterwards."),
    "images": ("Images", "Picture generation: service, quality, size and keys."),
    "island": ("Island & browser", "The Dynamic Island at the top of the screen, its modules and live activities, and how websites open."),
    "look": ("Appearance", "Theme, accent colour and text size - previewed instantly."),
    "brain": ("Memory", "What Jarvis remembers about you, and where those notes live."),
    "link": ("Phone & server", "JARVIS on your phone, and the JARVIS Server that connects them away from home and receives crash reports."),
    "reliability": ("Crash reports", "Automatic restarts, crash reports and what was last sent to your server."),
    "safety": ("Security & data", "What Jarvis may never do, your PINs, the Barndoor protocol and your data folders."),
}
SECTION_ALIAS = {"browser": "island"}
CLOUD_KEYS = (("GeminiAPIKey", "GeminiModel", "Google Gemini", "Free key at aistudio.google.com (Get API key). Model empty = the newest Flash model."),
              ("CohereAPIKey", "CohereModel", "Cohere", "dashboard.cohere.com › API keys. Model empty = the best Command model your key can use."),
              ("OpenRouterAPIKey", "OpenRouterModel", "OpenRouter", "openrouter.ai/keys - one key for hundreds of models. Model empty = openrouter/auto."),
              ("MistralAPIKey", "MistralModel", "Mistral", "console.mistral.ai. Model empty = mistral-small-latest."),
              ("DeepSeekAPIKey", "DeepSeekModel", "DeepSeek", "platform.deepseek.com. Model empty = deepseek-chat."),
              ("CerebrasAPIKey", "CerebrasModel", "Cerebras", "cloud.cerebras.ai - very fast. Model empty = the best one listed."),
              ("TogetherAPIKey", "TogetherModel", "Together AI", "api.together.xyz. Model empty = Llama 3.3 70B Turbo."))


class Segmented(QWidget):
    changed = pyqtSignal(str)

    def __init__(self, options, current=None):
        super().__init__()
        self.options = options
        self.cur = current if current in options else options[0]
        lay = QHBoxLayout(self); lay.setContentsMargins(3, 3, 3, 3); lay.setSpacing(2)
        self.btns = {}
        for o in options:
            b = QPushButton(o if o[:1].isupper() else o.capitalize()); b.setCheckable(True); b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, v=o: self.set(v, True))
            lay.addWidget(b); self.btns[o] = b
        self.set(self.cur, False)

    def set(self, v, emit=False):
        if v not in self.options:
            return
        self.cur = v
        for o, b in self.btns.items():
            b.setChecked(o == v)
            on = o == v
            b.setStyleSheet(f"QPushButton{{border:none; border-radius:9px; padding:6px 14px; font-weight:{600 if on else 400};"
                            f"background:{theme.C['panel'] if on else 'transparent'}; color:{theme.C['accent'] if on else theme.C['muted']};}}"
                            f"QPushButton:hover{{color:{theme.C['text']};}}")
        if emit:
            self.changed.emit(v)

    def value(self):
        return self.cur

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(theme.C["bg2"])); p.setPen(QPen(QColor(theme.C["border"]), 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


class Swatches(QWidget):
    changed = pyqtSignal(str)

    def __init__(self, current):
        super().__init__()
        self.cur = current
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(8)
        self.btns = {}
        for name, (d, l, _) in theme.ACCENTS.items():
            b = QPushButton(); b.setFixedSize(30, 30); b.setCursor(Qt.PointingHandCursor); b.setToolTip(f"{name}\nUse {name.lower()} as the accent colour.")
            b.clicked.connect(lambda _=False, n=name: self.set(n, True)); lay.addWidget(b); self.btns[name] = b
        self.set(current, False)

    def set(self, name, emit=False):
        if name not in self.btns:
            return
        self.cur = name
        for n, b in self.btns.items():
            c = theme.ACCENTS[n][0 if theme.dark else 1]
            ring = f"3px solid {theme.C['text']}" if n == name else f"2px solid {theme.C['border']}"
            b.setStyleSheet(f"QPushButton{{background:{c}; border:{ring}; border-radius:15px;}}")
        if emit:
            self.changed.emit(name)

    def value(self):
        return self.cur


class Row(QWidget):
    def __init__(self, title, desc, control, key="", tile=None):
        super().__init__()
        self.search = f"{title} {desc} {key}".lower()
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 10, 0, 10); lay.setSpacing(24)
        if tile:
            from Frontend.GUI.widgets import IconTile
            lay.setSpacing(14)
            lay.addWidget(IconTile(tile[0], tile[1], 30), 0, Qt.AlignVCenter)
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel(title); t.setFont(theme.font(10.5, True))
        if desc and not Config.flag("ShowDescriptions", False):
            # v5.9.5: the explanation is a tooltip (hover the row, its control or the ⓘ) instead of a paragraph under every setting
            head = QHBoxLayout(); head.setSpacing(6)
            head.addWidget(t)
            info = QLabel("ⓘ"); info.setProperty("role", "muted"); info.setFont(theme.font(10)); info.setToolTip(desc); info.setCursor(Qt.WhatsThisCursor)
            head.addWidget(info); head.addStretch(1)
            col.addLayout(head)
            for w in (self, t, control):
                if not w.toolTip():
                    w.setToolTip(desc)
        else:
            col.addWidget(t)
            if desc:
                d = QLabel(desc); d.setWordWrap(True); d.setProperty("role", "muted"); d.setFont(theme.font(9.5)); col.addWidget(d)
        lay.addLayout(col, 1)
        lay.addWidget(control, 0, Qt.AlignVCenter | Qt.AlignRight)


class SettingsPage(QWidget):
    saved = pyqtSignal()
    themePreview = pyqtSignal(str, str, str)
    goDevice = pyqtSignal()
    goCustomize = pyqtSignal()
    goLocalAI = pyqtSignal()
    toast = pyqtSignal(str, str, str)
    # worker -> UI
    diagDone = pyqtSignal(list)
    ollamaInfo = pyqtSignal(dict)
    devicesLoaded = pyqtSignal(list)
    modelsLoaded = pyqtSignal(str, list)
    busy = pyqtSignal(str, bool)          # worker -> UI: show / hide a loader  (keys: groq, diag, ollama)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.f = {}            # key -> (widget, kind)
        self.rows = []         # (Row, Card)
        self.cards = {}
        self.provider_ui = {}
        self._dirty = False
        self._loading = True
        root = QHBoxLayout(self); root.setContentsMargins(26, 22, 26, 22); root.setSpacing(22)

        # ---------------- left: search + section list
        left = QVBoxLayout(); left.setSpacing(8)
        t = QLabel("Settings"); t.setProperty("role", "h1"); left.addWidget(t)
        self.search = QLineEdit(); self.search.setPlaceholderText("Search settings…"); self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Search\nType a word like “microphone”, “theme” or “API key”.")
        self.search.textChanged.connect(self._filter)
        left.addWidget(self.search)
        self.navs = {}
        for key, label, ic in SECTIONS:
            b = QPushButton("  " + label.replace("&", "&&")); b.setCursor(Qt.PointingHandCursor); b.setIcon(icons.icon(ic, theme.C["muted"], 18)); b.setIconSize(QSize(18, 18))
            b.clicked.connect(lambda _=False, k=key: self._goto(k)); left.addWidget(b); self.navs[key] = (b, ic)
        left.addStretch(1)
        lw = QWidget(); lw.setLayout(left); lw.setFixedWidth(236)
        root.addWidget(lw)

        # ---------------- right: sections
        right = QVBoxLayout(); right.setSpacing(10)
        self.page_title = QLabel(""); self.page_title.setFont(theme.font(15, True))
        self.page_sub = QLabel(""); self.page_sub.setProperty("role", "muted"); self.page_sub.setWordWrap(True); self.page_sub.setFont(theme.font(9.5))
        right.addWidget(self.page_title); right.addWidget(self.page_sub); right.addSpacing(4)
        self._page = "general"
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget(); self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.body = QVBoxLayout(self.host); self.body.setContentsMargins(0, 0, 10, 20); self.body.setSpacing(18)
        self.scroll.setWidget(self.host)
        right.addWidget(self.scroll, 1)
        self.dirty_bar = QFrame(); self.dirty_bar.setFixedHeight(58); self.dirty_bar.hide()
        db = QHBoxLayout(self.dirty_bar); db.setContentsMargins(20, 8, 12, 8)
        dl = QLabel("You have unsaved changes"); dl.setFont(theme.font(10.5, True)); db.addWidget(dl); db.addStretch()
        rv = QPushButton("Revert"); rv.setProperty("kind", "ghost"); rv.setCursor(Qt.PointingHandCursor); rv.clicked.connect(self.revert)
        rv.setToolTip("Revert\nThrow away your changes and go back to what is saved.")
        sv = QPushButton("Save changes"); sv.setProperty("kind", "primary"); sv.setCursor(Qt.PointingHandCursor); sv.clicked.connect(self.save)
        sv.setToolTip("Save changes\nWrite your settings and apply them straight away.")
        db.addWidget(rv); db.addWidget(sv)
        right.addWidget(self.dirty_bar)
        rw = QWidget(); rw.setLayout(right); root.addWidget(rw, 1)

        self._build()
        self._goto("general")
        self._loading = False
        self.diagDone.connect(self._show_diag)
        self.ollamaInfo.connect(self._show_ollama)
        self.devicesLoaded.connect(self._fill_devices)
        self.modelsLoaded.connect(self._fill_models)
        self.busy.connect(self._set_busy)
        engine.aiHealth.connect(self.update_health)
        engine.micStateChanged.connect(self._mic_state)
        engine.levelChanged.connect(lambda v: self.meter.setValue(int(min(1, v) * 100)))
        engine.userSaid.connect(lambda t, s: self.heard.setText(f"Heard: “{t}”") if s in ("voice", "wake") and self._testing else None)
        self._testing = False
        self.update_health(Health.snapshot())
        QTimer(self).singleShot(400, self._async_loads)

    # ------------------------------------------------------------ builders
    def _send_log(self):
        """v5.9.1: Diagnostics > send the log (and the warnings / errors in it) to the server, through the same Report dialog."""
        from Frontend.GUI.report_dialog import ReportDialog
        errs = []
        try:
            from Backend.core.Crash import tail
            errs = [ln for ln in tail(LOG_DIR / "jarvis.log", 400).splitlines() if "[ERROR]" in ln or "[WARNING]" in ln][-15:]
        except Exception:
            pass
        hint = "Log from Settings > Diagnostics." + (("\n\nRecent warnings and errors:\n" + "\n".join(errs)) if errs else "")
        ReportDialog(self, hint).exec_()
        self._refresh_server_status() if hasattr(self, "_refresh_server_status") else None

    def _report_problem(self):
        """v5.9: a dialog that sends the report to the server at once and shows whether it arrived (Frontend/GUI/report_dialog.py)."""
        from Frontend.GUI.report_dialog import ReportDialog
        ReportDialog(self).exec_()
        QTimer.singleShot(500, self._refresh_server_status)

    def _card(self, key, title, icon):
        c = Card(title, icon); c.body.setSpacing(0)
        first = key.split("_")[0]
        c._section = SECTION_ALIAS.get(first, first)
        self.cards[key] = c
        self.body.addWidget(c)
        return c

    def _add(self, card, row=None, divider=True):
        if divider and card.body.count():
            d = QFrame(); d.setFixedHeight(1); d.setStyleSheet(f"background:{theme.C['border']};"); card.body.addWidget(d)
        card.body.addWidget(row); self.rows.append((row, card))

    def _text(self, key, title, desc, secret=False, ph="", width=260):
        e = QLineEdit(Config.get(key)); e.setPlaceholderText(ph); e.setFixedWidth(width)
        e.setToolTip(f"{title}\n{desc}")
        if secret:
            e.setEchoMode(QLineEdit.Password)
            holder = QWidget(); hl = QHBoxLayout(holder); hl.setContentsMargins(0, 0, 0, 0); hl.setSpacing(4)
            eye = IconButton("eye", "Show / hide\nReveal the key while you paste it.", 16, box=32); eye.setCheckable(True)
            eye.toggled.connect(lambda on: e.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
            hl.addWidget(e); hl.addWidget(eye); ctl = holder
        else:
            ctl = e
        e.textChanged.connect(self._touch)
        self.f[key] = (e, "text")
        return Row(title, desc, ctl, key)

    def _combo(self, key, title, desc, options, editable=False, width=260):
        c = QComboBox(); c.setEditable(editable); c.addItems(options); c.setFixedWidth(width)
        cur = Config.get(key)
        if cur and c.findText(cur) < 0:
            c.addItem(cur)
        c.setCurrentText(cur or options[0]); c.setToolTip(f"{title}\n{desc}")
        c.currentTextChanged.connect(self._touch)
        self.f[key] = (c, "combo")
        return Row(title, desc, c, key)

    def _seg(self, key, title, desc, options, live=False):
        s = Segmented(options, Config.get(key) or options[0]); s.setToolTip(f"{title}\n{desc}")
        s.changed.connect(self._touch)
        if live:
            s.changed.connect(lambda _: self._preview())
        self.f[key] = (s, "seg")
        return Row(title, desc, s, key)

    def _switch(self, key, title, desc, default):
        sw = Switch(Config.flag(key, default)); sw.setToolTip(f"{title}\n{desc}")
        sw.toggled.connect(self._touch)
        self.f[key] = (sw, "switch")
        return Row(title, desc, sw, key)

    def _build(self):
        # ---------------- General
        c = self._card("general", "Profile", "user")
        self._add(c, self._text("Username", "Your name", "How Jarvis addresses you."), divider=False)
        self._add(c, self._text("Assistantname", "Assistant name", "Shown in chat and the island."))
        self._add(c, self._text("WeatherCity", "Default weather city", "Used when you just say “what's the weather”. Leave empty to auto-detect.", ph="Auto-detect"))
        c = self._card("general_keys", "Wake words & shortcuts", "zap")
        self._add(c, self._text("WakeWords", "Wake words", "Say any of these to wake me. Comma-separated, e.g. jarvis,null.", ph="jarvis,null"), divider=False)
        self._add(c, self._text("Hotkey", "Talk hotkey", "A global shortcut that starts listening from anywhere.", ph="ctrl+shift+space", width=180))
        self._add(c, self._text("HotkeyType", "Type hotkey", "Opens the Dynamic Island text box.", ph="ctrl+alt+k", width=180))
        c = self._card("general_start", "Startup & power", "power")
        self._add(c, self._switch("StartWithWindows", "Start with Windows", "Jarvis launches by itself when you log in, quietly in the tray (no window, no greeting out loud), so the wake word works right away.", True), divider=False)
        self._add(c, self._switch("EcoMode", "Save power and RAM", "While no Jarvis window is open and nothing is happening, Jarvis runs on the efficient cores and gives unused memory back to Windows. It is at full speed the moment you talk or open a window.", True))
        self._add(c, self._switch("StartMinimized", "Start in the tray", "Launch quietly without opening this window.", False))
        c = self._card("general_greet", "Greeting", "sun")
        self._add(c, self._switch("GreetOnStart", "Greet me when Jarvis starts", "A hello that matches the time of day - “Good morning, sir”, or “You're up late” after midnight - plus a note of today's reminders.", True), divider=False)
        self._add(c, self._switch("SpeakGreeting", "Speak the greeting", "Say the greeting out loud.", True))
        self._add(c, self._switch("GreetAtLogin", "Also when Jarvis starts with Windows", "Greet out loud at login too (it waits a few seconds for the network so the natural voice is used).", True))

        # ---------------- AI
        c = self._card("ai", "AI brain", "cpu")
        self._add(c, divider=False, row=self._seg("AIMode", "Where AI runs",
                               "Auto = commands are understood on this PC (fast, private); conversation goes to the cloud when you're online and have a key, "
                               "and stays on this PC when you're not. Local = nothing leaves this computer. Cloud = always the cloud.",
                               ["auto", "local", "cloud"]))
        self._add(c, self._seg("BrainMode", "How Jarvis thinks",
                               "Fast = everyday commands (reminders, volume, apps, timers, media) run instantly with no AI, and everything else is first sorted by one "
                               "quick call to the fastest AI you have a key for (Cohere first, like the original Jarvis), then done. Agent = every request goes "
                               "through the full step-by-step agent (slower, better for long multi-step jobs).",
                               ["fast", "agent"]))
        bi_card = self._card("ai_builtin", "Jarvis AI (on this PC)", "zap")
        row = QHBoxLayout()
        txt = QLabel("Jarvis' own AI. A small, quick model understands every command - it is downloaded by itself on the first start. "
                     "Add a bigger one for better conversations on the Local AI page."); txt.setProperty("role", "muted"); txt.setWordWrap(True)
        go = QPushButton("Open Local AI"); go.setProperty("kind", "primary"); go.setCursor(Qt.PointingHandCursor); go.clicked.connect(self.goLocalAI.emit)
        go.setToolTip("Local AI\nModels, engine, speech recognition and other downloads.")
        row.addWidget(txt, 1); row.addWidget(go)
        w0 = QWidget(); w0.setLayout(row); bi_card.body.addWidget(w0)

        for name, label, helptxt in (("groq", "Groq (cloud, optional)", "Very fast and free. Get a key at console.groq.com."),):
            pc = self._card("ai_" + name, label, None)
            top = QHBoxLayout()
            pill = Pill("Checking…", "muted"); cnt = QLabel(""); cnt.setProperty("role", "muted"); cnt.setFont(theme.font(9))
            test = QPushButton("Test"); test.setProperty("kind", "ghost"); test.setCursor(Qt.PointingHandCursor)
            test.setToolTip("Test Groq\nChecks the key, lists the models you can use and sends a tiny test message.")
            test.clicked.connect(lambda _=False, n=name: self._test(n))
            spin = Spinner(16)
            top.addWidget(pill); top.addWidget(spin); top.addWidget(cnt); top.addStretch(); top.addWidget(test)
            pc.header.insertLayout(2, top)
            self.provider_ui[name] = {"pill": pill, "count": cnt, "test": test, "result": None, "spin": spin}
            self._add(pc, self._text("GroqAPIKey", "API key", helptxt, secret=True), divider=False)
            mrow = self._combo("ModelName", "Model", "Leave empty to use the best model your key can use. Press refresh to load the list.", [Config.get("ModelName") or ""], True)
            rf = IconButton("refresh-cw", "Load models\nAsk Groq which models your key can actually use.", 16, box=32); rf.clicked.connect(lambda: self._load_models("groq"))
            mrow.layout().insertWidget(2, rf)
            self._add(pc, mrow)
            res = QLabel(""); res.setWordWrap(True); res.setFont(theme.font(9.5)); res.hide()
            pc.body.addWidget(res); self.provider_ui[name]["result"] = res

        oc = self._card("ai_other", "Other cloud AI (optional)", None)
        self._add(oc, self._text("OpenAIAPIKey", "OpenAI-compatible key", "OpenAI, OpenRouter, Gemini (OpenAI endpoint), Together ... any OpenAI-compatible service.", True), divider=False)
        self._add(oc, self._text("OpenAIBaseURL", "Base URL", "The service's address, e.g. https://api.openai.com/v1 or https://openrouter.ai/api/v1"))
        self._add(oc, self._text("OpenAIModel", "Model", "Model name for that service."))
        self._add(oc, self._text("SerpAPIKey", "SerpAPI key", "Optional better web search. DuckDuckGo is used without it.", True))

        mc = self._card("ai_more", "More cloud AI (optional)", None)
        self._add(mc, self._combo("PreferredCloud", "Preferred cloud", "Which cloud answers first when several have keys. Auto = Groq, Gemini, Cohere, "
                                  "OpenRouter, Mistral, DeepSeek, Cerebras, Together, then the OpenAI-compatible slot. If one fails, the next one answers.",
                                  ["auto", "groq", "gemini", "cohere", "openrouter", "mistral", "deepseek", "cerebras", "together", "openai"]), divider=False)
        for key, model_key, label, helptxt in CLOUD_KEYS:
            self._add(mc, self._text(key, f"{label} key", helptxt, True))
            self._add(mc, self._text(model_key, f"{label} model", "Optional. Leave empty for the automatic choice."))

        lc = self._card("ai_local", "Ollama (optional)", None)
        top = QHBoxLayout(); self.ollama_pill = Pill("Checking…", "muted"); self.ollama_spin = Spinner(16)
        top.addWidget(self.ollama_pill); top.addWidget(self.ollama_spin); top.addStretch()
        lc.header.insertLayout(2, top)
        self._add(lc, self._switch("UseOllama", "Use Ollama when it's running",
                                   "Not needed - Jarvis has its own AI. If you already use Ollama, Jarvis can use its models as a local backup. Nothing to set up.", True), divider=False)
        self._add(lc, self._combo("OllamaModel", "Ollama model", "Leave empty to use the first installed model.", [Config.get("OllamaModel") or ""], True))

        dc = self._card("ai_diag", "Diagnostics", "activity")
        dr = QHBoxLayout(); b = QPushButton("Run full check"); b.setProperty("kind", "primary"); b.setCursor(Qt.PointingHandCursor)
        b.setToolTip("Run full check\nTests every AI, shows which models work and the exact reason for any failure.")
        b.clicked.connect(lambda: self._test(None))
        rst = QPushButton("Reset error counters"); rst.setProperty("kind", "ghost"); rst.setCursor(Qt.PointingHandCursor)
        rst.setToolTip("Reset cooldowns\nForget temporary failures so every AI is tried again right away.")
        rst.clicked.connect(lambda: (Health.reset_cooldown(), [p.reset() for p in LLM.PROVIDERS.values()], self.update_health(Health.snapshot())))
        self.diag_spin = Spinner(18)
        dr.addWidget(b); dr.addWidget(rst); dr.addWidget(self.diag_spin); dr.addStretch(); w = QWidget(); w.setLayout(dr); dc.body.addWidget(w)
        self.diag_lbl = QLabel("Jarvis switches between AIs by itself: an AI that keeps failing is paused for a few minutes and the next one takes over.")
        self.diag_lbl.setProperty("role", "muted"); self.diag_lbl.setWordWrap(True); self.diag_lbl.setFont(theme.font(9.5)); dc.body.addWidget(self.diag_lbl)

        # ---------------- Voice & microphone
        c = self._card("voice", "Microphone", "mic")
        mic = Switch(self.engine.hub.enabled); mic.setToolTip("Microphone\nThe master switch. Off = the microphone is fully released and I hear nothing.")
        mic.toggled.connect(lambda on: self.engine.set_mic(on))
        self.mic_switch = mic
        self._add(c, Row("Microphone", "Master switch. When off the microphone is released completely - nothing is listened to.", mic, "microphone mic on off"), divider=False)
        self.dev_combo = QComboBox(); self.dev_combo.setFixedWidth(260); self.dev_combo.addItem("System default"); self.dev_combo.currentTextChanged.connect(self._touch)
        self.dev_combo.setToolTip("Input device\nWhich microphone to use.")
        self.f["MicDevice"] = (self.dev_combo, "device")
        self._add(c, Row("Input device", "Pick a specific microphone, or use the system default.", self.dev_combo, "microphone device"))
        tw = QWidget(); tl = QVBoxLayout(tw); tl.setContentsMargins(0, 0, 0, 0); tl.setSpacing(4)
        trow = QHBoxLayout(); self.meter = QProgressBar(); self.meter.setFixedSize(150, 8); self.meter.setRange(0, 100)
        tb = QPushButton("Test microphone"); tb.setProperty("kind", "ghost"); tb.setCursor(Qt.PointingHandCursor); tb.clicked.connect(self._test_mic)
        tb.setToolTip("Test microphone\nSay something - the bar moves and I show what I heard.")
        trow.addWidget(self.meter); trow.addWidget(tb); tl.addLayout(trow)
        self.heard = QLabel(""); self.heard.setProperty("role", "muted"); self.heard.setFont(theme.font(9)); self.heard.setMaximumWidth(300); self.heard.setWordWrap(True); tl.addWidget(self.heard)
        self.mic_status = QLabel(""); self.mic_status.setProperty("role", "muted"); self.mic_status.setFont(theme.font(9)); tl.addWidget(self.mic_status)
        self._add(c, Row("Check it works", "Press the button and speak. The bar shows your voice level.", tw, "test microphone level"))
        c = self._card("voice_wake", "Wake word", "radio")
        self._add(c, divider=False, row=self._seg("WakeEngine", "Wake word method",
                               "Like Siri, a tiny always-on engine listens only for “Hey Jarvis” and wakes the speech recognizer after it hears it - so there are no speech-to-text "
                               "calls and almost no CPU while idle. Auto = Jarvis' own offline wake word (downloaded by itself on first start), else Porcupine if you have a key, "
                               "else OpenWakeWord, else Speech (sends short clips to Google). Off = hotkey / button only.",
                               ["auto", "jarvis", "openwakeword", "porcupine", "speech", "off"]))
        self._add(c, self._seg("WakeSensitivity", "Wake word sensitivity", "High wakes more easily (and sometimes by mistake); low needs a clearer “Hey Jarvis”.", ["low", "medium", "high"]))
        self._add(c, self._text("PORCUPINE_ACCESS_KEY", "Porcupine access key", "Optional, from console.picovoice.ai. Enables the offline wake word.", True))
        c = self._card("voice_stt", "Speech recognition", "type")
        self._add(c, divider=False, row=self._text("InputLanguage", "Speech language", "en, hi, gu …  English is recommended for commands.", width=120))
        self._add(c, self._seg("STTEngine", "Speech recognition", "Auto / Fast = Jarvis' own offline recognizer (about 0.15 s per command, nothing leaves the PC; English). "
                               "Google needs internet. Whisper is the larger offline option. Jarvis downloads what it needs when you switch.", ["auto", "fast", "google", "whisper"]))
        self._add(c, self._seg("FastSTTModel", "Offline recognizer size", "Tiny is instant; Base is more accurate with accents, names and noise (bigger download).", ["tiny", "base"]))
        c = self._card("voice_tts", "Jarvis' voice", "volume-2")
        self._add(c, divider=False, row=self._seg("TTSEngine", "Speech engine", "Auto = Jarvis' offline voice (instant, works without internet) once downloaded, else the online neural voice below. "
                               "Edge = always the online voice. Windows = the built-in voice.", ["auto", "piper", "edge", "windows"]))
        self._add(c, self._seg("JarvisVoice", "Offline voice", "Alan (British, the classic Jarvis), Northern English, or Ryan (American).", ["alan", "northern", "ryan"]))
        vc = QWidget(); vl = QHBoxLayout(vc); vl.setContentsMargins(0, 0, 0, 0)
        vcombo = QComboBox(); vcombo.setEditable(True); vcombo.addItems(VOICES); vcombo.setFixedWidth(210)
        cur = Config.get("AssistantVoice"); (vcombo.findText(cur) < 0 and cur) and vcombo.addItem(cur); vcombo.setCurrentText(cur or VOICES[0])
        vcombo.currentTextChanged.connect(self._touch); self.f["AssistantVoice"] = (vcombo, "combo")
        tv = QPushButton("Test"); tv.setProperty("kind", "ghost"); tv.setCursor(Qt.PointingHandCursor); tv.clicked.connect(self._test_voice)
        tv.setToolTip("Test voice\nHear how this voice sounds.")
        vl.addWidget(vcombo); vl.addWidget(tv)
        self._add(c, Row("Voice", "The voice I answer with.", vc, "voice speech tts"))
        c = self._card("voice_talk", "Conversation", "message-circle")
        self._add(c, divider=False, row=self._switch("SpeakReminders", "Speak reminders and timers", "When a reminder or timer goes off, say it out loud (for example “Reminder: call mom”).", True))
        self._add(c, self._switch("SpeakReplies", "Speak replies to typed messages", "Voice requests are always answered out loud. Turn this on to hear typed ones too.", False))
        self._add(c, self._switch("BargeIn", "Let me interrupt Jarvis", "Just start talking while Jarvis speaks: it stops and listens, like a person. Works best with headphones "
                                  "(with loud speakers you may need to speak up, or say “Jarvis”).", True))
        self._add(c, self._switch("FollowUp", "Keep listening after an answer", "After a spoken answer the microphone stays open a few seconds, so you can carry on talking without "
                                  "saying the wake word again.", True))

        # ---------------- Audio & ducking
        c = self._card("audio", "Audio ducking", "volume-2")
        self._add(c, self._switch("DuckEnabled", "Lower other sound while Jarvis speaks",
                                  "Music, videos, calls and games fade down so Jarvis is easy to hear, then smoothly return to exactly where they were. Jarvis's own voice is never lowered.", True), divider=False)
        self._add(c, self._combo("DuckLevel", "Other sound drops to", "Percent of its normal volume that other apps keep while Jarvis talks. Lower = quieter background.",
                                 ["0", "10", "20", "30", "40", "50", "60"], width=100))
        self._add(c, self._combo("DuckFadeMs", "Fade time (ms)", "How long the fade down and back up takes. Longer feels gentler.", ["150", "250", "350", "500", "800", "1200"], width=100))
        self._add(c, self._switch("DuckWhileListening", "Also lower it while I'm listening", "Helps the microphone hear you over loud music. Off by default.", False))
        tr = QHBoxLayout()
        tb = QPushButton("Test ducking"); tb.setProperty("kind", "ghost"); tb.setCursor(Qt.PointingHandCursor)
        tb.setToolTip("Test ducking\nPlay some music, then press this: Jarvis speaks and the music dips and returns.")
        tb.clicked.connect(self._test_duck)
        tr.addWidget(tb); tr.addStretch()
        tw2 = QWidget(); tw2.setLayout(tr)
        self._add(c, Row("Try it", "Play a song or video first. If you quit Jarvis mid-sentence, your volumes are restored at the next start.", tw2, "duck test audio"))

        # ---------------- Images
        c = self._card("images", "Image generation", "image")
        self._add(c, self._seg("ImageProvider", "Service", "Auto tries Hugging Face first (best quality, needs a key) and falls back to the free Pollinations service.", ["auto", "huggingface", "pollinations"]), divider=False)
        self._add(c, self._seg("ImageQuality", "Quality", "Best starts with Qwen-Image 2512, then FLUX.1-dev, Z-Image-Turbo and FLUX.1-schnell. Fast starts with FLUX.1-schnell.", ["best", "fast"]))
        self._add(c, self._text("ImageModel", "Use one specific model", "Optional Hugging Face model id, e.g. black-forest-labs/FLUX.1-dev. Empty = the automatic ladder above.", ph="Automatic", width=260))
        self._add(c, self._combo("ImageCount", "Variations per request", "How many pictures each request makes (they are generated one after another).", ["1", "2", "3", "4"], width=100))
        self._add(c, self._combo("ImageSize", "Picture size (px)", "Length of the longest side. Bigger = more detail, slower.", ["768", "1024", "1280", "1536"], width=100))
        self._add(c, self._switch("ImageAnimation", "Show the dot-matrix animation", "The animation on the island and in chat while a picture is being made, and the dissolve into the finished image.", True))
        self._add(c, self._switch("ImageAutoOpen", "Also open finished pictures in my viewer", "They always appear in the chat and on the island. This additionally opens the file.", False))
        self._add(c, self._text("HuggingFaceAPIKey", "Hugging Face key", "Free at huggingface.co/settings/tokens (enable “Inference Providers”). Without it Jarvis uses Pollinations.", True))
        self._add(c, self._text("PollinationsAPIKey", "Pollinations key (optional)", "Raises the free service's limits. Get one at enter.pollinations.ai.", True))
        ir = QHBoxLayout()
        ib = QPushButton("Open pictures folder"); ib.setProperty("kind", "ghost"); ib.setCursor(Qt.PointingHandCursor)
        ib.setToolTip("Open pictures folder\nEvery generated picture is saved here and never overwritten.")
        ib.clicked.connect(lambda: PICTURES_DIR.mkdir(parents=True, exist_ok=True) or self._open(PICTURES_DIR))
        ir.addWidget(ib); ir.addStretch()
        iw = QWidget(); iw.setLayout(ir); c.body.addSpacing(8); c.body.addWidget(iw)

        # ---------------- Island & browser
        c = self._card("island", "Dynamic Island", "maximize")
        self._add(c, self._switch("IslandEnabled", "Enable the Dynamic Island", "The pill at the top of your screen that listens, thinks and shows answers.", True))
        self._add(c, self._switch("IslandMini", "Always show the mini island", "A small pill that stays at the top of your screen. Click it to type, double-click it to open Jarvis.", True))
        self._add(c, self._combo("IslandDisplay", "Show on display", "cursor = whichever screen your mouse is on.", ["cursor", "primary", "1", "2", "3", "4"], width=160))
        cb = QPushButton("Design the island…"); cb.setProperty("kind", "ghost"); cb.setCursor(Qt.PointingHandCursor)
        cb.setToolTip("Design the island\nShape (pill or notch), idle display, listening look, sizes and the chat fold-back time live on the Customize page.")
        cb.clicked.connect(self.goCustomize.emit)
        cw2 = QWidget(); cl2 = QHBoxLayout(cw2); cl2.setContentsMargins(0, 0, 0, 0); cl2.addWidget(cb)
        self._add(c, Row("Look & behaviour", "Pill or notch, beat wave, orb-only listening, sizes, chat fold-back time and widgets.", cw2, "island shape notch pill wave orb size chat collapse"))
        bc = self._card("browser", "Browser tasks", "globe")
        self._add(bc, self._seg("BrowserMode", "When a task opens a website", "Countdown = the island shows it and opens in 3 s. Ask = wait for you. Direct = open immediately.",
                                ["countdown", "ask", "direct"]), divider=False)
        pb = QWidget(); pl = QHBoxLayout(pb); pl.setContentsMargins(0, 0, 0, 0)
        self.browser_combo = QComboBox(); self.browser_combo.setFixedWidth(210); self.browser_combo.currentTextChanged.connect(self._touch)
        self.f["PreferredBrowser"] = (self.browser_combo, "browser")
        self._fill_browsers()
        ab = QPushButton("Add app…"); ab.setProperty("kind", "ghost"); ab.setCursor(Qt.PointingHandCursor); ab.clicked.connect(self._add_browser)
        ab.setToolTip("Add app\nChoose any browser or program to use for links.")
        pl.addWidget(self.browser_combo); pl.addWidget(ab)
        self._add(bc, Row("Preferred browser", "Used for links. “System default” follows Windows.", pb, "browser default chrome edge firefox"))

        mc = self._card("island_modules", "Island modules", "grid")
        self._add(mc, self._switch("IslandDeck", "Modules in the island", "Hover the island (or right-click > Modules) for a deck of small pages. Drag files onto it to park them.", True), divider=False)
        self._add(mc, self._switch("IslandDeckHover", "Open them by hovering", "Rest the mouse on the island for half a second. Off = right-click > Modules only.", True))
        from Frontend.GUI.island.modules import ALL, enabled_modules
        on = set(enabled_modules())
        descs = {"music": "Now playing, with controls", "today": "Today's reminders, tasks and timers", "focus": "Pomodoro: 25 min focus, 5 / 15 min breaks",
                 "todo": "Open tasks - tick them off or add one", "shelf": "Park files and drag them out anywhere", "clipboard": "Your last copies, in memory only",
                 "water": "Glasses of water against a daily goal", "system": "CPU, memory, GPU and network",
                 "downloads": "Files arriving in Downloads, live, with speed - click to open", "stopwatch": "Stopwatch with laps (best and worst lap marked)"}
        colors = {"music": "#FF375F", "today": "#FF453A", "focus": "#FF9F0A", "todo": "#30D158", "shelf": "#40C8E0", "clipboard": "#5E5CE6", "water": "#0A84FF",
                  "system": "#64D2FF", "downloads": "#0A84FF", "stopwatch": "#FF9F0A"}
        for k, label, ic in ALL:
            sw = Switch(k in on); sw.setToolTip(f"{label}\n{descs[k]}"); sw.toggled.connect(self._touch)
            self.f[f"IslandMod_{k}"] = (sw, "switch")
            self._add(mc, Row(label, descs[k], sw, f"island module {k}", tile=(ic, colors[k])))
        self._add(mc, self._text("WaterGoalMl", "Daily water goal (ml)", "Used by the Water module.", ph="2000", width=120))
        ac = self._card("island_live", "Live activities", "bell")
        self._add(ac, self._switch("IslandActivities", "Show live activities", "Small moments in the island that go away by themselves.", True), divider=False)
        for key, title, desc, tile in (("IslandActCharging", "Charging and battery", "Charger connected or removed, battery low.", ("battery-charging", "#30D158")),
                                       ("IslandActDevices", "Headphones and speakers", "When the sound output changes - AirPods, a headset, a Bluetooth speaker.", ("headphones", "#0A84FF")),
                                       ("IslandActCopied", "Copied", "Text, links, images or files you copy.", ("clipboard", "#FF9F0A")),
                                       ("IslandActScreenshots", "Screenshot saved", "New screenshots in Pictures > Screenshots - click to open.", ("image", "#BF5AF2")),
                                       ("IslandClipboardHistory", "Remember copied text", "Keeps your last 20 copies in memory (never on disk) for the Clipboard module.", ("list", "#5E5CE6"))):
            sw = Switch(Config.flag(key, True)); sw.setToolTip(f"{title}\n{desc}"); sw.toggled.connect(self._touch)
            self.f[key] = (sw, "switch")
            self._add(ac, Row(title, desc, sw, key, tile=tile))

        # ---------------- Appearance
        c = self._card("look", "Appearance", "sun")
        self._add(c, self._seg("ThemeMode", "Theme", "System follows Windows. Changes preview instantly.", theme.MODES, live=True))
        self._add(c, self._switch("ShowDescriptions", "Show descriptions", "Off: each setting's explanation is a tip - hover it (or the ⓘ) to read it. Takes effect the next time Settings opens.", False))
        sw = Swatches(Config.get("Accent", "Blue")); sw.changed.connect(self._touch); sw.changed.connect(lambda _: self._preview())
        self.f["Accent"] = (sw, "swatch")
        self._add(c, Row("Accent colour", "Buttons, highlights and the orb.", sw, "accent colour color"))
        self._add(c, self._seg("FontSize", "Text size", "Make everything a little smaller or larger.", list(theme.SIZES), live=True))

        # ---------------- Brain (memory)
        c = self._card("brain", "Brain (memory)", "database")
        self._add(c, self._switch("BrainEnabled", "Long-term memory", "Jarvis remembers people, preferences, facts and learned commands as linked "
                                  "Markdown notes (an Obsidian-compatible vault) and gives the AI a short, relevant summary with every request.", True), divider=False)
        self._add(c, self._switch("BrainDailyLog", "Daily log", "Write one line per request into today's note (Daily/2026-11-28.md), so you can ask "
                                  "\"what did I do yesterday?\". PINs are never logged.", True))
        self._add(c, self._switch("BrainAutoLearn", "Learn from conversations (AI)", "After a conversation the AI may pick out up to three durable facts "
                                  "and save them. Uses one extra AI call. Off = only what you ask Jarvis to remember is stored.", False))
        self._add(c, self._combo("BrainPromptChars", "Memory sent to the AI", "How many characters of memory each request carries. Small local models "
                                 "work best with 600-900.", ["600", "900", "1500", "2500"]))
        self._add(c, self._text("BrainPath", "Vault folder", "Empty = Data\\Brain in Jarvis' data folder. Point it at an Obsidian vault folder to share it.", ph="(default)"))

        # ---------------- Phone link
        c = self._card("link", "JARVIS on your phone", "smartphone")
        self._add(c, self._switch("LinkEnabled", "Connect with JARVIS on your phone", "Pair your phone on the Devices page. On the same Wi-Fi they talk "
                                  "directly; elsewhere through your relay (below). Needs a restart after switching.", True), divider=False)
        self._add(c, self._switch("LinkClipboardSync", "Send what I copy to the phone", "Text you copy on the PC appears on the phone's clipboard.", True))
        self._add(c, self._switch("LinkMirrorNotifications", "Show phone notifications", "When the phone allows it, its notifications appear on the island.", True))
        self._add(c, self._switch("LinkAutoAcceptFiles", "Accept files from the phone", "Files shared from the phone are saved in Downloads\\JARVIS.", True))
        self._add(c, self._switch("BleNearby", "Notice my phone nearby (Bluetooth)", "The phone sends a tiny Bluetooth signal that only this PC can recognise "
                                  "(it changes every 10 minutes). Works without Wi-Fi. Turn it on in the phone's PC link settings too. Needs: pip install bleak. Restart Jarvis after switching.", False))
        self._add(c, self._switch("WalkAwayLock", "Walk-away lock", "Lock Windows when the phone has been out of Bluetooth range for the time below. It only locks - "
                                  "nothing is ever unlocked by being near.", False))
        self._add(c, self._combo("WalkAwayMinutes", "Walk-away lock after (minutes)", "How long the phone must be gone first.", ["1", "2", "5", "10"]))
        self._add(c, self._text("LinkExtraAddresses", "Anywhere: extra addresses for the phone", "Tailscale addresses (100.x.y.z) are found by themselves and sent "
                                "to the phone, so it reaches this PC away from home. Add others here (comma-separated), e.g. a ZeroTier address.", ph="e.g. 10.147.17.5"))
        self._build_server_card()
        c = self._card("link_ear", "Walls with Ear", "headphones")
        self._add(c, divider=False, row=self._seg("EarAllow", "Walls with Ear: let the phone listen to this PC", "Ask = a prompt here must be accepted (nobody can listen to an empty "
                               "room). Allow = starts without asking - the PC still shows that its microphone is live. Off = never.", ["ask", "allow", "off"]))
        self._add(c, self._combo("EarMaxMinutes", "Walls with Ear: stop after (minutes)", "Listening always ends by itself after this long.", ["15", "30", "60", "120"]))

        # ---------------- Reliability
        c = self._card("reliability", "Crashes & restarts", "activity")
        self._add(c, self._switch("AutoRestart", "Restart Jarvis after a crash or freeze", "A tiny watchdog brings Jarvis back and saves a crash report "
                                  "(Data\\Logs\\crashes). Takes effect at the next start.", True), divider=False)
        self._add(c, self._switch("CrashReports", "Send crash reports to my JARVIS Server", "Only when a server address is set above. Reports hold the error, "
                                  "the last log lines, the app and Windows version - keys and passwords are removed, chats and files are never included.", True))
        rp = QPushButton("Report a problem…"); rp.setProperty("kind", "ghost"); rp.setCursor(Qt.PointingHandCursor); rp.clicked.connect(self._report_problem)
        self._add(c, Row("Report a problem", "Describe what went wrong. The report (with the recent log) is saved in Data\\Logs\\crashes and sent to your server.", rp, "bug issue feedback report"))
        sc = self._card("reliability_status", "Last delivery", "upload-cloud")
        self.rel_status = QLabel(""); self.rel_status.setWordWrap(True); self.rel_status.setProperty("role", "muted"); self.rel_status.setFont(theme.font(9.5))
        sc.body.addWidget(self.rel_status)
        rr = QHBoxLayout()
        sn = QPushButton("Send queued reports now"); sn.setProperty("kind", "primary"); sn.setCursor(Qt.PointingHandCursor); sn.clicked.connect(self._send_reports_now)
        of = QPushButton("Open crash folder"); of.setProperty("kind", "ghost"); of.setCursor(Qt.PointingHandCursor)
        of.clicked.connect(lambda: self._open(LOG_DIR / "crashes"))
        rr.addWidget(sn); rr.addWidget(of); rr.addStretch(); w = QWidget(); w.setLayout(rr); sc.body.addSpacing(8); sc.body.addWidget(w)
        self._refresh_server_status()

        # ---------------- Safety
        c = self._card("safety", "Safety & data", "shield")
        msg = QLabel("Deleting is permanently switched off. Jarvis cannot delete, erase, uninstall or clear files, folders, apps, history or data - "
                     "by voice, text or through the AI. New files never overwrite old ones, and closing an app only asks it to close, so you're still asked to save.")
        msg.setWordWrap(True); msg.setFont(theme.font(10))
        c.body.addWidget(msg); c.body.addSpacing(8)
        prot = QLabel("Also protected: terminals (Command Prompt, PowerShell, Windows Terminal) are never closed or typed into - closing one could stop Jarvis itself. "
                      "Jarvis never closes, opens-for-editing, searches or changes anything inside C:\\Windows (System32) or other system windows.")
        prot.setWordWrap(True); prot.setFont(theme.font(10)); prot.setProperty("role", "muted")
        c.body.addWidget(prot); c.body.addSpacing(10)
        br = QHBoxLayout()
        for text, tip, fn in (("Open data folder", "Open data folder\nChats, notes, reminders, generated speech and logs.", lambda: self._open(DATA_DIR)),
                              ("Open documents", "Open documents\nDocuments\\Jarvis - everything Jarvis writes for you.", lambda: CONTENT_DIR.mkdir(parents=True, exist_ok=True) or self._open(CONTENT_DIR)),
                              ("Open pictures", "Open pictures\nPictures\\Jarvis - pictures Jarvis creates.", lambda: PICTURES_DIR.mkdir(parents=True, exist_ok=True) or self._open(PICTURES_DIR)),
                              ("Open log folder", "Open log folder\njarvis.log has details if something goes wrong.", lambda: self._open(LOG_DIR)),
                              ("Send log to server", "Send log to server\nThe recent log with its warnings and errors goes to your JARVIS Server's admin panel (keys removed).",
                               self._send_log),
                              ("Device report", "Device report\nSee your full computer configuration.", self.goDevice.emit),
                              ("Export settings", "Export settings\nSave your settings (without API keys) to a file you can keep or move to another PC.", self._export_settings),
                              ("Import settings", "Import settings\nLoad settings from a file made by Export. Your API keys are never touched.", self._import_settings)):
            b = QPushButton(text); b.setProperty("kind", "ghost"); b.setCursor(Qt.PointingHandCursor); b.setToolTip(tip); b.clicked.connect(fn); br.addWidget(b)
        br.addStretch(); w = QWidget(); w.setLayout(br); c.body.addWidget(w)

        pc = self._card("safety_pin", "Security PIN", "lock")
        txt = QLabel("Jarvis asks for this PIN before it switches Wi-Fi, Bluetooth, the mobile hotspot or airplane mode - by voice or text. "
                     "Without a PIN those switches are refused. Only a scrambled fingerprint of it is stored; it is never shown, logged or kept in the chat. "
                     "Three wrong tries lock it for five minutes."); txt.setWordWrap(True); txt.setProperty("role", "muted")
        pc.body.addWidget(txt)
        pr = QHBoxLayout()
        self.pin_state = Pill("", "muted"); pr.addWidget(self.pin_state)
        self.pin_set_btn = QPushButton(""); self.pin_set_btn.setProperty("kind", "primary"); self.pin_set_btn.setCursor(Qt.PointingHandCursor)
        self.pin_set_btn.clicked.connect(self._set_pin); pr.addWidget(self.pin_set_btn)
        self.pin_rm_btn = QPushButton("Remove PIN"); self.pin_rm_btn.setProperty("kind", "ghost"); self.pin_rm_btn.setCursor(Qt.PointingHandCursor)
        self.pin_rm_btn.clicked.connect(lambda: self._set_pin(remove=True)); pr.addWidget(self.pin_rm_btn)
        pr.addStretch(); w = QWidget(); w.setLayout(pr); pc.body.addWidget(w)
        self._pin_ui()

        bc = self._card("safety_bandoor", "Barndoor protocol", "shield")
        txt = QLabel("Your phone can put this PC in Barndoor mode: behind a full-screen lock that stays on top of every app (say \"activate Barndoor protocol\" to Jarvis on "
                     "the phone, or use PC link > Barndoor). It opens again from the phone, or here with Ctrl+Shift+Alt+D and this PIN. Without its own PIN "
                     "the Security PIN above is used. Five wrong tries pause PIN entry (30 s, then longer)."); txt.setWordWrap(True); txt.setProperty("role", "muted")
        bc.body.addWidget(txt)
        brow = QHBoxLayout()
        self.band_state = Pill("", "muted"); brow.addWidget(self.band_state)
        self.band_btn = QPushButton(""); self.band_btn.setProperty("kind", "primary"); self.band_btn.setCursor(Qt.PointingHandCursor)
        self.band_btn.clicked.connect(self._set_bandoor_pin); brow.addWidget(self.band_btn)
        test = QPushButton("Lock now"); test.setProperty("kind", "ghost"); test.setCursor(Qt.PointingHandCursor)
        test.setToolTip("Lock now\nStart Barndoor mode right away (open it with Barndoor options > Unlock, or Ctrl+Shift+Alt+D, and the PIN).")
        test.clicked.connect(self._bandoor_now); brow.addWidget(test)
        brow.addStretch(); w = QWidget(); w.setLayout(brow); bc.body.addWidget(w)
        self._bandoor_ui()
        self.body.addStretch(1)
        self._style_nav("general")

    # ------------------------------------------------------------ JARVIS Server (v5.8)
    serverTested = pyqtSignal(list)

    def _build_server_card(self):
        c = self._card("link_server", "JARVIS Server", "server")
        from Backend.core import Server as _Srv
        surl = self._text("ServerURL", "Server URL", "The one address Jarvis uses for your JARVIS Server, like an API: http://localhost:8787 (this PC), "
                          "http://192.168.1.50:8787 (another PC on your network) or https://jarvis.example.com (hosted). The phone gets it from this PC.",
                          ph="http://localhost:8787", width=300)
        if _Srv.locked():
            e = self.f["ServerURL"][0]; e.blockSignals(True); e.setText(_Srv.raw()); e.blockSignals(False); e.setReadOnly(True)
            e.setToolTip("Set by JARVIS_SERVER_URL in the .env next to main.py (development). Remove it there to edit it here.")
        elif not Config.get("ServerURL", "") and Config.get("LinkRelayURL", ""):
            e = self.f["ServerURL"][0]; e.blockSignals(True); e.setText(_Srv.http_base(Config.get("LinkRelayURL", ""))); e.blockSignals(False)
        self._add(c, surl, divider=False)
        self._add(c, self._text("LinkRelayToken", "Relay token", "Only if the server asks for one (admin panel › Server settings). Passed to the phone.", True))
        self._add(c, self._text("CrashReportToken", "Report token", "Only if the server asks for one for reports and check-ins. Passed to the phone.", True))
        self._add(c, self._switch("UseServerPublicUrl", "Follow the server's public address", "Off: Jarvis uses exactly the URL above. On: when the "
                                  "server announces a public address (admin panel > Network & hosting), switch to it.", False))
        tw = QWidget(); tl = QVBoxLayout(tw); tl.setContentsMargins(0, 0, 0, 0); tl.setSpacing(6)
        br = QHBoxLayout()
        tb = QPushButton("Test server"); tb.setProperty("kind", "primary"); tb.setCursor(Qt.PointingHandCursor)
        tb.setToolTip("Test server\nChecks the address, the network path, the server and the tokens, step by step.")
        tb.clicked.connect(self._test_server)
        self.server_spin = Spinner(16)
        br.addWidget(tb); br.addWidget(self.server_spin); br.addStretch(); tl.addLayout(br)
        self.server_result = QLabel(""); self.server_result.setWordWrap(True); self.server_result.setFont(theme.font(9.5)); self.server_result.setTextFormat(Qt.RichText)
        self.server_status = QLabel(""); self.server_status.setWordWrap(True); self.server_status.setProperty("role", "muted"); self.server_status.setFont(theme.font(9))
        tl.addWidget(self.server_result); tl.addWidget(self.server_status)
        d = QFrame(); d.setFixedHeight(1); d.setStyleSheet(f"background:{theme.C['border']};"); c.body.addWidget(d)
        hint = QLabel("Press Test after changing the address or a token (save first)."); hint.setProperty("role", "muted"); hint.setFont(theme.font(9.5))
        c.body.addSpacing(8); c.body.addWidget(hint); c.body.addSpacing(4); c.body.addWidget(tw)
        self.serverTested.connect(self._show_server_test)

    def _test_server(self):
        url = self._val("ServerURL") if "ServerURL" in self.f else ""
        self.server_spin.start() if hasattr(self.server_spin, "start") else None
        self.server_result.setText("Testing…")

        def work():
            try:
                from Backend.core import ServerSync
                res = ServerSync.test(url)
            except Exception as e:
                res = [(False, f"Test failed: {e}")]
            self.serverTested.emit(res)
        threading.Thread(target=work, daemon=True, name="server-test").start()

    def _show_server_test(self, res):
        if hasattr(self.server_spin, "stop"):
            self.server_spin.stop()
        ok_c, bad_c = theme.C.get("ok", "#34D399"), theme.C.get("danger", "#FB7185")
        lines = [f"<span style='color:{ok_c if ok else bad_c}'>{'✓' if ok else '✗'}</span> {t}" for ok, t in res]
        all_ok = all(ok for ok, _ in res)
        lines.append(f"<b style='color:{ok_c}'>Everything works.</b>" if all_ok else "")
        self.server_result.setText("<br>".join(l for l in lines if l))
        if all_ok:
            try:
                from Backend.core import ServerSync
                ServerSync.sync_now()
            except Exception:
                pass
        QTimer.singleShot(1500, self._refresh_server_status)

    def _refresh_server_status(self):
        try:
            from Backend.core import ServerSync
            st = ServerSync.status()
        except Exception:
            return
        import time as _t
        ago = lambda t: "never" if not t else (f"{int(_t.time() - t)} s ago" if _t.time() - t < 90 else f"{int((_t.time() - t) / 60)} min ago")
        up = st.get("upload") or {}
        hello = ("not yet" if not st.get("last_hello") else (f"OK {ago(st['last_hello'])}" if st.get("last_ok") else f"failed {ago(st['last_hello'])} ({st.get('last_error')})"))
        text = (f"Server: {st.get('server') or 'not set'} · last check-in: {hello} · queued reports: {st.get('pending', 0)}"
                + (f" · last delivery: {up.get('sent', 0)} sent {ago(up.get('at'))}" + (f" ({up.get('error')})" if up.get("error") else "") if up.get("at") else "")
                + (f" · update {st['latest'].get('version')} available" if (st.get("latest") or {}).get("version") else ""))
        if hasattr(self, "server_status"):
            self.server_status.setText(text)
        if hasattr(self, "rel_status"):
            self.rel_status.setText(text if st.get("server") else "No JARVIS Server is set, so reports stay in Data\\Logs\\crashes. Set one under Phone & server.")

    def _send_reports_now(self):
        def work():
            try:
                from Backend.core import Crash
                n = Crash.upload_pending()
                err = Crash.last_upload.get("error")
                self.toast.emit("warn" if err else "ok", "Crash reports", f"{n} sent" + (f" - {err}" if err else "") + f", {len(Crash.pending())} still queued.")
            except Exception as e:
                self.toast.emit("warn", "Crash reports", str(e)[:120])
        threading.Thread(target=work, daemon=True).start()
        QTimer.singleShot(3000, self._refresh_server_status)

    def _bandoor_ui(self):
        from Backend.core import Bandoor
        own = Bandoor.has_own_pin()
        self.band_state.set("Own PIN set" if own else ("Uses the Security PIN" if Bandoor.has_pin() else "No PIN yet"), "ok" if Bandoor.has_pin() else "warn")
        self.band_btn.setText("Change Barndoor PIN" if own else "Set a Barndoor PIN")

    def _set_bandoor_pin(self):
        from Backend.core import Bandoor, Pin
        from Frontend.GUI.pages.productivity import EditDialog
        fields = [("cur", "Current Barndoor PIN", "pin", "", "")] if Bandoor.has_own_pin() else []
        fields += [("new", "New PIN (4-8 digits)", "pin", "", ""), ("again", "New PIN again", "pin", "", "")]
        d = EditDialog("Barndoor PIN", fields, self)

        def check(dlg):
            if not Pin.valid(dlg.value("new")):
                return "Use 4 to 8 digits."
            if dlg.value("new") != dlg.value("again"):
                return "The two PINs are different."
            return ""
        d.validator = check
        if d.exec_() != QDialog.Accepted:
            return
        ok, msg = Bandoor.set_pin(d.value("new"), d.value("cur") if "cur" in d.w else "")
        self.toast.emit("success" if ok else "warn", "Barndoor protocol", msg)
        self._bandoor_ui()

    def _bandoor_now(self):
        from Backend.core import Bandoor
        ok, msg = Bandoor.lock(by="this PC")
        if not ok:
            self.toast.emit("warn", "Barndoor protocol", msg)

    # ------------------------------------------------------------ PIN
    def _pin_ui(self):
        from Backend.core import Pin
        on = Pin.is_set()
        self.pin_state.set("PIN is set" if on else "No PIN yet", "ok" if on else "warn")
        self.pin_set_btn.setText("Change PIN" if on else "Set a PIN")
        self.pin_rm_btn.setVisible(on)

    def _set_pin(self, remove=False):
        from Backend.core import Pin
        from Frontend.GUI.pages.productivity import EditDialog
        fields = [("cur", "Current PIN", "pin", "", "Your current PIN")] if Pin.is_set() else []
        if not remove:
            fields += [("new", "New PIN (4-8 digits)", "pin", "", ""), ("again", "New PIN again", "pin", "", "")]
        d = EditDialog("Remove the PIN" if remove else ("Change the PIN" if Pin.is_set() else "Set a PIN"), fields, self)

        def check(dlg):
            if not remove and not Pin.valid(dlg.value("new")):
                return "Use 4 to 8 digits."
            if not remove and dlg.value("new") != dlg.value("again"):
                return "The two PINs are different."
            if Pin.is_set() and not Pin.verify(dlg.value("cur")):
                return "The current PIN isn't right." + (" PIN entry is locked for a few minutes." if Pin.locked_for() else "")
            return ""
        d.validator = check
        if d.exec_() != QDialog.Accepted:
            return
        ok, msg = Pin.set_pin("" if remove else d.value("new"), d.value("cur") if "cur" in d.w else "")
        self.toast.emit("success" if ok else "warn", "Security PIN", msg)
        self._pin_ui()

    # ------------------------------------------------------------ helpers
    def _open(self, path):
        try:
            os.startfile(str(path)) if sys.platform == "win32" else subprocess.Popen(["xdg-open", str(path)])
        except Exception as e:
            self.toast.emit("warn", "Couldn't open", str(e)[:100])

    TILES = {"general": "#8E8E93", "ai": "#BF5AF2", "voice": "#FF375F", "audio": "#FF9F0A", "images": "#30D158", "island": "#0A84FF", "look": "#5E5CE6",
             "safety": "#FF453A"}

    def _style_nav(self, active):
        from PyQt5.QtGui import QIcon
        for k, (b, ic) in self.navs.items():
            on = k == active
            if not hasattr(b, "_tile_icon"):
                from Frontend.GUI.widgets import tile_pixmap
                b._tile_icon = QIcon(tile_pixmap(ic, self.TILES.get(k, theme.C["accent"]), 24))
                b.setIconSize(QSize(24, 24))
            b.setIcon(b._tile_icon)
            b.setStyleSheet(f"QPushButton{{text-align:left; border:none; border-radius:10px; padding:7px 10px; font-weight:{600 if on else 400};"
                            f"background:{theme.col('accent', 34).name(QColor.HexArgb) if on else 'transparent'}; color:{theme.C['text']};}}"
                            f"QPushButton:hover{{background:{theme.C['hover']};}}")

    def _spy(self, _v=0):
        """(v5.7 scroll-spy; the page mode highlights the open section instead.)"""
        return
        y = self.scroll.verticalScrollBar().value() + 60
        active = SECTIONS[0][0]
        for key, _label, _ic in SECTIONS:
            c = self.cards.get(key)
            if c is not None and c.isVisible() and c.pos().y() <= y:
                active = key
        self._style_nav(active)

    def _test_duck(self):
        """Shows exactly what the ducker can see (which apps would be lowered, which audio is Jarvis's own), then speaks."""
        import threading

        def work():
            from Backend.voice import Ducking, TextToSpeech
            rows = Ducking.diagnose()
            others = sorted({r["name"].replace(".exe", "") for r in rows if not r["own"]})
            mine = sorted({r["name"].replace(".exe", "") for r in rows if r["own"]})
            if not Ducking.IS_WIN:
                self.toast.emit("warn", "Windows only", "Audio ducking works through the Windows volume mixer.")
            elif not rows:
                self.toast.emit("warn", "No audio sessions found", "Windows reported no apps on the default output. Is pycaw installed (pip install pycaw comtypes)?")
            elif not others:
                self.toast.emit("info", "Nothing else is playing", "Start some music or a video, then test again. Jarvis's own audio: " + (", ".join(mine) or "not active") + " (protected).")
            else:
                self.toast.emit("ok", "Ducking will lower: " + ", ".join(others[:5]), "Jarvis's own audio (" + (", ".join(mine) or "python") + ") is never lowered.")
            TextToSpeech.speak("Testing audio ducking. Other sound should drop while I speak, then come back.")
        threading.Thread(target=work, daemon=True).start()

    SECRET_KEYS = ("GroqAPIKey", "OpenAIAPIKey", "SerpAPIKey", "HuggingFaceAPIKey", "PollinationsAPIKey", "PORCUPINE_ACCESS_KEY", "LinkRelayToken", "CrashReportToken") + tuple(k for k, *_ in CLOUD_KEYS)

    def _export_settings(self):
        import json
        path = DATA_DIR / "settings-export.json"
        data = {k: self._val(k) for k in self.f if k not in self.SECRET_KEYS}
        try:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
            self.toast.emit("ok", "Settings exported", f"{path.name} (no API keys) is in your data folder.")
            self._open(DATA_DIR)
        except Exception as e:
            self.toast.emit("error", "Couldn't export", str(e)[:120])

    def _import_settings(self):
        import json
        from PyQt5.QtWidgets import QFileDialog
        from Frontend.GUI import dialogs
        path = dialogs.open_file(self, "Import Jarvis settings", str(DATA_DIR), "Settings (*.json)")
        if not path:
            return
        try:
            data = json.loads(open(path, encoding="utf-8").read())
            ok = {k: str(v) for k, v in data.items() if k in self.f and k not in self.SECRET_KEYS}
            Config.save(ok)
            self.revert()
            self.toast.emit("ok", "Settings imported", f"{len(ok)} settings applied. Review them and press Save to keep them.")
            self._touch()
        except Exception as e:
            self.toast.emit("error", "Couldn't import", str(e)[:120])

    def _goto(self, key):
        """Open one section as its own page: only its cards are shown, with its heading on top."""
        if key not in SECTION_INFO:
            key = SECTION_ALIAS.get(key, "general")
        self._page = key
        if self.search.text().strip():
            self.search.blockSignals(True); self.search.clear(); self.search.blockSignals(False)
            for row, _card in self.rows:
                row.setVisible(True)
        for c in self.cards.values():
            c.setVisible(getattr(c, "_section", "") == key)
        title, sub = SECTION_INFO[key]
        self.page_title.setText(title); self.page_sub.setText(sub)
        self.scroll.verticalScrollBar().setValue(0)
        self._style_nav(key)
        if key in ("link", "reliability"):
            self._refresh_server_status()

    def _filter(self, text):
        """Search looks through EVERY section; clearing it goes back to the open page."""
        q = text.strip().lower()
        if not q:
            self._goto(self._page)
            return
        vis = {}
        for row, card in self.rows:
            show = q in row.search or q in card._title.text().lower()
            row.setVisible(show)
            vis[card] = vis.get(card, False) or show
        n = 0
        for c in self.cards.values():
            on = vis.get(c, False)
            c.setVisible(on)
            n += on
        self.page_title.setText(f"Search: “{text.strip()}”")
        self.page_sub.setText(f"{n} matching group{'s' if n != 1 else ''} across all sections." if n else "Nothing matches. Try another word, like “microphone”, “theme” or “key”.")
        self._style_nav("")

    def _touch(self, *_):
        if not self._loading:
            self._dirty = True
            self.dirty_bar.show()
            self.dirty_bar.setStyleSheet(f"QFrame{{background:{theme.C['panel']}; border:1px solid {theme.C['accent']}; border-radius:16px;}} QLabel{{border:none; background:transparent;}}")

    def _val(self, key):
        w, kind = self.f[key]
        if kind == "switch":
            return "On" if w.isChecked() else "Off"
        if kind in ("combo",):
            return w.currentText().strip()
        if kind in ("seg", "swatch"):
            return w.value()
        if kind == "device":
            t = w.currentText()
            return "" if t == "System default" else t
        if kind == "browser":
            return w.currentData() or ""
        return w.text().strip()

    def _preview(self):
        self.themePreview.emit(self._val("ThemeMode"), self._val("Accent"), self._val("FontSize"))

    def save(self, quiet=False):
        try:
            data = {k: self._val(k) for k in self.f}
            from Frontend.GUI.island.modules import ALL
            if any(k.startswith("IslandMod_") for k in data):
                data["IslandModules"] = ",".join(k for k, _, _ in ALL if data.pop(f"IslandMod_{k}", "Off") == "On") or "today"
            for k in ("GroqAPIKey", "OpenAIAPIKey", "SerpAPIKey", "HuggingFaceAPIKey", "PORCUPINE_ACCESS_KEY", "ModelName") + tuple(x for row in CLOUD_KEYS for x in row[:2]):
                if k in data:
                    data[k] = LLM.clean_secret(data[k]) if k.endswith(("Key", "KEY")) or k.endswith("Model") or k == "ModelName" else data[k]
            if data.get("WakeWords") and not [w for w in data["WakeWords"].split(",") if w.strip()]:
                data["WakeWords"] = "jarvis,null"
            from Backend.core import Server as _Srv
            if _Srv.locked():
                data.pop("ServerURL", None)                  # comes from the development .env: never copied into the settings
            elif data.get("ServerURL"):
                data["ServerURL"] = _Srv.http_base(data["ServerURL"]) or data["ServerURL"]
            before = dict(Config.load())
            Config.save(data)
            try:
                from Backend.addons import Features
                Features.on_settings_changed(before, dict(Config.load()))        # a feature that was just switched on fetches what it needs
            except Exception:
                log.debug("feature provisioning failed", exc_info=True)
            for p in LLM.PROVIDERS.values():
                p.reset()
            Health.reset_cooldown()
            try:
                from Backend import brain, link
                if before.get("BrainPath", "") != data.get("BrainPath", before.get("BrainPath", "")):
                    brain.reset()
                if link.manager() is not None:
                    link.manager().refresh_relays()
                    link.manager().push_cfg()                    # the phone follows the new server URL
                from Backend.core import ServerSync
                ServerSync.sync_now()
            except Exception:
                log.debug("applying brain/link settings failed", exc_info=True)
            theme.apply(data.get("ThemeMode", "System"), data.get("Accent", "Blue"), data.get("FontSize", "Medium"))
            self._dirty = False
            self.dirty_bar.hide()
            self.engine.reload_config()
            Browsers.refresh()
            if not quiet:
                self.saved.emit()
        except Exception as e:
            self.toast.emit("error", "Couldn't save", str(e)[:140])

    def revert(self):
        self._loading = True
        for k, (w, kind) in self.f.items():
            v = Config.get(k)
            if kind == "switch" and k.startswith("IslandMod_"):
                from Frontend.GUI.island.modules import enabled_modules
                w.setChecked(k[len("IslandMod_"):] in enabled_modules())
            elif kind == "switch":
                w.setChecked(Config.flag(k, False))
            elif kind in ("seg", "swatch"):
                w.set(v or (theme.MODES[0] if k == "ThemeMode" else "Blue"))
            elif kind == "combo":
                w.setCurrentText(v)
            elif kind == "text":
                w.setText(v)
        self._loading = False
        self._dirty = False
        self.dirty_bar.hide()
        self._preview()

    # ------------------------------------------------------------ async work
    def _set_busy(self, key, on):
        """Show / hide the loader that belongs to `key` (called on the UI thread via the busy signal)."""
        sp = {"diag": getattr(self, "diag_spin", None), "ollama": getattr(self, "ollama_spin", None)}.get(key)
        if sp is None and key in self.provider_ui:
            sp = self.provider_ui[key].get("spin")
        if sp is not None:
            sp.start() if on else sp.stop()

    def _async_loads(self):
        self._load_ollama()
        threading.Thread(target=lambda: self.devicesLoaded.emit(Audio.list_input_devices()), daemon=True).start()

    def _fill_devices(self, devs):
        self._loading = True
        cur = Config.get("MicDevice")
        for i, name in devs:
            self.dev_combo.addItem(name)
        self.dev_combo.setCurrentText(cur if cur and self.dev_combo.findText(cur) >= 0 else "System default")
        self._loading = False

    def _fill_browsers(self):
        self._loading = True
        self.browser_combo.clear(); self.browser_combo.addItem("System default", "")
        for b in Browsers.list_browsers():
            self.browser_combo.addItem(b["name"], b["id"])
        i = self.browser_combo.findData(Config.get("PreferredBrowser"))
        self.browser_combo.setCurrentIndex(max(0, i))
        self._loading = False

    def _add_browser(self):
        try:      # Qt's own dialog: the native Windows one talks COM and can trip over another library's COM apartment
            from Frontend.GUI import dialogs
            path = dialogs.open_file(self, "Choose a browser or app", "C:/Program Files", "Programs (*.exe);;All files (*)")
        except Exception:
            log.exception("file dialog failed")
            return
        if path:
            b = Browsers.add_custom(path)
            self._fill_browsers()
            if b:
                self.browser_combo.setCurrentIndex(max(0, self.browser_combo.findData(b["id"])))
                self._touch()

    def _load_models(self, provider):
        self.save(quiet=True)

        self.busy.emit(provider, True)

        def work():
            try:
                p = LLM.PROVIDERS[provider]; p.reset()
                self.modelsLoaded.emit(provider, p.discover(True))
            except LLM.LLMError as e:
                self.toast.emit("warn", f"{LLM.NAMES[provider]} models", e.user_message)
            finally:
                self.busy.emit(provider, False)
        threading.Thread(target=work, daemon=True).start()

    def _fill_models(self, provider, models):
        w = self.f["ModelName"][0]
        self._loading = True
        cur = w.currentText()
        w.clear(); w.addItems([""] + models)
        w.setCurrentText(cur if cur in models or not models else models[0])
        self._loading = False
        self.toast.emit("success" if models else "warn", f"{LLM.NAMES[provider]} models", f"{len(models)} models available to your key." if models else "No models were returned for this key.")

    def _test(self, only):
        self.save(quiet=True)
        self.diag_lbl.setText("Testing… (up to 20 seconds)")
        keys = [only] if only else ["diag"] + list(self.provider_ui)
        for k in keys:
            self.busy.emit(k, True)
        if only:
            self.busy.emit("diag", True)

        def work():
            try:
                rows = LLM.diagnose(only)
            except Exception as e:
                log.exception("diagnostics failed")
                rows = [{"provider": only or "", "label": "Check", "configured": True, "ok": False, "detail": f"The check itself failed: {e}", "models": [], "ms": 0}]
            self.diagDone.emit(rows)
            for k in set(keys + ["diag"]):
                self.busy.emit(k, False)
        threading.Thread(target=work, daemon=True).start()

    def _show_diag(self, rows):
        lines = []
        for r in rows:
            mark = "✓" if r["ok"] else ("–" if not r["configured"] else "✗")
            lines.append(f"{mark} {r['label']}: {r['detail']}" + (f"  ({len(r['models'])} models, {r['ms']} ms)" if r["models"] else ""))
            ui = self.provider_ui.get(r["provider"])
            if ui and ui["result"]:
                ui["result"].setText(("✓ " if r["ok"] else "✗ ") + r["detail"])
                ui["result"].setStyleSheet(f"color:{theme.C['ok' if r['ok'] else 'err']}; background:transparent;")
                ui["result"].show()
        self.diag_lbl.setText("\n".join(lines) or "Nothing to test.")
        self.update_health(Health.snapshot())

    def update_health(self, snap):
        for name, ui in self.provider_ui.items():
            configured = LLM.PROVIDERS[name].configured()
            h = snap.get(name) or Health.get(name)
            if not configured:
                ui["pill"].set("No key", "muted")
            elif Health.cooling(name):
                ui["pill"].set(f"Paused {Health.cooldown_left(name)}s", "warn")
            elif h["consecutive"] > 0:
                ui["pill"].set("Problem", "err")
            elif h["ok"]:
                ui["pill"].set("Working", "ok")
            else:
                ui["pill"].set("Ready", "accent")
            tip = h["last_error"] if h["last_error"] else "No errors so far."
            ui["pill"].setToolTip(f"{LLM.NAMES[name]} status\n{tip}")
            ui["count"].setText(f"{h['ok']} ok  ·  {h['fail']} failed" + (f"  ·  {h['fallbacks']} backup answers" if h["fallbacks"] else ""))

    def _load_ollama(self):
        self.busy.emit("ollama", True)

        def work():
            try:
                p = LLM.PROVIDERS["ollama"]
                import shutil
                running = p.running(True)
                self.ollamaInfo.emit({"running": running, "installed": bool(shutil.which("ollama")) or running, "models": p.discover(True) if running else []})
            finally:
                self.busy.emit("ollama", False)
        threading.Thread(target=work, daemon=True).start()

    def _show_ollama(self, d):
        if d["running"]:
            self.ollama_pill.set(f"Running · {len(d['models'])} model(s)", "ok")
        else:
            self.ollama_pill.set("Not running", "muted")
        w = self.f["OllamaModel"][0]
        if d["models"]:
            self._loading = True
            cur = w.currentText(); w.clear(); w.addItems([""] + d["models"]); w.setCurrentText(cur if cur in d["models"] else ""); self._loading = False

    def _test_mic(self):
        self._testing = True; self.heard.setText("Listening… say something")
        self.engine.activate()
        QTimer.singleShot(9000, lambda: setattr(self, "_testing", False))

    def _mic_state(self, state, detail):
        self.mic_switch.blockSignals(True); self.mic_switch.setChecked(state != "off"); self.mic_switch.blockSignals(False)
        self.mic_status.setText({"off": "Microphone is off", "standby": f"On - waiting for “{Config.wake_words()[0]}”" + (f" · {detail.replace('Using ', '')}" if detail.startswith("Using") else ""),
                                 "listening": "Listening…", "error": f"Problem: {detail}"}.get(state, ""))
        if state != "listening":
            self.meter.setValue(0)

    def _test_voice(self):
        self.save(quiet=True)
        threading.Thread(target=lambda: TextToSpeech.speak("Hello, I'm your assistant. This is how I sound."), daemon=True).start()

    def refresh_theme(self):
        self._style_nav("general")
        for w, kind in self.f.values():
            if kind in ("seg", "swatch"):
                w.set(w.value())
        self.update()
