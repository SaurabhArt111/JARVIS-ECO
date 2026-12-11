# -*- coding: utf-8 -*-
"""The Home / island orbs except Glass (see glass.py): Aura, Reactor and Particles.

All orbs share one tiny API - set_state(s), set_level(v), clicked - and read their options from orbopts, so the Customize page can
edit them live. `transparent=True` removes any backdrop (used when the island shows the orb directly, with no bar behind it) and
`interactive=False` removes the click behaviour.
"""
import math
import random

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QBrush, QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient
from PyQt5.QtWidgets import QSizePolicy, QWidget

from Frontend.GUI import icons, theme
from Frontend.GUI.visuals import orbopts
from Frontend.GUI.theme import col

_STATE_KEY = {"idle": "accent", "listening": "accent", "thinking": "accent2", "speaking": "accent", "error": "err"}
_ICON = {"idle": "mic", "listening": "mic", "thinking": "cpu", "speaking": "volume-2", "error": "alert-circle"}


def _a(c, a):
    return QColor(c.red(), c.green(), c.blue(), max(0, min(255, int(a))))


def _shift(c, deg, s=None, v=None):
    h = c.hue() if c.hue() >= 0 else 200
    return QColor.fromHsv((h + deg) % 360, s if s is not None else max(120, c.saturation()), v if v is not None else max(200, c.value()))


class _OrbBase(QWidget):
    clicked = pyqtSignal()
    STYLE = ""
    MIN = 220

    def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
        super().__init__(parent)
        self.state, self.level = "idle", 0.0
        self.transparent = transparent
        self.pal = pal
        self._interactive = interactive
        self._t = 0.0
        self.opts = orbopts.get(self.STYLE)
        orbopts.bus.changed.connect(self._opts_changed)
        if interactive:
            self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(self.MIN, self.MIN)
        self._interval = int(1000 / fps)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._step)
        import time
        self._last = time.perf_counter()

    # ---- shared API
    def set_state(self, s):
        if s in _ICON:
            self.state = s

    def set_level(self, v):
        self.level = max(self.level * 0.6, v) if v > self.level else self.level * 0.85 + v * 0.15

    def mouseReleaseEvent(self, e):
        if self._interactive and e.button() == Qt.LeftButton:
            self.clicked.emit()

    def showEvent(self, e):
        import time
        self._last = time.perf_counter()
        self._timer.start(self._interval)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _opts_changed(self, style):
        if style == self.STYLE:
            self.opts = orbopts.get(self.STYLE)
            self._on_options()
            self.update()

    def _on_options(self):
        pass

    def _p(self):
        return self.pal or theme.C

    def _step(self):
        if not self.isVisible():
            return
        import time
        now = time.perf_counter()
        dt = min(0.06, max(0.001, now - self._last))
        self._last = now
        self._t += dt
        self._tick(dt)
        self.update()

    def _tick(self, dt):
        pass


