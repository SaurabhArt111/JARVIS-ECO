# -*- coding: utf-8 -*-
"""Rich result cards shared by chat and the Dynamic Island. Every card takes a palette so it looks right on the
light/dark app surface AND on the island's black pill."""
import math
import threading
import time
import uuid
from urllib.parse import urlparse

from PyQt5.QtCore import (QEasingCurve, QObject, QPointF, QPropertyAnimation, QRectF, QSize, Qt, QTimer, pyqtProperty, pyqtSignal)
from PyQt5.QtGui import QColor, QLinearGradient, QPainter, QPen, QRadialGradient
from PyQt5.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget)

from Backend.integrations import Browsers
from Backend.core import Config
from Backend.system import SystemControl
from Frontend.GUI.idle import gate
from Frontend.GUI import appicons, icons, theme

_opened = set()          # browse tokens already opened (prevents double-opening from chat + island)


def _P(pal):
    return pal or theme.C


def _label(text, pal, pt=None, bold=False, color="text", wrap=False):
    l = QLabel(text)
    l.setFont(theme.font(pt, bold))
    l.setStyleSheet(f"color: {_P(pal)[color]}; background: transparent;")
    l.setWordWrap(wrap)
    return l


def _icon_label(name, color, pal, size=22):
    l = QLabel()
    l.setPixmap(icons.pixmap(name, _P(pal)[color], size))
    l.setFixedSize(size + 4, size + 4)
    l.setStyleSheet("background: transparent;")
    return l


class _Bar(QWidget):
    def __init__(self, value, pal, colorkey="accent", h=8):
        super().__init__()
        self.value, self.colorkey, self.pal = max(0, min(100, value)), colorkey, _P(pal)
        self.setFixedHeight(h)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(0, 0, self.width(), self.height())
        p.setBrush(QColor(self.pal["border"])); p.setPen(Qt.NoPen); p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setBrush(QColor(self.pal[self.colorkey]))
        p.drawRoundedRect(QRectF(0, 0, max(r.height(), r.width() * self.value / 100), r.height()), r.height() / 2, r.height() / 2)


class _Ring(QWidget):
    def __init__(self, seconds, ends, pal):
        super().__init__()
        self.total, self.ends, self.pal = max(1, seconds), ends, _P(pal)
        self.setFixedSize(64, 64)
        self.label = QLabel(self); self.label.setAlignment(Qt.AlignCenter); self.label.setGeometry(0, 0, 64, 64)
        self.label.setFont(theme.font(10, True, mono=True)); self.label.setStyleSheet(f"background: transparent; color: {self.pal['text']};")
        self._t = QTimer(self); self._t.timeout.connect(self._tick); self._t.start(250); gate(self, self._t)
        self._tick()

    def left(self):
        return max(0, self.ends - time.time())

    def _tick(self):
        s = int(math.ceil(self.left()))
        self.label.setText(f"{s // 60:02d}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{(s % 3600) // 60:02d}")
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(5, 5, 54, 54)
        p.setPen(QPen(QColor(self.pal["border"]), 5)); p.drawEllipse(r)
        p.setPen(QPen(QColor(self.pal["warn"]), 5, Qt.SolidLine, Qt.RoundCap))
        p.drawArc(r, 90 * 16, int(-360 * 16 * self.left() / self.total))


class _DisplayMap(QWidget):
    def __init__(self, items, pal):
        super().__init__()
        self.items, self.pal = items, _P(pal)
        self.setFixedHeight(64)
        self.setMinimumWidth(40 * max(1, len(items)) + 20)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        total_w = sum(i["w"] for i in self.items) or 1
        scale = (self.width() - 8 * len(self.items)) / total_w
        x = 0
        for it in self.items:
            w, h = max(30, it["w"] * scale), max(22, min(56, it["h"] * scale))
            r = QRectF(x, (self.height() - h) / 2, w, h)
            ac = QColor(self.pal["accent"])
            p.setPen(QPen(ac, 1.6)); p.setBrush(QColor(ac.red(), ac.green(), ac.blue(), 40)); p.drawRoundedRect(r, 6, 6)
            p.setPen(QColor(self.pal["text"])); p.setFont(theme.font(9, True))
            p.drawText(r, Qt.AlignCenter, f"{it['index']}{' ★' if it.get('primary') else ''}")
            x += w + 8



