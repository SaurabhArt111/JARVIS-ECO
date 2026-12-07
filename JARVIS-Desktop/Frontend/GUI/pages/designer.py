# -*- coding: utf-8 -*-
"""Customize page building blocks:

    OrbOptionsCard   - every option of the selected orb, generated from orbopts.SCHEMA, with presets and "Reset to defaults".
                       Changes reach every orb on screen immediately (Home page, previews, the island).
    IslandDesigner   - how the Dynamic Island looks and behaves (shape, idle display, listening look, sizes, collapse time ...)
                       with a live preview of Idle / Music / Listening / Chat drawn by the island's own shape code.
"""
import math
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (QColorDialog, QHBoxLayout, QLabel, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget)

from Backend.core import Config
from Frontend.GUI.island import islandwidgets
from Frontend.GUI.visuals import orbopts
from Frontend.GUI import theme
from Frontend.GUI.flow import FlowLayout
from Frontend.GUI.pages.settings import Segmented
from Frontend.GUI.widgets import Card, Switch

PRESETS = {
    "Glass": [("Floating sheets (new)", {"look": "Sheets", "bubble": False, "ribbon": "Flow", "fringe": True}),
              ("Glass bead (classic)", {"look": "Classic", "bubble": True, "ribbon": "Flow", "fringe": True}),
              ("Sheets in a bead", {"look": "Sheets", "bubble": True, "ribbon": "Flow", "fringe": True}),
              ("Equaliser", {"ribbon": "Bars", "bubble": False}),
              ("Thin line", {"ribbon": "Line", "bubble": False, "thickness": 80})],
    "Particles": [("Classic dark stage", {"background": "Black", "count": 700, "color": "Accent"}),
                  ("Floating sphere", {"background": "Transparent", "count": 700}),
                  ("Dense & fast", {"count": 1100, "spin": 200, "dot": 80}),
                  ("Rainbow", {"color": "Rainbow", "background": "Black"})],
    "Aura": [("Liquid glass", {"palette": "Accent", "blobs": 4, "shine": True, "sparks": True}),
             ("Aurora", {"palette": "Aurora", "blobs": 5}),
             ("Sunset", {"palette": "Sunset", "blobs": 4}),
             ("Calm", {"palette": "Ocean", "blobs": 3, "sparks": False, "ripples": False, "speed": 60})],
    "Reactor": [("Full reactor", {"rings": 3, "ticks": True, "bars": True, "core": "Glow"}),
                ("Minimal", {"rings": 1, "ticks": False, "bars": False, "core": "Hollow"}),
                ("Solid core", {"core": "Solid", "rings": 2})],
}


def _drop(w):
    """Remove a widget NOW (hide + detach) - deleteLater alone leaves it painted until the event loop gets to it."""
    if w is not None:
        from Frontend.GUI.widgets import discard
        discard(w)


def _muted(text, size=9):
    l = QLabel(text)
    l.setProperty("role", "muted")
    l.setFont(theme.font(size))
    l.setWordWrap(True)
    return l


class _Slider(QWidget):
    changed = pyqtSignal(int)

    def __init__(self, lo, hi, value, unit="", width=210):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.s = QSlider(Qt.Horizontal)
        self.s.setRange(lo, hi)
        self.s.setValue(int(value))
        self.s.setFixedWidth(width)
        self.unit = unit
        self.val = QLabel(f"{int(value)}{unit}")
        self.val.setMinimumWidth(48)
        self.val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.val.setFont(theme.font(9.5, True))
        lay.addWidget(self.s)
        lay.addWidget(self.val)
        self.s.valueChanged.connect(self._ch)

    def _ch(self, v):
        self.val.setText(f"{v}{self.unit}")
        self.changed.emit(v)

    def set(self, v):
        self.s.blockSignals(True)
        self.s.setValue(int(v))
        self.s.blockSignals(False)
        self.val.setText(f"{int(v)}{self.unit}")


