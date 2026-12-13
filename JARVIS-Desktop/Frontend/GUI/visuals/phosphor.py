# -*- coding: utf-8 -*-
"""Phosphor orb (v5.9.2) - a ray-marched glowing torus of light (port of the "Phosphor" WebGL shader the user supplied).

Same API as the other orbs (set_state, set_level, clicked, options from orbopts "Phosphor"). Jarvis's state drives it: listening and speaking
brighten it with your voice level and stir it up, thinking spins it faster. It runs on the GPU through QOpenGLWidget; where OpenGL is not
available it falls back to a painted look-alike, so the app never fails because of it.
"""
import math
import time

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QRadialGradient, QConicalGradient, QPen
from PyQt5.QtWidgets import QSizePolicy, QWidget

from Frontend.GUI import theme
from Frontend.GUI.visuals import orbopts

VERT = """
attribute vec2 aPos;
void main() { gl_Position = vec4(aPos, 0.0, 1.0); }
"""

FRAG = """
#ifdef GL_ES
#ifdef GL_FRAGMENT_PRECISION_HIGH
precision highp float;
#else
precision mediump float;
#endif
#endif
uniform vec2  uRes;
uniform float uTime;
uniform vec3  uBg;
uniform float uOpaque;                              // v5.9.4: 0 = no background (premultiplied alpha), 1 = painted background
uniform vec3  uBase;
uniform float uSpread;
uniform float uRadius;
uniform float uDist;
uniform float uTurb;
uniform float uGain;

vec3 tanh3(vec3 x) {
    vec3 e = exp(-2.0 * abs(x));
    return sign(x) * (1.0 - e) / (1.0 + e);
}

void main() {
    vec3 dir = normalize(vec3(2.0 * gl_FragCoord.xy - uRes, 1.0 - uRes.y));
    vec3 acc = vec3(0.0);
    float z = 0.0;
    float d = 0.0;
    float s = 0.0;
    for (int i = 0; i < 80; i++) {
        vec3 p = z * dir;
        vec3 a = normalize(cos(vec3(1.0, 2.0, 0.0) + uTime - d * 8.0));
        p.z += uDist;
        a = a * dot(a, p) - cross(a, p);
        for (float k = 2.0; k < 10.0; k += 1.0) {
            a += uTurb * sin(a * k + uTime).yzx / k;
        }
        s = a.y;
        d = max(1e-6, 0.1 * abs(length(p) - uRadius) + 0.04 * abs(s));
        z += d;
        acc += (cos(s + vec3(0.0, 1.0, 2.0) * uSpread) + 1.0) / d * z;
    }
    vec3 glow = tanh3(acc * uBase * uGain);
    float cover = max(max(glow.r, glow.g), glow.b);
    if (uOpaque > 0.5) { gl_FragColor = vec4(uBg * (1.0 - cover) + glow, 1.0); return; }
    // v5.9.5: no background - cut the faint haze (it made a visible box) and fade out towards the edge, so only the ring of light remains
    vec2 q = (gl_FragCoord.xy - 0.5 * uRes) / (0.5 * min(uRes.x, uRes.y));
    float fade = 1.0 - smoothstep(0.80, 1.0, length(q));
    vec3 g2 = max(glow - 0.09, 0.0) * (1.0 / 0.91) * fade;
    float c2 = clamp(max(max(g2.r, g2.g), g2.b) * 1.1, 0.0, 1.0);
    gl_FragColor = vec4(min(g2, vec3(c2)), c2);
}
"""

REF_RADIUS, REF_EXPOSURE, TAU = 3.0, 3e4, 6.283185307179586


def _rgb(c: QColor):
    return c.redF(), c.greenF(), c.blueF()