# ===================================================================== slider + level card
class LevelSlider(QWidget):
    """A proper slider: press anywhere on the track to jump, drag to adjust (mouse, pen or touch), mouse wheel and arrow
    keys fine-tune. `valueChanged` fires only for changes made by the user, so programmatic updates never loop back."""
    valueChanged = pyqtSignal(int)
    pressed = pyqtSignal()
    released = pyqtSignal()

    def __init__(self, value=50, pal=None, colorkey="accent", parent=None):
        super().__init__(parent)
        self.pal, self.colorkey = _P(pal), colorkey
        self._value = int(max(0, min(100, value)))
        self._shown = float(self._value)
        self._grow = 0.0                          # 0 idle .. 1 hovered / pressed (knob + track swell)
        self._drag = False
        self._muted = False
        self.setFixedHeight(30)
        self.setMinimumWidth(120)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.PointingHandCursor)
        self._va = QPropertyAnimation(self, b"shown", self); self._va.setDuration(220); self._va.setEasingCurve(QEasingCurve.OutCubic)
        self._ga = QPropertyAnimation(self, b"grow", self); self._ga.setDuration(140); self._ga.setEasingCurve(QEasingCurve.OutCubic)

    # animated properties
    def _get_shown(self):
        return self._shown

    def _set_shown(self, v):
        self._shown = v; self.update()

    shown = pyqtProperty(float, _get_shown, _set_shown)

    def _get_grow(self):
        return self._grow

    def _set_grow(self, v):
        self._grow = v; self.update()

    grow = pyqtProperty(float, _get_grow, _set_grow)

    # public
    def value(self):
        return self._value

    def dragging(self):
        return self._drag

    def set_muted(self, m):
        self._muted = bool(m); self.update()

    def set_value(self, v, animate=True):
        """Programmatic change (e.g. the hardware volume keys). Ignored while the user is dragging."""
        v = int(max(0, min(100, v)))
        if self._drag or v == self._value:
            return
        self._value = v
        if animate and self.isVisible():
            self._va.stop(); self._va.setStartValue(self._shown); self._va.setEndValue(float(v)); self._va.start()
        else:
            self._shown = float(v); self.update()

    # geometry
    def _pad(self):
        return 11

    def _x_of(self, v):
        pad = self._pad()
        return pad + (self.width() - 2 * pad) * v / 100.0

    def _v_at(self, x):
        pad = self._pad()
        return int(round(max(0.0, min(1.0, (x - pad) / max(1.0, self.width() - 2 * pad))) * 100))

    def _user_set(self, v):
        if v != self._value:
            self._value = v
            self._shown = float(v)
            self.update()
            self.valueChanged.emit(v)

    def _swell(self, to):
        self._ga.stop(); self._ga.setStartValue(self._grow); self._ga.setEndValue(to); self._ga.start()

    # input
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.isEnabled():
            self._drag = True
            self._va.stop()
            self.pressed.emit()
            self._swell(1.0)
            self._user_set(self._v_at(e.x()))
            e.accept()
        else:
            super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._drag:
            self._user_set(self._v_at(e.x()))
            e.accept()
        else:
            super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._drag and e.button() == Qt.LeftButton:
            self._drag = False
            self._swell(1.0 if self.underMouse() else 0.0)
            self.released.emit()
            e.accept()
        else:
            super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e):
        e.accept()                                # a quick second click is just another jump, never "open the app"

    def wheelEvent(self, e):
        if self.isEnabled():
            step = 2 if abs(e.angleDelta().y()) < 240 else 5
            self.pressed.emit()
            self._user_set(max(0, min(100, self._value + (step if e.angleDelta().y() > 0 else -step))))
            self.released.emit()
        e.accept()

    def keyPressEvent(self, e):
        k = e.key()
        step = {Qt.Key_Left: -2, Qt.Key_Down: -2, Qt.Key_Right: 2, Qt.Key_Up: 2, Qt.Key_PageDown: -10, Qt.Key_PageUp: 10}.get(k)
        if k == Qt.Key_Home:
            self._user_set(0); return
        if k == Qt.Key_End:
            self._user_set(100); return
        if step is None:
            super().keyPressEvent(e); return
        self.pressed.emit(); self._user_set(max(0, min(100, self._value + step))); self.released.emit()

    def enterEvent(self, e):
        self._swell(1.0); super().enterEvent(e)

    def leaveEvent(self, e):
        if not self._drag:
            self._swell(0.0)
        super().leaveEvent(e)

    # paint
    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        w, h, g = self.width(), self.height(), self._grow
        cy = h / 2.0
        th = 8.0 + 4.0 * g
        pad = self._pad()
        x = pad + (w - 2 * pad) * self._shown / 100.0
        track = QRectF(pad - 3, cy - th / 2, w - 2 * pad + 6, th)
        base = QColor(self.pal["border"])
        p.setPen(Qt.NoPen); p.setBrush(base); p.drawRoundedRect(track, th / 2, th / 2)
        acc = QColor(self.pal["muted"] if (self._muted or not self.isEnabled()) else self.pal[self.colorkey])
        if x - track.left() > 1:
            fill = QRectF(track.left(), track.top(), max(th, x - track.left() + 2), th)
            lg = QLinearGradient(fill.left(), 0, fill.right(), 0)
            lg.setColorAt(0, acc.darker(112)); lg.setColorAt(1, acc.lighter(118))
            p.setBrush(lg); p.drawRoundedRect(fill, th / 2, th / 2)
        r = 7.5 + 2.5 * g
        if self._drag or g > 0.01:                                           # soft halo under the knob
            hg = QRadialGradient(QPointF(x, cy), r * 2.4)
            hg.setColorAt(0, QColor(acc.red(), acc.green(), acc.blue(), int(95 * g))); hg.setColorAt(1, QColor(acc.red(), acc.green(), acc.blue(), 0))
            p.setBrush(hg); p.drawEllipse(QPointF(x, cy), r * 2.4, r * 2.4)
        p.setBrush(QColor(0, 0, 0, 55)); p.drawEllipse(QPointF(x, cy + 1.2), r, r)
        p.setBrush(QColor("#FFFFFF")); p.drawEllipse(QPointF(x, cy), r, r)
        if self.hasFocus() and not self._drag:
            p.setPen(QPen(acc, 1.6)); p.setBrush(Qt.NoBrush); p.drawEllipse(QPointF(x, cy), r + 2.5, r + 2.5)