class _ColorButton(QPushButton):
    changed = pyqtSignal(str)

    def __init__(self, value):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(92, 30)
        self.value = value
        self.clicked.connect(self._pick)
        self._paint()

    def _paint(self):
        c = QColor(self.value)
        fg = "#000" if c.lightness() > 140 else "#FFF"
        self.setText(self.value.upper())
        self.setStyleSheet(f"QPushButton{{background:{self.value}; color:{fg}; border:1px solid {theme.C['border']}; border-radius:15px; font-weight:600;}}")

    def set(self, v):
        self.value = v
        self._paint()

    def _pick(self):
        from Frontend.GUI import dialogs
        c = dialogs.pick_color(self, self.value)
        if c:
            self.value = c
            self._paint()
            self.changed.emit(self.value)


def _row(title, tip, control):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 3, 0, 3)
    lay.setSpacing(14)
    left = QVBoxLayout()
    left.setSpacing(1)
    t = QLabel(title)
    t.setFont(theme.font(10.5, True))
    left.addWidget(t)
    if tip:
        left.addWidget(_muted(tip, 8.5))
    lay.addLayout(left, 1)
    lay.addWidget(control, 0, Qt.AlignRight | Qt.AlignVCenter)
    return w


# ======================================================================================== orb options
class OrbOptionsCard(Card):
    def __init__(self):
        super().__init__("Customize this orb", "sliders")
        self.style = "Glass"
        self.controls = {}
        self.pre = QWidget()
        self.pre_l = FlowLayout(self.pre, 0, 8)
        self.pre.setLayout(self.pre_l)
        self.body.addWidget(self.pre)
        self.form = QVBoxLayout()
        self.form.setSpacing(2)
        self.body.addLayout(self.form)
        foot = QHBoxLayout()
        self.reset_btn = QPushButton("Reset to defaults")
        self.reset_btn.setProperty("kind", "ghost")
        self.reset_btn.setCursor(Qt.PointingHandCursor)
        self.reset_btn.setToolTip("Reset to defaults\nPuts every option of this orb back to how it came. Nothing else changes.")
        self.reset_btn.clicked.connect(self._reset)
        foot.addWidget(self.reset_btn)
        foot.addStretch(1)
        self.body.addLayout(foot)
        orbopts.bus.changed.connect(self._external)
        self.set_style("Glass")

    def set_style(self, style):
        self.style = style
        self.set_title(f"Customize the {style} orb")
        while self.pre_l.count():
            it = self.pre_l.takeAt(0)
            _drop(it.widget())
        for name, vals in PRESETS.get(style, []):
            b = QPushButton(name)
            b.setProperty("kind", "chip")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(f"{name}\nApply this preset. You can still tweak every option afterwards.")
            b.clicked.connect(lambda _=False, v=vals: self._preset(v))
            self.pre_l.addWidget(b)
        while self.form.count():
            it = self.form.takeAt(0)
            _drop(it.widget())
        self.controls = {}
        cur = orbopts.get(style)
        for o in orbopts.SCHEMA[style]:
            k, kind, val = o["key"], o["kind"], cur[o["key"]]
            if kind == "choice":
                c = Segmented(o["options"], val)
                c.changed.connect(lambda v, key=k: self._set(key, v))
            elif kind == "switch":
                c = Switch(bool(val))
                c.toggled.connect(lambda v, key=k: self._set(key, bool(v)))
            elif kind == "slider":
                c = _Slider(o["lo"], o["hi"], val, o.get("unit", ""))
                c.changed.connect(lambda v, key=k: self._set(key, int(v)))
            else:
                c = _ColorButton(val)
                c.changed.connect(lambda v, key=k: self._set(key, v))
            self.controls[k] = c
            row = _row(o["label"], o.get("tip", ""), c)
            self.form.addWidget(row)
            row.setProperty("opt", k)
        self._visibility()

    def _visibility(self):
        """Hide options that do not matter right now (the custom colour only when 'Custom' is chosen)."""
        cur = orbopts.get(self.style)
        for i in range(self.form.count()):
            w = self.form.itemAt(i).widget()
            if w is None:
                continue
            key = w.property("opt")
            if key == "custom":
                mode = cur.get("color", cur.get("palette"))
                w.setVisible(mode == "Custom")

    def _set(self, key, value):
        orbopts.set(self.style, key, value)
        self._visibility()

    def _preset(self, vals):
        for k, v in vals.items():
            orbopts.set(self.style, k, v)
        self._sync()

    def _reset(self):
        orbopts.reset(self.style)
        self._sync()

    def _external(self, style):
        if style == self.style:
            self._sync()

    def _sync(self):
        cur = orbopts.get(self.style)
        for o in orbopts.SCHEMA[self.style]:
            c, v = self.controls.get(o["key"]), cur[o["key"]]
            if c is None:
                continue
            if isinstance(c, Segmented):
                c.set(v)
            elif isinstance(c, Switch):
                c.blockSignals(True); c.setChecked(bool(v)); c.blockSignals(False); c._pos = 1.0 if v else 0.0; c.update()
            elif isinstance(c, _Slider):
                c.set(v)
            elif isinstance(c, _ColorButton):
                c.set(v)
        self._visibility()


