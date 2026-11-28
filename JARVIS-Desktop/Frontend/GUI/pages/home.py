# -*- coding: utf-8 -*-
"""HOME: dashboard - system gauges, the centre orb, quick actions, activity and timers/reminders.
Columns scroll instead of overlapping, and a compact layout kicks in on short windows (e.g. 1366x768)."""
import datetime
import os
import threading
import time

import psutil
from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QFont, QGuiApplication
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from Backend.core import Config
from Backend.system import SystemControl
from Frontend.GUI import icons, theme
from Frontend.GUI.visuals.cards import LevelCard
from Frontend.GUI.flow import FlowLayout
from Frontend.GUI.widgets import Card, Gauge, IconButton, Sparkline, Spinner, _STATE_LABEL, make_orb
from Frontend.GUI.idle import gate

COMPACT_BELOW = 800        # window height (px) under which the compact layout is used


def _lbl(text="", pt=None, bold=False, role=None, color=None):
    l = QLabel(text)
    l.setFont(theme.font(pt, bold))
    if role:
        l.setProperty("role", role)
    if color:
        l.setStyleSheet(f"color:{theme.C[color]}; background:transparent;")
    return l


class ElideLabel(QLabel):
    """A label that shrinks and shows “…” instead of forcing its column wider."""

    def __init__(self, text="", pt=None, bold=False):
        super().__init__(text)
        self.setFont(theme.font(pt, bold))
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(20)
        self.setStyleSheet("background:transparent;")

    def paintEvent(self, _):
        from PyQt5.QtGui import QPainter
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()) if False else __import__("PyQt5.QtGui", fromlist=["QColor"]).QColor(theme.C["text"]))
        p.setFont(self.font())
        p.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width()))


def _scroll(widget, width):
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame); sa.setFixedWidth(width)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff); sa.setWidget(widget)
    widget.setStyleSheet("background:transparent;")
    return sa


