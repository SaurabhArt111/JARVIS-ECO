# -*- coding: utf-8 -*-
"""The Barndoor protocol screen (v5.8 redesign): one frameless, always-on-top cover on EVERY display while the PC is sealed.

What it looks like
  * every display: a large clock and date, the animated JARVIS shield, "BARNDOOR PROTOCOL", who sealed it and for how long, and which display
    this is ("Display 2 of 3");
  * the PIN panel opens on the display you click or type on (Ctrl+Shift+Alt+D opens it under the mouse): PIN dots, an on-screen keypad,
    tries left, a live countdown after too many wrong PINs and a shake on a wrong PIN.

Multiple displays
  * plugging in / removing a display, or changing resolution / scaling, re-covers within a second (QGuiApplication screenAdded /
    screenRemoved / geometry changes, plus a periodic check), so a newly attached monitor is never left uncovered.

Staying on top
  * every 250 ms each cover takes the top of the Z-order back; Alt+F4, Alt+Tab, the Windows key, Ctrl+Esc, Ctrl+Shift+Esc are swallowed.
  * The Win32 calls go through Backend/core/Win32.user32 (keeps the GIL on the GUI thread) - the old ctypes.windll calls every 250 ms were
    one of the paths to the 0xC0000005 crashes.
State lives in Backend/core/Bandoor.py; this file only draws it.
"""
import math
import sys
import time

from PyQt5.QtCore import QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient, QLinearGradient
from PyQt5.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

from Backend.core import Bandoor
from Backend.core import Config
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
ACCENT = QColor("#22D3EE")
ACCENT2 = QColor("#5B8CFF")
DANGER = QColor("#FF4D6A")
TEXT = QColor("#EAF1FF")
MUTED = QColor("#8A97B4")

PANEL_CSS = """
#bpanel{background:rgba(9,14,28,238);border:1px solid #22304F;border-radius:26px}
QLabel{color:#EAF1FF;background:transparent}
QLabel#msg{color:#8A97B4;font-size:13px}
QLabel#dots{font-size:26px;letter-spacing:10px;color:#22D3EE}
QLineEdit{background:transparent;border:none;color:transparent;selection-background-color:transparent}
QPushButton{background:rgba(255,255,255,10);color:#EAF1FF;border:1px solid #22304F;border-radius:30px;font-size:20px;font-weight:500}
QPushButton:hover{background:rgba(34,211,238,30);border-color:#22D3EE}
QPushButton:pressed{background:rgba(34,211,238,70)}
QPushButton#act{background:qlineargradient(x1:0,y1:0,x2:1,y2:0,stop:0 #22D3EE,stop:1 #5B8CFF);color:#03131C;border:none;font-size:15px;font-weight:700}
QPushButton#ghost{background:transparent;border:none;color:#8A97B4;font-size:14px}
QPushButton#ghost:hover{color:#EAF1FF}
"""


def _fmt_for(ms_since: int) -> str:
    if not ms_since:
        return ""
    s = max(0, int(time.time() - ms_since / 1000))
    if s < 60:
        return "under a minute"
    if s < 3600:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