_appliers = {}


def _applier(kind):
    if kind not in _appliers:
        _appliers[kind] = SystemControl.LevelApplier(kind)
    return _appliers[kind]


class LevelCard(QWidget):
    """Volume / brightness: icon (click = mute), label, percentage and a real slider that controls the system as you drag.
    It also follows changes made elsewhere (hardware keys, other apps)."""
    interacting = pyqtSignal(bool)
    _external = pyqtSignal(object, object)             # value, muted - posted from the polling thread

    def __init__(self, card, pal=None, parent=None):
        super().__init__(parent)
        self.pal = _P(pal)
        label = card.get("label", "")
        self.kind = card.get("kind") or ("brightness" if (card.get("icon") == "sun" or "bright" in label.lower()) else "volume")
        self.muted = bool(card.get("muted")) or label.lower() == "muted"
        self._seen = card.get("value") is not None
        value = card.get("value")
        self._gone = False
        self._misses = 0
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(12)
        self.icon = QToolButton(); self.icon.setFixedSize(34, 34); self.icon.setAutoRaise(True); self.icon.setIconSize(QSize(26, 26))
        self.icon.setStyleSheet("QToolButton{background:transparent; border:none;}")
        if self.kind == "volume":
            self.icon.setCursor(Qt.PointingHandCursor); self.icon.setToolTip("Mute / unmute\nClick to silence or restore the sound.")
            self.icon.clicked.connect(self._toggle_mute)
        lay.addWidget(self.icon)
        col = QVBoxLayout(); col.setSpacing(1); col.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout(); top.setContentsMargins(0, 0, 0, 0)
        self.title = _label("Volume" if self.kind == "volume" else "Brightness", pal, 10, True)
        self.pct = _label("", pal, 10, True, "accent")
        top.addWidget(self.title); top.addStretch(); top.addWidget(self.pct)
        col.addLayout(top)
        self.slider = LevelSlider(50 if value is None else value, pal)
        self.slider.valueChanged.connect(self._changed)
        self.slider.pressed.connect(lambda: self.interacting.emit(True))
        self.slider.released.connect(lambda: self.interacting.emit(False))
        col.addWidget(self.slider)
        lay.addLayout(col, 1)
        self._show(self.slider.value())
        if value is None:
            self.pct.setText("…")                         # until the first real reading arrives
        self._external.connect(self._on_external)
        self._poll_ms = 700 if self.kind == "volume" else 1800
        self._poll = QTimer(self); self._poll.timeout.connect(self._poll_now); self._poll.start(self._poll_ms); gate(self, self._poll)
        QTimer.singleShot(60, self._poll_now)

    # -- display
    def _show(self, v):
        self.muted = self.muted and self.kind == "volume"
        self.pct.setText("Muted" if self.muted else f"{int(v)}%")
        if self.kind == "volume":
            name = "volume-x" if (self.muted or v == 0) else ("volume-1" if v < 50 else "volume-2")
        else:
            name = "moon" if v < 12 else "sun"
        self.icon.setIcon(icons.icon(name, self.pal["accent"] if not self.muted else self.pal["muted"], 26))
        self.slider.set_muted(self.muted)

    # -- user -> system
    def _changed(self, v):
        if self.muted and self.kind == "volume":
            self.muted = False                          # the volume setter also unmutes
        self._show(v)
        _applier(self.kind).set(v)

    def _toggle_mute(self):
        self.muted = not self.muted
        self._show(self.slider.value())
        want = self.muted

        def work():
            try:
                SystemControl.set_mute(want)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    # -- system -> UI (hardware keys etc.)
    def _poll_now(self):
        if not self.isVisible() or self.slider.dragging() or self._gone:
            return
        kind = self.kind

        def work():
            try:
                v = SystemControl.get_volume() if kind == "volume" else SystemControl.get_brightness()
                m = SystemControl.get_mute() if kind == "volume" else None
                self._external.emit(v, m)
            except RuntimeError:
                pass                                   # the card was closed while we were reading
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _on_external(self, v, m):
        if v is None:
            self._misses += 1
            if self.kind == "brightness" and self._misses >= 2 and not self._seen and not self._gone:     # (volume still works via media keys)
                self._gone = True
                self.slider.setEnabled(False); self.slider.setCursor(Qt.ArrowCursor)
                self.pct.setText("Not available")
                self.title.setToolTip("This display doesn't allow software brightness (desktop monitors often don't).\nInstall screen-brightness-control for external monitors.")
            return
        self._seen, self._misses = True, 0
        if m is not None and bool(m) != self.muted and not self.slider.dragging():
            self.muted = bool(m)
        if not self.slider.dragging():
            self.slider.set_value(v)
            self._show(v)


