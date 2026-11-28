# -*- coding: utf-8 -*-
"""A picture viewer for generated images: opens when you click a picture in the chat or on the island.

Fit-to-window by default; mouse wheel zooms around the pointer, drag pans, double-click toggles Fit / 100 %. Arrow keys switch between
variations, +/- zoom, 0 fits, Esc closes. Buttons: open in your system viewer, show in folder, copy, save a copy as...
(saving always makes a NEW file; the original in Data/Images is never touched).
"""
import os
import shutil
import subprocess
import sys

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from Frontend.GUI import icons, theme

_open_viewers = []            # keep references so a viewer is not garbage collected while it is on screen


class _Canvas(QWidget):
    zoomChanged = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self.pix = QPixmap()
        self.fit = True
        self.zoom = 1.0
        self.offset = QPointF(0, 0)
        self._drag = None
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_pixmap(self, pm):
        self.pix = pm
        self.fit_view()

    def fit_scale(self):
        if self.pix.isNull():
            return 1.0
        return min((self.width() - 24) / self.pix.width(), (self.height() - 24) / self.pix.height(), 1.0 if self.pix.width() < 400 else 10.0)

    def fit_view(self):
        self.fit, self.offset = True, QPointF(0, 0)
        self.zoom = self.fit_scale()
        self.zoomChanged.emit(self.zoom)
        self.update()

    def actual_size(self):
        self.fit, self.zoom, self.offset = False, 1.0, QPointF(0, 0)
        self.zoomChanged.emit(self.zoom)
        self.update()

    def zoom_by(self, factor, anchor=None):
        if self.pix.isNull():
            return
        old = self.zoom
        self.zoom = max(0.05, min(16.0, self.zoom * factor))
        self.fit = False
        a = anchor if anchor is not None else QPointF(self.width() / 2, self.height() / 2)
        c = QPointF(self.width() / 2, self.height() / 2) + self.offset                 # keep the point under the pointer still
        self.offset += (a - c) * (1 - self.zoom / old)
        self.zoomChanged.emit(self.zoom)
        self.update()

    def resizeEvent(self, e):
        if self.fit:
            self.zoom = self.fit_scale()
            self.zoomChanged.emit(self.zoom)
        super().resizeEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), QColor("#0B0C0F"))
        if self.pix.isNull():
            return
        w, h = self.pix.width() * self.zoom, self.pix.height() * self.zoom
        r = QRectF(self.width() / 2 - w / 2 + self.offset.x(), self.height() / 2 - h / 2 + self.offset.y(), w, h)
        p.drawPixmap(r, self.pix, QRectF(self.pix.rect()))

    def wheelEvent(self, e):
        self.zoom_by(1.15 if e.angleDelta().y() > 0 else 1 / 1.15, QPointF(e.pos()))

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = (QPointF(e.pos()), QPointF(self.offset))
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._drag is not None:
            self.fit = False
            self.offset = self._drag[1] + (QPointF(e.pos()) - self._drag[0])
            self.update()

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.ArrowCursor)

    def mouseDoubleClickEvent(self, e):
        self.actual_size() if self.fit else self.fit_view()