# ======================================================================================== Aura
class AuraOrb(_OrbBase):
    """A liquid-glass presence orb: layered colour blobs swirling inside a marble, an iridescent rim, a voice ring that follows
    the sound, ripples and orbiting sparks. (Redesigned: the first version was a flat gradient disc.)"""
    STYLE = "Aura"
    MIN = 240

    def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
        super().__init__(parent, transparent, interactive, pal, fps)
        self._spin = 0.0
        self._amp = 0.0
        self._cols = [QColor("#4C9BFF"), QColor("#7C5CFF"), QColor("#38E1C0")]
        self._seed = (id(self) % 89) * 0.41
        self._sparks = [dict(a=random.random() * 6.283, r=1.22 + random.random() * 0.34, sp=(0.5 + random.random() * 0.9) * random.choice((-1, 1)),
                             tilt=0.28 + random.random() * 0.5, sz=1.4 + random.random() * 1.8) for _ in range(9)]
        self._noise = [random.random() * 6.283 for _ in range(24)]

    def _target_palette(self):
        pal = self._p()
        o = self.opts
        if self.state == "error":
            c1 = QColor(pal["err"])
            return [c1, _shift(c1, -25), QColor(pal["warn"])]
        name = o["palette"]
        if name in orbopts.PALETTES:
            return [QColor(x) for x in orbopts.PALETTES[name]]
        if name == "Custom":
            c = QColor(o["custom"])
            return [c, _shift(c, 38), _shift(c, -52)]
        c1 = QColor(pal[_STATE_KEY[self.state]])
        c2 = QColor(pal["accent2"] if self.state != "thinking" else pal["accent"])
        return [c1, c2, _shift(c1, 62, 150, 255)]

    def _tick(self, dt):
        spd = self.opts["speed"] / 100.0
        speed = {"idle": 0.35, "listening": 0.8, "thinking": 2.4, "speaking": 1.2, "error": 0.2}[self.state]
        self._spin += dt * speed * spd
        tgt = {"idle": 0.0, "listening": self.level, "thinking": 0.35, "speaking": 0.5 + 0.3 * math.sin(self._t * 9), "error": 0.0}[self.state]
        self._amp += (tgt - self._amp) * min(1.0, dt * 9)
        for i, t in enumerate(self._target_palette()):
            self._cols[i] = theme.mix(self._cols[i], t, min(1.0, dt * 5))
        for s in self._sparks:
            s["a"] += dt * s["sp"] * (0.6 + 1.4 * spd) * (1.0 + 2.5 * self._amp)
        self.level *= math.exp(-dt * 2.4)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        o = self.opts
        glow_k = o["glow"] / 100.0
        lim = min(w, h) / 2 - 1
        base = min(w, h) * 0.285
        R = min(base * (1 + 0.03 * math.sin(self._t * 1.6)) * (1 + 0.14 * self._amp), lim * 0.74)
        c1, c2, c3 = self._cols
        dark = theme.dark if self.pal is None else QColor(self.pal["bg"]).lightness() < 128

        # ambient glow
        if glow_k > 0.01:
            gr = min(R * 2.5, lim)
            g = QRadialGradient(cx, cy, gr)
            g.setColorAt(0, _a(c1, (84 if dark else 64) * glow_k)); g.setColorAt(0.6, _a(c2, 20 * glow_k)); g.setColorAt(1, _a(c2, 0))
            p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(QPointF(cx, cy), gr, gr)

        # ripples
        if o["ripples"] and self.state in ("listening", "speaking", "thinking"):
            for i in range(3):
                ph = (self._t * 0.62 + i / 3) % 1.0
                a = 85 * (1 - ph) * (0.35 + self._amp) * (0.6 if self.state == "thinking" else 1.0)
                rr = min(R * (1.08 + 0.85 * ph), lim)
                p.setPen(QPen(_a(c1, a), 2.0)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(cx, cy), rr, rr)

        # voice ring: a circle whose radius follows the sound
        if self.state in ("listening", "speaking") and self._amp > 0.03:
            n = 96
            poly = QPolygonF()
            for k in range(n):
                ang = k / n * 6.2832
                wob = (math.sin(ang * 5 + self._t * 4.2 + self._seed) + math.sin(ang * 9 - self._t * 5.6) * 0.6 + math.sin(ang * 3 + self._t * 2.3) * 0.5) / 2.1
                r = R * (1.13 + 0.30 * self._amp * wob)
                poly.append(QPointF(cx + math.cos(ang) * r, cy + math.sin(ang) * r))
            lg = QConicalGradient(cx, cy, (self._spin * 40) % 360)
            lg.setColorAt(0, _a(c1, 230)); lg.setColorAt(0.5, _a(c3, 230)); lg.setColorAt(1, _a(c1, 230))
            pen = QPen(QBrush(lg), 2.0); pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen); p.setBrush(Qt.NoBrush); p.drawPolygon(poly)

        # the marble
        path = QPainterPath(); path.addEllipse(QPointF(cx, cy), R, R)
        p.save(); p.setClipPath(path)
        bg = QRadialGradient(cx - R * 0.2, cy - R * 0.3, R * 1.35)
        bg.setColorAt(0, c2.lighter(115)); bg.setColorAt(0.55, c2.darker(130)); bg.setColorAt(1, c1.darker(240))
        p.fillPath(path, bg)
        p.setCompositionMode(QPainter.CompositionMode_Plus)
        cols = (c1, c3, c2.lighter(130), _shift(c1, 100), _shift(c2, -80), c1.lighter(140), c3.lighter(120))
        n = int(o["blobs"])
        for i in range(n):
            a = self._spin * (0.9 + i * 0.27) + i * 2.399 + self._seed
            bx = cx + math.cos(a) * R * (0.42 + 0.12 * math.sin(a * 0.7 + i))
            by = cy + math.sin(a * 1.17 + i) * R * (0.42 + 0.10 * math.cos(a * 0.6))
            rad = R * (0.62 + 0.22 * math.sin(self._t * 0.9 + i * 1.7)) * (1 + 0.25 * self._amp)
            rg = QRadialGradient(bx, by, rad)
            cc = cols[i % len(cols)]
            rg.setColorAt(0, _a(cc, 175)); rg.setColorAt(0.6, _a(cc, 55)); rg.setColorAt(1, _a(cc, 0))
            p.fillPath(path, rg)
        if self._amp > 0.05:                                         # a bright heart when the voice is loud
            hg = QRadialGradient(cx, cy, R * (0.35 + 0.35 * self._amp))
            hg.setColorAt(0, QColor(255, 255, 255, int(150 * self._amp))); hg.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillPath(path, hg)
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        vg = QRadialGradient(cx, cy, R)                              # depth: darker toward the edge
        vg.setColorAt(0.55, QColor(0, 0, 0, 0)); vg.setColorAt(1, QColor(0, 0, 8, 105))
        p.fillPath(path, vg)
        if o["shine"]:
            hl = QRadialGradient(cx - R * 0.38, cy - R * 0.5, R * 0.75)
            hl.setColorAt(0, QColor(255, 255, 255, 135)); hl.setColorAt(0.5, QColor(255, 255, 255, 28)); hl.setColorAt(1, QColor(255, 255, 255, 0))
            p.fillPath(path, hl)
            bl = QRadialGradient(cx + R * 0.3, cy + R * 0.62, R * 0.55)       # bounce light at the bottom
            bl.setColorAt(0, _a(c3.lighter(150), 70)); bl.setColorAt(1, _a(c3, 0))
            p.fillPath(path, bl)
        p.restore()
        if o["shine"]:                                               # iridescent rim
            rim = QConicalGradient(cx, cy, (self._spin * 55) % 360)
            rim.setColorAt(0.0, QColor(255, 255, 255, 150)); rim.setColorAt(0.25, _a(c3, 120)); rim.setColorAt(0.5, QColor(255, 255, 255, 40))
            rim.setColorAt(0.75, _a(c1, 130)); rim.setColorAt(1.0, QColor(255, 255, 255, 150))
            p.setPen(QPen(QBrush(rim), 1.8)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(cx, cy), R - 0.5, R - 0.5)
        else:
            p.setPen(QPen(QColor(255, 255, 255, 70), 1.4)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(cx, cy), R, R)

        # orbiting sparks with short trails
        if o["sparks"]:
            p.setPen(Qt.NoPen)
            for s in self._sparks:
                for tr in range(4, -1, -1):
                    ang = s["a"] - tr * 0.07 * (1 if s["sp"] > 0 else -1)
                    x = cx + math.cos(ang) * s["r"] * R
                    y = cy + math.sin(ang) * s["r"] * R * (0.35 + s["tilt"] * 0.5) + math.sin(ang * 2) * R * 0.04
                    front = math.sin(ang) > -0.2
                    al = (230 if tr == 0 else 70 - tr * 12) * (1.0 if front else 0.45)
                    p.setBrush(_a(c3.lighter(135), al))
                    p.drawEllipse(QPointF(x, y), s["sz"] * (1 - tr * 0.13), s["sz"] * (1 - tr * 0.13))

        if o["icon"]:
            sz = int(R * 0.52)
            p.setOpacity(0.94)
            p.drawPixmap(int(cx - sz / 2), int(cy - sz / 2), icons.pixmap(_ICON[self.state], "#FFFFFF", sz, 2.0))


