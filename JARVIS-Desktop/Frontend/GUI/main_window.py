# -*- coding: utf-8 -*-
"""Main window: soft colour-wash backdrop, floating sidebar, title bar with ONE consistent microphone switch,
live AI status, pages, banner and toasts."""
from PyQt5.QtCore import QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QKeySequence, QLinearGradient, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLabel, QLineEdit, QMainWindow, QPushButton, QShortcut, QSizeGrip,
                             QStackedWidget, QVBoxLayout, QWidget)

from Backend.core import Config, Health
from Backend.addons import Features
from Backend.ai import LLM
from Frontend.GUI import icons, theme
from Frontend.GUI.pages.chat import ToastHost
from Frontend.GUI.pages.chatpage import ChatPage
from Frontend.GUI.pages.control import ControlPage
from Frontend.GUI.pages.device import DevicePage
from Frontend.GUI.pages.customize import CustomizePage
from Frontend.GUI.pages.home import HomePage
from Frontend.GUI.pages.brain import BrainPage
from Frontend.GUI.pages.phone import PhonePage
from Frontend.GUI.pages.localai import LocalAIPage
from Frontend.GUI.pages.productivity import ProductivityPage
from Frontend.GUI.pages.settings import SettingsPage
from Frontend.GUI.pages.skills import SkillsPage
from Frontend.GUI.widgets import IconButton, IconTile, NavButton, Pill, SideNavButton
from Frontend.GUI.idle import gate

PAGES = [("home", "Home", "home", "Home\nYour dashboard: system status, quick actions and activity."),
         ("chat", "Chat", "message-circle", "Chat\nTalk or type to Jarvis and see the whole conversation."),
         ("productivity", "Planner", "check-square", "Productivity\nTasks, reminders, notes, timers and your schedule - view, edit and delete them."),
         ("brain", "Brain", "database", "Brain\nJarvis' long-term memory: people, preferences, facts and learned commands as linked notes (opens in Obsidian too)."),
         ("phone", "Phone", "smartphone", "Phone\nPair JARVIS on your phone with a PIN: hand over calls, share clipboard, files and contacts."),
         ("localai", "Local AI", "zap", "Local AI & add-ons\nJarvis' own offline AI, speech recognition and everything it downloads - install, update or remove."),
         ("control", "Displays", "monitor", "Displays & windows\nSee every window on every display. Drag to move, click to control."),
         ("device", "Device", "cpu", "Device\nYour computer's full configuration."),
         ("skills", "Commands", "grid", "Commands\nEverything Jarvis can do - click to try it."),
         ("customize", "Customize", "sliders", "Customize\nPick your Home orb and the Dynamic Island look."),
         ("settings", "Settings", "settings", "Settings\nAI, voice, microphone, island, browser and theme.")]

KEYS = [p[0] for p in PAGES]
GROUPS = [("Assistant", ["home", "chat", "productivity", "brain"]), ("Devices", ["phone", "control", "device", "skills"]), ("AI", ["localai"]),
          ("Personalise", ["customize", "settings"])]
TILE = {"home": "#0A84FF", "chat": "#30D158", "productivity": "#FF9F0A", "brain": "#FFD60A", "phone": "#32ADE6", "localai": "#BF5AF2", "control": "#64D2FF", "device": "#8E8E93", "skills": "#5E5CE6",
        "customize": "#FF375F", "settings": "#8E8E93"}
VERSION = "5.4"
SETTINGS_I = KEYS.index("settings")


class Backdrop(QWidget):
    """Calm gradient with two soft colour washes (accent + secondary)."""

    def paintEvent(self, _):
        p = QPainter(self)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), theme.col("bg"))
        a1, a2 = theme.col("accent"), QColor(theme.ACCENTS.get(theme._accent, theme.ACCENTS["Blue"])[2])
        for cx, cy, r, c, al in ((0.05 * w, -0.05 * h, 0.62 * w, a1, 46 if theme.dark else 40), (w, h, 0.7 * w, a2, 34 if theme.dark else 30)):
            g = QRadialGradient(cx, cy, r)
            g.setColorAt(0, QColor(c.red(), c.green(), c.blue(), al)); g.setColorAt(1, QColor(c.red(), c.green(), c.blue(), 0))
            p.fillRect(self.rect(), g)