# ===================================================================== browser card
class BrowseCard(QWidget):
    """Browser-related result: shows what will open, a countdown, and lets you pick the browser/app."""
    finished = pyqtSignal(str)

    def __init__(self, card, pal, auto):
        super().__init__()
        self.pal, self.card = _P(pal), card
        self.token = card.get("token") or uuid.uuid4().hex
        self.url = card.get("url", "")
        self.links = card.get("links") or []
        self.secs = int(card.get("auto_secs", 3)) if auto and card.get("auto_secs", 3) else 0
        self._hover, self._done = False, False
        pref = Config.get("PreferredBrowser", "")
        self.browser = pref or None
        self.setStyleSheet("background: transparent;")
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(10)
        top = QHBoxLayout(); top.setSpacing(12)
        top.addWidget(_icon_label(card.get("icon", "globe"), "accent", pal, 26))
        col = QVBoxLayout(); col.setSpacing(1)
        col.addWidget(_label(card.get("title", ""), pal, 11.5, True, wrap=True))
        sub = card.get("subtitle") or (urlparse(self.url).netloc or self.url)
        col.addWidget(_label(sub, pal, 9.5, False, "muted", wrap=True))
        top.addLayout(col, 1)
        v.addLayout(top)
        for ln in self.links[:4]:
            b = QPushButton(f"  {ln['title'][:58]}   ·   {urlparse(ln['url']).netloc.replace('www.', '')}")
            b.setCursor(Qt.PointingHandCursor); b.setIcon(icons.icon("arrow-up-right", self.pal["accent"], 14))
            b.setStyleSheet(f"QPushButton{{text-align:left; background:{self.pal['panel2']}; color:{self.pal['text']}; border:none; border-radius:9px; padding:7px 10px;}}"
                            f"QPushButton:hover{{background:{self.pal['hover']}; color:{self.pal['accent']};}}")
            b.clicked.connect(lambda _=False, u=ln["url"]: self._open(u, explicit=True))
            v.addWidget(b)
        self.row = QHBoxLayout(); self.row.setSpacing(8)
        self.go = QPushButton(); self.go.setCursor(Qt.PointingHandCursor)
        self.go.setStyleSheet(f"QPushButton{{background:{self.pal['accent']}; color:white; border:none; border-radius:15px; padding:7px 16px; font-weight:600;}}"
                              f"QPushButton:hover{{background:{self.pal['accent2']};}}")
        self.go.setToolTip("Open now\nOpens the link in your default browser (or the one you chose).")
        self.go.clicked.connect(lambda: self._open(self.url, explicit=True))
        self.pick = QPushButton("Browser"); self.pick.setCursor(Qt.PointingHandCursor)
        self.pick.setIcon(icons.icon("chevron-down", self.pal["text"], 14))
        self.pick.setStyleSheet(f"QPushButton{{background:{self.pal['panel2']}; color:{self.pal['text']}; border:1px solid {self.pal['border']}; border-radius:15px; padding:7px 14px;}}"
                                f"QPushButton:hover{{border-color:{self.pal['accent']};}}")
        self.pick.setToolTip("Choose browser\nPick any installed browser, or another app, to open this link.")
        self.pick.clicked.connect(self._menu)
        self.cancel = QPushButton("Cancel"); self.cancel.setCursor(Qt.PointingHandCursor)
        self.cancel.setStyleSheet(f"QPushButton{{background:transparent; color:{self.pal['muted']}; border:none; padding:7px 10px;}} QPushButton:hover{{color:{self.pal['text']};}}")
        self.cancel.setToolTip("Cancel\nDon't open the link automatically.")
        self.cancel.clicked.connect(self._cancel)
        self.status = _label("", pal, 10, True, "ok")
        for w in (self.go, self.pick, self.cancel):
            self.row.addWidget(w)
        self.row.addWidget(self.status); self.row.addStretch()
        if self.url:
            v.addLayout(self.row)
        self._refresh_text()
        self._t = QTimer(self); self._t.timeout.connect(self._tick)
        if self.secs and self.url:
            self._t.start(1000)
        else:
            self.cancel.hide()

    def _bname(self):
        if self.browser:
            b = next((x for x in Browsers.list_browsers() if x["id"] == self.browser), None)
            if b:
                return b["name"]
        return Browsers.default_name().replace("your default browser", "default browser")

    def _refresh_text(self):
        short = self._bname().replace("Google ", "").replace("Microsoft ", "").replace("Mozilla ", "")
        self.go.setText(f"Open in {short}" + (f"  ({self.secs})" if self.secs else ""))
        self.go.setMinimumWidth(self.go.sizeHint().width() + 8)

    def enterEvent(self, e):
        self._hover = True; super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False; super().leaveEvent(e)

    def _tick(self):
        if self._done or self._hover:
            return
        self.secs -= 1
        if self.secs <= 0:
            self._t.stop(); self._open(self.url, explicit=False)
        else:
            self._refresh_text()

    def _cancel(self):
        self._t.stop(); self.secs = 0; self.cancel.hide(); self._refresh_text()

    def _open(self, url, explicit):
        if self._done and not explicit:
            return
        if not explicit and self.token in _opened:      # another view (chat/island) already opened it
            self._mark("Opened"); return
        self._t.stop()
        ok, msg = Browsers.open_url(url, self.browser)
        if url == self.url:
            _opened.add(self.token)
        self._mark(msg if ok else msg, ok)

    def _mark(self, msg, ok=True):
        self._done = True
        for w in (self.go, self.pick, self.cancel):
            w.hide()
        self.status.setText(("✓ " if ok else "⚠ ") + msg)
        self.status.setStyleSheet(f"color: {self.pal['ok' if ok else 'err']}; background: transparent; font-weight:600;")
        self.finished.emit(msg)

    def _menu(self):
        self._hover = True
        m = QMenu(self)
        remember = {"on": False}
        for b in Browsers.list_browsers():
            a = m.addAction(b["name"] + ("  (default)" if b.get("default") else ""))
            a.triggered.connect(lambda _=False, bid=b["id"]: self._chosen(bid, remember["on"]))
        m.addSeparator()
        other = m.addAction("Choose another app…")
        other.triggered.connect(self._other)
        rem = m.addAction("Remember my choice"); rem.setCheckable(True)
        rem.toggled.connect(lambda on: remember.__setitem__("on", on))
        m.exec_(self.pick.mapToGlobal(self.pick.rect().bottomLeft()))
        self._hover = False

    def _chosen(self, bid, remember):
        self.browser = bid
        if remember:
            Config.save({"PreferredBrowser": bid})
        self._open(self.url, explicit=True)

    def _other(self):
        path, _ = QFileDialog.getOpenFileName(None, "Choose a browser or app to open this link", "C:/Program Files",
                                              "Programs (*.exe);;All files (*)")
        if path:
            b = Browsers.add_custom(path)
            if b:
                self._chosen(b["id"], False)


