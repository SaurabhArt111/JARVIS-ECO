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

from PyQt5.QtCore import QPoint, QPointF, QPropertyAnimation, QRect, QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen, QRadialGradient, QLinearGradient
from PyQt5.QtWidgets import QApplication, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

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


class _Screen(QWidget):
    """One display's cover (v5.9 design): a quiet horizon glow at the top, the clock top-right, BHANDOOR PROTOCOL bottom-left, and an Options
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
        return QRectF(w - pw - max(40, w * 0.035), h - ph - max(40, h * 0.07), pw, ph)

    def emblem_rect(self) -> QRect:          # the animated part: the horizon glow (kept for the 30 fps repaint)
        return QRect(0, 0, self.width(), int(self.height() * 0.42))

    # ---- input
    def mousePressEvent(self, e):
        if self.pill_rect().contains(e.pos()):
            r = self.pill_rect()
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
        bg = QLinearGradient(0, 0, 0, h)
        bg.setColorAt(0, QColor("#04111F")); bg.setColorAt(0.55, QColor("#020B16")); bg.setColorAt(1, QColor("#01050C"))
        p.fillRect(self.rect(), bg)
        # horizon: a huge circle whose top edge glows, breathing slowly
        breathe = 0.82 + 0.18 * math.sin(t * 0.9)
        R = w * 0.62
        cx, top = w / 2, h * 0.095
        halo = QRadialGradient(cx, top + R, R * 1.12)
        halo.setColorAt(0.86, QColor(0, 0, 0, 0)); halo.setColorAt(0.895, QColor(34, 211, 238, int(26 * breathe)))
        halo.setColorAt(0.905, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), halo)
        inner = QRadialGradient(cx, top + R * 0.5, R * 0.9)
        inner.setColorAt(0, QColor(8, 60, 92, 70)); inner.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), inner)
        seg = 4                                          # degrees per piece: bright at the top, fading out towards the sides
        for width, alpha in ((10, 18), (5, 40), (2.2, 150), (1.2, 255)):
            for a0 in range(28, 152, seg):
                fall = max(0.0, math.cos(math.radians((a0 + seg / 2 - 90) * 1.45))) ** 1.6
                pen = QPen(QColor(110, 232, 250, int(alpha * breathe * fall)), width)
                pen.setCapStyle(Qt.FlatCap)
                p.setPen(pen)
                p.drawArc(QRectF(cx - R, top, R * 2, R * 2), int(a0 * 16), int(seg * 16))
        # top-right: clock, date, accent bar
        m = max(40, w * 0.035)
        p.setPen(QColor("#EAF6FF"))
        fc = QFont("Segoe UI Light", max(30, int(h * 0.062)))
        p.setFont(fc)
        clock_r = QRectF(w - m - 520, m * 0.75, 500, h * 0.09)
        p.drawText(clock_r, Qt.AlignRight | Qt.AlignVCenter, time.strftime("%H:%M"))
        fd = QFont("Segoe UI", max(9, int(h * 0.012)))
        fd.setLetterSpacing(QFont.AbsoluteSpacing, 4)
        p.setFont(fd)
        p.setPen(QColor(170, 196, 214))
        p.drawText(QRectF(w - m - 520, clock_r.bottom() + 2, 500, 24), Qt.AlignRight | Qt.AlignVCenter, time.strftime("%a, %d %B").upper())
        p.setPen(Qt.NoPen); p.setBrush(QColor(34, 211, 238))
        p.drawRoundedRect(QRectF(w - m + 8, clock_r.top() + 6, 3, clock_r.height() + 22), 1.5, 1.5)
        # bottom-left: title + who / since
        by = h - max(40, h * 0.07) - 52
        p.setBrush(QColor(34, 211, 238))
        p.drawRoundedRect(QRectF(m, by, 3, 58), 1.5, 1.5)
        ft = QFont("Segoe UI Semilight", max(14, int(h * 0.024)))
        ft.setLetterSpacing(QFont.AbsoluteSpacing, 7)
        p.setFont(ft); p.setPen(QColor("#F2FAFF"))
        p.drawText(QRectF(m + 22, by - 4, w * 0.6, 34), Qt.AlignLeft | Qt.AlignVCenter, "BHANDOOR PROTOCOL")
        since = time.strftime("%H:%M", time.localtime(st["since"] / 1000)) if st["since"] else ""
        line = "Bhandoor mode on" + (f"  ·  by {st['by']}" if st.get("by") else "") + (f"  ·  since {since}" if since else "") + \
               (f"  ·  {_fmt_for(st['since'])}" if st["since"] else "")
        if st.get("wait"):
            line = f"Too many wrong PINs  ·  try again in {st['wait']} s"
        p.setFont(QFont("Segoe UI", max(10, int(h * 0.0125))))
        p.setPen(QColor(120, 150, 172) if not st.get("wait") else QColor("#FF7A8C"))
        p.drawText(QRectF(m + 22, by + 34, w * 0.6, 26), Qt.AlignLeft | Qt.AlignVCenter, line)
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
            p.drawText(QRectF(gear_c.x() + 16, r.top(), r.right() - gear_c.x() - 30, r.height()), Qt.AlignLeft | Qt.AlignVCenter, "Bhandoor options")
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

    def _open_menu(self, screen_widget, at: QPoint):
        """Bhandoor options: unlock with the PIN first; also turn the displays off or show which display this is."""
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
        info = m.addAction(f"Bhandoor mode on · {st.get('wrong', 0)} wrong PIN(s)")
        info.setEnabled(False)
        m.adjustSize()
        pos = screen_widget.mapToGlobal(at) - QPoint(m.sizeHint().width(), m.sizeHint().height())
        chosen = m.exec_(pos)
        if chosen is a_unlock:
            self._open_pin(screen_widget)
        elif chosen is a_off:
            try:
                from Backend.system import WindowControl as WC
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
            s.wantsMenu.connect(self._open_menu)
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
            log.info("Bhandoor: touchpad 3/4-finger gestures off while sealed")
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
        # tell Explorer the touchpad settings changed (WM_SETTINGCHANGE, broadcast, non-blocking)
        import ctypes
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, ctypes.c_wchar_p("PrecisionTouchPad"), 0x0002, 200, None)
    except Exception:
        log.debug("touchpad gesture switch failed", exc_info=True)
