# -*- coding: utf-8 -*-
"""The Bhandoor protocol screen: one frameless, always-on-top window over every display while the PC is sealed.

* It cannot be closed, moved or minimised; Alt+F4, Alt+Tab, the Windows key, Ctrl+Esc and Ctrl+Shift+Esc are swallowed while it is up.
* Every 250 ms it takes the top of the Z-order and the keyboard focus back (so a window that pops up, even Task Manager, ends up behind it).
* Ctrl+Shift+Alt+D shows the PIN box (registered in main.py, so it works whatever has focus). The phone can also open it.
State lives in Backend/core/Bandoor.py; this file only draws it.
"""
import math
import sys
import time

from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from Backend.core import Bandoor
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
ACCENT = QColor("#22D3EE")
DANGER = QColor("#FF4D6A")


class _Screen(QWidget):
    """One display's cover."""

    def __init__(self, geo, primary: bool, owner):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.X11BypassWindowManagerHint)
        self.owner, self.primary = owner, primary
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        self.setCursor(Qt.ArrowCursor)
        self.setGeometry(geo)
        self.t0 = time.time()
        self.panel = None
        if primary:
            self._build_panel()

    # ---- PIN panel (primary display only)
    def _build_panel(self):
        p = QWidget(self)
        p.setObjectName("bpanel")
        p.setStyleSheet("#bpanel{background:rgba(10,16,32,235);border:1px solid #1F2B45;border-radius:22px}"
                        "QLabel{color:#EAF1FF;background:transparent} QLineEdit{background:#0A1020;color:#EAF1FF;border:1px solid #22D3EE;"
                        "border-radius:14px;padding:10px 14px;font-size:22px;letter-spacing:8px} QPushButton{background:#22D3EE;color:#03131C;border:none;"
                        "border-radius:14px;padding:10px 22px;font-weight:600} QPushButton#ghost{background:transparent;color:#8A97B4}")
        v = QVBoxLayout(p)
        v.setContentsMargins(28, 24, 28, 24)
        v.setSpacing(12)
        t = QLabel("Enter the Bhandoor PIN")
        t.setFont(QFont("Segoe UI", 15, QFont.DemiBold))
        self.msg = QLabel(" ")
        self.msg.setStyleSheet("color:#8A97B4")
        self.pin = QLineEdit()
        self.pin.setEchoMode(QLineEdit.Password)
        self.pin.setMaxLength(8)
        self.pin.setAlignment(Qt.AlignCenter)
        self.pin.returnPressed.connect(self._submit)
        row = QHBoxLayout()
        cancel = QPushButton("Cancel"); cancel.setObjectName("ghost"); cancel.clicked.connect(self.hide_pin)
        ok = QPushButton("Unlock"); ok.clicked.connect(self._submit)
        row.addWidget(cancel); row.addStretch(1); row.addWidget(ok)
        v.addWidget(t); v.addWidget(self.pin); v.addWidget(self.msg); v.addLayout(row)
        p.setFixedSize(380, 220)
        p.hide()
        self.panel = p

    def show_pin(self):
        if not self.panel:
            return
        self.panel.move((self.width() - self.panel.width()) // 2, int(self.height() * 0.58))
        self.panel.show()
        self.panel.raise_()
        self.msg.setText(" ")
        self.pin.clear()
        self.activateWindow()
        self.pin.setFocus(Qt.OtherFocusReason)

    def hide_pin(self):
        if self.panel:
            self.pin.clear()
            self.panel.hide()

    def pin_open(self) -> bool:
        return bool(self.panel and self.panel.isVisible())

    def _submit(self):
        ok, msg = Bandoor.unlock_with_pin(self.pin.text())
        self.pin.clear()
        if not ok:
            self.msg.setText(msg)
            self.msg.setStyleSheet("color:#FF6B7D")

    # ---- no way out
    def closeEvent(self, e):
        if Bandoor.locked():
            e.ignore()
        else:
            e.accept()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self.pin_open():
            self.hide_pin()
            return
        if e.key() == Qt.Key_F4 and e.modifiers() & Qt.AltModifier:
            return
        super().keyPressEvent(e)

    def changeEvent(self, e):
        super().changeEvent(e)
        if Bandoor.locked() and self.isMinimized():
            QTimer.singleShot(0, self.showFullScreen)

    # ---- drawing
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor("#03060D"))
        g = QRadialGradient(w / 2, h * 0.36, max(w, h) * 0.55)
        g.setColorAt(0, QColor(34, 211, 238, 40)); g.setColorAt(1, QColor(0, 0, 0, 0))
        p.fillRect(self.rect(), g)
        cx, cy, r = w / 2, h * 0.36, min(w, h) * 0.12
        t = time.time() - self.t0
        for i, (rad, width, alpha, speed) in enumerate(((r * 1.55, 2, 70, 0.25), (r * 1.25, 3, 150, -0.4), (r, 6, 230, 0.7))):
            pen = QPen(QColor(34, 211, 238, alpha), width)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            start = int((t * speed * 360) % 360 * 16)
            for k in range(3):
                p.drawArc(QRectF(cx - rad, cy - rad, rad * 2, rad * 2), start + k * 120 * 16, 80 * 16)
        pulse = 0.5 + 0.5 * math.sin(t * 2.2)
        p.setBrush(QColor(255, 77, 106, int(120 + 100 * pulse)))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(cx - r * 0.22, cy - r * 0.22, r * 0.44, r * 0.44))
        if self.primary:
            p.setPen(QColor("#EAF1FF"))
            p.setFont(QFont("Segoe UI", 30, QFont.Bold))
            p.drawText(QRectF(0, cy + r * 1.8, w, 50), Qt.AlignCenter, "BHANDOOR PROTOCOL ACTIVE")
            p.setPen(QColor("#8A97B4"))
            p.setFont(QFont("Segoe UI", 12))
            st = Bandoor.state()
            since = time.strftime("%H:%M", time.localtime(st["since"] / 1000)) if st["since"] else ""
            line = f"Sealed by {st['by'] or 'JARVIS'}" + (f" at {since}" if since else "") + ". Unlock from your phone, or press Ctrl+Shift+Alt+D."
            p.drawText(QRectF(0, cy + r * 1.8 + 52, w, 30), Qt.AlignCenter, line)
        p.end()