# ===================================================================== builder
# ================================================================================ generated images
class _ImageBus(QObject):
    """Image jobs report from a worker thread; this turns every event into a Qt signal for whichever cards are on screen."""
    event = pyqtSignal(dict)


_img_bus = None


def image_bus() -> _ImageBus:
    global _img_bus
    if _img_bus is None:
        from Backend.integrations import ImageGeneration
        _img_bus = _ImageBus()
        ImageGeneration.listeners.append(_img_bus.event.emit)
    return _img_bus


class ImageCard(QWidget):
    """A picture being made (the dot-matrix animation, in the picture's real shape) and then shown (dots dissolve into it). Follows its job live.
    Click the picture (or Preview) for the full viewer with zoom; Open / Folder / Copy sit under it."""
    finished = pyqtSignal(str)

    def __init__(self, card, pal, big=False):
        super().__init__()
        from Backend.integrations import ImageGeneration as IG
        from Frontend.GUI.island.dotmatrix import DotMatrix
        self.pal, self.card, self.job = _P(pal), card, card.get("job")
        self.max_side = 430 if big else 340
        self.paths = list(card.get("paths") or [])
        self.cur = 0
        self.info = ""
        size = card.get("size")
        job = IG.job(self.job) if self.job else None
        if not size and job:
            size = job.size
        self.aspect = (size[0] / size[1]) if size and size[1] else 1.0
        v = QVBoxLayout(self); v.setContentsMargins(0, 0, 0, 0); v.setSpacing(8)
        self.dots = DotMatrix(n=26, pal=self.pal, color=self.pal["accent"], caption=True, aspect=self.aspect)
        self._fit(self.aspect)
        self.dots.setCursor(Qt.PointingHandCursor)
        self.dots.setToolTip("Preview\nClick to see the picture full size - zoom, pan, save a copy.")
        self.dots.clicked.connect(self._preview)
        v.addWidget(self.dots, 0, Qt.AlignHCenter)
        self.prompt = _label(card.get("prompt", ""), self.pal, 9, False, "muted", wrap=True)
        v.addWidget(self.prompt)
        self.thumbs = QHBoxLayout(); self.thumbs.setSpacing(6)
        self.thumb_host = QWidget(); self.thumb_host.setLayout(self.thumbs); self.thumb_host.setFixedHeight(48)
        n_expected = max(len(self.paths), job.n if job else 1)
        self.thumb_host.setVisible(n_expected > 1)                  # space for the variation thumbnails is reserved up front (no layout jump later)
        v.addWidget(self.thumb_host)
        self.row = QWidget(); rl = QHBoxLayout(self.row); rl.setContentsMargins(0, 0, 0, 0); rl.setSpacing(6)
        for text, ic, tip, fn in (("Preview", "maximize-2", "Preview\nSee the picture full size: zoom, pan, save a copy.", self._preview),
                                  ("Open", "image", "Open\nOpen it in your usual picture viewer.", self._open),
                                  ("Folder", "folder", "Show in folder\nReveal the file in File Explorer.", self._folder),
                                  ("Copy", "copy", "Copy image\nPut the picture on the clipboard.", self._copy)):
            b = QPushButton("  " + text); b.setCursor(Qt.PointingHandCursor); b.setIcon(icons.icon(ic, self.pal["text"], 14)); b.setToolTip(tip)
            b.setStyleSheet(f"QPushButton{{background:{self.pal['panel2']}; color:{self.pal['text']}; border:1px solid {self.pal['border']}; border-radius:13px; padding:5px 11px;}}"
                            f"QPushButton:hover{{border-color:{self.pal['accent']}; color:{self.pal['accent']};}}")
            b.clicked.connect(fn); rl.addWidget(b)
        rl.addStretch()
        self.row.setEnabled(False)                                  # present from the start so the card never changes height; live once there is a picture
        v.addWidget(self.row)
        if self.paths:
            self._show(0, instant=True)
        elif job and job.status == "done":
            self.paths = list(job.paths); self._show(0, instant=not card.get("reveal"))
        elif job and job.status == "error":
            self.dots.set_error(job.error)
        else:
            self.dots.set_caption((job.stage if job else "") or "Dreaming it up…")
            image_bus().event.connect(self._on_event)

    def _fit(self, aspect):
        """Size the picture area to the picture's own shape (never a square crop of a tall or wide image)."""
        aspect = max(0.3, min(3.2, aspect or 1.0))
        if aspect >= 1:
            w, h = self.max_side, self.max_side / aspect
        else:
            w, h = self.max_side * aspect, self.max_side
        self.aspect = aspect
        self.dots.set_aspect(aspect)
        self.dots.setFixedSize(int(w), int(h) + 24)

    def _on_event(self, ev):
        if ev.get("job") != self.job:
            return
        t = ev["type"]
        if t == "image_stage":
            self.dots.set_caption(ev.get("stage", ""))
        elif t == "image_partial" and not self.paths:
            self.paths.append(ev["path"]); self._show(0)
        elif t == "image_partial":
            self.paths.append(ev["path"]); self._thumbs()
        elif t == "image_done":
            self.paths = list(ev["paths"]); self.info = f"{ev.get('provider', '')} · {str(ev.get('model', '')).split('/')[-1]}".strip(" ·"); self._thumbs()
            if not self.dots.has_image():
                self._show(0)
            self.finished.emit(ev.get("prompt", ""))
        elif t == "image_error" and not self.paths:
            self.dots.set_error(ev.get("error", "That didn't work."))
            self.finished.emit("")

    def _show(self, i, instant=False):
        from PyQt5.QtGui import QPixmap
        self.cur = max(0, min(i, len(self.paths) - 1))
        pm = QPixmap(self.paths[self.cur])
        if pm.isNull():
            self.dots.set_error("I couldn't read the saved picture.")
            return
        if pm.height():
            self._fit(pm.width() / pm.height())                  # the real shape of the finished picture
        self.dots.set_caption("")
        self.dots.reveal(pm, instant=instant)
        self.row.setEnabled(True)
        self._thumbs()

    def _thumbs(self):
        from PyQt5.QtGui import QIcon, QPixmap
        while self.thumbs.count():
            it = self.thumbs.takeAt(0)
            if it.widget():
                from Frontend.GUI.widgets import discard
                discard(it.widget())
        if len(self.paths) < 2:
            return
        for k, path in enumerate(self.paths):
            b = QToolButton(); b.setFixedSize(46, 46); b.setCursor(Qt.PointingHandCursor); b.setToolTip(f"Variation {k + 1}")
            pm = QPixmap(path)
            if not pm.isNull():
                b.setIcon(QIcon(pm.scaled(46, 46, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation))); b.setIconSize(QSize(42, 42))
            b.setStyleSheet(f"QToolButton{{border:2px solid {self.pal['accent'] if k == self.cur else self.pal['border']}; border-radius:10px; background:{self.pal['panel2']};}}")
            b.clicked.connect(lambda _c, kk=k: self._show(kk, instant=True))
            self.thumbs.addWidget(b)
        self.thumbs.addStretch()

    def _file(self):
        return self.paths[self.cur] if self.paths else None

    def _preview(self):
        if self.paths:
            from Frontend.GUI.visuals.imageviewer import show_viewer
            show_viewer(self.paths, self.cur, self.card.get("prompt", ""), self.info)

    def _open(self):
        import os
        f = self._file()
        if f:
            try:
                os.startfile(f)
            except Exception:
                pass

    def _folder(self):
        import os
        import subprocess
        import sys as _sys
        f = self._file()
        if f and _sys.platform == "win32":
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(f)])
            except Exception:
                pass

    def _copy(self):
        from PyQt5.QtGui import QGuiApplication, QImage
        f = self._file()
        if f:
            QGuiApplication.clipboard().setImage(QImage(f))