class _PhosphorMixin:
    """State, options and the uniform values - shared by the GL widget and the painted fallback."""
    STYLE = "Phosphor"

    def _init_common(self, transparent, interactive, pal):
        self.state, self.level = "idle", 0.0
        self.transparent, self.pal, self._interactive = transparent, pal, interactive
        self.opts = orbopts.get(self.STYLE)
        orbopts.bus.changed.connect(self._opts_changed)
        self._clock, self._boost, self._last = 0.0, 0.0, time.perf_counter()
        if interactive:
            self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumSize(220, 220)

    def set_state(self, s):
        self.state = s
        # v5.9.7: half the frames while idle (the swirl is slow then anyway) - less GPU and battery
        t = getattr(self, "_timer", None)
        if t is not None:
            t.setInterval(int(1000 / (self._fps if s in ("listening", "thinking", "speaking") else max(12, self._fps // 2))))

    def set_level(self, v):
        self.level = max(self.level * 0.6, v) if v > self.level else self.level * 0.85 + v * 0.15

    def _opts_changed(self, style):
        if style == self.STYLE:
            self.opts = orbopts.get(self.STYLE)
            self.update()

    def mouseReleaseEvent(self, e):
        if self._interactive and e.button() == Qt.LeftButton:
            self.clicked.emit()

    def _advance(self):
        now = time.perf_counter()
        dt = min(0.05, max(0.0, now - self._last))
        self._last = now
        o = self.opts
        rate = max(0.0, min(100.0, float(o.get("speed", 100)))) / 50.0
        if self.state == "thinking":
            rate *= 1.9
        want = 0.0
        if self.state in ("listening", "speaking"):
            want = 0.25 + min(1.0, self.level * 3.0) * 0.75
        self._boost += (want - self._boost) * min(1.0, dt * 6.0)
        self._clock = (self._clock + dt * rate) % TAU

    def _uniforms(self, w, h):
        o, pal = self.opts, (self.pal or theme.C)
        mode = o.get("color", "White")
        if mode == "Accent":
            base = QColor(pal["accent"]).lighter(140)
        elif mode == "Custom":
            base = QColor(o.get("custom", "#9BD8FF"))
        else:
            base = QColor("#FFFFFF")
        bgmode = o.get("background", "None")
        bg = QColor("#000000") if bgmode == "Black" else QColor(pal.get("panel", "#10141F")) if bgmode == "Theme" else QColor(pal.get("bg", "#0B0F17"))
        opaque = 0.0 if (bgmode in ("None", "Transparent") or self.transparent) else 1.0
        gain = max(10.0, min(400.0, float(o.get("brightness", 176)))) / 100.0 / REF_EXPOSURE * (1.0 + 0.9 * self._boost)
        turb = max(0.0, min(200.0, float(o.get("turbulence", 49)))) / 100.0 + 0.35 * self._boost
        return {"uRes": (float(w), float(h)), "uTime": self._clock, "uBg": _rgb(bg), "uBase": _rgb(base),
                "uSpread": max(0.0, min(100.0, float(o.get("spectrum", 100)))) / 100.0,
                "uRadius": max(20.0, min(200.0, float(o.get("size", 200)))) / 100.0 * REF_RADIUS,
                "uDist": max(2.0, min(20.0, float(o.get("distance", 12)))), "uTurb": turb, "uGain": gain, "uOpaque": opaque}


try:
    from PyQt5.QtWidgets import QOpenGLWidget
    from PyQt5.QtGui import QOpenGLShader, QOpenGLShaderProgram, QOpenGLVersionProfile, QSurfaceFormat
    _HAVE_GL = True
except Exception:                                   # a PyQt5 build without OpenGL
    _HAVE_GL = False


if _HAVE_GL:
    class PhosphorGL(QOpenGLWidget, _PhosphorMixin):
        clicked = pyqtSignal()

        def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
            super().__init__(parent)
            # v5.9.4: an alpha channel + stack-on-top so the orb floats on the page with no black box (background "None")
            fmt = QSurfaceFormat.defaultFormat()
            fmt.setAlphaBufferSize(8)
            self.setFormat(fmt)
            self.setAttribute(Qt.WA_AlwaysStackOnTop, True)
            self.setAttribute(Qt.WA_TranslucentBackground, True)
            self._init_common(transparent, interactive, pal)
            self._prog, self._gl, self.failed = None, None, False
            self._timer = QTimer(self)
            self._timer.timeout.connect(self._frame)
            self._fps = fps
            self._timer.setInterval(int(1000 / max(12, fps // 2)))

        def showEvent(self, e):
            self._last = time.perf_counter(); self._timer.start(); super().showEvent(e)

        def hideEvent(self, e):
            self._timer.stop(); super().hideEvent(e)

        def _frame(self):
            self._advance()
            self.update()

        def initializeGL(self):
            try:
                ctx = self.context()
                prof = QOpenGLVersionProfile()
                prof.setVersion(2, 0)
                self._gl = ctx.versionFunctions(prof) if not ctx.isOpenGLES() else ctx.versionFunctions()
                if self._gl is None:
                    raise RuntimeError("no OpenGL functions")
                self._gl.initializeOpenGLFunctions()
                p = QOpenGLShaderProgram(self)
                if not p.addShaderFromSourceCode(QOpenGLShader.Vertex, VERT) or not p.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAG):
                    raise RuntimeError(p.log())
                p.bindAttributeLocation("aPos", 0)
                if not p.link():
                    raise RuntimeError(p.log())
                self._prog = p
            except Exception as e:
                from Backend.core.Config import log
                log.info("Phosphor orb: OpenGL unavailable (%s) - using the painted version", e)
                self.failed = True

        def paintGL(self):
            gl = self._gl
            if self.failed or self._prog is None or gl is None:
                return
            r = self.devicePixelRatioF()
            w, h = int(self.width() * r), int(self.height() * r)
            gl.glViewport(0, 0, w, h)
            gl.glDisable(0x0BE2)                         # GL_BLEND: write the premultiplied colour + alpha as they are
            p = self._prog
            p.bind()
            from PyQt5.QtGui import QVector2D, QVector3D
            for k, v in self._uniforms(w, h).items():
                loc = p.uniformLocation(k)
                if loc < 0:
                    continue
                if isinstance(v, tuple):
                    p.setUniformValue(loc, QVector2D(*v) if len(v) == 2 else QVector3D(*v))
                else:
                    p.setUniformValue(loc, float(v))
            p.enableAttributeArray(0)
            p.setAttributeArray(0, [QVector2D(-1.0, -1.0), QVector2D(3.0, -1.0), QVector2D(-1.0, 3.0)])
            gl.glDrawArrays(0x0004, 0, 3)                # GL_TRIANGLES
            p.disableAttributeArray(0)
            p.release()


class PhosphorPainted(QWidget, _PhosphorMixin):
    """Fallback without OpenGL: two bright crescents swirling on a faint torus, coloured like the shader."""
    clicked = pyqtSignal()

    def __init__(self, parent=None, transparent=False, interactive=True, pal=None, fps=30):
        super().__init__(parent)
        self._init_common(transparent, interactive, pal)
        self._fps = fps
        self._timer = QTimer(self); self._timer.timeout.connect(lambda: (self._advance(), self.update())); self._timer.setInterval(int(1000 / max(12, fps // 2)))

    def showEvent(self, e):
        self._last = time.perf_counter(); self._timer.start(); super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop(); super().hideEvent(e)

    def paintEvent(self, _):
        u = self._uniforms(self.width(), self.height())
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        bg = QColor.fromRgbF(*u["uBg"])
        if u["uOpaque"] > 0.5:
            p.fillRect(self.rect(), bg)
        c = QPointF(self.width() / 2, self.height() / 2)
        R = min(self.width(), self.height()) * 0.30 * (u["uRadius"] / 6.0) ** 0.5
        base = QColor.fromRgbF(*u["uBase"])
        g = QRadialGradient(c, R * 1.25)
        g.setColorAt(0.55, QColor(base.red(), base.green(), base.blue(), 0))
        g.setColorAt(0.8, QColor(90, 150, 220, 70))
        g.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setPen(Qt.NoPen); p.setBrush(g); p.drawEllipse(c, R * 1.25, R * 1.25)
        t = math.degrees(u["uTime"]) * 2
        for k, tint in ((0, QColor(255, 210, 150)), (180, QColor(200, 240, 255))):
            cg = QConicalGradient(c, -t - k)
            cg.setColorAt(0.0, QColor(tint.red(), tint.green(), tint.blue(), 235))
            cg.setColorAt(0.18, QColor(tint.red(), tint.green(), tint.blue(), 60))
            cg.setColorAt(0.3, QColor(0, 0, 0, 0)); cg.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.setPen(QPen(cg, R * (0.16 + 0.1 * self._boost), Qt.SolidLine, Qt.RoundCap)); p.setBrush(Qt.NoBrush)
            p.drawEllipse(c, R, R)
        p.end()


def PhosphorOrb(parent=None, transparent=False, interactive=True, pal=None, fps=30):
    """The GL orb when OpenGL works (Setting PhosphorGL = Off forces the painted one)."""
    from Backend.core import Config
    if _HAVE_GL and Config.flag("PhosphorGL", True):
        try:
            return PhosphorGL(parent, transparent, interactive, pal, fps)
        except Exception:
            pass
    return PhosphorPainted(parent, transparent, interactive, pal, fps)


PhosphorOrb.STYLE = "Phosphor"