class ImageViewer(QWidget):
    def __init__(self, paths, index=0, prompt="", info=""):
        super().__init__(None, Qt.Window)
        self.paths = [p for p in paths if p]
        self.i = max(0, min(index, len(self.paths) - 1))
        self.prompt, self.info = prompt, info
        self.setWindowTitle("Jarvis - picture")
        self.setStyleSheet("background:#0B0C0F; color:#E8EAF0;")
        self.setAttribute(Qt.WA_DeleteOnClose)
        scr = QGuiApplication.screenAt(QGuiApplication.primaryScreen().geometry().center()) or QGuiApplication.primaryScreen()
        g = scr.availableGeometry()
        self.resize(int(g.width() * 0.62), int(g.height() * 0.8))
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        self.canvas = _Canvas()
        self.canvas.zoomChanged.connect(self._zoom_label)
        v.addWidget(self.canvas, 1)
        bar = QWidget()
        bar.setStyleSheet("background:#14161B;")
        h = QHBoxLayout(bar)
        h.setContentsMargins(14, 10, 14, 10)
        h.setSpacing(8)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setStyleSheet("color:#9AA0AE; background:transparent;")
        h.addWidget(self.caption, 1)
        self.prev = self._btn("chevrons-left", "Previous variation", self.step_prev, icon_only=True)
        self.count = QLabel("")
        self.count.setStyleSheet("background:transparent; color:#9AA0AE;")
        self.next = self._btn("chevrons-right", "Next variation", self.step_next, icon_only=True)
        for w in (self.prev, self.count, self.next):
            h.addWidget(w)
        self.zoom_lbl = QLabel("")
        self.zoom_lbl.setMinimumWidth(52)
        self.zoom_lbl.setAlignment(Qt.AlignCenter)
        self.zoom_lbl.setStyleSheet("background:transparent; color:#9AA0AE;")
        h.addWidget(self._btn("minus", "Zoom out (-)", lambda: self.canvas.zoom_by(1 / 1.25), icon_only=True))
        h.addWidget(self.zoom_lbl)
        h.addWidget(self._btn("plus" if icons.exists("plus") else "maximize-2", "Zoom in (+)", lambda: self.canvas.zoom_by(1.25), icon_only=True))
        h.addWidget(self._btn("maximize", "Fit to window (0)", self.canvas.fit_view, "Fit"))
        h.addSpacing(10)
        h.addWidget(self._btn("image", "Open in your picture viewer", self.open_system, "Open"))
        h.addWidget(self._btn("folder", "Show the file in its folder", self.show_folder, "Folder"))
        h.addWidget(self._btn("copy", "Copy the picture to the clipboard", self.copy, "Copy"))
        h.addWidget(self._btn("save", "Save a copy as...\nAlways a new file; the original is never changed.", self.save_as, "Save as…"))
        v.addWidget(bar)
        self.load()
        from Frontend.GUI import dialogs
        dialogs.dark_title_bar(self)

    def _btn(self, ic, tip, fn, text="", icon_only=False):
        b = QPushButton(("  " + text) if text else "")
        b.setIcon(icons.icon(ic, "#E8EAF0", 16))
        b.setIconSize(QSize(16, 16))
        b.setToolTip(tip)
        b.setCursor(Qt.PointingHandCursor)
        b.setFixedHeight(32)
        if icon_only:
            b.setFixedWidth(34)
        b.setStyleSheet("QPushButton{background:#1E2128; border:1px solid #2A2E38; border-radius:16px; padding:0 12px; color:#E8EAF0;}"
                        "QPushButton:hover{border-color:#5C9DFF; color:#5C9DFF;}")
        b.clicked.connect(fn)
        return b

    # ------------------------------------------------------------------ content
    def load(self):
        path = self.paths[self.i]
        pm = QPixmap(path)
        self.canvas.set_pixmap(pm)
        multi = len(self.paths) > 1
        self.prev.setVisible(multi)
        self.next.setVisible(multi)
        self.count.setVisible(multi)
        self.count.setText(f"{self.i + 1} / {len(self.paths)}")
        dims = f"{pm.width()} x {pm.height()}" if not pm.isNull() else "unreadable"
        self.caption.setText((self.prompt + "\n" if self.prompt else "") + f"{os.path.basename(path)}  ·  {dims}" + (f"  ·  {self.info}" if self.info else ""))

    def _zoom_label(self, z):
        self.zoom_lbl.setText(f"{int(round(z * 100))}%")

    def step_prev(self):
        self.i = (self.i - 1) % len(self.paths)
        self.load()

    def step_next(self):
        self.i = (self.i + 1) % len(self.paths)
        self.load()

    # ------------------------------------------------------------------ actions
    def open_system(self):
        try:
            if sys.platform == "win32":
                os.startfile(self.paths[self.i])                            # noqa
            elif sys.platform == "darwin":
                subprocess.Popen(["open", self.paths[self.i]])
            else:
                subprocess.Popen(["xdg-open", self.paths[self.i]])
        except Exception:
            pass

    def show_folder(self):
        p = os.path.normpath(self.paths[self.i])
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", "/select,", p])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R", p])
            else:
                subprocess.Popen(["xdg-open", os.path.dirname(p)])
        except Exception:
            pass

    def copy(self):
        QGuiApplication.clipboard().setImage(QImage(self.paths[self.i]))

    def save_as(self):
        src = self.paths[self.i]
        from Frontend.GUI import dialogs
        dest = dialogs.save_file(self, "Save a copy of this picture", os.path.join(os.path.expanduser("~"), "Pictures", os.path.basename(src)),
                                 "Images (*.png *.jpg *.jpeg *.webp)")
        if dest:
            try:
                shutil.copyfile(src, dest)                                  # a copy: the generated original is untouched
            except Exception:
                pass

    # ------------------------------------------------------------------ keys
    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.close()
        elif k in (Qt.Key_Right, Qt.Key_Down) and len(self.paths) > 1:
            self.step_next()
        elif k in (Qt.Key_Left, Qt.Key_Up) and len(self.paths) > 1:
            self.step_prev()
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.canvas.zoom_by(1.25)
        elif k == Qt.Key_Minus:
            self.canvas.zoom_by(1 / 1.25)
        elif k == Qt.Key_0:
            self.canvas.fit_view()
        else:
            super().keyPressEvent(e)

    def closeEvent(self, e):
        if self in _open_viewers:
            _open_viewers.remove(self)
        super().closeEvent(e)


def show_viewer(paths, index=0, prompt="", info=""):
    """Open (and raise) a viewer for these pictures."""
    paths = [p for p in paths if p and os.path.exists(p)]
    if not paths:
        return None
    v = ImageViewer(paths, index, prompt, info)
    _open_viewers.append(v)
    v.show()
    v.raise_()
    v.activateWindow()
    return v