def build(card: dict, parent=None, pal=None, auto=True, bare=None) -> QWidget:
    """Return a widget for the card dict, or None."""
    if not card:
        return None
    pal = _P(pal)
    t = card.get("type")
    if t in ("generating", "images"):
        return ImageCard(card, pal, big=bool(bare))
    if t in ("music", "calendar", "system") or (t == "weather" and card.get("city") is not None):
        from Frontend.GUI.island import islandwidgets
        return islandwidgets.build(card, pal, bare=bool(bare))
    if t == "browse":
        return BrowseCard(card, pal, auto)
    if t == "level":
        return LevelCard(card, pal)
    w = QWidget(parent)
    w.setStyleSheet("background: transparent;")
    lay = None
    if t not in ("windows", "stats", "device", "items"):          # list cards own a vertical layout instead (one layout per widget!)
        lay = QHBoxLayout(w); lay.setContentsMargins(0, 0, 0, 0); lay.setSpacing(12)

    if t == "timer":
        lay.addWidget(_Ring(card["seconds"], card["ends"], pal))
        col_ = QVBoxLayout(); col_.setSpacing(2)
        col_.addWidget(_label(card.get("label", "Timer"), pal, 12, True)); col_.addWidget(_label("Counting down", pal, 9, False, "muted"))
        lay.addLayout(col_, 1)
    elif t == "weather":
        lay.addWidget(_icon_label("cloud", "accent", pal, 34)); lay.addWidget(_label(f"{card['temp']}°", pal, 28, True))
        col_ = QVBoxLayout(); col_.setSpacing(1)
        col_.addWidget(_label(card["city"], pal, 11, True)); col_.addWidget(_label(card["desc"], pal, 10, False, "muted"))
        col_.addWidget(_label(f"Feels {card['feels']}°  ·  {card['humidity']}% humidity  ·  {card['wind']} km/h", pal, 9, False, "muted"))
        lay.addLayout(col_, 1)
    elif t == "window":
        if card.get("exe"):
            ic = QLabel(); ic.setPixmap(appicons.pixmap(card["exe"], card.get("process", "?"), 30)); ic.setFixedSize(34, 34); ic.setStyleSheet("background:transparent;")
            lay.addWidget(ic)
        else:
            lay.addWidget(_icon_label("layout", "accent", pal, 26))
        col_ = QVBoxLayout(); col_.setSpacing(1)
        col_.addWidget(_label(card.get("verb", ""), pal, 9, False, "muted"))
        title = card.get("title", "")
        col_.addWidget(_label(title if len(title) < 46 else title[:44] + "…", pal, 11, True))
        lay.addLayout(col_, 1)
        lay.addWidget(_label(f"Display {card.get('display', 1)}", pal, 9.5, True, "accent"))
    elif t == "windows":
        v = QVBoxLayout(w); v.setSpacing(4)
        for it in card["items"][:6]:
            row = QHBoxLayout(); row.setSpacing(8)
            if it.get("exe"):
                ic = QLabel(); ic.setPixmap(appicons.pixmap(it["exe"], it["process"], 18)); ic.setFixedSize(20, 20); ic.setStyleSheet("background:transparent;")
                row.addWidget(ic)
            else:
                row.addWidget(_icon_label("minus" if it.get("min") else "square", "muted", pal, 12))
            row.addWidget(_label(f"{it['process'].title()}  ·  {it['title'][:34]}", pal, 9.5), 1)
            row.addWidget(_label(f"D{it['display']}", pal, 9, True, "accent"))
            v.addLayout(row)
        return w
    elif t == "items":                                   # notes / reminders: one row per item
        v = QVBoxLayout(w); v.setSpacing(7)
        if card.get("title"):
            v.addWidget(_label(card["title"], pal, 9, True, "muted"))
        for it in card.get("items", [])[:6]:
            row = QHBoxLayout(); row.setSpacing(10)
            row.addWidget(_icon_label(card.get("icon", "list"), "accent", pal, 15), 0, Qt.AlignTop)
            col_ = QVBoxLayout(); col_.setSpacing(0)
            col_.addWidget(_label(it.get("text", ""), pal, 10.5, True, wrap=True))
            if it.get("sub"):
                col_.addWidget(_label(it["sub"], pal, 9, False, "muted", wrap=True))
            row.addLayout(col_, 1); v.addLayout(row)
        return w
    elif t == "displays":
        lay.addWidget(_DisplayMap(card["items"], pal)); lay.addStretch()
    elif t == "stats":
        v = QVBoxLayout(w); v.setSpacing(5)
        for k, label in (("cpu", "CPU"), ("ram", "Memory"), ("disk", "Disk")):
            row = QHBoxLayout(); row.setSpacing(10)
            lab = _label(label, pal, 9, True, "muted"); lab.setFixedWidth(52); row.addWidget(lab)
            row.addWidget(_Bar(card.get(k, 0), pal, "warn" if card.get(k, 0) > 80 else "accent"), 1)
            row.addWidget(_label(f"{card.get(k, 0):.0f}%", pal, 9.5, True))
            v.addLayout(row)
        b = card.get("battery")
        if b:
            row = QHBoxLayout(); row.addWidget(_icon_label("battery-charging" if b["plugged"] else "battery", "ok", pal, 14))
            row.addWidget(_label(f"Battery {b['percent']}%" + ("  ·  charging" if b["plugged"] else ""), pal, 9.5)); row.addStretch(); v.addLayout(row)
        return w
    elif t == "shot":
        from PyQt5.QtGui import QGuiApplication, QImage, QPixmap
        import os, subprocess, sys as _sys
        path = card["path"]
        pm = QPixmap(path)
        thumb = QLabel(); thumb.setFixedSize(116, 72); thumb.setStyleSheet("background: transparent; border-radius: 8px;")
        if not pm.isNull():
            thumb.setPixmap(pm.scaled(116, 72, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation).copy(0, 0, 116, 72))
        lay.addWidget(thumb)
        col_ = QVBoxLayout(); col_.setSpacing(6)
        col_.addWidget(_label(card.get("title", "Screenshot saved"), pal, 11.5, True))
        col_.addWidget(_label(card.get("subtitle", ""), pal, 9, False, "muted"))
        row = QHBoxLayout(); row.setSpacing(6)
        def mk(text, ic, tip, fn):
            b = QPushButton("  " + text); b.setCursor(Qt.PointingHandCursor); b.setIcon(icons.icon(ic, pal["text"], 14)); b.setToolTip(tip)
            b.setStyleSheet(f"QPushButton{{background:{pal['panel2']}; color:{pal['text']}; border:1px solid {pal['border']}; border-radius:13px; padding:5px 11px;}}"
                            f"QPushButton:hover{{border-color:{pal['accent']}; color:{pal['accent']};}}")
            b.setMinimumWidth(b.sizeHint().width() + 6); b.clicked.connect(fn); row.addWidget(b)
        def opn():
            try:
                os.startfile(path)
            except Exception:
                pass
        def folder():
            try:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)]) if _sys.platform == "win32" else None
            except Exception:
                pass
        mk("Open", "image", "Open\nView the screenshot in your image viewer.", opn)
        mk("Folder", "folder", "Show in folder\nReveal the file in File Explorer.", folder)
        mk("Copy", "copy", "Copy image\nPut the screenshot on the clipboard so you can paste it.", lambda: QGuiApplication.clipboard().setImage(QImage(path)))
        row.addStretch(); col_.addLayout(row)
        lay.addLayout(col_, 1)
    elif t == "notify":
        lay.addWidget(_icon_label(card.get("icon", "bell"), "warn", pal, 28))
        col_ = QVBoxLayout(); col_.setSpacing(1)
        col_.addWidget(_label(card.get("title", ""), pal, 12, True)); col_.addWidget(_label(card.get("subtitle", ""), pal, 10, False, "muted", wrap=True))
        lay.addLayout(col_, 1)
    elif t == "device":
        v = QVBoxLayout(w); v.setSpacing(5)
        for k, val in card["rows"][:6]:
            row = QHBoxLayout(); row.setSpacing(10)
            lab = _label(k, pal, 9, True, "muted"); lab.setFixedWidth(78); row.addWidget(lab)
            row.addWidget(_label(val, pal, 9.5, wrap=True), 1)
            v.addLayout(row)
        return w
    else:  # info
        if card.get("icon") == "loader":                 # "Starting Spotify..." -> a real spinner, not a static picture
            from Frontend.GUI.widgets import Spinner
            sp = Spinner(26, "accent", pal, auto_hide=False); sp.start(); lay.addWidget(sp)
        else:
            lay.addWidget(_icon_label(card.get("icon", "check-circle"), "accent", pal, 26))
        col_ = QVBoxLayout(); col_.setSpacing(1)
        col_.addWidget(_label(card.get("title", ""), pal, 12, True, wrap=True))
        if card.get("subtitle"):
            col_.addWidget(_label(card["subtitle"], pal, 9.5, False, "muted", wrap=True))
        lay.addLayout(col_, 1)
    return w