class HomePage(QWidget):
    micClicked = pyqtSignal()
    commandRequested = pyqtSignal(str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self._compact = None
        self._tm_sig = None
        self._tm_labels = {}
        root = QHBoxLayout(self); root.setContentsMargins(22, 14, 14, 14); root.setSpacing(14)

        # ------------------------------------------------------------ left
        lw = QWidget(); left = QVBoxLayout(lw); left.setContentsMargins(0, 0, 8, 0); left.setSpacing(14)
        self.sysp = Card("System", "cpu")
        self.grid = QGridLayout(); self.grid.setSpacing(4)
        self.g_cpu, self.g_ram = Gauge("CPU", "accent"), Gauge("RAM", "accent2")
        self.g_disk, self.g_x = Gauge("DISK", "warn"), Gauge("GPU", "ok")
        self.gauges = [self.g_cpu, self.g_ram, self.g_disk, self.g_x]
        self.sysp.body.addLayout(self.grid)
        self.batt = _lbl("", 9.5, color="muted")
        self.sysp.body.addWidget(self.batt)
        left.addWidget(self.sysp)
        self.ctlp = Card("Sound & display", "volume-2")           # real sliders: drag to change the system volume / brightness
        self.vol = LevelCard({"type": "level", "kind": "volume", "label": "Volume", "value": None})
        self.bri = LevelCard({"type": "level", "kind": "brightness", "label": "Brightness", "value": None})
        self.ctlp.body.addWidget(self.vol); self.ctlp.body.addSpacing(2); self.ctlp.body.addWidget(self.bri)
        left.addWidget(self.ctlp)
        self.netp = Card("Network", "activity")
        self.up_l, self.dn_l = _lbl("↑  Upload  0 KB/s", 10, True, color="ok"), _lbl("↓  Download  0 KB/s", 10, True, color="accent")
        self.up_s, self.dn_s = Sparkline("ok"), Sparkline("accent")
        for w in (self.dn_l, self.dn_s, self.up_l, self.up_s):
            self.netp.body.addWidget(w)
        left.addWidget(self.netp)
        self.disp = Card("Displays", "monitor")
        self.disp_list = QVBoxLayout(); self.disp_list.setSpacing(4)
        self.disp.body.addLayout(self.disp_list)
        left.addWidget(self.disp)
        left.addStretch(1)
        self.left_scroll = _scroll(lw, 360)
        root.addWidget(self.left_scroll)

        # ---------------------------------------------------------- center
        mid = self._mid = QVBoxLayout(); mid.setSpacing(4)
        self.clock = QLabel(); self.clock.setAlignment(Qt.AlignCenter)
        self.date = _lbl("", 11, False, role="muted"); self.date.setAlignment(Qt.AlignCenter)
        mid.addWidget(self.clock); mid.addWidget(self.date)
        self.orb = make_orb(); self.orb.clicked.connect(self.micClicked.emit)
        mid.addWidget(self.orb, 1)
        self.state_l = _lbl("Ready", 14, True, color="accent"); self.state_l.setAlignment(Qt.AlignCenter)
        self.live = _lbl("", 11, color="muted"); self.live.setAlignment(Qt.AlignCenter); self.live.setWordWrap(True)
        self.hint = _lbl("", 9.5, color="muted"); self.hint.setAlignment(Qt.AlignCenter)
        state_row = QHBoxLayout(); state_row.setSpacing(8); state_row.addStretch(1)
        self.state_spin = Spinner(18, "accent2")                       # loader: visible only while Jarvis is thinking
        state_row.addWidget(self.state_spin); state_row.addWidget(self.state_l); state_row.addStretch(1)
        mid.addLayout(state_row); mid.addWidget(self.live); mid.addWidget(self.hint)
        qa = Card("Quick actions", "zap")
        qa_host = QWidget(); row = FlowLayout(qa_host, 0, 4)          # wraps onto a second line on narrow windows
        actions = [("volume-x", "Mute / unmute\nToggle the computer's sound.", "toggle mute"), ("volume-1", "Volume down\nLower the volume a little.", "volume down"),
                   ("volume-2", "Volume up\nRaise the volume a little.", "volume up"), ("moon", "Brightness down\nDim the screen.", "brightness down"),
                   ("sun", "Brightness up\nBrighten the screen.", "brightness up"), ("skip-back", "Previous track\nGo back one song.", "previous track"),
                   ("play-circle", "Play / pause\nPause or resume the music or video.", "play pause"), ("skip-forward", "Next track\nSkip to the next song.", "next track"),
                   ("camera", "Screenshot\nCapture all your screens.", "take a screenshot"), ("monitor", "Show desktop\nMinimize everything.", "show desktop"),
                   ("lock", "Lock PC\nLock the computer.", "lock screen"), ("cloud", "Weather\nHear the weather.", "what's the weather")]
        self._qa_buttons = []
        for ic, tip, cmd in actions:
            b = IconButton(ic, tip, 20, box=40)
            b.clicked.connect(lambda _=False, c=cmd: self.commandRequested.emit(c))
            row.addWidget(b); self._qa_buttons.append(b)
        qa.body.addWidget(qa_host)
        mid.addWidget(qa)
        mw = QWidget(); mw.setLayout(mid)
        root.addWidget(mw, 1)

        # ----------------------------------------------------------- right
        rw = QWidget(); right = QVBoxLayout(rw); right.setContentsMargins(0, 0, 8, 0); right.setSpacing(14)
        act = Card("Activity", "list")
        self.act_box = QVBoxLayout(); self.act_box.setSpacing(6)
        act.body.addLayout(self.act_box)
        self.act_empty = _lbl("No activity yet. Say “Jarvis” and give me a command.", 10, role="muted"); self.act_empty.setWordWrap(True)
        self.act_box.addWidget(self.act_empty)
        act.body.addStretch(1)
        right.addWidget(act, 3)
        tp = Card("Timers & reminders", "clock")
        self.tm_box = QVBoxLayout(); self.tm_box.setSpacing(6)
        tp.body.addLayout(self.tm_box); tp.body.addStretch(1)
        right.addWidget(tp, 2)
        self.right_scroll = _scroll(rw, 350)
        root.addWidget(self.right_scroll)

        self.g_cpu.setToolTip("CPU load\nHow busy the processor is right now.")
        self.g_ram.setToolTip("Memory\nRAM currently in use.")
        self.g_disk.setToolTip("Disk\nSpace used on your main drive.")
        self.g_x.setToolTip("GPU or battery\nGraphics load (NVIDIA) or battery level.")
        self.orb.setToolTip("Talk to Jarvis\nClick to start or stop listening.")
        self._net_last = psutil.net_io_counters(); self._gpu = None
        self._tick = QTimer(self); self._tick.timeout.connect(self._update); self._tick.start(1000)
        self._gpu_t = QTimer(self); self._gpu_t.timeout.connect(self._poll_gpu); self._gpu_t.start(3000)
        gate(self, self._tick, self._gpu_t, on_show=self._update)
        self._apply_layout(self.height() < COMPACT_BELOW)
        self._update(); self._poll_gpu(); self.refresh_displays(); self.set_hint()

    # ------------------------------------------------------- responsive
    def resizeEvent(self, e):
        self._apply_layout(self.height() < COMPACT_BELOW)
        super().resizeEvent(e)

    def _apply_layout(self, compact):
        if compact == self._compact:
            return
        self._compact = compact
        while self.grid.count():
            self.grid.takeAt(0)
        for i, g in enumerate(self.gauges):
            g.compact = compact
            g.setMinimumSize(*((70, 84) if compact else (104, 112)))
            self.grid.addWidget(g, 0 if compact else i // 2, i if compact else i % 2)
        self.left_scroll.setFixedWidth(330 if compact else 360)
        self.right_scroll.setFixedWidth(320 if compact else 350)
        self.disp.setVisible(not compact)                    # the Displays page has this already
        self.sp_h = 40 if compact else 52
        self.up_s.setMinimumHeight(self.sp_h); self.dn_s.setMinimumHeight(self.sp_h)
        self.clock.setFont(theme.font(34 if compact else 46, weight=QFont.Light))
        self.clock.setStyleSheet(f"color:{theme.C['text']}; background:transparent;")
        self.orb.setMinimumSize(200 if compact else 240, 200 if compact else 240)

    def replace_orb(self, style=None):
        """Swap the centre visual live (used by the Customize page)."""
        old = self.orb
        i = self._mid.indexOf(old)
        new = make_orb(style)
        new.clicked.connect(self.micClicked.emit)
        new.setToolTip(old.toolTip())
        self._mid.insertWidget(i, new, 1)
        self._mid.removeWidget(old); old.hide(); old.deleteLater()
        self.orb = new
        n = 200 if self._compact else 240
        self.orb.setMinimumSize(n, n)
        self.orb.set_state(getattr(self, "_cur_state", "idle"))

    # --------------------------------------------------------------- live
    def set_hint(self):
        w = Config.wake_words()
        hk = Config.get("Hotkey", "ctrl+alt+j").upper().replace("+", " + ")
        self.hint.setText(f"Say “{' / '.join(x.title() for x in w[:2])}”   ·   press {hk}   ·   or click the orb")

    def set_state(self, state):
        self._cur_state = state
        self.orb.set_state(state)
        key = {"idle": "accent", "listening": "accent", "thinking": "accent2", "speaking": "accent", "error": "err"}[state]
        self.state_l.setText(_STATE_LABEL[state])
        self.state_l.setStyleSheet(f"color:{theme.C[key]}; background:transparent;")
        self.state_spin.start() if state == "thinking" else self.state_spin.stop()
        if state == "idle":
            QTimer.singleShot(2500, self._clear_live_if_idle)

    def _clear_live_if_idle(self):
        try:                                      # the page may have been rebuilt (theme change) while the timer ran
            if self.engine.state == "idle":
                self.live.setText("")
        except RuntimeError:
            pass

    def set_live(self, text):
        self.live.setText(text if len(text) < 90 else text[:88] + "…")

    def _poll_gpu(self):
        self._gpu = SystemControl.gpu_percent_cached()            # never blocks: one background poller owns the real reading

    def _update(self):
        n = datetime.datetime.now()
        self.clock.setText(n.strftime("%H:%M"))
        self.date.setText(n.strftime("%A, %d %B %Y"))
        self.g_cpu.set_value(psutil.cpu_percent())
        vm = psutil.virtual_memory()
        self.g_ram.set_value(vm.percent, f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.0f} GB")
        try:
            d = psutil.disk_usage(os.path.abspath(os.sep))
            self.g_disk.set_value(d.percent, f"{d.used / 2**30:.0f}/{d.total / 2**30:.0f} GB")
        except Exception:
            self.g_disk.set_value(None)
        b = psutil.sensors_battery()
        if self._gpu is not None:
            self.g_x.label = "GPU"; self.g_x.set_value(self._gpu)
        elif b:
            self.g_x.label = "BATTERY"; self.g_x.set_value(b.percent, "charging" if b.power_plugged else "")
        else:
            self.g_x.label = "GPU"; self.g_x.set_value(None)
        self.batt.setText(f"Battery {b.percent:.0f}% {'· charging' if b.power_plugged else ''}" if b else "")
        cur = psutil.net_io_counters()
        up, dn = (cur.bytes_sent - self._net_last.bytes_sent) / 1024, (cur.bytes_recv - self._net_last.bytes_recv) / 1024
        self._net_last = cur
        self.up_s.push(up); self.dn_s.push(dn)
        fmt = lambda v: f"{v:,.0f} KB/s" if v < 1024 else f"{v / 1024:.1f} MB/s"
        self.up_l.setText(f"↑  Upload  {fmt(up)}"); self.dn_l.setText(f"↓  Download  {fmt(dn)}")
        self._refresh_timers()

    # ------------------------------------------------ timers & reminders
    def _refresh_timers(self):
        sched = self.engine.scheduler
        timers, rems = sched.active_timers()[:3], sched.upcoming()[:4]
        sig = (tuple(t["id"] for t in timers), tuple(r["id"] for r in rems))
        if sig != self._tm_sig:                              # rebuild only when the list changes (no flicker, buttons stay clickable)
            self._tm_sig, self._tm_labels = sig, {}
            while self.tm_box.count():
                it = self.tm_box.takeAt(0)
                if it.widget():
                    it.widget().deleteLater()
            for t in timers:
                w = QWidget(); r = QHBoxLayout(w); r.setContentsMargins(0, 0, 0, 0); r.setSpacing(6)
                ic = QLabel(); ic.setPixmap(icons.pixmap("clock", theme.C["warn"], 16)); r.addWidget(ic)
                r.addWidget(ElideLabel(t["label"], 10.5), 1)
                tl = _lbl("", 12, True, color="warn"); self._tm_labels[t["id"]] = tl; r.addWidget(tl)
                b = IconButton("x", "Stop timer\nStop this countdown.", 14, box=28); b.clicked.connect(lambda _=False, i=t["id"]: (sched.stop_timer(i), self._refresh_timers()))
                r.addWidget(b); self.tm_box.addWidget(w)
            for rm in rems:
                w = QWidget(); r = QHBoxLayout(w); r.setContentsMargins(0, 0, 0, 0); r.setSpacing(6)
                ic = QLabel(); ic.setPixmap(icons.pixmap("bell", theme.C["accent"], 16)); r.addWidget(ic)
                tx = ElideLabel(rm["text"], 10.5); tx.setToolTip(f"{rm['text']}\nDue {rm['when'].replace('T', ' ')}"); r.addWidget(tx, 1)
                dl = _lbl(rm["when"][5:].replace("T", " "), 9, role="muted"); dl.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred); r.addWidget(dl)
                b = IconButton("check-circle", "Mark done\nI've handled this. It stays in your reminders file - nothing is deleted.", 15, box=28)
                b.clicked.connect(lambda _=False, i=rm["id"]: (sched.mark_done(i), self._refresh_timers()))
                r.addWidget(b); self.tm_box.addWidget(w)
            if not timers and not rems:
                self.tm_box.addWidget(_lbl("Nothing scheduled. Try “set a timer for 10 minutes”.", 10, role="muted"))
        for t in timers:
            lab = self._tm_labels.get(t["id"])
            if lab is not None:
                left = max(0, int(t["ends"] - time.time()))
                lab.setText(f"{left // 60:02d}:{left % 60:02d}")

    def refresh_displays(self):
        while self.disp_list.count():
            it = self.disp_list.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        screens = sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))
        prim = QGuiApplication.primaryScreen()
        for i, s in enumerate(screens, 1):
            g = s.geometry(); dpr = s.devicePixelRatio()
            w = QWidget(); r = QHBoxLayout(w); r.setContentsMargins(0, 0, 0, 0)
            ic = QLabel(); ic.setPixmap(icons.pixmap("monitor", theme.C["accent"] if s is prim else theme.C["muted"], 16)); r.addWidget(ic)
            r.addWidget(_lbl(f"Display {i}" + ("  ★" if s is prim else ""), 10.5, s is prim)); r.addStretch()
            r.addWidget(_lbl(f"{int(g.width() * dpr)}×{int(g.height() * dpr)}", 9.5, role="muted"))
            self.disp_list.addWidget(w)

    # ----------------------------------------------------------- activity
    def add_activity(self, icon, text, ok=True):
        if self.act_empty is not None:
            self.act_empty.hide(); self.act_empty.deleteLater(); self.act_empty = None
        w = QFrame(); r = QHBoxLayout(w); r.setContentsMargins(0, 2, 0, 2); r.setSpacing(10)
        ic = QLabel(); ic.setPixmap(icons.pixmap(icon if icons.exists(icon) else "check-circle", theme.C["ok" if ok else "err"], 16))
        ic.setFixedWidth(18); r.addWidget(ic, 0, Qt.AlignTop)
        t = _lbl(text, 10); t.setWordWrap(True); r.addWidget(t, 1)
        r.addWidget(_lbl(datetime.datetime.now().strftime("%H:%M"), 9, role="muted"), 0, Qt.AlignTop)
        self.act_box.insertWidget(0, w)
        while self.act_box.count() > 7:
            old = self.act_box.takeAt(self.act_box.count() - 1)
            if old.widget():
                old.widget().deleteLater()

    def refresh_theme(self):
        for b in self._qa_buttons:
            b.refresh()
        self.clock.setStyleSheet(f"color:{theme.C['text']}; background:transparent;")
        self.set_hint()
