# -*- coding: utf-8 -*-
"""Files between the PC and the phone, with progress (v5.9.1).

A small floating card in the bottom-right corner of the primary display: one row per file (arrow, name, bar that fills, "4.2 of 12 MB ·
same Wi-Fi"), a ✓ when it has arrived, and it fades away a few seconds after the last file. It never takes the keyboard focus.
Fed by the link manager's "transfer" events (Backend/link/linkmanager.py _xfer), which come from the link thread - hence the signal.
"""
import time

from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PyQt5.QtWidgets import QWidget

ACCENT = QColor("#22D3EE")
OK = QColor("#3BE3A0")
BAD = QColor("#FF6B7D")


def _size(n: float) -> str:
    for unit, f in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= f:
            return f"{n / f:.1f} {unit}" if unit != "KB" else f"{n / f:.0f} KB"
    return f"{int(n)} B"


class TransferPanel(QWidget):
    got = pyqtSignal(object)          # (not "event": that is QWidget.event)
    ROW_H = 58

    def __init__(self):
        super().__init__(None, Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.items = {}                     # id -> dict (+ "t_end")
        self.got.connect(self._on_event)
        self._tick = QTimer(self)
        self._tick.timeout.connect(self._sweep)
        self._tick.start(500)
        self.resize(360, 80)

    def attach(self, manager) -> None:
        manager.listeners.append(lambda ev, d: self.got.emit(d) if ev == "transfer" else None)

    @pyqtSlot(object)
    def _on_event(self, d):
        fid = str(d.get("id", ""))
        if not fid:
            return
        it = self.items.get(fid, {"t0": time.time()})
        it.update(d)
        if d.get("state") != "running":
            it["t_end"] = time.time()
        self.items[fid] = it
        self._layout()
        if not self.isVisible():
            self.show()
        self.update()

    def _sweep(self):
        now = time.time()
        gone = [k for k, v in self.items.items() if v.get("t_end") and now - v["t_end"] > 6]
        for k in gone:
            self.items.pop(k, None)
        if gone:
            self._layout()
        if not self.items and self.isVisible():
            self.hide()
        elif self.items:
            self.update()

    def _layout(self):
        rows = max(1, len(self.items))
        h = 44 + rows * self.ROW_H
        scr = QGuiApplication.primaryScreen().availableGeometry()
        self.setGeometry(scr.right() - 360 - 18, scr.bottom() - h - 18, 360, h)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(r, 16, 16)
        p.fillPath(path, QColor(10, 16, 30, 242))
        p.setPen(QPen(QColor(34, 211, 238, 70), 1))
        p.drawPath(path)
        p.setPen(QColor(138, 151, 180))
        f = QFont("Segoe UI", 8)
        f.setLetterSpacing(QFont.AbsoluteSpacing, 1.5)
        p.setFont(f)
        running = sum(1 for v in self.items.values() if v.get("state") == "running")
        p.drawText(QRectF(18, 10, 320, 22), Qt.AlignVCenter, (f"PHONE LINK · {running} FILE{'S' if running != 1 else ''} MOVING" if running else "PHONE LINK · DONE"))
        y = 38
        for it in sorted(self.items.values(), key=lambda v: v.get("t0", 0)):
            size, done = float(it.get("size") or 0), float(it.get("done") or 0)
            st = it.get("state", "running")
            frac = 1.0 if st == "done" else (done / size if size > 0 else 0.0)
            col = OK if st == "done" else BAD if st == "failed" else ACCENT
            p.setPen(col)
            p.setFont(QFont("Segoe UI Symbol", 11))
            p.drawText(QRectF(16, y, 22, 22), Qt.AlignCenter, "↑" if it.get("out") else "↓")
            p.setPen(QColor("#EAF1FF"))
            p.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
            name = p.fontMetrics().elidedText(str(it.get("name", "")), Qt.ElideMiddle, 230)
            p.drawText(QRectF(44, y, 240, 22), Qt.AlignVCenter, name)
            p.setPen(col)
            p.drawText(QRectF(280, y, 62, 22), Qt.AlignVCenter | Qt.AlignRight, "✓" if st == "done" else "!" if st == "failed" else f"{int(frac * 100)}%")
            bar = QRectF(44, y + 26, 298, 5)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(138, 151, 180, 60))
            p.drawRoundedRect(bar, 2.5, 2.5)
            if st == "running" and done == 0:                 # waiting for the other side: a sliding segment
                x = (time.time() * 140) % (bar.width() + 60) - 60
                seg = QRectF(bar.left() + max(0, x), bar.top(), min(60, bar.width() - max(0, x)) if x >= 0 else 60 + x, bar.height())
                p.setBrush(col)
                p.drawRoundedRect(seg, 2.5, 2.5)
            else:
                p.setBrush(col)
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(5, bar.width() * frac), bar.height()), 2.5, 2.5)
            p.setPen(QColor(138, 151, 180))
            p.setFont(QFont("Segoe UI", 8))
            sub = f"{_size(done)} of {_size(size)} · {it.get('text', '')}" if st == "running" else str(it.get("text", ""))
            p.drawText(QRectF(44, y + 33, 298, 18), Qt.AlignVCenter, p.fontMetrics().elidedText(sub, Qt.ElideRight, 298))
            y += self.ROW_H
        p.end()


_panel = None


def install():
    """Create the panel once and hook it to the link manager (safe to call when the link is off)."""
    global _panel
    if _panel is not None:
        return _panel
    try:
        from Backend import link
        m = link.manager()
    except Exception:
        m = None
    if m is None:
        return None
    _panel = TransferPanel()
    _panel.attach(m)
    return _panel