# ======================================================================================== island designer
class _Stage(QWidget):
    """A mini desktop strip with the island on it, drawn with the island's own shape code."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(190)
        self.kind = "Idle"
        self.beat = islandwidgets.BeatModel(38)
        self._t = time.perf_counter()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(33)
        self.orb = None

    def _tick(self):
        if not self.isVisible():
            return
        now = time.perf_counter()
        self._demo_level = 0.0
        self.beat.step(min(0.08, now - self._t), True)
        self._t = now
        self.update()

    def paintEvent(self, _):
        from PyQt5.QtGui import QLinearGradient
        from Frontend.GUI.island import islandshapes as IS
        from Frontend.GUI.island.island import island_shape_path
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        pal = theme.island_pal()
        acc = Config.get("IslandAccent", "").strip()
        accent = QColor(acc) if acc and QColor(acc).isValid() else QColor(pal["accent"])
        # the "desktop"
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor("#7FB2E5") if not theme.dark else QColor("#243a5e")); g.setColorAt(1, QColor("#C7DDF4") if not theme.dark else QColor("#101a2c"))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        shape = {"notch": "Notch", "taskbar": "Taskbar"}.get(Config.get("IslandShape", "Pill").lower(), "Pill")
        try:
            s = max(0.7, min(1.4, int(Config.get("IslandSize", "100")) / 100.0))
        except ValueError:
            s = 1.0
        k = 1.5                                                           # drawn 1.5x so it is easy to see
        cx, W, H = self.width() / 2, self.width(), self.height()
        if shape == "Taskbar":                                            # a slice of taskbar the island stands on
            p.setBrush(QColor(*TASKBAR_PREVIEW_RGB, 236)); p.drawRoundedRect(QRectF(8, H - 34, W - 16, 28), 8, 8)
        stream = self.kind == "Video"                                      # StreamSync for every shape (on the Taskbar island it hangs from the top)
        wave = (self.kind == "Music") or (self.kind == "Idle" and Config.get("IslandIdle", "Auto") == "Wave")
        if self.kind == "Listening" and Config.get("IslandListenStyle", "Bar") != "Bar":
            return
        if self.kind == "Listening":
            r = QRectF(cx - 190, 0 if shape == "Notch" else 14, 380, 62)
            p.setBrush(QColor(pal["bg"])); p.drawPath(island_shape_path(r, shape if shape != "Taskbar" else "Pill", 22))
            return
        def slim_bar(text):
            """v5.9.1: the same slim bar the island now uses for video and for music ("Creating image…" style)."""
            bw, bh = IS.gen_size(shape.lower(), s * k)
            bw = max(bw, 240 * s)
            if shape == "Taskbar":
                br = QRectF(cx - bw / 2, H - 34 - bh + 2, bw, bh)
            else:
                br = QRectF(cx - bw / 2, 0 if shape == "Notch" else 14, bw, bh)
            path = island_shape_path(br, shape, bh, 0.0, 1.0 if shape in ("Notch", "Taskbar") else 0.0)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(*TASKBAR_PREVIEW_RGB, 236) if (shape == "Taskbar" and Config.flag("IslandTaskbarSync", True)) else QColor(pal["bg"]))
            p.drawPath(path)
            cy = br.center().y()
            x = br.left() + br.width() * 0.07 + 8 * s
            for i in range(4):
                amp = max(0.22, self.beat.v[(i * 5 + 3) % self.beat.n] * 2.2)
                hh = min(bh * 0.46, bh * 0.46 * amp)
                p.setPen(QPen(accent, 2.2 * s, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x + i * 4.8 * s, cy + hh / 2), QPointF(x + i * 4.8 * s, cy - hh / 2))
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(8.5))
            tx = x + 4 * 4.8 * s + 9 * s
            p.drawText(QRectF(tx, br.top(), br.right() - tx - 10, bh), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(text, Qt.ElideRight, int(br.right() - tx - 10)))

        if stream:
            if Config.get("IslandStreamStyle", "Bar") == "Classic":
                w, h = IS.stream_size(s * k)
                fill, rim = IS.stream_paths(QRectF(cx - w / 2, 0, w, h))
                gg = QLinearGradient(cx - w / 2, 0, cx + w / 2, 0)
                gg.setColorAt(0, QColor("#1B181C")); gg.setColorAt(0.5, QColor("#434345")); gg.setColorAt(1, QColor("#1B181C"))
                p.setBrush(gg); p.drawPath(fill); p.setBrush(QColor(235, 236, 236, 92)); p.drawPath(rim)
                p.setPen(QColor(236, 236, 240, 225)); p.setFont(theme.font(8.5))
                p.drawText(QRectF(cx - w * 0.30, 0, w * 0.62, h), Qt.AlignVCenter | Qt.AlignLeft, "Peaky Blinders · YouTube")
                return
            slim_bar("Peaky Blinders · YouTube")
            return
        if self.kind == "Music" and shape in ("Notch", "Taskbar") and Config.get("IslandIdle", "Auto") != "Dot" and Config.flag("IslandNowPlayingBar", True):
            slim_bar("Kesariya · Arijit Singh")
            return
        w, h = IS.idle_size(shape.lower(), wave, s * k)
        if shape == "Taskbar":
            r = QRectF(cx - w / 2, H - 34 - h + 2, w, h)
        else:
            r = QRectF(cx - w / 2, 0 if shape == "Notch" else 14, w, h)
        path = island_shape_path(r, shape, h)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(*TASKBAR_PREVIEW_RGB, 236) if (shape == "Taskbar" and Config.flag("IslandTaskbarSync", True)) else QColor(pal["bg"]))
        p.drawPath(path)
        if wave:
            p.save(); p.setClipPath(path)
            n = self.beat.n
            span = r.width() * {"Pill": 0.84, "Notch": 0.58, "Taskbar": 0.40}[shape]
            gap = span / n
            x0 = cx - span / 2
            hang = shape == "Notch"
            edge = r.top() + 1 if hang else r.bottom() - 1
            for i, v in enumerate(self.beat.v):
                hh = max(1.5, v * r.height() * {"Pill": 0.92, "Notch": 0.78, "Taskbar": 0.86}[shape])
                x = x0 + gap * (i + 0.5)
                p.setPen(QPen(accent, max(1.2, gap * 0.34), Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(x, edge), QPointF(x, edge + (hh if hang else -hh)))
            p.restore()
        else:
            frac = {"Pill": 0.5, "Notch": 0.40, "Taskbar": 0.56}[shape]
            cy = r.top() + r.height() * frac
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(accent.red(), accent.green(), accent.blue(), 50)); p.drawEllipse(QPointF(cx, cy), 9 * s * k / 1.5 * 1.1, 9 * s * k / 1.5 * 1.1)
            p.setBrush(accent); p.drawEllipse(QPointF(cx, cy), 5.2 * s * k / 1.5 * 1.1, 5.2 * s * k / 1.5 * 1.1)


class _ListenStage(QWidget):
    """The Listening bar on the island shape you picked: glass orb, "Listening…" and the flowing ribbon that follows your voice."""

    def __init__(self):
        super().__init__()
        from Frontend.GUI.visuals.glass import GlassOrb
        self.setFixedHeight(190)
        self._pal = theme.island_pal()
        self.orb = GlassOrb(pal=self._pal, interactive=False)
        self.orb.setMinimumSize(0, 0); self.orb.setFixedSize(46, 46); self.orb.set_state("listening")
        self.orb.setParent(self)
        self.label = QLabel("Listening…", self)
        self.label.setFont(theme.font(11.5, True)); self.label.setStyleSheet(f"color:{self._pal['text']}; background:transparent;")
        self.label.adjustSize()
        self.ribbon = GlassOrb(ribbon=True, pal=self._pal, interactive=False)
        self.ribbon.setFixedSize(110, 34); self.ribbon.set_state("listening")
        self.ribbon.setParent(self)
        self._n = 0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    def _tick(self):
        if not self.isVisible():
            return
        self._n += 1
        v = max(0.0, 0.55 + 0.4 * math.sin(self._n * 0.23) * math.sin(self._n * 0.071 + 1))      # a pretend voice
        for w in (self.orb, self.ribbon):
            try:
                w.set_level(v)
            except RuntimeError:
                pass

    def paintEvent(self, _):
        from PyQt5.QtGui import QLinearGradient
        from Frontend.GUI.island import islandshapes as IS
        from Frontend.GUI.island.island import island_shape_path
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        g = QLinearGradient(0, 0, self.width(), self.height())
        g.setColorAt(0, QColor("#7FB2E5") if not theme.dark else QColor("#243a5e")); g.setColorAt(1, QColor("#C7DDF4") if not theme.dark else QColor("#101a2c"))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)
        shape = {"notch": "Notch", "taskbar": "Taskbar"}.get(Config.get("IslandShape", "Pill").lower(), "Pill")
        W, H = self.width(), self.height()
        cx = W / 2
        fill = QColor(self._pal["bg"])
        if shape == "Taskbar":
            bar = QColor(*TASKBAR_PREVIEW_RGB, 236)
            p.setBrush(bar); p.drawRoundedRect(QRectF(8, H - 34, W - 16, 28), 8, 8)
            r = QRectF(cx - 180, H - 34 - 60 + TASKBAR_PREVIEW_SINK, 360, 60)
            if Config.flag("IslandTaskbarSync", True):
                fill = QColor(bar)                                         # blends with the taskbar
        else:
            r = QRectF(cx - 180, 0 if shape == "Notch" else 14, 360, 60)
        idle_h = IS.idle_size(shape.lower(), False, 1.0)[1]
        path = island_shape_path(r, shape, idle_h, 60)
        p.setPen(Qt.NoPen); p.setBrush(fill); p.drawPath(path)
        self.orb.move(int(r.left() + 22), int(r.top() + 7))
        self.label.move(int(r.left() + 22 + 46 + 12), int(r.center().y() - self.label.height() / 2))
        self.ribbon.move(int(r.right() - 22 - 110), int(r.center().y() - 17))


TASKBAR_PREVIEW_RGB = (34, 34, 38)
TASKBAR_PREVIEW_SINK = 2


class IslandDesigner(Card):
    changed = pyqtSignal()

    def __init__(self):
        super().__init__("Dynamic Island", "maximize")
        intro = _muted("Design how the island looks and behaves. Tap the pill to chat; a quick chat folds back by itself, a longer one stays for the session. "
                       "Changes apply instantly, even to the island on your screen.")
        self.body.addWidget(intro)

        # ---- live preview
        self.kinds = Segmented(["Idle", "Music", "Video", "Listening", "Chat"], "Idle")
        self.kinds.changed.connect(self._show)
        pr = QHBoxLayout()
        pr.addWidget(_muted("Preview", 9))
        pr.addWidget(self.kinds)
        pr.addStretch(1)
        self.body.addLayout(pr)
        self.stage = _Stage()
        self.stack = QStackedWidget()
        self.stack.setFixedHeight(190)
        self.stack.addWidget(self.stage)                       # 0: idle / music / bar-listening drawn by _Stage
        self._orb_holder = QWidget()                           # 1: orb-only listening
        self.stack.addWidget(self._orb_holder)
        self._chat_holder = QWidget()                          # 2: chat mock
        self.stack.addWidget(self._chat_holder)
        self.body.addWidget(self.stack)

        # ---- controls
        def seg(key, options, default, title, tip):
            cur = Config.get(key, default)
            cur = next((o for o in options if o.lower() == str(cur).lower()), default)
            c = Segmented(options, cur)
            c.changed.connect(lambda v, k=key: self._save(k, v))
            self.body.addWidget(_row(title, tip, c))
            return c

        def sw(key, default, title, tip):
            c = Switch(Config.flag(key, default))
            c.toggled.connect(lambda v, k=key: self._save(k, "On" if v else "Off"))
            self.body.addWidget(_row(title, tip, c))
            return c

        self.shape = seg("IslandShape", ["Pill", "Notch", "Taskbar"], "Pill", "Shape", "Pill floats just below the top edge. Notch hangs from the very top. Taskbar rises from the top of your taskbar and grows upward.")
        self.idle = seg("IslandIdle", ["Auto", "Dot", "Wave"], "Auto", "Idle display", "Auto: a lit dot - and a live beat wave while music plays. Dot / Wave force one of them.")
        self.listen = seg("IslandListenStyle", ["Bar", "Orb"], "Bar", "While listening", "Bar: an island bar with your orb and ribbon. Orb: just the orb you picked on the Home page, with no background.")
        try:
            size = int(Config.get("IslandSize", "100"))
        except ValueError:
            size = 100
        self.size = _Slider(70, 140, size, "%")
        self.size.changed.connect(lambda v: self._save("IslandSize", str(v)))
        self.body.addWidget(_row("Island size", "Idle pill / notch. 140% is the largest it can get.", self.size))
        try:
            orb = int(Config.get("IslandOrbSize", "96"))
        except ValueError:
            orb = 96
        self.orbsize = _Slider(56, 150, orb, " px")
        self.orbsize.changed.connect(lambda v: self._save("IslandOrbSize", str(v)))
        self.orbsize_row = _row("Orb size", "Height of the orb in Orb mode. 150 px is the largest.", self.orbsize)
        self.body.addWidget(self.orbsize_row)
        try:
            cs = int(float(Config.get("IslandChatCollapse", "4")))
        except ValueError:
            cs = 4
        self.collapse = _Slider(0, 15, cs, " s")
        self.collapse.changed.connect(lambda v: self._save("IslandChatCollapse", str(v)))
        self.body.addWidget(_row("Fold the input bar after", "A small input bar (no conversation) folds back after this many seconds of inactivity - never while you type or Jarvis is busy. 0 = stay open until you close it.", self.collapse))
        try:
            ses = int(float(Config.get("IslandChatSession", "5")))
        except ValueError:
            ses = 5
        self.session = _Slider(0, 30, ses, " min")
        self.session.changed.connect(lambda v: self._save("IslandChatSession", str(v)))
        self.body.addWidget(_row("Chat session", "Keep chatting within this time and the island opens the whole scrolling conversation - and keeps it open until you have been idle that long. After a longer break you get a fresh, small input bar. 0 = always the small bar.", self.session))
        self.stream = sw("IslandStreamSync", True, "StreamSync for videos", "When a video plays - or a full-screen game runs - on the same display as the island (any shape), it becomes a slim bar; tap it for controls. A video on another display changes nothing, and waking Jarvis always shows the listening look.")
        self.tb_sync = sw("IslandTaskbarSync", True, "Blend with the taskbar", "Taskbar shape: the island takes the colour and see-through look of your Windows taskbar (light or dark, accent colour, transparency) so it looks like a part of it.")
        self.stream_fs = sw("IslandStreamFullscreenOnly", False, "…only for full-screen videos", "StreamSync only when the video fills the display; a video in a normal window leaves the island alone.")
        self.hover = sw("IslandMusicHover", True, "Hover opens the music player", "Rest the pointer on the idle island while music plays to see the player.")
        self.ask = sw("IslandWidgetsOnAsk", True, "Answers as widgets", "Weather, reminders, system and music answers appear as the designed widgets.")
        self.over = sw("IslandOverFullscreen", True, "Stay above full-screen apps", "Keeps the island visible over games and videos.")
        acc_row = QHBoxLayout()
        self.accent_mode = Segmented(["Follow app", "Custom"], "Custom" if Config.get("IslandAccent", "").strip() else "Follow app")
        self.accent_btn = _ColorButton(Config.get("IslandAccent", "").strip() or "#00A3E6")
        self.accent_mode.changed.connect(self._accent_mode)
        self.accent_btn.changed.connect(lambda v: self._save("IslandAccent", v))
        acc_box = QWidget()
        al = QHBoxLayout(acc_box); al.setContentsMargins(0, 0, 0, 0); al.setSpacing(8)
        al.addWidget(self.accent_mode); al.addWidget(self.accent_btn)
        self.accent_btn.setVisible(self.accent_mode.value() == "Custom")
        self.body.addWidget(_row("Island colour", "The dot, beat wave and highlights. Follow app uses your accent colour.", acc_box))
        self._show("Idle")

    def _accent_mode(self, v):
        self.accent_btn.setVisible(v == "Custom")
        self._save("IslandAccent", self.accent_btn.value if v == "Custom" else "")

    def _save(self, key, value):
        Config.save({key: value})
        self.orbsize_row.setVisible(Config.get("IslandListenStyle", "Bar").lower() == "orb")
        self._show(self.kinds.value())
        self.changed.emit()

    def _show(self, kind):
        from Frontend.GUI.visuals.glass import GlassOrb
        from Frontend.GUI.visuals.orbs import make_orb
        self.orbsize_row.setVisible(Config.get("IslandListenStyle", "Bar").lower() == "orb")
        self.stage.kind = kind
        orb_mode = Config.get("IslandListenStyle", "Bar").lower() == "orb"
        pal = theme.island_pal()
        self.stack.setFixedHeight(190)
        if kind == "Listening":
            if orb_mode:
                self._fill(self._orb_holder, self._listening_orb)
                self.stack.setCurrentIndex(1)
            else:
                self._fill(self._orb_holder, self._listening_bar)
                self.stack.setCurrentIndex(1)
        elif kind == "Chat":
            self._fill(self._chat_holder, self._chat_mock)
            self.stack.setCurrentIndex(2)
        else:
            self.stack.setCurrentIndex(0)

    @staticmethod
    def _clear(holder):
        lay = holder.layout()
        if lay is not None:
            while lay.count():
                it = lay.takeAt(0)
                _drop(it.widget())
        return lay

    def _fill(self, holder, builder):
        lay = self._clear(holder)
        if lay is None:
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(0, 0, 0, 0)
        builder(lay)

    def _listening_orb(self, lay):
        from Frontend.GUI.visuals.orbs import make_orb
        pal = theme.island_pal()
        try:
            s = max(56, min(150, int(Config.get("IslandOrbSize", "96"))))
        except ValueError:
            s = 96
        glass = Config.get("OrbStyle", "Glass").lower() == "glass"
        orb = make_orb(transparent=True, interactive=False, pal=pal)
        orb.setMinimumSize(0, 0)
        orb.setFixedSize(int(s * 1.8) if glass else s, s)
        orb.set_state("listening")
        self._demo = [orb]
        host = QWidget(); hl = QVBoxLayout(host); hl.setAlignment(Qt.AlignCenter); hl.addWidget(orb, 0, Qt.AlignCenter)
        host.setStyleSheet("background:#0B0D12; border-radius:14px;")
        lay.addWidget(host)
        self._ensure_demo()

    def _listening_bar(self, lay):
        lay.addWidget(_ListenStage())
        self._demo = []

    def _chat_mock(self, lay):
        from Frontend.GUI.island.islandchat import ChatPanel
        pal = theme.island_pal()
        frame = QWidget(); frame.setStyleSheet(f"background:{pal['bg']}; border-radius:26px;")
        fl = QVBoxLayout(frame); fl.setContentsMargins(18, 6, 18, 6)
        import datetime as dt
        now = dt.datetime.now().isoformat(timespec="seconds")
        panel = ChatPanel(pal, 520, history=[("assistant", "Okay, I'll remind you to send email to Saurabh Maurya 2:30 PM today.", now, None),
                                              ("user", "Well Jarvis, how's my system?", now, None)])
        panel.set_voice(Config.flag("IslandSpeak", False), False)
        fl.addWidget(panel, 0, Qt.AlignCenter)
        panel.setFixedHeight(panel.desired_height())
        frame.setFixedHeight(panel.desired_height() + 16)
        self.stack.setFixedHeight(frame.height() + 4)
        lay.addWidget(frame)

    def _ensure_demo(self):
        if getattr(self, "_demo_timer", None) is None:
            self._demo_timer = QTimer(self)
            self._demo_timer.timeout.connect(self._drive)
            self._demo_timer.start(40)
            self._n = 0

    def _drive(self):
        if not self.isVisible():
            return
        self._n += 1
        v = max(0.0, 0.55 + 0.4 * math.sin(self._n * 0.23) * math.sin(self._n * 0.071 + 1))
        for o in getattr(self, "_demo", []):
            try:
                o.set_level(v)
            except RuntimeError:
                pass