class _PinPanel(QWidget):
    """PIN entry with dots and a keypad. One instance moves to whichever display is being used."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("bpanel")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(PANEL_CSS)
        v = QVBoxLayout(self)
        v.setContentsMargins(30, 26, 30, 22)
        v.setSpacing(10)
        title = QLabel("Enter the Barndoor PIN")
        title.setFont(QFont("Segoe UI", 15, QFont.DemiBold))
        title.setAlignment(Qt.AlignCenter)
        self.dots = QLabel("")
        self.dots.setObjectName("dots")
        self.dots.setAlignment(Qt.AlignCenter)
        self.dots.setMinimumHeight(40)
        self.pin = QLineEdit(self)                       # invisible: receives typing and paste, the dots show it
        self.pin.setMaxLength(8)
        self.pin.setEchoMode(QLineEdit.Password)
        self.pin.setFixedSize(1, 1)
        self.pin.textChanged.connect(self._dots)
        self.pin.returnPressed.connect(self.submit)
        self.msg = QLabel(" ")
        self.msg.setObjectName("msg")
        self.msg.setAlignment(Qt.AlignCenter)
        grid = QGridLayout()
        grid.setSpacing(12)
        keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "→"]
        for i, k in enumerate(keys):
            b = QPushButton(k)
            b.setFixedSize(60, 60)
            b.setFocusPolicy(Qt.NoFocus)
            if k == "→":
                b.setObjectName("act")
                b.clicked.connect(self.submit)
            elif k == "⌫":
                b.clicked.connect(lambda: self.pin.backspace())
            else:
                b.clicked.connect(lambda _=False, d=k: self.pin.insert(d))
            grid.addWidget(b, i // 3, i % 3, Qt.AlignCenter)
        cancel = QPushButton("Cancel")
        cancel.setObjectName("ghost")
        cancel.setFocusPolicy(Qt.NoFocus)
        cancel.clicked.connect(self.close_panel)
        v.addWidget(title)
        v.addWidget(self.dots)
        v.addWidget(self.msg)
        v.addLayout(grid)
        v.addWidget(cancel, 0, Qt.AlignCenter)
        self.setFixedSize(330, 470)
        self._wait_timer = QTimer(self)
        self._wait_timer.setInterval(500)
        self._wait_timer.timeout.connect(self._refresh_wait)
        self.hide()

    def _dots(self, t):
        self.dots.setText("●" * len(t) + "○" * max(0, 4 - len(t)))

    def open_on(self, screen_widget):
        self.setParent(screen_widget)
        h = screen_widget.height()
        self.move((screen_widget.width() - self.width()) // 2, max(16, (h - self.height()) // 2))      # the empty centre
        self.pin.clear()
        self._dots("")
        self._status()
        self.show()
        self.raise_()
        screen_widget.activateWindow()
        self.pin.setFocus(Qt.OtherFocusReason)
        self._wait_timer.start()

    def close_panel(self):
        self.pin.clear()
        self._wait_timer.stop()
        self.hide()

    def _status(self, text=None, bad=False):
        st = Bandoor.state()
        if st.get("wait"):
            text, bad = f"Too many wrong PINs. Try again in {st['wait']} s.", True
        elif text is None:
            left = st.get("left", 5)
            text = "Type your PIN or use the keypad." if left >= st.get("max_tries", 5) else f"{left} tries left."
        self.msg.setText(text)
        self.msg.setStyleSheet(f"color:{'#FF6B7D' if bad else '#8A97B4'}")

    def _refresh_wait(self):
        if Bandoor.state().get("wait"):
            self._status()

    def submit(self):
        if not self.pin.text():
            return
        ok, msg = Bandoor.unlock_with_pin(self.pin.text())
        self.pin.clear()
        if not ok:
            self._status(msg, True)
            self._shake()

    def _shake(self):
        a = QPropertyAnimation(self, b"pos", self)
        p = self.pos()
        a.setDuration(320)
        for i, dx in enumerate((0, -14, 12, -9, 6, -3, 0)):
            a.setKeyValueAt(i / 6, QPoint(p.x() + dx, p.y()))
        a.start(QPropertyAnimation.DeleteWhenStopped)



# ================================================================================================ background (v5.9.1)
# Drawn from the "Bhandoor Protocol - Ambient Background V3" scene: a 1585 x 992 canvas scaled to cover the display (like
# preserveAspectRatio="xMidYMid slice"), a large disc (r = 750) centred at (790, 842) whose top edge is the glowing rim. Qt has no SVG
# filters, so each blurred glow is painted on its own layer and softened by scaling it down and up again (close to a gaussian blur).
# Everything but the breathing crown is painted once per display size and cached.
_SCENE_W, _SCENE_H = 1585.0, 992.0
_DISC_C, _DISC_R = (790.0, 842.0), 750.0
_scene_cache = {}


def _stops(g, stops):
    for off, col, a in stops:
        c = QColor(col)
        c.setAlphaF(a)
        g.setColorAt(off, c)
    return g


def _rim_path():
    from PyQt5.QtGui import QPainterPath as _PP
    cx, cy = _DISC_C
    path = _PP()
    rect = QRectF(cx - _DISC_R, cy - _DISC_R, 2 * _DISC_R, 2 * _DISC_R)
    path.arcMoveTo(rect, 180)
    path.arcTo(rect, 180, -180)
    return path


def _glow_fade():
    return _stops(QLinearGradient(200, 0, 1380, 0), [(0, "#00c8e0", 0), (.22, "#00c8e0", .35), (.40, "#00d8ee", .80), (.50, "#00e8f8", 1),
                                                    (.60, "#00d8ee", .80), (.78, "#00c8e0", .32), (1, "#00c8e0", 0)])


def _rim_fade():
    return _stops(QLinearGradient(120, 0, 1460, 0), [(0, "#0a8fa3", 0), (.08, "#0fa6bb", .18), (.25, "#16c9dc", .55), (.40, "#10e0f0", .88),
                                                    (.50, "#14f2ff", 1), (.60, "#10e0f0", .88), (.75, "#16c9dc", .50), (.92, "#0fa6bb", .14),
                                                    (1, "#0a8fa3", 0)])


def _peak_fade():
    return _stops(QLinearGradient(560, 0, 1020, 0), [(0, "#2af5ff", 0), (.30, "#2af5ff", .55), (.50, "#9bfdff", 1), (.70, "#2af5ff", .55),
                                                    (1, "#2af5ff", 0)])


def _soften(img, sd_px: float):
    """Approximate a gaussian blur of sd_px pixels: scale down, then back up with smooth filtering (twice, to hide the steps)."""
    from PyQt5.QtGui import QImage
    if sd_px < 1.2:
        return img
    w, h = img.width(), img.height()
    f = max(1.0, sd_px / 1.6)
    a = img.scaled(max(1, int(w / f)), max(1, int(h / f)), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    b = a.scaled(max(1, a.width() // 2), max(1, a.height() // 2), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    a = b.scaled(a.width(), a.height(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    out = a.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    return out.convertToFormat(QImage.Format_ARGB32_Premultiplied)


def _scene(w: int, h: int):
    """(base, crown) images for a w x h display; crown = the bright hot-spot at the top of the arc (drawn with a breathing opacity)."""
    key = (w, h)
    if key in _scene_cache:
        return _scene_cache[key]
    from PyQt5.QtGui import QBrush, QImage, QTransform
    k = max(w / _SCENE_W, h / _SCENE_H)
    ox, oy = (w - _SCENE_W * k) / 2, (h - _SCENE_H * k) / 2
    cx, cy = _DISC_C
    disc = QPainterPath()
    disc.addEllipse(QPointF(cx, cy), _DISC_R, _DISC_R)
    rim = _rim_path()

    def layer():
        im = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
        im.fill(Qt.transparent)
        q = QPainter(im)
        q.setRenderHint(QPainter.Antialiasing)
        q.translate(ox, oy)
        q.scale(k, k)
        return im, q

    def stroke(q, grad, width, opacity):
        pen = QPen(QBrush(grad), width)
        pen.setCapStyle(Qt.RoundCap)
        q.setOpacity(opacity)
        q.setPen(pen)
        q.setBrush(Qt.NoBrush)
        q.drawPath(rim)
        q.setOpacity(1.0)

    base, p = layer()
    # 1. backdrop
    p.fillRect(QRectF(-ox / k, -oy / k, w / k, h / k), _stops(QLinearGradient(0, 0, _SCENE_W, _SCENE_H * 0.15),
                                                          [(0, "#01111f", 1), (.5, "#000e1e", 1), (1, "#000a1a", 1)]))
    # 2. disc body + darker right side + the soft light under the rim
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(_stops(QRadialGradient(790, 800, 780), [(0, "#002944", 1), (.30, "#00233d", 1), (.58, "#001d34", 1), (.82, "#001629", 1),
                                                              (1, "#00101f", 1)])))
    p.drawPath(disc)
    p.setBrush(QBrush(_stops(QLinearGradient(0, 0, _SCENE_W, 0), [(0, "#000616", 0), (.55, "#000616", 0), (1, "#000616", .30)])))
    p.drawPath(disc)
    under = QBrush(_stops(QRadialGradient(790, 92, 620), [(0, "#0a8fa8", .30), (.25, "#067a96", .16), (.6, "#044a68", .05), (1, "#003050", 0)]))
    under.setTransform(QTransform().translate(790, 92).scale(1, .62).translate(-790, -92))
    p.setBrush(under)
    p.drawPath(disc)
    p.end()

    def blurred(width, opacity, sd, clip=False):
        im, q = layer()
        if clip:
            q.setClipPath(disc)
        stroke(q, _glow_fade(), width, 1.0)
        q.end()
        im = _soften(im, sd * k)
        pp = QPainter(base)
        pp.setOpacity(opacity)
        pp.drawImage(0, 0, im)
        pp.end()

    # 3. outer glow (short), 4. inner glow bleeding down into the disc
    blurred(10, .55, 6)
    blurred(14, .16, 16)
    blurred(110, .34, 42, clip=True)
    blurred(64, .42, 16, clip=True)
    blurred(22, .62, 6, clip=True)
    # 5. the crisp rim line
    p = QPainter(base)
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(ox, oy)
    p.scale(k, k)
    stroke(p, _rim_fade(), 1.5, 1.0)
    # 6. vignette
    vig = QBrush(_stops(QRadialGradient(792, 520, 1000), [(.45, "#00040c", 0), (.80, "#00040c", .28), (1, "#00030a", .62)]))
    vig.setTransform(QTransform().translate(792, 520).scale(1, .78).translate(-792, -520))
    p.setPen(Qt.NoPen)
    p.setBrush(vig)
    p.drawRect(QRectF(-ox / k - 2, -oy / k - 2, w / k + 4, h / k + 4))
    p.end()
    # crown (animated separately): blurred 5 px stroke at .7 + a 2.4 px core
    crown, q = layer()
    stroke(q, _peak_fade(), 5, 1.0)
    q.end()
    crown = _soften(crown, 3 * k)
    top, q = layer()
    stroke(q, _peak_fade(), 2.4, 1.0)
    q.end()
    final, q = layer()
    q.resetTransform()
    q.setOpacity(.7)
    q.drawImage(0, 0, crown)
    q.setOpacity(1.0)
    q.drawImage(0, 0, top)
    q.end()
    if len(_scene_cache) > 6:
        _scene_cache.clear()
    _scene_cache[key] = (base, final, QRectF(ox + 540 * k, oy + 40 * k, 500 * k, 140 * k))
    return _scene_cache[key]


class _Screen(QWidget):
    """One display's cover (v5.9 design): a quiet horizon glow at the top, the clock top-right, BARNDOOR PROTOCOL bottom-left, and an Options
    button bottom-right. The middle stays empty. Nothing opens by "any key" any more: Options > Unlock with PIN (or Enter) shows the PIN pad."""
    wantsPin = pyqtSignal(object)
    wantsMenu = pyqtSignal(object, QPoint)

    def __init__(self, screen, index: int, total: int, owner):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.X11BypassWindowManagerHint)
        self.qscreen, self.index, self.total, self.owner = screen, index, total, owner
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.ArrowCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setGeometry(screen.geometry())
        self.t0 = time.time()
        self._hover = False

    def place(self):
        g = self.qscreen.geometry()
        if self.geometry() != g:
            self.setGeometry(g)
        if self.windowHandle() is not None and self.windowHandle().screen() is not self.qscreen:
            self.windowHandle().setScreen(self.qscreen)
        self.showFullScreen()

    # ---- geometry of the Options pill (bottom-right)
    def pill_rect(self) -> QRectF:
        w, h = self.width(), self.height()
        pw, ph = 300, 52
        mid = getattr(self, "_text_mid", 0) or (h - max(48, h * 0.085) - 30)
        return QRectF(w - pw - max(40, w * 0.035), mid - ph / 2, pw, ph)

    def emblem_rect(self) -> QRect:          # the animated part: the crown of the arc (kept for the repaint timer)
        try:
            return _scene(self.width(), self.height())[2].toRect().adjusted(-8, -8, 8, 8)
        except Exception:
            return QRect(0, 0, self.width(), int(self.height() * 0.3))

    # ---- input
    def mousePressEvent(self, e):
        self.activateWindow(); self.setFocus()           # so Enter / digits / Ctrl+Shift+Alt+D reach the cover after any click
        if self.pill_rect().contains(e.pos()):
            r = self.pill_rect()
            # v5.9.3: the left part of the pill ("Enter ↵") opens the PIN box directly; the rest opens the Options menu
            if e.pos().x() < r.left() + 92:
                self.wantsPin.emit(self)
            else:
                self.wantsMenu.emit(self, QPoint(int(r.right()), int(r.top()) - 8))

    def mouseMoveEvent(self, e):
        hov = self.pill_rect().contains(e.pos())
        if hov != self._hover:
            self._hover = hov
            self.setCursor(Qt.PointingHandCursor if hov else Qt.ArrowCursor)
            self.update(self.pill_rect().toRect().adjusted(-4, -4, 4, 4))

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_F4 and e.modifiers() & Qt.AltModifier:
            return
        p = self.owner.panel
        if p.isVisible() and p.parent() is self:
            if k == Qt.Key_Escape:
                p.close_panel()
                return
            if Qt.Key_0 <= k <= Qt.Key_9 or k in (Qt.Key_Backspace, Qt.Key_Return, Qt.Key_Enter):
                p.pin.setFocus()
                QApplication.sendEvent(p.pin, e)
            return
        mods = e.modifiers()
        if k == Qt.Key_D and mods & Qt.ControlModifier and mods & Qt.ShiftModifier and mods & Qt.AltModifier:
            self.wantsPin.emit(self)                    # v5.9.3: Ctrl+Shift+Alt+D works on the cover itself too
            return
        if Qt.Key_0 <= k <= Qt.Key_9:                   # start typing the PIN straight away: the box opens with that digit in it
            self.wantsPin.emit(self)
            p = self.owner.panel
            if p.isVisible():
                p.pin.setFocus(); QApplication.sendEvent(p.pin, e)
            return
        if k in (Qt.Key_Return, Qt.Key_Enter):          # the shortcut shown on the pill
            self.wantsPin.emit(self)
        elif k in (Qt.Key_Menu, Qt.Key_Space):
            r = self.pill_rect()
            self.wantsMenu.emit(self, QPoint(int(r.right()), int(r.top()) - 8))

    def closeEvent(self, e):
        e.ignore() if Bandoor.locked() else e.accept()

    def changeEvent(self, e):
        super().changeEvent(e)
        if Bandoor.locked() and self.isMinimized():
            QTimer.singleShot(0, self.showFullScreen)

    # ---- drawing
    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        t = time.time() - self.t0
        st = Bandoor.state()
        base, crown, _ = _scene(w, h)
        p.drawImage(0, 0, base)
        p.setOpacity(0.88 + 0.12 * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 6.0)))   # the crown breathes (6 s), like the design
        p.drawImage(0, 0, crown)
        p.setOpacity(1.0)
        # top-right: clock, date, accent bar
        m = max(40, w * 0.035)
        fc = QFont("Segoe UI Light")
        fc.setPixelSize(max(48, int(h * 0.085)))
        p.setFont(fc)
        ch = p.fontMetrics().height()
        clock_r = QRectF(w - m - 620, m * 0.7, 600, ch)
        p.setPen(QColor("#EAF6FF"))
        p.drawText(clock_r, Qt.AlignRight | Qt.AlignVCenter, time.strftime("%H:%M"))
        fd = QFont("Segoe UI")
        fd.setPixelSize(max(12, int(h * 0.0165)))
        fd.setLetterSpacing(QFont.AbsoluteSpacing, max(3, h * 0.0035))
        p.setFont(fd)
        dh = p.fontMetrics().height()
        date_r = QRectF(w - m - 620, clock_r.bottom() - ch * 0.08, 600, dh)
        p.setPen(QColor(170, 196, 214))
        p.drawText(date_r, Qt.AlignRight | Qt.AlignVCenter, time.strftime("%a, %d %B").upper())
        p.setPen(Qt.NoPen); p.setBrush(QColor(34, 211, 238))
        p.drawRoundedRect(QRectF(w - m + 14, clock_r.top() + ch * 0.12, 3, date_r.bottom() - clock_r.top() - ch * 0.12), 1.5, 1.5)
        # bottom-left: title, then who / since on its own line (measured, so they never overlap)
        ft = QFont("Segoe UI Semilight")
        ft.setPixelSize(max(20, int(h * 0.03)))
        ft.setLetterSpacing(QFont.AbsoluteSpacing, max(5, h * 0.0065))
        fs = QFont("Segoe UI")
        fs.setPixelSize(max(13, int(h * 0.0165)))
        from PyQt5.QtGui import QFontMetricsF
        th, sh = QFontMetricsF(ft).height(), QFontMetricsF(fs).height()
        block = th + 6 + sh
        by = h - max(48, h * 0.085) - block
        p.drawRoundedRect(QRectF(m, by + 2, 3, block - 4), 1.5, 1.5)
        p.setFont(ft); p.setPen(QColor("#F2FAFF"))
        p.drawText(QRectF(m + 22, by, w * 0.6, th), Qt.AlignLeft | Qt.AlignVCenter, "BARNDOOR PROTOCOL")
        since = time.strftime("%H:%M", time.localtime(st["since"] / 1000)) if st["since"] else ""
        line = "Barndoor mode on" + (f"  ·  by {st['by']}" if st.get("by") else "") + (f"  ·  since {since}" if since else "") + \
               (f"  ·  {_fmt_for(st['since'])}" if st["since"] else "")
        if st.get("wait"):
            line = f"Too many wrong PINs  ·  try again in {st['wait']} s"
        p.setFont(fs)
        p.setPen(QColor(122, 150, 170) if not st.get("wait") else QColor("#FF7A8C"))
        p.drawText(QRectF(m + 22, by + th + 6, w * 0.6, sh), Qt.AlignLeft | Qt.AlignVCenter, line)
        self._text_mid = by + block / 2
        if self.total > 1:
            p.setPen(QColor(90, 118, 140))
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(QRectF(m, m * 0.75, 300, 20), Qt.AlignLeft | Qt.AlignVCenter, f"DISPLAY {self.index} / {self.total}")
        if getattr(self, "_num_until", 0) > time.time():
            p.setPen(QColor(34, 211, 238, 200))
            p.setFont(QFont("Segoe UI Light", int(h * 0.22)))
            p.drawText(QRectF(0, 0, w, h), Qt.AlignCenter, str(self.index))
        # bottom-right: the Options pill (Enter chip | gear + label)
        panel_here = self.owner.panel.isVisible() and self.owner.panel.parent() is self
        if not panel_here:
            r = self.pill_rect()
            p.setPen(QPen(QColor(34, 211, 238, 200 if self._hover else 120), 1.2))
            p.setBrush(QColor(34, 211, 238, 28 if self._hover else 10))
            p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
            chip = QRectF(r.left() + 22, r.center().y() - 12, 62, 24)
            p.setPen(QPen(QColor(220, 240, 250, 210), 1)); p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(chip, 4, 4)
            p.setFont(QFont("Segoe UI", 9))
            p.drawText(chip, Qt.AlignCenter, "Enter ↵")
            p.setPen(QPen(QColor(34, 211, 238, 160), 1.2))
            p.drawLine(int(chip.right() + 16), int(r.top() + 14), int(chip.right() + 16), int(r.bottom() - 14))
            gear_c = QPointF(chip.right() + 40, r.center().y())
            _draw_gear(p, gear_c, 8.5, QColor(220, 240, 250))
            p.setPen(QColor(220, 240, 250))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(gear_c.x() + 16, r.top(), r.right() - gear_c.x() - 30, r.height()), Qt.AlignLeft | Qt.AlignVCenter, "Barndoor options")
        p.end()


def _draw_gear(p, c, r, col):
    """A small settings gear (no icon font needed)."""
    path = QPainterPath()
    teeth = 8
    for i in range(teeth * 2):
        ang = math.pi * i / teeth
        rad = r if i % 2 == 0 else r * 0.74
        pt = QPointF(c.x() + rad * math.cos(ang), c.y() + rad * math.sin(ang))
        (path.moveTo if i == 0 else path.lineTo)(pt)
    path.closeSubpath()
    p.setPen(QPen(col, 1.4)); p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.drawEllipse(c, r * 0.32, r * 0.32)


class BandoorLock(QWidget):
    """Owns the covers; lives for the whole session (hidden while unlocked)."""
    changed = pyqtSignal(dict)            # Bandoor state, delivered on the GUI thread
    pinRequested = pyqtSignal()           # Ctrl+Shift+Alt+D from the keyboard hook thread

    def __init__(self):
        super().__init__()
        self.pinRequested.connect(self.show_pin)
        self.screens = []
        self._hooks = []
        self.panel = _PinPanel(None)
        self.tick = QTimer(self)
        self.tick.setInterval(250)
        self.tick.timeout.connect(self._enforce)
        self.anim = QTimer(self)                      # ~30 fps, repaints only the emblem
        self.anim.setInterval(33)
        self.anim.timeout.connect(self._animate)
        self.clock = QTimer(self)                     # clock, "for 5 min", countdown
        self.clock.setInterval(1000)
        self.clock.timeout.connect(lambda: [s.update() for s in self.screens])
        self.changed.connect(self._apply)
        Bandoor.listeners.append(lambda s: self.changed.emit(s))
        app = QGuiApplication.instance()
        # decorated slots, not lambdas: Qt-singleton signals connected to Python closures were the 5.8.1 crash (see Backend/link/host.py)
        app.screenAdded.connect(self._on_screens_changed)
        app.screenRemoved.connect(self._on_screens_changed)
        app.primaryScreenChanged.connect(self._on_screens_changed)
        self._sig = None
        QTimer.singleShot(1500, lambda: self._apply(Bandoor.state()))     # sealed before a restart: seal again

    # ---- public
    def show_pin(self):
        """Ctrl+Shift+Alt+D or the phone: open the PIN panel on the display under the mouse."""
        if not Bandoor.locked() or not self.screens:
            return
        at = QGuiApplication.screenAt(QCursor.pos())
        target = next((s for s in self.screens if s.qscreen is at), None) or self.screens[0]
        self._open_pin(target)

    # ---- internals
    def _open_pin(self, screen_widget):
        for s in self.screens:
            s.update()
        self.panel.open_on(screen_widget)

    def _open_menu(self, screen_widget, at: QPoint):
        """Barndoor options: unlock with the PIN first; also turn the displays off or show which display this is."""
        m = QMenu(screen_widget)
        m.setStyleSheet("QMenu{background:#0B1A2A;color:#EAF6FF;border:1px solid #1F4A63;border-radius:10px;padding:6px}"
                        "QMenu::item{padding:9px 26px 9px 18px;border-radius:6px}QMenu::item:selected{background:#123B55}"
                        "QMenu::item:disabled{color:#5F7C92}QMenu::separator{height:1px;background:#1F4A63;margin:6px 10px}")
        st = Bandoor.state()
        a_unlock = m.addAction("Unlock with PIN…")
        a_unlock.setEnabled(not st.get("wait"))
        m.addSeparator()
        a_off = m.addAction("Turn the displays off")
        a_which = m.addAction("Which display is this?")
        info = m.addAction(f"Barndoor mode on · {st.get('wrong', 0)} wrong PIN(s)")
        info.setEnabled(False)
        m.adjustSize()
        pos = screen_widget.mapToGlobal(at) - QPoint(m.sizeHint().width(), m.sizeHint().height())
        m.setWindowFlags(m.windowFlags() | Qt.WindowStaysOnTopHint)
        self._menu_open = True
        try:
            chosen = m.exec_(pos)
        finally:
            self._menu_open = False
        if chosen is a_unlock:
            self._open_pin(screen_widget)
        elif chosen is a_off:
            try:
                from Backend.system import WindowControl as WC
                self._keep_awake(True, screen=False)           # displays may sleep; the PC (and its Wi-Fi link) stays awake
                QTimer.singleShot(400, WC.screen_off)
            except Exception:
                pass
        elif chosen is a_which:
            for sc in self.screens:                     # a big number on every display for 3 s
                sc._num_until = time.time() + 3
                sc.update()
            QTimer.singleShot(3100, lambda: [sc.update() for sc in self.screens])

    def _screens_signature(self):
        return tuple((s.name(), s.geometry().getRect(), round(s.devicePixelRatio(), 2)) for s in QGuiApplication.screens())

    @pyqtSlot("QScreen*")
    def _on_screens_changed(self, _screen=None):
        self._recover_later()

    def _recover_later(self):
        if Bandoor.locked():
            QTimer.singleShot(400, self._recover)

    def _recover(self):
        """Display list changed: rebuild every cover (cheap) so nothing is left uncovered or doubled."""
        if not Bandoor.locked():
            return
        log.info("Barndoor: displays changed - covering %d display(s) again", len(QGuiApplication.screens()))
        self._uncover(keep_hooks=True)
        self._cover(hooks=False)

    def _keep_awake(self, on, screen=True):
        """v5.9.7: while sealed nobody can touch the keyboard or mouse, so Windows thought the PC was idle, turned the screen off and went to
        sleep (Modern Standby) - which drops Wi-Fi and the phone link. While sealed the PC stays awake (and the cover stays on screen,
        unless you turned the displays off from the menu). Settings key BandoorKeepAwake (default on)."""
        if sys.platform != "win32":
            return
        try:
            import ctypes
            ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
            if on and Config.flag("BandoorKeepAwake", True):
                flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | (ES_DISPLAY_REQUIRED if screen else 0)
            else:
                flags = ES_CONTINUOUS
            ctypes.windll.kernel32.SetThreadExecutionState(flags)    # this (GUI) thread lives as long as Jarvis
        except Exception:
            log.debug("SetThreadExecutionState failed", exc_info=True)

    def _apply(self, st):
        self._keep_awake(bool(st.get("locked")))
        if st.get("locked"):
            if not self.screens:
                self._cover()
            for s in self.screens:
                s.update()
            if self.panel.isVisible():
                self.panel._status()
        else:
            self._uncover()

    def _cover(self, hooks=True):
        screens = sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))
        for i, scr in enumerate(screens, 1):
            s = _Screen(scr, i, len(screens), self)
            s.wantsPin.connect(self._open_pin)
            s.wantsMenu.connect(self._open_menu)
            s.place()
            self.screens.append(s)
        self._sig = self._screens_signature()
        if hooks:
            self._block_keys(True)
        self.tick.start(); self.anim.start(); self.clock.start()
        log.warning("Barndoor screen up on %d display(s)", len(self.screens))

    def _uncover(self, keep_hooks=False):
        self.tick.stop(); self.anim.stop(); self.clock.stop()
        if not keep_hooks:
            self._block_keys(False)
        self.panel.close_panel()
        self.panel.setParent(None)
        for s in self.screens:
            s.hide()
            s.deleteLater()
        self.screens = []

    def _animate(self):
        for s in self.screens:
            s.update(s.emblem_rect())

    def _enforce(self):
        if not Bandoor.locked():
            self._uncover()
            return
        # v5.9.3: while the Options menu (or any popup / dialog of ours) is open, don't raise the cover or take the focus back. Doing that every
        # 250 ms pushed the cover above the menu, so it flashed for a split second and vanished - and with it "Unlock with PIN…".
        if getattr(self, "_menu_open", False) or QApplication.activePopupWidget() is not None or QApplication.activeModalWidget() is not None:
            return
        if self._screens_signature() != self._sig:     # resolution / scaling / arrangement changed without a screen signal
            self._recover()
            return
        topmost = None
        if IS_WIN:
            try:
                from Backend.core.Win32 import user32
                topmost = user32
            except Exception:
                topmost = None
        for s in self.screens:
            if not s.isVisible() or s.isMinimized():
                s.place()
            s.raise_()
            if topmost is not None:
                try:   # HWND_TOPMOST, no move / size / activate / owner-z-order / changing-message
                    topmost.SetWindowPos(int(s.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200 | 0x0400)
                except Exception:
                    pass
        if IS_WIN:
            _close_shell_overlays()
        if not QApplication.activeWindow():
            target = self.panel.parent() if self.panel.isVisible() and self.panel.parent() in self.screens else (self.screens[0] if self.screens else None)
            if target is not None:
                target.activateWindow()
                if topmost is not None:
                    try:
                        topmost.SetForegroundWindow(int(target.winId()))
                    except Exception:
                        pass
                if self.panel.isVisible():
                    self.panel.pin.setFocus()

    def _block_keys(self, on: bool):
        _touchpad_gestures(not on)
        self._block_keys_only(on)

    def _block_keys_only(self, on: bool):
        """Swallow the keys that switch away (needs the `keyboard` package; without it the 250 ms re-take still wins)."""
        try:
            import keyboard
        except Exception:
            return
        for h in self._hooks:
            try:
                keyboard.remove_hotkey(h)
            except Exception:
                try:
                    keyboard.unblock_key(h)
                except Exception:
                    pass
        self._hooks = []
        if not on:
            return
        # v5.9.3: the PIN shortcut first, through the same hook - with the other combos suppressed, the global Ctrl+Shift+Alt+D hotkey could
        # be swallowed and the PIN box never appeared
        try:
            from Backend.core import Config as _C
            self._hooks.append(keyboard.add_hotkey(_C.BANDOOR_HOTKEY, lambda: self.pinRequested.emit(), suppress=True))
        except Exception:
            pass
        for combo in ("alt+tab", "alt+shift+tab", "alt+f4", "alt+esc", "ctrl+esc", "ctrl+shift+esc", "windows+d", "windows+tab", "windows+r",
                      "ctrl+windows+left", "ctrl+windows+right", "ctrl+windows+d", "windows+a", "windows+n", "windows+s", "windows+x", "windows+i",
                      "windows+e", "windows+p", "windows+shift+left", "windows+shift+right"):
            try:
                self._hooks.append(keyboard.add_hotkey(combo, lambda: None, suppress=True))
            except Exception:
                pass
        for key in ("left windows", "right windows"):
            try:
                keyboard.block_key(key)
                self._hooks.append(key)
            except Exception:
                pass


# ------------------------------------------------------------------------------------------------ escaping through the shell (v5.9)
# Task View (Win+Tab or the touchpad's 3-finger swipe up), the Start menu, search, Action Center and the virtual-desktop switcher are drawn by
# Explorer ABOVE every top-most window, so the cover alone can't hide them. Two defences:
#   * while sealed, the precision-touchpad 3- and 4-finger gestures are switched off (per-user setting, restored afterwards);
#   * every 250 ms, if one of those shell surfaces has the foreground it is dismissed with Esc and the cover takes the focus back.
_SHELL_CLASSES = {"MultitaskingViewFrame", "XamlExplorerHostIslandWindow", "TaskSwitcherWnd", "Windows.UI.Core.CoreWindow",
                  "ForegroundStaging", "Shell_TrayWnd", "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland"}
_TP_KEY = r"Software\Microsoft\Windows\CurrentVersion\PrecisionTouchPad"
_TP_VALUES = ("ThreeFingerSlideEnabled", "FourFingerSlideEnabled", "ThreeFingerTapEnabled", "FourFingerTapEnabled", "ThreeFingerGestureSettings",
              "FourFingerGestureSettings")
_tp_saved = {}


def _close_shell_overlays():
    try:
        import ctypes
        from Backend.core.Win32 import user32
        fg = user32.GetForegroundWindow()
        if not fg:
            return
        buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(fg, buf, 128)
        if buf.value in _SHELL_CLASSES:
            user32.keybd_event(0x1B, 0, 0, 0)            # Esc down / up: closes Task View, Start, search
            user32.keybd_event(0x1B, 0, 2, 0)
    except Exception:
        pass


def _touchpad_gestures(enable: bool):
    """Switch the 3- and 4-finger touchpad gestures off while sealed (enable=False) and put the user's settings back (enable=True)."""
    if not IS_WIN:
        return
    try:
        import winreg
        if not enable:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _TP_KEY, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
                for v in _TP_VALUES:
                    try:
                        _tp_saved[v] = winreg.QueryValueEx(k, v)
                    except OSError:
                        _tp_saved[v] = None
                    winreg.SetValueEx(k, v, 0, winreg.REG_DWORD, 0 if "Enabled" in v else 0xFFFF)
            _tp_saved["_on"] = True
            log.info("Barndoor: touchpad 3/4-finger gestures off while sealed")
        elif _tp_saved.pop("_on", False):
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _TP_KEY, 0, winreg.KEY_SET_VALUE) as k:
                for v in _TP_VALUES:
                    old = _tp_saved.pop(v, None)
                    if old is None:
                        try:
                            winreg.DeleteValue(k, v)
                        except OSError:
                            pass
                    else:
                        winreg.SetValueEx(k, v, 0, old[1], old[0])
        # tell Explorer the touchpad settings changed (WM_SETTINGCHANGE broadcast). v5.9.1: from a worker thread - on the GUI thread the
        # broadcast also reaches Jarvis's own windows while ctypes has dropped the GIL, the re-entry pattern behind the 0xC0000005 crashes
        import ctypes
        import threading

        def _tell():
            try:
                ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, ctypes.c_wchar_p("PrecisionTouchPad"), 0x0002 | 0x0008, 300, None)
            except Exception:
                pass
        threading.Thread(target=_tell, name="tp-broadcast", daemon=True).start()
    except Exception:
        log.debug("touchpad gesture switch failed", exc_info=True)
