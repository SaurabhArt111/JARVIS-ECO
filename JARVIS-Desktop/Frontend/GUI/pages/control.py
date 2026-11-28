# -*- coding: utf-8 -*-
"""DISPLAYS & WINDOWS - one lane per display, real app icons, drag a window onto another display to move it,
click a window for the inspector (focus / minimise / maximise / snap / move / close)."""
import threading

from PyQt5.QtCore import QMimeData, QPoint, QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QDrag, QFontMetrics, QGuiApplication, QPainter, QPen
from PyQt5.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QToolButton, QVBoxLayout, QWidget, QApplication)

from Backend.system import WindowControl as WC
from Frontend.GUI import appicons, icons, theme
from Frontend.GUI.flow import FlowLayout
from Frontend.GUI.theme import col
from Frontend.GUI.widgets import Card, IconButton

MIME = "application/x-jarvis-window"


# =========================================================== small visual snap buttons
class SnapButton(QToolButton):
    """A tiny window glyph with the target zone filled - self-explanatory, no text needed."""
    ZONES = {"left": (0, 0, .5, 1), "right": (.5, 0, .5, 1), "top": (0, 0, 1, .5), "bottom": (0, .5, 1, .5),
             "top-left": (0, 0, .5, .5), "top-right": (.5, 0, .5, .5), "bottom-left": (0, .5, .5, .5), "bottom-right": (.5, .5, .5, .5),
             "center": (.2, .2, .6, .6), "full": (0, 0, 1, 1)}
    NAMES = {"left": "Left half", "right": "Right half", "top": "Top half", "bottom": "Bottom half", "top-left": "Top-left corner",
             "top-right": "Top-right corner", "bottom-left": "Bottom-left corner", "bottom-right": "Bottom-right corner",
             "center": "Centered", "full": "Full screen"}

    def __init__(self, where):
        super().__init__()
        self.where = where
        self.setFixedSize(40, 30)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"Snap: {self.NAMES[where]}\nResize this window to fill that part of its display.")
        self._hover = False

    def enterEvent(self, e):
        self._hover = True; self.update()

    def leaveEvent(self, e):
        self._hover = False; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 4, -5, -4)
        if self._hover:
            p.setBrush(col("hover")); p.setPen(Qt.NoPen); p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)
        p.setPen(QPen(col("accent" if self._hover else "muted"), 1.4)); p.setBrush(Qt.NoBrush); p.drawRoundedRect(r, 3, 3)
        x, y, w, h = self.ZONES[self.where]
        z = QRectF(r.x() + r.width() * x, r.y() + r.height() * y, r.width() * w, r.height() * h).adjusted(1.5, 1.5, -1.5, -1.5)
        p.setPen(Qt.NoPen); p.setBrush(col("accent", 200 if self._hover else 130)); p.drawRoundedRect(z, 2, 2)