class BandoorLock(QWidget):
    """Owns the covers; lives for the whole session (hidden while unlocked)."""
    changed = pyqtSignal(dict)            # Bandoor state, delivered on the GUI thread

    def __init__(self):
        super().__init__()
        self.screens = []
        self._hooks = []
        self.tick = QTimer(self)
        self.tick.setInterval(250)
        self.tick.timeout.connect(self._enforce)
        self.changed.connect(self._apply)
        Bandoor.listeners.append(lambda s: self.changed.emit(s))
        QTimer.singleShot(1500, lambda: self._apply(Bandoor.state()))     # sealed before a restart: seal again

    def show_pin(self):
        if not Bandoor.locked():
            return
        for s in self.screens:
            if s.primary:
                s.show_pin()

    def _apply(self, st):
        if st.get("locked"):
            if not self.screens:
                self._cover()
            for s in self.screens:
                s.update()
        else:
            self._uncover()

    def _cover(self):
        app = QApplication.instance()
        prim = app.primaryScreen()
        for scr in app.screens():
            s = _Screen(scr.geometry(), scr is prim, self)
            s.show()
            s.showFullScreen()
            self.screens.append(s)
        self._block_keys(True)
        self.tick.start()
        log.warning("Bhandoor screen up on %d display(s)", len(self.screens))

    def _uncover(self):
        self.tick.stop()
        self._block_keys(False)
        for s in self.screens:
            s.hide_pin()
            s.hide()
            s.deleteLater()
        self.screens = []

    def _enforce(self):
        if not Bandoor.locked():
            self._uncover()
            return
        for s in self.screens:
            if not s.isVisible() or s.isMinimized():
                s.showFullScreen()
            s.raise_()
            s.update()
            if IS_WIN:
                try:
                    import ctypes
                    u = ctypes.windll.user32
                    u.SetWindowPos(int(s.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002)   # HWND_TOPMOST, SWP_NOSIZE|SWP_NOMOVE
                except Exception:
                    pass
        prim = next((s for s in self.screens if s.primary), None)
        if prim is not None and not QApplication.activeWindow():
            prim.activateWindow()
            if IS_WIN:
                try:
                    import ctypes
                    ctypes.windll.user32.SetForegroundWindow(int(prim.winId()))
                except Exception:
                    pass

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
        for combo in ("alt+tab", "alt+shift+tab", "alt+f4", "alt+esc", "ctrl+esc", "ctrl+shift+esc", "windows+d", "windows+tab", "windows+r", "windows+e"):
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
