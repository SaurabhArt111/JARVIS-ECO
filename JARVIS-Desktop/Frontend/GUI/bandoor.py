# -*- coding: utf-8 -*-
"""The Bhandoor protocol screen (v5.8 redesign): one frameless, always-on-top cover on EVERY display while the PC is sealed.

What it looks like
  * every display: a large clock and date, the animated JARVIS shield, "BHANDOOR PROTOCOL", who sealed it and for how long, and which display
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

from PyQt5.QtCore import QPoint, QPropertyAnimation, QRect, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient, QLinearGradient
from PyQt5.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from Backend.core import Bandoor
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
        title = QLabel("Enter the Bhandoor PIN")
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
        self.move((screen_widget.width() - self.width()) // 2, max(16, min(int(h * 0.52), h - self.height() - 24)))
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


class _Screen(QWidget):
    """One display's cover."""
    wantsPin = pyqtSignal(object)

    def __init__(self, screen, index: int, total: int, owner):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.X11BypassWindowManagerHint)
        self.qscreen, self.index, self.total, self.owner = screen, index, total, owner
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setCursor(Qt.ArrowCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setGeometry(screen.geometry())
        self.t0 = time.time()

    def place(self):
        g = self.qscreen.geometry()
        if self.geometry() != g:
            self.setGeometry(g)
        if self.windowHandle() is not None and self.windowHandle().screen() is not self.qscreen:
            self.windowHandle().setScreen(self.qscreen)
        self.showFullScreen()

    # ---- the way in
    def mousePressEvent(self, e):
        self.wantsPin.emit(self)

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
        self.wantsPin.emit(self)
        if Qt.Key_0 <= k <= Qt.Key_9:
            p.pin.insert(e.text())

    def closeEvent(self, e):
        e.ignore() if Bandoor.locked() else e.accept()

    def changeEvent(self, e):
        super().changeEvent(e)
        if Bandoor.locked() and self.isMinimized():
            QTimer.singleShot(0, self.showFullScreen)

    # ---- drawing
    def emblem_rect(self) -> QRect:
        w, h = self.width(), self.height()
        r = min(w, h) * 0.10
        cx, cy = w / 2, h * 0.33
        return QRect(int(cx - r * 1.8), int(cy - r * 1.8), int(r * 3.6), int(r * 3.6))

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        bg = QLinearGradient(0, 0, 0, h)
        bg.setColorAt(0, QColor("#050A16")); bg.setColorAt(1, QColor("#02040A"))
        p.fillRect(self.rect(), bg)
        g = QRadialGradient(w / 2, h * 0.33, max(w, h) * 0.55)
        g.setColorAt(0, QColor(34, 211, 238, 34)); g.setColorAt(0.5, QColor(91, 140, 255, 12)); g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), g)
        locked_ui = Bandoor.locked()
        st = Bandoor.state()
        t = time.time() - self.t0
        # clock (top)
        p.setPen(TEXT)
        p.setFont(QFont("Segoe UI Light", max(28, int(h * 0.075))))
        p.drawText(QRectF(0, h * 0.025, w, h * 0.11), Qt.AlignHCenter | Qt.AlignVCenter, time.strftime("%H:%M"))
        p.setPen(MUTED)
        p.setFont(QFont("Segoe UI", max(11, int(h * 0.016))))
        p.drawText(QRectF(0, h * 0.14, w, 30), Qt.AlignHCenter, time.strftime("%A, %d %B"))
        # emblem: three counter-rotating arc rings + a shield with a pulsing core
        cx, cy, r = w / 2, h * 0.33, min(w, h) * 0.10
        for rad, width, alpha, speed in ((r * 1.62, 2, 60, 0.18), (r * 1.32, 3, 140, -0.32), (r * 1.05, 5, 220, 0.55)):
            pen = QPen(QColor(34, 211, 238, alpha), width)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            start = int((t * speed * 360) % 360 * 16)
            for k in range(3):
                p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), start + k * 120 * 16, 78 * 16)
        s = r * 0.62
        shield = QPainterPath()
        shield.moveTo(cx, cy - s)
        shield.cubicTo(cx + s * 0.55, cy - s * 0.78, cx + s * 0.85, cy - s * 0.80, cx + s * 0.85, cy - s * 0.80)
        shield.lineTo(cx + s * 0.85, cy + s * 0.05)
        shield.cubicTo(cx + s * 0.85, cy + s * 0.55, cx + s * 0.35, cy + s * 0.88, cx, cy + s)
        shield.cubicTo(cx - s * 0.35, cy + s * 0.88, cx - s * 0.85, cy + s * 0.55, cx - s * 0.85, cy + s * 0.05)
        shield.lineTo(cx - s * 0.85, cy - s * 0.80)
        shield.cubicTo(cx - s * 0.85, cy - s * 0.80, cx - s * 0.55, cy - s * 0.78, cx, cy - s)
        sg = QLinearGradient(cx, cy - s, cx, cy + s)
        sg.setColorAt(0, QColor(34, 211, 238, 55)); sg.setColorAt(1, QColor(91, 140, 255, 25))
        p.setBrush(sg)
        p.setPen(QPen(QColor(34, 211, 238, 200), 2))
        p.drawPath(shield)
        pulse = 0.5 + 0.5 * math.sin(t * 2.4)
        core = DANGER if locked_ui else ACCENT
        glow = QRadialGradient(cx, cy, s * 0.6)
        glow.setColorAt(0, QColor(core.red(), core.green(), core.blue(), int(150 + 90 * pulse))); glow.setColorAt(1, QColor(0, 0, 0, 0))
        p.setBrush(glow); p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(cx - s * 0.6, cy - s * 0.6, s * 1.2, s * 1.2))
        p.setBrush(QColor(core.red(), core.green(), core.blue(), 235))
        p.drawEllipse(QRectF(cx - s * 0.16, cy - s * 0.16, s * 0.32, s * 0.32))
        # titles
        panel_here = self.owner.panel.isVisible() and self.owner.panel.parent() is self
        ty = cy + r * 1.95
        if panel_here:            # the PIN panel takes this space
            p.end()
            return
        p.setPen(TEXT)
        f = QFont("Segoe UI", max(18, int(h * 0.030)), QFont.Bold)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 6)
        p.setFont(f)
        p.drawText(QRectF(0, ty, w, 54), Qt.AlignCenter, "BHANDOOR PROTOCOL")
        p.setFont(QFont("Segoe UI", max(11, int(h * 0.0155))))
        p.setPen(MUTED)
        since = time.strftime("%H:%M", time.localtime(st["since"] / 1000)) if st["since"] else ""
        who = f"Sealed by {st['by'] or 'JARVIS'}" + (f" at {since}" if since else "") + (f" · {_fmt_for(st['since'])}" if st["since"] else "")
        p.drawText(QRectF(0, ty + 52, w, 28), Qt.AlignCenter, who)
        if True:
            hint = "Click or press any key to unlock  ·  or open it from your phone"
            if st.get("wait"):
                hint = f"Too many wrong PINs - try again in {st['wait']} s"
            p.setPen(QColor(34, 211, 238, int(150 + 80 * pulse)))
            p.setFont(QFont("Segoe UI", max(11, int(h * 0.015)), QFont.DemiBold))
            p.drawText(QRectF(0, h * 0.62, w, 30), Qt.AlignCenter, hint)
        # footer: which display
        if self.total > 1:
            p.setPen(QColor(138, 151, 180, 150))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(0, h - 44, w, 24), Qt.AlignCenter, f"Display {self.index} of {self.total}")
        p.end()


class BandoorLock(QWidget):
    """Owns the covers; lives for the whole session (hidden while unlocked)."""
    changed = pyqtSignal(dict)            # Bandoor state, delivered on the GUI thread

    def __init__(self):
        super().__init__()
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
        log.info("Bhandoor: displays changed - covering %d display(s) again", len(QGuiApplication.screens()))
        self._uncover(keep_hooks=True)
        self._cover(hooks=False)

    def _apply(self, st):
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
            s.place()
            self.screens.append(s)
        self._sig = self._screens_signature()
        if hooks:
            self._block_keys(True)
        self.tick.start(); self.anim.start(); self.clock.start()
        log.warning("Bhandoor screen up on %d display(s)", len(self.screens))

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
        for combo in ("alt+tab", "alt+shift+tab", "alt+f4", "alt+esc", "ctrl+esc", "ctrl+shift+esc", "windows+d", "windows+tab", "windows+r",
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