# ================================================================= window tile
class WindowTile(QFrame):
    selected = pyqtSignal(int)
    activated = pyqtSignal(int)
    contextRequested = pyqtSignal(int, QPoint)

    def __init__(self, w):
        super().__init__()
        self.w = w
        self.hwnd = w["hwnd"]
        self.sel = False
        self._hover = False
        self._press = None
        self.setFixedSize(108, 118)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{w['title']}\nClick to select · double-click to bring to front · drag onto another display to move it.")
        self._name = appicons.friendly(w["process"], w["title"])
        self._pm = appicons.pixmap(w.get("exe", ""), self._name, 44)

    def set_selected(self, on):
        self.sel = on; self.update()

    def enterEvent(self, e):
        self._hover = True; self.update()

    def leaveEvent(self, e):
        self._hover = False; self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.pos()
            self.selected.emit(self.hwnd)

    def mouseMoveEvent(self, e):
        if self._press is not None and (e.pos() - self._press).manhattanLength() > 9:
            self._press = None
            drag = QDrag(self)
            mime = QMimeData(); mime.setData(MIME, str(self.hwnd).encode())
            drag.setMimeData(mime)
            drag.setPixmap(self.grab().scaled(86, 94, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            drag.setHotSpot(QPoint(43, 30))
            drag.exec_(Qt.MoveAction)

    def mouseReleaseEvent(self, e):
        self._press = None

    def mouseDoubleClickEvent(self, e):
        self.activated.emit(self.hwnd)

    def contextMenuEvent(self, e):
        self.selected.emit(self.hwnd)
        self.contextRequested.emit(self.hwnd, e.globalPos())

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        if self.sel:
            p.setBrush(col("accent", 34)); p.setPen(QPen(col("accent"), 1.6))
        elif self._hover:
            p.setBrush(col("hover")); p.setPen(QPen(col("border"), 1))
        else:
            p.setBrush(col("panel2")); p.setPen(QPen(col("border"), 1))
        p.drawRoundedRect(r, 14, 14)
        p.setOpacity(0.45 if self.w["min"] else 1.0)
        p.drawPixmap(int((self.width() - 44) / 2), 14, self._pm)
        p.setOpacity(1.0)
        fm = QFontMetrics(theme.font(9, True))
        p.setPen(col("text")); p.setFont(theme.font(9, True))
        p.drawText(QRectF(6, 64, self.width() - 12, 16), Qt.AlignCenter, fm.elidedText(self._name, Qt.ElideRight, self.width() - 14))
        p.setPen(col("muted")); p.setFont(theme.font(8))
        fm2 = QFontMetrics(theme.font(8))
        title = self.w["title"].split(" - ")[0] if " - " in self.w["title"] else self.w["title"]
        p.drawText(QRectF(6, 82, self.width() - 12, 28), Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
                   fm2.elidedText(title, Qt.ElideRight, (self.width() - 14) * 2))
        if self.w["active"]:
            p.setBrush(col("ok")); p.setPen(Qt.NoPen); p.drawEllipse(QPoint(self.width() - 14, 14), 4, 4)
        glyph = "minus" if self.w["min"] else ("maximize-2" if self.w["max"] else None)
        if glyph:
            p.drawPixmap(10, 9, icons.pixmap(glyph, theme.C["muted"], 12, 2.2))


# ================================================================ display lane
class DisplayLane(QFrame):
    moveRequested = pyqtSignal(int, int)        # hwnd, display
    minimizeAll = pyqtSignal(int)

    def __init__(self, mon, wins):
        super().__init__()
        self.mon, self._drop = mon, False
        self.setAcceptDrops(True)
        self.setMinimumWidth(300)
        v = QVBoxLayout(self); v.setContentsMargins(16, 14, 16, 14); v.setSpacing(10)
        head = QHBoxLayout(); head.setSpacing(8)
        ic = QLabel(); ic.setPixmap(icons.pixmap("monitor", theme.C["accent"] if mon.get("primary") else theme.C["muted"], 18))
        title = QLabel(f"Display {mon['index']}" + ("  ★ main" if mon.get("primary") else "")); title.setFont(theme.font(11.5, True))
        sub = QLabel(f"{mon['w']}×{mon['h']}" + (f"  ·  {mon['hz']} Hz" if mon.get("hz") else "") + (f"  ·  {mon['scale']}%" if mon.get("scale") else ""))
        sub.setProperty("role", "muted"); sub.setFont(theme.font(9))
        col_ = QVBoxLayout(); col_.setSpacing(0); col_.addWidget(title); col_.addWidget(sub)
        mn = IconButton("minimize-2", f"Minimize all on Display {mon['index']}\nShows the desktop on this display only.", 16, box=30)
        mn.clicked.connect(lambda: self.minimizeAll.emit(mon["index"]))
        head.addWidget(ic); head.addLayout(col_, 1); head.addWidget(mn)
        v.addLayout(head)
        self.flow_host = QWidget(); self.flow = FlowLayout(self.flow_host, 0, 10)
        v.addWidget(self.flow_host)
        self.tiles = []
        self.empty = QLabel("No windows here.\nDrag a window onto this display to move it.")
        self.empty.setProperty("role", "muted"); self.empty.setAlignment(Qt.AlignCenter); self.empty.setFont(theme.font(9.5))
        v.addWidget(self.empty)
        self.empty.setVisible(not wins)
        v.addStretch(1)

    def add_tile(self, tile):
        self.flow.addWidget(tile); self.tiles.append(tile)

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME):
            self._drop = True; self.update(); e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._drop = False; self.update()

    def dropEvent(self, e):
        self._drop = False; self.update()
        try:
            hwnd = int(bytes(e.mimeData().data(MIME)).decode())
        except Exception:
            return
        e.acceptProposedAction()
        self.moveRequested.emit(hwnd, self.mon["index"])

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(col("accent", 26) if self._drop else col("panel")); p.setPen(QPen(col("accent") if self._drop else col("border"), 2 if self._drop else 1))
        p.drawRoundedRect(r, 18, 18)
        if self._drop:
            p.setPen(col("accent")); p.setFont(theme.font(10, True))
            p.drawText(QRectF(0, self.height() - 34, self.width(), 24), Qt.AlignCenter, f"Drop to move to Display {self.mon['index']}")


# ================================================================ inspector
class Inspector(QFrame):
    action = pyqtSignal(str, int, object)       # name, hwnd, arg

    def __init__(self):
        super().__init__()
        self.hwnd = 0
        self.setFixedHeight(92)
        self.lay = QHBoxLayout(self); self.lay.setContentsMargins(18, 10, 18, 10); self.lay.setSpacing(10)
        self.icon = QLabel(); self.icon.setFixedSize(46, 46)
        self.name = QLabel(); self.name.setFont(theme.font(11.5, True))
        self.sub = QLabel(); self.sub.setProperty("role", "muted"); self.sub.setFont(theme.font(9))
        info = QVBoxLayout(); info.setSpacing(1); info.addWidget(self.name); info.addWidget(self.sub)
        self.lay.addWidget(self.icon); self.lay.addLayout(info, 1)
        self.btns = QHBoxLayout(); self.btns.setSpacing(4)
        self.lay.addLayout(self.btns)
        self.hide()

    def _clear(self):
        while self.btns.count():
            it = self.btns.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def show_window(self, w, n_displays):
        self.hwnd = w["hwnd"]
        nm = appicons.friendly(w["process"], w["title"])
        self.icon.setPixmap(appicons.pixmap(w.get("exe", ""), nm, 46))
        t = w["title"]
        self.name.setText(nm + (" — " + t if t and t.lower() != nm.lower() else "")[:70])
        state = "Minimized" if w["min"] else ("Maximized" if w["max"] else "Windowed")
        self.sub.setText(f"Display {w['monitor']}  ·  {state}" + ("  ·  Active" if w["active"] else ""))
        self._clear()
        def btn(ic, tip, name, arg=None, danger=False):
            b = IconButton(ic, tip, 18, box=38, danger=danger); b.clicked.connect(lambda: self.action.emit(name, self.hwnd, arg)); self.btns.addWidget(b)
        btn("external-link", "Bring to front\nFocus this window and show it above the others.", "focus")
        btn("minus", "Minimize\nSend this window to the taskbar.", "minimize")
        btn("copy" if w["max"] else "maximize-2", "Restore size\nBring the window back to its normal size." if w["max"] else "Maximize\nFill this display.", "restore" if w["max"] else "maximize")
        sep = QFrame(); sep.setFixedSize(1, 30); sep.setStyleSheet(f"background:{theme.C['border']};"); self.btns.addWidget(sep)
        for z in ("left", "right", "top", "bottom", "top-left", "top-right", "bottom-left", "bottom-right", "center"):
            b = SnapButton(z); b.clicked.connect(lambda _=False, zz=z: self.action.emit("snap", self.hwnd, zz)); self.btns.addWidget(b)
        if n_displays > 1:
            sep = QFrame(); sep.setFixedSize(1, 30); sep.setStyleSheet(f"background:{theme.C['border']};"); self.btns.addWidget(sep)
            for i in range(1, n_displays + 1):
                if i == w["monitor"]:
                    continue
                b = IconButton("monitor", f"Move to Display {i}\nSend this window to Display {i}.", 18, box=38)
                lab = QLabel(str(i)); lab.setFont(theme.font(8, True))
                b.clicked.connect(lambda _=False, ii=i: self.action.emit("move", self.hwnd, ii))
                self.btns.addWidget(b)
                n = QLabel(f"→{i}"); n.setFont(theme.font(9, True)); n.setStyleSheet(f"color:{theme.C['muted']};"); self.btns.addWidget(n)
        sep = QFrame(); sep.setFixedSize(1, 30); sep.setStyleSheet(f"background:{theme.C['border']};"); self.btns.addWidget(sep)
        btn("x", "Ask to close\nSends a normal close request - the app will ask you to save first.", "close", danger=True)
        self.show()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(col("panel")); p.setPen(QPen(col("accent", 120), 1.2)); p.drawRoundedRect(r, 18, 18)


# ================================================================ identify overlay
_overlays = []


def identify_displays():
    """Flash a big number on every display so you know which is 'Display 1', 'Display 2' ..."""
    for o in _overlays:
        o.close()
    _overlays.clear()
    screens = sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))
    for i, s in enumerate(screens, 1):
        w = _Overlay(i, s.geometry()); _overlays.append(w); w.show()
        QTimer.singleShot(1800, w.close)