Orb = AuraOrb     # backwards-compatible name


# ===================================================================================== Reactor
class ReactorOrb(_OrbBase):
    """Concentric rotating rings, tick marks and audio bars around a glowing core."""
    STYLE = "Reactor"
    KEYS = {"idle": "accent", "listening": "ok", "thinking": "warn", "speaking": "accent2", "error": "err"}

    def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
        super().__init__(parent, transparent, interactive, pal, fps)
        self._cur = QColor(theme.C["accent"])
        self._a1 = self._a2 = 0.0
        self._bars = [0.0] * 72

    def _target(self):
        o, pal = self.opts, self._p()
        if self.state == "error":
            return QColor(pal["err"])
        if o["color"] == "Custom":
            return QColor(o["custom"])
        if o["color"] == "Accent":
            return QColor(pal["accent"])
        return QColor(pal[self.KEYS[self.state]])

    def _tick(self, dt):
        spd = self.opts["speed"] / 100.0
        speed = {"idle": 0.4, "listening": 1.0, "thinking": 3.2, "speaking": 1.4, "error": 0.2}[self.state] * spd
        self._a1 = (self._a1 + speed * 1.6 * dt * 30) % 360
        self._a2 = (self._a2 - speed * 2.4 * dt * 30) % 360
        self._cur = theme.mix(self._cur, self._target(), min(1.0, dt * 4))
        self.level *= math.exp(-dt * 1.9)
        t = self._t
        for i in range(len(self._bars)):
            if self.state == "listening":
                tgt = self.level * (0.5 + 0.5 * math.sin(t * 6 + i * 0.7)) + random.random() * self.level * 0.4
            elif self.state == "speaking":
                tgt = 0.25 + 0.25 * math.sin(t * 7 + i * 0.5) * math.sin(t * 3 + i * 0.2)
            elif self.state == "thinking":
                tgt = 0.12 + 0.1 * math.sin(t * 5 - i * 0.35)
            else:
                tgt = 0.03 + 0.02 * math.sin(t * 1.3 + i * 0.3)
            self._bars[i] += (max(0.0, tgt) - self._bars[i]) * 0.35

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cx, cy = w / 2, h / 2
        o = self.opts
        R = min(w, h) * 0.46
        c = QColor(self._cur)
        dark = theme.dark if self.pal is None else QColor(self.pal["bg"]).lightness() < 128
        k = 1.0 if dark else 0.7
        breathe = 1 + 0.025 * math.sin(self._t * 2)
        g = QRadialGradient(cx, cy, R * 1.2)
        g.setColorAt(0.0, _a(c, 90 * k)); g.setColorAt(0.55, _a(c, 26 * k)); g.setColorAt(1.0, _a(c, 0))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(QPointF(cx, cy), R * 1.2, R * 1.2)
        if o["ticks"]:
            p.save(); p.translate(cx, cy); p.rotate(self._a1 * 0.25)
            for i in range(90):
                long = i % 6 == 0
                p.setPen(QPen(_a(c, 200 if long else 90), 1.6 if long else 1))
                p.save(); p.rotate(i * 4)
                p.drawLine(QPointF(0, -R), QPointF(0, -R + (11 if long else 5)))
                p.restore()
            p.restore()
        rings = int(o["rings"])
        if rings >= 3:                                              # thin outer ring
            p.setPen(QPen(_a(c, 70), 1.2)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(cx, cy), R * 0.965, R * 0.965)
        if rings >= 2:
            p.save(); p.translate(cx, cy); p.rotate(self._a1)
            pen = QPen(_a(c, 150), 2); pen.setDashPattern([6, 8]); p.setPen(pen); p.setBrush(Qt.NoBrush)
            p.drawEllipse(QPointF(0, 0), R * 0.86, R * 0.86); p.restore()
        p.save(); p.translate(cx, cy); p.rotate(self._a2)
        p.setPen(QPen(c, 4, Qt.SolidLine, Qt.RoundCap))
        r = R * 0.74
        for i in range(3):
            p.drawArc(QRectF(-r, -r, 2 * r, 2 * r), int((i * 120 + 8) * 16), int(78 * 16))
        p.restore()
        if o["bars"]:
            p.save(); p.translate(cx, cy)
            r0 = R * 0.52
            for i, b in enumerate(self._bars):
                p.save(); p.rotate(i * 360 / len(self._bars))
                p.setPen(QPen(_a(c, 230), 2.2, Qt.SolidLine, Qt.RoundCap))
                p.drawLine(QPointF(0, -r0), QPointF(0, -r0 - 3 - b * R * 0.38))
                p.restore()
            p.restore()
        core = R * 0.42 * breathe * (1 + (self.level * 0.18 if self.state == "listening" else 0))
        style = o["core"]
        if style == "Glow":
            cg = QRadialGradient(cx, cy - core * 0.2, core)
            cg.setColorAt(0, QColor(255, 255, 255, 235)); cg.setColorAt(0.35, _a(c, 240))
            cg.setColorAt(1, QColor(c.red() // 4, c.green() // 4, c.blue() // 4 + 20, 255))
            p.setBrush(cg); p.setPen(QPen(_a(c, 220), 2))
        elif style == "Solid":
            p.setBrush(_a(c, 235)); p.setPen(QPen(c.lighter(140), 2))
        else:
            p.setBrush(_a(c, 28)); p.setPen(QPen(_a(c, 235), 3))
        p.drawEllipse(QPointF(cx, cy), core, core)
        if o["icon"]:
            sz = int(core * 0.9)
            ic = {"idle": "mic", "listening": "mic", "thinking": "cpu", "speaking": "volume-2", "error": "alert-triangle"}[self.state]
            p.drawPixmap(int(cx - sz / 2), int(cy - sz / 2), icons.pixmap(ic, c.name() if style == "Hollow" else "#06121C", sz, 2.2))


# =============================================================================== Particles
class ParticleOrb(_OrbBase):
    """Dots on a rotating sphere, sweeping glow bands, an equatorial ring and orbiting particles."""
    STYLE = "Particles"
    TASKS = ["Analyzing context...", "Searching vector space...", "Optimizing response...", "Synthesizing knowledge...",
             "Validating logic gates...", "Refining linguistic tone...", "Mapping semantic clusters...", "Resolving tensor fields..."]

    def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
        import numpy as np
        self.np = np
        self.N = 0
        super().__init__(parent, transparent, interactive, pal, fps)
        self._build()
        self.bands = [[-1.0, 0.9, 60 / 180, 0.0], [-0.1, 1.3, 40 / 180, 0.7 * math.pi], [0.7, 0.6, 80 / 180, 1.4 * math.pi]]
        rng = np.random.default_rng(11)
        self.parts = [dict(a=rng.random() * 6.283, r=1.1 + rng.random() * 0.3, sp=(rng.random() * 0.003 + 0.001) * (1 if rng.random() > .5 else -1),
                           sz=rng.random() * 1.5 + 0.5, op=rng.random() * 0.4 + 0.1, yo=(rng.random() - .5) * 1.5) for _ in range(18)]
        self.rx = self.ry = 0.0
        self._task, self._task_t, self._amp, self._hue = 0, 0.0, 0.0, 0.0

    def _on_options(self):
        if int(self.opts["count"]) != self.N:
            self._build()

    def _build(self):
        np = self.np
        self.N = int(self.opts["count"])
        i = np.arange(self.N)
        phi = np.arccos(-1 + 2 * i / self.N)
        theta = np.sqrt(self.N * np.pi) * phi
        self.pts = np.stack([np.cos(theta) * np.sin(phi), np.sin(theta) * np.sin(phi), np.cos(phi)], axis=1)
        rng = np.random.default_rng(7)
        self.dot_sizes = rng.random(self.N) * 1.5 + 0.8        # (not 'size': that would shadow QWidget.size())
        self.warm = rng.random(self.N) > 0.92

    def _tick(self, dt):
        spin = self.opts["spin"] / 100.0
        k = {"idle": 1.0, "listening": 1.7, "thinking": 3.0, "speaking": 2.0, "error": 0.5}[self.state] * spin
        self.rx += 0.008 * k * dt * 30
        self.ry += 0.014 * k * dt * 30
        for b in self.bands:
            b[0] += b[1] * dt * 60 / 180
            if b[0] > 1.3:
                b[0] = -1.3
        for pt in self.parts:
            pt["a"] += pt["sp"] * 2 * dt * 30
        tgt = {"idle": 0.0, "listening": self.level, "thinking": 0.15, "speaking": 0.3 + 0.2 * math.sin(self._t * 9), "error": 0.0}[self.state]
        self._amp += (tgt - self._amp) * min(1.0, dt * 7)
        self.level *= math.exp(-dt * 2.2)
        self._task_t += dt
        self._hue = (self._hue + dt * 30) % 360
        if self._task_t > 2.2:
            self._task_t, self._task = 0.0, (self._task + 1) % len(self.TASKS)

    def _base(self):
        o, pal = self.opts, self._p()
        if self.state == "error":
            return QColor(pal["err"])
        if o["color"] == "Custom":
            return QColor(o["custom"])
        if o["color"] == "Rainbow":
            return QColor.fromHsv(int(self._hue), 190, 255)
        return QColor(pal["accent"])

    def paintEvent(self, _):
        np = self.np
        o = self.opts
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bgmode = "Transparent" if self.transparent else o["background"]
        if bgmode != "Transparent":
            stage = QRectF(self.rect()).adjusted(2, 2, -2, -2)
            fill = QColor("#050608") if bgmode == "Black" else QColor(self._p()["panel"])
            p.setBrush(fill); p.setPen(QPen(col("border"), 1)); p.drawRoundedRect(stage, 24, 24)
            p.setClipRect(stage.toRect())
        cx, cy = w / 2, h / 2 - (8 if (self.state == "thinking" and o["status"] and bgmode != "Transparent") else 0)
        R = min(w, h) * 0.30 * (1 + 0.1 * self._amp)
        base = self._base()
        br, bg, bb = base.red(), base.green(), base.blue()
        glow = 0.5 + 0.5 * math.sin(self._t * 1.2) + self._amp
        g = QRadialGradient(cx, cy, R * 0.7); g.setColorAt(0, QColor(br, bg, bb, int(min(255, 15 * glow + 10)))); g.setColorAt(1, QColor(br, bg, bb, 0))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(QPointF(cx, cy), R * 0.7, R * 0.7)
        if o["ring"]:
            p.save(); p.translate(cx, cy); p.scale(1, 0.18)
            p.setPen(QPen(QColor(br, bg, bb, int(30 + 15 * glow)), 2.5)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(0, 0), R * 1.02, R * 1.02); p.restore()
        if o["orbiters"]:
            for pt in self.parts:
                px = cx + math.cos(pt["a"]) * pt["r"] * R
                py = cy + pt["yo"] * R * 0.15 + math.sin(pt["a"]) * pt["r"] * R * 0.22
                p.setBrush(QColor(br, bg, bb, int(255 * pt["op"] * (0.6 + 0.4 * math.sin(self._t * 2 + pt["a"]))))); p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(px, py), pt["sz"], pt["sz"])
        cY, sY, cX, sX = math.cos(self.ry), math.sin(self.ry), math.cos(self.rx), math.sin(self.rx)
        x, y, z = self.pts[:, 0], self.pts[:, 1], self.pts[:, 2]
        x1, z1 = x * cY - z * sY, x * sY + z * cY
        y2, z2 = y * cX - z1 * sX, y * sX + z1 * cX
        order = np.argsort(-z2)
        persp = 5.0
        scale = persp / (persp + z2)
        X, Y = x1 * R * scale + cx, y2 * R * scale + cy
        depth = (z2 + 1) / 2 * 0.85 + 0.15
        gl = np.zeros(self.N)
        if o["bands"]:
            for by, _, bw, _ in self.bands:
                gl = np.maximum(gl, np.clip(1 - np.abs(y2 - by) / bw, 0, 1))
        else:
            gl = np.clip(0.18 + 0.35 * self._amp + 0.0 * y2, 0, 1)
        rs = R / 180.0 * (o["dot"] / 100.0) * 1.4 * (700 / max(self.N, 1)) ** 0.25
        warm = QColor(self._p()["warn"])
        for i in order:
            g_, a_ = gl[i], depth[i]
            if self.warm[i]:
                col_, alpha, sz = warm, a_ * 0.5, self.dot_sizes[i] * scale[i] * 0.9 * rs
            elif g_ > 0.82:
                col_, alpha, sz = QColor(255, 255, 255), 1.0, self.dot_sizes[i] * 2.2 * rs
                p.setBrush(QColor(br, bg, bb, 28)); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(X[i], Y[i]), sz * 2.4, sz * 2.4)
            elif g_ > 0.25:
                col_ = QColor(int(br + (255 - br) * g_), int(bg + (255 - bg) * g_), int(bb + (255 - bb) * g_))
                alpha, sz = a_ * (0.5 + 0.5 * g_), self.dot_sizes[i] * scale[i] * (1 + g_ * 1.5) * rs
            else:
                col_, alpha, sz = base, a_ * 0.5, self.dot_sizes[i] * scale[i] * rs
            c2 = QColor(col_); c2.setAlpha(int(max(0, min(255, alpha * 255))))
            p.setBrush(c2); p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(X[i], Y[i]), max(sz, 0.5), max(sz, 0.5))
        if o["bands"]:
            for b in self.bands:
                wy = cy + b[0] * R
                sg = QLinearGradient(0, wy - b[2] * R * 0.5, 0, wy + b[2] * R * 0.5)
                sg.setColorAt(0, QColor(br, bg, bb, 0)); sg.setColorAt(0.5, QColor(br, bg, bb, 10)); sg.setColorAt(1, QColor(br, bg, bb, 0))
                p.setBrush(sg); p.setPen(Qt.NoPen); p.drawEllipse(QPointF(cx, wy), R * 1.1, max(1.0, b[2] * R * 0.5))
        if self.state == "thinking" and o["status"] and bgmode != "Transparent":
            fade = min(1.0, self._task_t / 0.4, max(0.0, (2.2 - self._task_t) / 0.4))
            p.setPen(QColor(br, bg, bb, int(200 * fade))); p.setFont(theme.font(9.5, mono=True, spacing=1.5))
            p.drawText(QRectF(0, h - 40, w, 24), Qt.AlignCenter, self.TASKS[self._task])


# ===================================================================================== factory
def make_orb(style=None, transparent=False, interactive=True, pal=None):
    """Create the centre visual: Glass | Reactor | Particles | Aura | Phosphor. transparent=True = no backdrop at all (island Orb mode)."""
    from Backend.core import Config
    from Frontend.GUI.visuals.glass import GlassOrb
    style = (style or Config.get("OrbStyle", "Glass")).lower()
    if style == "particles":
        return ParticleOrb(transparent=transparent, interactive=interactive, pal=pal)
    if style == "aura":
        return AuraOrb(transparent=transparent, interactive=interactive, pal=pal)
    if style == "reactor":
        return ReactorOrb(transparent=transparent, interactive=interactive, pal=pal)
    if style == "phosphor":
        from Frontend.GUI.visuals.phosphor import PhosphorOrb
        return PhosphorOrb(transparent=transparent, interactive=interactive, pal=pal)
    return GlassOrb(pal=pal, interactive=interactive)