class Rail(QFrame):
    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(theme.col("panel", 235)); p.setPen(QPen(theme.col("border"), 1))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 22, 22)


class TalkButton(QAbstractButton):
    """Round push-to-talk button. Shows the REAL mic state (off / on / listening / problem)."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(56, 56)
        self.setCursor(Qt.PointingHandCursor)
        self.state = "standby"
        self._t = 0.0
        self._timer = QTimer(self); self._timer.timeout.connect(self._tick); self._timer.start(40); gate(self, self._timer)
        self.set_state("standby")

    def set_state(self, s):
        self.state = s
        self.setToolTip({"off": "Microphone is off\nClick to turn it on and talk.", "standby": "Talk to Jarvis\nClick, or press the hotkey, then speak.",
                         "listening": "Listening…\nClick to stop.", "error": "Microphone problem\nClick to try again."}.get(s, "Talk"))
        self.update()

    def _tick(self):
        if self.state == "listening" and self.isVisible():
            self._t += 0.08; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        if self.state == "listening":
            import math
            k = (math.sin(self._t * 3) + 1) / 2
            c = theme.col("accent", int(70 * (1 - k)))
            p.setBrush(c); p.setPen(Qt.NoPen); p.drawEllipse(r.adjusted(-4 * k, -4 * k, 4 * k, 4 * k))
        if self.state in ("off", "error"):
            p.setBrush(theme.col("err", 40) if self.state == "error" else theme.col("hover")); p.setPen(QPen(theme.col("err" if self.state == "error" else "border"), 1.5))
            p.drawEllipse(r)
            p.drawPixmap(int(r.center().x() - 12), int(r.center().y() - 12), icons.pixmap("mic-off", theme.C["err"] if self.state == "error" else theme.C["muted"], 24))
        else:
            g = QLinearGradient(r.topLeft(), r.bottomRight()); g.setColorAt(0, theme.col("accent")); g.setColorAt(1, theme.col("accent2"))
            p.setBrush(g); p.setPen(Qt.NoPen); p.drawEllipse(r)
            p.drawPixmap(int(r.center().x() - 12), int(r.center().y() - 12), icons.pixmap("mic", "#FFFFFF", 24, 2.2))


class TitleBar(QWidget):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setFixedHeight(54)
        lay = QHBoxLayout(self); lay.setContentsMargins(20, 0, 10, 0); lay.setSpacing(8)
        self.logo = QLabel(); lay.addWidget(self.logo)
        self.name = QLabel(); self.name.setFont(theme.font(13, True)); lay.addWidget(self.name)
        lay.addSpacing(14)
        self.ai = Pill("AI", "muted"); self.mic = Pill("Mic", "muted")
        lay.addWidget(self.ai); lay.addWidget(self.mic)
        lay.addStretch(1)
        self.mute = IconButton("volume-2", "Jarvis's voice\nTurn spoken answers on or off. (Does not affect the microphone.)", 18, box=38); self.mute.setCheckable(True)
        self.island = IconButton("maximize", "Dynamic Island\nShow or hide the pill at the top of your screen.", 18, box=38); self.island.setCheckable(True)
        self.mn = IconButton("minus", "Minimize", 17, box=38)
        self.mx = IconButton("square", "Maximize", 15, box=38)
        self.cl = IconButton("x", "Hide to tray\nJarvis keeps listening in the background. Quit from the tray icon.", 17, box=38, danger=True)
        for b in (self.mute, self.island, self.mn, self.mx, self.cl):
            lay.addWidget(b)
        self.mn.clicked.connect(win.showMinimized)
        self.mx.clicked.connect(self.toggle_max)
        self.cl.clicked.connect(win.hide)
        self._drag = None
        self.refresh()

    def refresh(self):
        from Frontend.GUI import appicon
        self.logo.setPixmap(appicon.pixmap(26))
        self.name.setText(Config.assistant_name())
        self.name.setStyleSheet(f"color:{theme.C['text']};")
        for b in (self.mute, self.island, self.mn, self.mx, self.cl):
            b.refresh()

    def toggle_max(self):
        self.win.showNormal() if self.win.isMaximized() else self.win.showMaximized()

    def mouseDoubleClickEvent(self, e):
        self.toggle_max()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPos() - self.win.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton and not self.win.isMaximized():
            self.win.move(e.globalPos() - self._drag)

    def mouseReleaseEvent(self, e):
        self._drag = None


class MainWindow(QMainWindow):
    commandRequested = pyqtSignal(str)
    quietCommand = pyqtSignal(str)
    micRequested = pyqtSignal()
    settingsApplied = pyqtSignal()
    islandToggled = pyqtSignal(bool)
    iconChanged = pyqtSignal()              # the app icon changed (main.py updates the taskbar and tray)
    featureEvent = pyqtSignal(str, str, str)   # a feature finished downloading / failed (from a worker thread -> toast)
    localEvent = pyqtSignal(str, str)          # the local AI engine was blocked by Windows / a trusted build was found

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.setWindowTitle("JARVIS")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Window)
        self._fit_to_screen()
        central = Backdrop(); self.setCentralWidget(central)
        try:
            from PyQt5.QtWidgets import QApplication
            from Frontend.GUI.widgets import install_auto_tips
            self._autotips = install_auto_tips(QApplication.instance())
        except Exception:
            pass
        outer = QVBoxLayout(central); outer.setContentsMargins(0, 0, 0, 0); outer.setSpacing(0)
        self.title = TitleBar(self); outer.addWidget(self.title)
        body = QHBoxLayout(); body.setContentsMargins(14, 0, 0, 14); body.setSpacing(10); outer.addLayout(body, 1)

        self.rail = Rail(); self.rail.setFixedWidth(228)
        rl = QVBoxLayout(self.rail); rl.setContentsMargins(12, 14, 12, 12); rl.setSpacing(2)
        # app header: badge, name, live AI status
        head = QHBoxLayout(); head.setSpacing(10); head.setContentsMargins(4, 0, 0, 6)
        self.app_tile = IconTile("zap", theme.C["accent"], 34)
        head.addWidget(self.app_tile)
        hc = QVBoxLayout(); hc.setSpacing(0)
        self.app_name = QLabel(Config.assistant_name() or "Jarvis"); self.app_name.setFont(theme.font(12, True))
        self.app_sub = QLabel("Starting…"); self.app_sub.setProperty("role", "muted"); self.app_sub.setFont(theme.font(8.5))
        hc.addWidget(self.app_name); hc.addWidget(self.app_sub); head.addLayout(hc, 1)
        self.rail_head = QWidget(); self.rail_head.setLayout(head); rl.addWidget(self.rail_head)
        # search (Ctrl+K): pages and settings
        self.search = QLineEdit(); self.search.setPlaceholderText("Search            Ctrl K"); self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Search\nType a page or a setting (microphone, PIN, theme ...) and press Enter.")
        self.search.returnPressed.connect(self._search)
        rl.addWidget(self.search); rl.addSpacing(6)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=lambda: (self.search.setFocus(), self.search.selectAll()))
        self.nav = [None] * len(PAGES)
        self.group_labels = []
        for gname, keys in GROUPS:
            gl = QLabel(gname.upper()); gl.setFont(theme.font(8, True)); gl.setProperty("role", "section"); gl.setContentsMargins(10, 8, 0, 2)
            rl.addWidget(gl); self.group_labels.append(gl)
            for key in keys:
                i = KEYS.index(key)
                _, label, ic, tip = PAGES[i]
                b = SideNavButton(ic, label, tip, TILE[key]); b.set_compact(False)
                b.clicked.connect(lambda _=False, k=i: self.go(k)); rl.addWidget(b, 0, Qt.AlignHCenter); self.nav[i] = b
        rl.addStretch(1)
        foot = QHBoxLayout(); foot.setSpacing(10); foot.setContentsMargins(0, 0, 0, 0)
        self.talk = TalkButton(); self.talk.clicked.connect(self.micRequested.emit)
        foot.addWidget(self.talk)
        self.foot_txt = QLabel(f"Talk to {Config.assistant_name() or 'Jarvis'}\nCtrl+Shift+Space  ·  v{VERSION}"); self.foot_txt.setProperty("role", "muted")
        self.foot_txt.setFont(theme.font(8.5))
        foot.addWidget(self.foot_txt, 1)
        self.rail_foot = QWidget(); self.rail_foot.setLayout(foot); rl.addWidget(self.rail_foot)
        self._compact = None
        body.addWidget(self.rail)

        col = QVBoxLayout(); col.setContentsMargins(0, 0, 0, 0); col.setSpacing(0); body.addLayout(col, 1)
        self.banner = QFrame(); self.banner.setFixedHeight(46)
        bl = QHBoxLayout(self.banner); bl.setContentsMargins(26, 0, 18, 0)
        self.banner_ic = QLabel(); self.banner_txt = QLabel(); self.banner_txt.setFont(theme.font(10, True))
        self.banner_btn = QPushButton("Set up AI"); self.banner_btn.setProperty("kind", "primary"); self.banner_btn.setCursor(Qt.PointingHandCursor)
        self.banner_btn.setToolTip("Set up AI\nJarvis' own offline AI (free, about 430 MB), or a free Groq key for the cloud.")
        self.banner_btn.clicked.connect(lambda: self.go(KEYS.index("localai")))
        bl.addWidget(self.banner_ic); bl.addWidget(self.banner_txt, 1); bl.addWidget(self.banner_btn)
        col.addWidget(self.banner)
        self.stack = QStackedWidget(); col.addWidget(self.stack, 1)

        self.grip = QSizeGrip(self); self.grip.setFixedSize(16, 16)
        self.toasts = ToastHost(self)
        self.settings = SettingsPage(engine)
        self._make_pages()
        self.stack.addWidget(self.settings)         # last page
        self.settings.saved.connect(self._settings_saved)
        self.settings.themePreview.connect(self._theme_preview)
        self.settings.goDevice.connect(lambda: self.go(KEYS.index("device")))
        self.settings.goLocalAI.connect(lambda: self.go(KEYS.index("localai")))
        self.featureEvent.connect(self._feature_event)
        Features.listeners.append(lambda fid, ev, text: self.featureEvent.emit(fid, ev, text))
        from Backend.ai import LocalLLM as _L
        self.localEvent.connect(self._local_event)
        _L.listeners.append(lambda ev, text: self.localEvent.emit(ev, text))
        self.settings.goCustomize.connect(lambda: self.go(KEYS.index("customize")))
        QTimer.singleShot(2500, self._install_transfer_panel)     # v5.9.1: file progress between PC and phone
        self.settings.toast.connect(self.toasts.show_toast)

        self.title.mute.toggled.connect(self._mute)
        self.title.island.toggled.connect(self._island)
        self.title.mic.clicked.connect(lambda: engine.set_mic(not engine.hub.enabled))
        self.title.mic.setToolTip("Microphone\nClick to turn the microphone on or off. This is the master switch.")
        self.title.ai.clicked.connect(lambda: (self.go(KEYS.index("localai")) if not [n for n in LLM.order("chat") if LLM.PROVIDERS[n].configured()] else (self.go(SETTINGS_I), self.settings._goto("ai"))))

        e = engine
        e.stateChanged.connect(self._state)
        from Backend.core import Power as _Power                   # v5.9.7: Efficiency mode while idle and out of sight
        e.stateChanged.connect(_Power.set_busy)
        e.micStateChanged.connect(self._mic)
        e.levelChanged.connect(lambda v: (self.home.orb.set_level(v), self.chat.on_level(v)))
        e.userSaid.connect(self._user)
        e.assistantSaid.connect(self._result)
        e.notify.connect(self.toasts.show_toast)
        e.activity.connect(self.home.add_activity)
        e.gotoPage.connect(lambda k: self.go(KEYS.index(k)) if k in KEYS else None)
        e.aiHealth.connect(lambda snap: self.refresh_status())

        e.mutedChanged.connect(self._muted_changed)                                       # the island's speaker button and this one stay in step
        self.title.mute.blockSignals(True); self.title.mute.setChecked(engine.muted); self.title.mute.set_name("volume-x" if engine.muted else "volume-2")
        self.title.mute.blockSignals(False)
        self.title.island.setChecked(Config.flag("IslandEnabled", True))
        self._mic(engine.hub.state, "")
        self.go(0)
        self.refresh_status()
        self._t = QTimer(self); self._t.timeout.connect(self.refresh_status); self._t.start(5000); gate(self, self._t, on_show=self.refresh_status)

    # --------------------------------------------------------------- pages
    def _make_pages(self):
        """(Re)create every page except Settings (so a theme change restyles them cleanly)."""
        cur = self.stack.currentIndex() if self.stack.count() else 0
        for w in [self.stack.widget(i) for i in range(self.stack.count()) if self.stack.widget(i) is not getattr(self, "settings", None)]:
            self.stack.removeWidget(w); w.deleteLater()
        e = self.engine
        self.home, self.chat, self.control = HomePage(e), ChatPage(e), ControlPage(e)
        self.device, self.skills, self.customize = DevicePage(e), SkillsPage(), CustomizePage(e)
        self.productivity = ProductivityPage(e)
        self.brain, self.phone = BrainPage(e), PhonePage(e)
        self.localai = LocalAIPage(e)
        for pg in (self.home, self.chat, self.productivity, self.brain, self.phone, self.localai, self.control, self.device, self.skills, self.customize):
            self.stack.addWidget(pg)
        if getattr(self, "settings", None) is not None:
            self.stack.addWidget(self.settings)
        self.customize.orbChosen.connect(lambda _k: self.home.replace_orb())
        self.customize.islandLookChanged.connect(self.settingsApplied.emit)
        self.customize.iconChanged.connect(self._icon_changed)
        self.customize.goSettings.connect(lambda key: (self.go(SETTINGS_I), self.settings._goto(key)))
        self.customize.themeChanged.connect(self._theme_from_customize)
        self.home.micClicked.connect(self.micRequested.emit)
        self.chat.micClicked.connect(self.micRequested.emit)
        self.home.commandRequested.connect(self.quietCommand.emit)
        self.chat.sendRequested.connect(self.commandRequested.emit)
        self.skills.commandRequested.connect(lambda t: (self.go(1), self.commandRequested.emit(t)))
        self.control.toast.connect(self.toasts.show_toast)
        self.productivity.toast.connect(self.toasts.show_toast)
        self.localai.toast.connect(self.toasts.show_toast)
        self.device.toast.connect(self.toasts.show_toast)
        self.brain.toast.connect(self.toasts.show_toast)
        self.phone.toast.connect(self.toasts.show_toast)
        self.phone.goSettings.connect(lambda: (self.go(SETTINGS_I), self.settings._goto("link")))
        self.device.goSettings.connect(lambda: (self.go(SETTINGS_I), self.settings._goto("ai")))
        self.home.set_state(self.engine.state)
        self.chat.on_mic(self.engine.hub.state)
        self.stack.setCurrentIndex(cur)

    def _local_event(self, event, text):
        level = {"blocked": "warn", "still_blocked": "warn", "unblocked": "success"}.get(event)
        if level:
            self.toasts.show_toast(level, "Offline AI", text)
        try:
            self.localai._later()
        except Exception:
            pass

    def _install_transfer_panel(self, tries=0):
        try:
            from Frontend.GUI import transfer_panel
            if transfer_panel.install() is None and tries < 20:      # the link starts a little after the window
                QTimer.singleShot(5000, lambda: self._install_transfer_panel(tries + 1))
        except Exception:
            pass

    def _feature_event(self, fid, event, text):
        f = Features.get(fid)
        title = f.title if f else "Download"
        if event == "ready":
            self.toasts.show_toast("success", title, "Ready to use.")
            self.localai.rebuild()
        elif event == "failed":
            self.toasts.show_toast("error", title, (text or "Something went wrong.")[:160])
            self.localai.rebuild()

    def _icon_changed(self):
        """The app icon was changed in Customize: update the title bar and tell main.py (tray / taskbar)."""
        self.title.refresh()
        self.iconChanged.emit()

    def go_page(self, key):
        if key in KEYS:
            self.go(KEYS.index(key))

    def go(self, i):
        self.stack.setCurrentIndex(i)
        for k, b in enumerate(self.nav):
            b.setChecked(k == i)
        if i == 1:
            self.chat.focus_input()

    def resizeEvent(self, e):
        self.grip.move(self.width() - 18, self.height() - 18)
        self._fit_rail()
        super().resizeEvent(e)

    def _fit_rail(self):
        """Wide window: the full sidebar. Narrow window: a slim rail of icon tiles."""
        compact = self.width() < 1060
        if compact == self._compact:
            return
        self._compact = compact
        self.rail.setFixedWidth(84 if compact else 228)
        for b in self.nav:
            b.set_compact(compact)
        for w in [self.search, self.foot_txt, self.app_sub, self.app_name] + self.group_labels:
            w.setVisible(not compact)

    def _search(self):
        """Enter in the sidebar search: a page whose name matches, else Settings with the words searched."""
        q = self.search.text().strip().lower()
        if not q:
            return
        for i, (key, label, _ic, tip) in enumerate(PAGES):
            if q in label.lower() or q == key or q in tip.split("\n")[0].lower():
                self.go(i); self.search.clear(); return
        self.go(SETTINGS_I)
        self.settings.search.setText(self.search.text().strip())
        self.search.clear()

    # ---------------------------------------------------------- status
    def refresh_status(self):
        snap = Health.snapshot()
        names = [n for n in LLM.order("chat") if LLM.PROVIDERS[n].configured()]
        working = [n for n in names if not Health.cooling(n) and snap.get(n, {}).get("consecutive", 0) == 0]
        setup = LLM._setup_busy()
        if not names and setup:
            self.title.ai.set(f"AI · setting up {setup}", "accent"); tip = "Jarvis is downloading its own offline AI in the background.\nCommands like apps, volume and timers already work."
        elif not names:
            self.title.ai.set("AI not set up", "warn"); tip = "No AI is connected yet.\nClick to set up Jarvis' offline AI or add a free key."
        elif working:
            self.title.ai.set("AI · " + LLM.NAMES[working[0]].split(" ")[0], "ok")
            tip = "AI is working.\n" + ", ".join(LLM.NAMES[n] for n in working) + " ready. Click for details."
        else:
            self.title.ai.set("AI problem", "err")
            bad = names[0]; tip = f"{LLM.NAMES[bad]}: {snap.get(bad, {}).get('last_error', 'not responding')[:120]}\nClick to fix."
        self.title.ai.setToolTip(tip)
        try:
            from Backend.ai import LocalLLM as _L
            blocked = _L.engine.blocked()
            self.app_sub.setText("Offline AI blocked by Windows" if blocked else f"Setting up AI · {setup}" if setup else
                                 ("AI ready · " + LLM.NAMES[working[0]].split(" (")[0]) if working else "AI needs attention" if names else "AI not set up")
            self.nav[KEYS.index("localai")].badge = "!" if blocked else ""
            self.nav[KEYS.index("localai")].update()
        except Exception:
            pass
        self.banner.setVisible(not names)
        if not names:
            c = theme.C["warn"]
            self.banner.setStyleSheet(f"QFrame{{background:{QColor(c).name()}22; border-bottom:1px solid {c};}} QLabel{{background:transparent;}}")
            self.banner_ic.setPixmap(icons.pixmap("alert-triangle", c, 18))
            if setup:
                c = theme.C["accent"]
                self.banner.setStyleSheet(f"QFrame{{background:{QColor(c).name()}22; border-bottom:1px solid {c};}} QLabel{{background:transparent;}}")
                self.banner_ic.setPixmap(icons.pixmap("download", c, 18))
                self.banner_txt.setText(f"Setting up Jarvis' offline AI ({setup}). It downloads once in the background - apps, volume and timers already work.")
                self.banner_btn.setText("View")
            else:
                self.banner_txt.setText("AI isn't set up. Apps, windows, volume, timers and screenshots still work - set up the offline AI (free) or add a key to chat.")
                self.banner_btn.setText("Set up AI")

    def _mic(self, state, detail):
        text, key = {"off": ("Mic off", "muted"), "standby": ("Mic on", "ok"), "listening": ("Listening…", "accent"), "error": ("Mic problem", "err")}.get(state, ("Mic", "muted"))
        self.title.mic.set(text, key)
        tip = {"off": "Microphone is off\nNothing is being heard. Click to turn it on.", "standby": f"Microphone is on\nWaiting for “{Config.wake_words()[0].title()}”. {detail.replace('Using ', 'Using: ')}",
               "listening": "Listening for your command…", "error": f"Microphone problem\n{detail}\nClick to switch it off and on again."}.get(state, "")
        self.title.mic.setToolTip(tip)
        self.talk.set_state(state)
        self.chat.on_mic(state)

    def _state(self, s):
        self.home.set_state(s); self.chat.on_state(s)

    def _user(self, text, source):
        self.chat.on_user(text, source); self.home.set_live(f"“{text}”")

    def _result(self, r):
        island_on = Config.flag("IslandEnabled", True)
        self.chat.on_result(r, auto=not island_on)        # the island owns the browser countdown when it is enabled
        self.home.set_live(r.text)

    def _fit_to_screen(self):
        """Default size 1380 x 860, but never bigger than the display it opens on (a smaller or highly scaled display made Windows refuse the
        geometry and log 'Unable to set geometry'): the size and the minimum size are clamped to the usable area."""
        from PyQt5.QtGui import QGuiApplication, QCursor
        scr = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        a = scr.availableGeometry()
        w, h = min(1380, a.width() - 24), min(860, a.height() - 24)
        self.setMinimumSize(min(1060, w), min(700, h))
        self.resize(w, h)
        self.move(a.left() + (a.width() - w) // 2, a.top() + (a.height() - h) // 2)

    def _mute(self, muted):
        self.engine.set_muted(muted)
        self.title.mute.set_name("volume-x" if muted else "volume-2")

    def _muted_changed(self, muted):
        b = self.title.mute
        b.blockSignals(True); b.setChecked(muted); b.blockSignals(False)
        b.set_name("volume-x" if muted else "volume-2")

    def _island(self, on):
        Config.save({"IslandEnabled": "On" if on else "Off"})
        self.islandToggled.emit(on)

    def _settings_saved(self):
        self.apply_theme()
        self.toasts.show_toast("success", "Settings saved", "Your changes are active.")
        self.refresh_status()
        self.settingsApplied.emit()

    def _theme_from_customize(self, mode, accent, size):
        """Customize › Theme saved it already; keep Settings' own controls in step so a later Save there doesn't undo it."""
        for k, v in (("ThemeMode", mode), ("Accent", accent), ("FontSize", size)):
            try:
                self.settings.f[k][0].set(v)
            except Exception:
                pass
        self._theme_preview(mode, accent, size)

    def _theme_preview(self, mode, accent, size):
        theme.apply(mode, accent, size)
        self.apply_theme()

    def apply_theme(self):
        QApplication.instance().setStyleSheet(theme.stylesheet())
        QApplication.instance().setFont(theme.font())
        self.title.refresh()
        self._make_pages()
        self.settings.refresh_theme()
        for b in self.nav:
            b.update()
        self.talk.update(); self.rail.update(); self.update()
        for w in self.findChildren(QWidget):
            w.update()

    def changeEvent(self, e):
        super().changeEvent(e)
        try:
            from PyQt5.QtCore import QEvent
            if e.type() == QEvent.WindowStateChange:
                from Backend.core import Power
                Power.set_window_visible(self.isVisible() and not self.isMinimized())
        except Exception:
            pass

    def hideEvent(self, e):
        super().hideEvent(e)
        from Backend.core import Power
        Power.set_window_visible(False)

    def showEvent(self, e):
        super().showEvent(e)
        from Backend.core import Power
        Power.set_window_visible(not self.isMinimized())

    def closeEvent(self, e):
        e.ignore(); self.hide()    # close hides to the tray; Quit lives in the tray menu