class _Overlay(QWidget):
    def __init__(self, n, g):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus)
        self.n = n
        self.setAttribute(Qt.WA_TranslucentBackground); self.setAttribute(Qt.WA_ShowWithoutActivating); self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setGeometry(g.x() + g.width() // 2 - 110, g.y() + g.height() // 2 - 110, 220, 220)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(0, 0, 0, 215)); p.setPen(QPen(col("accent"), 3)); p.drawRoundedRect(QRectF(self.rect()).adjusted(4, 4, -4, -4), 44, 44)
        p.setPen(QColor("white")); p.setFont(theme.font(86, True)); p.drawText(self.rect(), Qt.AlignCenter, str(self.n))


# ================================================================ the page
class ControlPage(QWidget):
    dataReady = pyqtSignal(list, list)
    actionDone = pyqtSignal(bool, str)
    toast = pyqtSignal(str, str, str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.mons, self.wins, self.sel, self._sig, self._busy = [], [], 0, None, False
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 22); root.setSpacing(14)
        head = QHBoxLayout()
        col_ = QVBoxLayout(); col_.setSpacing(2)
        t = QLabel("Displays & windows"); t.setProperty("role", "h1")
        self.count = QLabel(""); self.count.setProperty("role", "muted")
        col_.addWidget(t); col_.addWidget(self.count)
        head.addLayout(col_); head.addStretch()
        for ic, tip, fn in (("hash", "Identify displays\nFlash a big number on each screen so you know which is which.", identify_displays),
                            ("refresh-cw", "Refresh\nReload the list of windows now.", self.refresh),
                            ("monitor", "Show desktop\nMinimize everything to reveal the desktop.", lambda: self.run(lambda: (WC.show_desktop(), "Desktop shown"))),
                            ("repeat", "Switch window\nAlt-Tab to the previous window.", lambda: self.run(lambda: (WC.alt_tab(), "Switched"))),
                            ("chevrons-right", "Next virtual desktop\nMove to the virtual desktop on the right.", lambda: self.run(lambda: (WC.virtual_desktop("right"), "Next desktop"))),
                            ("chevrons-left", "Previous virtual desktop\nMove to the virtual desktop on the left.", lambda: self.run(lambda: (WC.virtual_desktop("left"), "Previous desktop"))),
                            ("layers", "Display modes\nOpen Windows' Duplicate / Extend / Second-screen menu.", lambda: self.run(lambda: (WC.win_hotkey("project"), "Display modes")))):
            b = IconButton(ic, tip, 19, box=40); b.clicked.connect(fn); head.addWidget(b)
        root.addLayout(head)
        hint = QLabel("Drag a window onto another display to move it  ·  click a window to see its controls  ·  double-click to bring it to the front")
        hint.setProperty("role", "muted"); hint.setFont(theme.font(9.5)); root.addWidget(hint)

        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget(); self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.lanes = QHBoxLayout(self.host); self.lanes.setContentsMargins(0, 0, 0, 0); self.lanes.setSpacing(14)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)
        self.note = QLabel(""); self.note.setProperty("role", "muted"); self.note.setAlignment(Qt.AlignCenter); self.note.setWordWrap(True); self.note.hide()
        root.addWidget(self.note)
        self.inspector = Inspector(); self.inspector.action.connect(self._inspect_action)
        root.addWidget(self.inspector)

        self.dataReady.connect(self._apply)
        self.actionDone.connect(lambda ok, m: (not ok) and self.toast.emit("warn", "Window control", m))
        self._timer = QTimer(self); self._timer.timeout.connect(self.refresh); self._timer.setInterval(2500)

    def showEvent(self, e):
        self.refresh(); self._timer.start(); super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop(); super().hideEvent(e)

    # ---------------------------------------------------------------- data
    def refresh(self):
        if self._busy:
            return
        self._busy = True

        def work():
            try:
                if WC.IS_WIN:
                    mons = [dict(index=m.index, x=m.x, y=m.y, w=m.w, h=m.h, primary=m.primary, hz=m.hz, scale=m.scale) for m in WC.list_monitors()]
                    wins = [dict(hwnd=w.hwnd, title=w.title, process=w.process, monitor=w.monitor, min=w.minimized, max=w.maximized,
                                 active=w.active, rect=w.rect, exe=w.exe) for w in WC.list_windows()]
                else:
                    mons = [dict(index=i, x=s.geometry().x(), y=s.geometry().y(), w=s.geometry().width(), h=s.geometry().height(),
                                 primary=s is QGuiApplication.primaryScreen(), hz=0, scale=int(s.devicePixelRatio() * 100))
                            for i, s in enumerate(sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y())), 1)]
                    wins = []
                self.dataReady.emit(mons, wins)
            except Exception as e:
                self.toast.emit("error", "Window list failed", str(e)[:120])
                self.dataReady.emit(self.mons, self.wins)
        threading.Thread(target=work, daemon=True).start()

    def _apply(self, mons, wins):
        self._busy = False
        sig = (tuple((m["index"], m["w"], m["h"]) for m in mons), tuple((w["hwnd"], w["title"], w["monitor"], w["min"], w["max"], w["active"]) for w in wins))
        self.mons, self.wins = mons, wins
        self.count.setText(f"{len(mons)} display{'s' if len(mons) != 1 else ''}  ·  {len(wins)} window{'s' if len(wins) != 1 else ''}")
        if sig == self._sig:
            return
        self._sig = sig
        while self.lanes.count():
            it = self.lanes.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self.tiles = {}
        self.note.setVisible(not WC.IS_WIN)
        if not WC.IS_WIN:
            self.note.setText(WC.UNSUPPORTED + " This is a layout preview of your screens.")
        for m in mons:
            mine = sorted([w for w in wins if w["monitor"] == m["index"]], key=lambda w: (w["min"], w["title"].lower()))
            lane = DisplayLane(m, mine)
            lane.moveRequested.connect(lambda hwnd, idx: self.run(lambda: WC.move_to_monitor(hwnd, idx)))
            lane.minimizeAll.connect(self._minimize_all)
            for w in mine:
                tile = WindowTile(w)
                tile.selected.connect(self._select); tile.activated.connect(lambda h: self.run(lambda: (WC.focus(h), "Focused")))
                tile.contextRequested.connect(self._context)
                lane.add_tile(tile); self.tiles[w["hwnd"]] = tile
            self.lanes.addWidget(lane, 1)
        if self.sel not in self.tiles:
            self.sel = 0
        self._select(self.sel, refresh_only=True)

    # ------------------------------------------------------------ actions
    def _select(self, hwnd, refresh_only=False):
        self.sel = hwnd
        for h, t in self.tiles.items():
            t.set_selected(h == hwnd)
        w = next((w for w in self.wins if w["hwnd"] == hwnd), None)
        if w:
            self.inspector.show_window(w, len(self.mons))
        else:
            self.inspector.hide()

    def _context(self, hwnd, pos):
        w = next((w for w in self.wins if w["hwnd"] == hwnd), None)
        if not w:
            return
        m = QMenu(self)
        m.addAction("Bring to front", lambda: self._inspect_action("focus", hwnd, None))
        m.addAction("Minimize", lambda: self._inspect_action("minimize", hwnd, None))
        m.addAction("Restore size" if w["max"] else "Maximize", lambda: self._inspect_action("restore" if w["max"] else "maximize", hwnd, None))
        sn = m.addMenu("Snap")
        for z, nm in SnapButton.NAMES.items():
            sn.addAction(nm, lambda zz=z: self._inspect_action("snap", hwnd, zz))
        if len(self.mons) > 1:
            mv = m.addMenu("Move to display")
            for mon in self.mons:
                a = mv.addAction(f"Display {mon['index']}" + (" (main)" if mon.get("primary") else ""), lambda i=mon["index"]: self._inspect_action("move", hwnd, i))
                a.setEnabled(mon["index"] != w["monitor"])
        m.addSeparator()
        m.addAction("Ask to close", lambda: self._inspect_action("close", hwnd, None))
        m.exec_(pos)

    def _inspect_action(self, name, hwnd, arg):
        fns = {"focus": lambda: (WC.focus(hwnd), "Focused"), "minimize": lambda: (WC.minimize(hwnd), "Minimized"),
               "maximize": lambda: (WC.maximize(hwnd), "Maximized"), "restore": lambda: (WC.restore(hwnd), "Restored"),
               "snap": lambda: WC.snap(hwnd, arg), "move": lambda: WC.move_to_monitor(hwnd, arg), "close": lambda: (WC.close_window(hwnd), "Close requested")}
        self.run(fns[name])

    def _minimize_all(self, index):
        def work():
            n = 0
            for w in WC.list_windows(include_minimized=False):
                if w.monitor == index:
                    WC.minimize(w.hwnd); n += 1
            return True, f"Minimized {n} window{'s' if n != 1 else ''}"
        self.run(work)

    def run(self, fn):
        """Run a window action off the UI thread; surface failures; refresh."""
        def work():
            try:
                res = fn()
                ok, msg = (res if isinstance(res, tuple) else (bool(res), ""))
                self.actionDone.emit(bool(ok), str(msg))
            except Exception as e:
                self.actionDone.emit(False, str(e)[:140])
            QTimer.singleShot(0, lambda: QTimer.singleShot(450, self.refresh))
        threading.Thread(target=work, daemon=True).start()
