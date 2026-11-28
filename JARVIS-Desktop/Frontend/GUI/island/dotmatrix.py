# -*- coding: utf-8 -*-
"""The image-generation animation: a dot-matrix that glows where soft blobs of light drift across it - a native, resolution-independent
re-creation of the supplied generation-animation video (measured from it: 26 x 26 grid, dots about 40 % of the pitch at their
brightest, dim dots shrink to specks, 2-3 broad blobs that wander, merge and fade in and out on a black field, accent-blue light).

    DotMatrix(n=26)            the loading animation (transparent background; put it on any dark surface)
    .set_caption("...")        small status text under the grid
    .reveal(QPixmap)           the finished picture: the dots swell into square tiles and dissolve into the image
    .set_error("...")          the grid goes quiet and shows the reason

Painting is ~700 tiny ellipses; the brightness field is computed with numpy, so it stays light on the CPU (and it stops when hidden).
"""
import math
import random

import numpy as np
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PyQt5.QtWidgets import QSizePolicy, QWidget

from Frontend.GUI import theme


class DotMatrix(QWidget):
    revealed = pyqtSignal()
    clicked = pyqtSignal()

    def __init__(self, n=26, pal=None, color=None, parent=None, fps=30, speed=1.0, rounded=True, caption=True, aspect=1.0):
        super().__init__(parent)
        self.n = n
        self.aspect = 1.0
        self.pal = pal
        self._color = QColor(color) if color else None
        self.speed = speed
        self.rounded = rounded
        self.show_caption = caption
        self.caption = ""
        self._t = random.random() * 20
        self._seed = [(random.random() * 6.28, 0.18 + random.random() * 0.33, 0.14 + random.random() * 0.30, random.random() * 6.28,
                       0.20 + random.random() * 0.34, random.random() * 6.28) for _ in range(3)]
        self.rows = n
        self.set_aspect(aspect)
        self._quiet = 0.0           # 0 = animating, 1 = error / idle
        self._pix = None
        self._reveal_t = None       # None | 0..1
        self._error = ""
        self._last = None
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._interval = int(1000 / fps)

    # ------------------------------------------------------------------ API
    def set_aspect(self, aspect: float):
        """Width / height of the picture being made: the grid keeps square cells, so a 9:16 picture gets a tall grid."""
        aspect = max(0.3, min(3.2, float(aspect or 1.0)))
        self.aspect = aspect
        self.rows = max(6, min(70, int(round(self.n / aspect))))
        ii, jj = np.meshgrid(np.arange(self.n), np.arange(self.rows))
        self._u = (ii + 0.5) / self.n
        self._v = (jj + 0.5) / self.rows
        self.update()

    def set_caption(self, text):
        self.caption = text or ""
        self.update()

    def set_color(self, c):
        self._color = QColor(c) if c else None

    def reveal(self, pix: QPixmap, instant=False):
        self._pix = pix
        self._reveal_t = 1.0 if instant else 0.0
        self._error = ""
        if not instant and not self._timer.isActive() and self.isVisible():
            self._timer.start(self._interval)
        self.update()

    def set_error(self, msg):
        self._error = msg or "Something went wrong."
        self._reveal_t = None
        self._pix = None
        self.update()

    def has_image(self):
        return self._pix is not None and self._reveal_t is not None and self._reveal_t >= 1.0

    def sizeHint(self):
        from PyQt5.QtCore import QSize
        return QSize(260, 260)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return w

    # ------------------------------------------------------------------ lifecycle
    def showEvent(self, e):
        self._timer.start(self._interval)
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def _tick(self):
        if not self.isVisible():
            return
        self._t += (self._interval / 1000.0) * self.speed
        if self._reveal_t is not None and self._reveal_t < 1.0:
            self._reveal_t = min(1.0, self._reveal_t + (self._interval / 1000.0) / 1.15)
            if self._reveal_t >= 1.0:
                self.revealed.emit()
        tgt = 1.0 if self._error else 0.0
        self._quiet += (tgt - self._quiet) * 0.12
        if self._reveal_t is not None and self._reveal_t >= 1.0:
            self._timer.stop()                                  # nothing moves any more: no CPU
        self.update()

    # ------------------------------------------------------------------ the brightness field
    def _field(self):
        t = self._t
        b = np.full((self.rows, self.n), 0.045)
        for k, (ph, fx, fy, ph2, fa, ph3) in enumerate(self._seed):
            cx = 0.5 + 0.36 * math.sin(t * fx * 1.3 + ph)
            cy = 0.5 + 0.36 * math.sin(t * fy * 1.1 + ph2 + k)
            amp = (0.5 + 0.5 * math.sin(t * fa + ph3)) ** 1.6
            sig = 0.12 + 0.05 * math.sin(t * 0.37 + k)
            d2 = (self._u - cx) ** 2 + (self._v - cy) ** 2
            b = b + amp * 0.95 * np.exp(-d2 / (2 * sig * sig))
        return np.clip(b, 0.0, 1.0)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        cap_h = 22 if (self.show_caption and (self.caption or self._error)) else 0
        rw = max(10.0, min(float(w), (h - cap_h) * self.aspect))              # the biggest rectangle of the picture's shape that fits
        rh = rw / self.aspect
        ox, oy = (w - rw) / 2, (h - cap_h - rh) / 2
        pitch = rw / self.n
        pal = self.pal or theme.C
        base = self._color or QColor(pal["accent"])
        dim = theme.mix(QColor(8, 12, 24), base, 0.35)
        reveal = self._reveal_t
        f = self._field() * (1.0 - 0.9 * self._quiet)
        p.setPen(Qt.NoPen)

        # tile coverage when the picture is arriving
        cover = None
        if reveal is not None and self._pix is not None:
            cover = QPainterPath()
        for j in range(self.rows):
            for i in range(self.n):
                b = float(f[j, i])
                cx, cy = ox + (i + 0.5) * pitch, oy + (j + 0.5) * pitch
                if reveal is not None:
                    order = (math.hypot(i - self.n / 2 + 0.5, j - self.rows / 2 + 0.5) / (max(self.n, self.rows) * 0.72)) * 0.55 + random_hash(i, j) * 0.30
                    local = max(0.0, min(1.0, (reveal - order * 0.7) / 0.30))
                    if cover is not None and local > 0.0:
                        s = pitch * (0.35 + 0.80 * local)                       # tiles swell past their cell so they merge into one picture
                        cover.addRoundedRect(QRectF(cx - s / 2, cy - s / 2, s, s), s * (0.5 - 0.42 * local), s * (0.5 - 0.42 * local))
                    b = b * (1.0 - local)
                r = pitch * (0.06 + 0.37 * (b ** 0.85))
                if r < 0.35:
                    continue
                c = theme.mix(dim, base, min(1.0, 0.25 + 0.95 * b))
                c.setAlpha(int(60 + 195 * min(1.0, b * 1.15)))
                p.setBrush(c)
                p.drawEllipse(QPointF(cx, cy), r, r)

        if cover is not None:
            p.save()
            rad = min(rw, rh) * 0.05 if self.rounded else 0
            clip = QPainterPath(); clip.addRoundedRect(QRectF(ox, oy, rw, rh), rad, rad)
            cover = clip if reveal >= 0.999 else cover.intersected(clip)       # finished: the whole picture, no seams
            p.setClipPath(cover)
            sc = self._pix.scaled(int(round(rw)), int(round(rh)), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)      # (same shape: no real cropping)
            p.drawPixmap(int(ox + (rw - sc.width()) / 2), int(oy + (rh - sc.height()) / 2), sc)
            p.restore()

        if cap_h:
            p.setPen(QColor(pal["danger"] if False else (pal["err"] if self._error else pal["muted"])))
            p.setFont(theme.font(9, False))
            text = self._error if self._error else self.caption
            fm = p.fontMetrics()
            p.drawText(QRectF(0, h - cap_h, w, cap_h), Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, int(w - 8)))


def random_hash(i, j):
    """Stable pseudo-random 0..1 per tile (so the dissolve order does not flicker between frames)."""
    x = math.sin(i * 12.9898 + j * 78.233) * 43758.5453
    return x - math.floor(x)
