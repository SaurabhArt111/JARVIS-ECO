# -*- coding: utf-8 -*-
"""Island modules: a deck of small, useful pages inside the Dynamic Island, and live activities.

Deck (hover the island, or right-click > Modules; drag files onto it for the Shelf):
    Music      now playing with controls                     Today     reminders, tasks and timers of today
    Focus      a Pomodoro timer (25 / 5 / 15 minutes)         To-do     open tasks, tick them off, add one
    Shelf      park files, drag them out anywhere             Clipboard what you copied recently (kept in memory only)
    Water      glasses today against your goal               System    CPU, memory, GPU, network
Header: the module's name, the date and time, chat and close; arrows / mouse wheel / dots move between pages.
Which modules appear (and in what order) is the IslandModules setting (Settings > Island).

Live activities (small pills that come and go by themselves, when the island is idle):
    charger connected / on battery / battery low · headphones or speakers connected · copied (text, link, image, files) ·
    screenshot saved · a focus session finished · Wi-Fi / Bluetooth switched by Jarvis
"""
import datetime as dt
import os
import time
from pathlib import Path

from PyQt5.QtCore import QFileInfo, QMimeData, QObject, QPointF, QRectF, QSize, Qt, QTimer, QUrl, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QColor, QDrag, QPainter, QPen
from PyQt5.QtWidgets import (QApplication, QFileIconProvider, QHBoxLayout, QLabel, QLineEdit, QPushButton, QStackedWidget, QVBoxLayout,
                             QWidget)

from Backend.core import Config
from Backend.core.Config import log
from Backend.productivity import Focus as F
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import IconButton, clear_layout

BODY_W, BODY_H = 500, 232
ALL = [("music", "Music", "music"), ("today", "Today", "calendar"), ("focus", "Focus", "clock"), ("todo", "To-do", "check-square"),
       ("shelf", "Shelf", "folder"), ("clipboard", "Clipboard", "clipboard"), ("water", "Water", "droplet"), ("system", "System", "cpu"),
       ("downloads", "Downloads", "download"), ("stopwatch", "Stopwatch", "watch")]
TITLES = {"music": ("Now", "Playing"), "today": ("Today", ""), "focus": ("Focus", "Timer"), "todo": ("To-do", "List"), "shelf": ("File", "Shelf"),
          "clipboard": ("Clipboard", "History"), "water": ("Water", "Reminder"), "system": ("System", "Monitor"),
          "downloads": ("Downloads", "Live"), "stopwatch": ("Stop", "watch")}
DEFAULT_MODULES = "music,today,focus,downloads,stopwatch,todo,shelf,clipboard,water,system"
NEW_IN_58 = ("downloads", "stopwatch")        # added once to an existing module list, then left to the user
CLIPS = []                                  # recent copies (text), newest first - memory only, never written to disk
GREEN, AMBER, RED = "#30D158", "#F5A524", "#F0524A"


def enabled_modules() -> list:
    want = [m.strip() for m in Config.get("IslandModules", DEFAULT_MODULES).split(",") if m.strip()]
    if Config.get("IslandModulesV58", "") != "1":           # v5.8: offer the new Windows modules once
        for k in NEW_IN_58:
            if k not in want:
                want.insert(min(3, len(want)), k)
        try:
            Config.save({"IslandModules": ",".join(want), "IslandModulesV58": "1"})
        except Exception:
            pass
    known = {k for k, _, _ in ALL}
    return [m for m in want if m in known] or ["today"]


def _human(n):
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def _btn(text, pal, primary=False, icon=None, h=30):
    b = QPushButton(text)
    b.setCursor(Qt.PointingHandCursor); b.setFixedHeight(h)
    if icon:
        b.setIcon(icons.icon(icon, "#FFFFFF" if primary else pal["text"], 15))
    bg = pal["accent"] if primary else theme.col("text", 26, pal).name(QColor.HexArgb)
    hov = theme.mix(QColor(pal["accent"]), QColor("#FFFFFF"), 0.15).name() if primary else theme.col("text", 46, pal).name(QColor.HexArgb)
    b.setStyleSheet(f"QPushButton{{background:{bg}; color:{'#FFFFFF' if primary else pal['text']}; border:none; border-radius:{h // 2}px; padding:0 14px;"
                    f" font-weight:600;}} QPushButton:hover{{background:{hov};}} QPushButton:disabled{{color:{pal['muted']};}}")
    return b


def _label(text, pal, size=10, bold=False, color="text", wrap=False):
    l = QLabel(text); l.setFont(theme.font(size, bold)); l.setWordWrap(wrap)
    l.setStyleSheet(f"color:{pal.get(color, color)}; background:transparent;")
    return l


class Module(QWidget):
    key = ""

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(parent)
        self.pal, self.engine = pal, engine
        self.setFixedSize(BODY_W, BODY_H)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def refresh(self):
        pass

    def tile(self, p, r, radius=16, alpha=18):
        p.setPen(Qt.NoPen); p.setBrush(theme.col("text", alpha, self.pal)); p.drawRoundedRect(r, radius, radius)


# ================================================================================================= Today
class TodayModule(Module):
    key = "today"

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        self.rows = []
        self.refresh()

    def refresh(self):
        self.rows = []
        try:
            from Backend.productivity import Agenda
            sched = getattr(self.engine, "scheduler", None)
            if sched is not None:
                now = dt.datetime.now()
                self.rows = [e for e in Agenda.day(sched, dt.date.today(), include_done=False) if e["all_day"] or e["when"] >= now - dt.timedelta(minutes=30)]
        except Exception:
            log.debug("today module failed", exc_info=True)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        pal, now = self.pal, dt.datetime.now()
        left = QRectF(4, 6, 150, BODY_H - 12)
        self.tile(p, left)
        p.setPen(QColor(RED)); p.setFont(theme.font(11, True)); p.drawText(left.adjusted(16, 14, 0, 0), Qt.AlignLeft | Qt.AlignTop, now.strftime("%A").upper())
        p.setPen(QColor(pal["text"])); p.setFont(theme.font(44, True)); p.drawText(left.adjusted(14, 34, 0, 0), Qt.AlignLeft | Qt.AlignTop, str(now.day))
        p.setPen(QColor(pal["muted"])); p.setFont(theme.font(10)); p.drawText(left.adjusted(16, 108, 0, 0), Qt.AlignLeft | Qt.AlignTop, now.strftime("%B %Y"))
        n = len(self.rows)
        p.setFont(theme.font(9.5, True)); p.setPen(QColor(pal["accent"]))
        p.drawText(left.adjusted(16, 0, -10, -16), Qt.AlignLeft | Qt.AlignBottom, f"{n} coming up" if n else "All clear")
        x0, y = 170, 10
        if not self.rows:
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(11))
            p.drawText(QRectF(x0, 0, BODY_W - x0 - 6, BODY_H), Qt.AlignCenter | Qt.TextWordWrap, "Nothing else today.\nSay “remind me …” or add a task.")
            return
        for e in self.rows[:5]:
            r = QRectF(x0, y, BODY_W - x0 - 6, 38)
            self.tile(p, r, 12, 14)
            color = {"reminder": pal["accent"], "task": GREEN, "timer": AMBER}.get(e["kind"], pal["accent"])
            p.setBrush(QColor(color)); p.drawRoundedRect(QRectF(r.x() + 10, r.y() + 10, 4, 18), 2, 2)
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(9.5, True, mono=True))
            p.drawText(QRectF(r.x() + 22, r.y(), 64, r.height()), Qt.AlignVCenter, "all day" if e["all_day"] else e["when"].strftime("%H:%M"))
            p.setPen(QColor(pal["text"])); p.setFont(theme.font(10.5))
            p.drawText(QRectF(r.x() + 88, r.y(), r.width() - 96, r.height()), Qt.AlignVCenter,
                       p.fontMetrics().elidedText(e["title"], Qt.ElideRight, int(r.width() - 96)))
            y += 44
        if len(self.rows) > 5:
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(9))
            p.drawText(QRectF(x0, y - 4, BODY_W - x0, 14), Qt.AlignRight, f"+{len(self.rows) - 5} more")


# ================================================================================================= Focus
class _Ring(QWidget):
    def __init__(self, pal, parent=None):
        super().__init__(parent)
        self.pal, self.frac, self.running, self.color = pal, 1.0, False, RED
        self.setFixedSize(132, 132)
        self.setAttribute(Qt.WA_TranslucentBackground)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(10, 10, 112, 112)
        p.setPen(QPen(theme.col("text", 30, self.pal), 9, Qt.SolidLine, Qt.RoundCap)); p.drawArc(r, 0, 360 * 16)
        p.setPen(QPen(QColor(self.color), 9, Qt.SolidLine, Qt.RoundCap)); p.drawArc(r, 90 * 16, int(-360 * 16 * max(0.0, min(1.0, self.frac))))
        p.drawPixmap(46, 46, icons.pixmap("pause" if self.running else "clock", self.color, 40, 2.2))


class FocusModule(Module):
    key = "focus"

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        h = QHBoxLayout(self); h.setContentsMargins(14, 8, 10, 8); h.setSpacing(22)
        self.ring = _Ring(pal); h.addWidget(self.ring, 0, Qt.AlignVCenter)
        self.ring.mousePressEvent = lambda e: self._toggle()
        self.ring.setCursor(Qt.PointingHandCursor)
        col = QVBoxLayout(); col.setSpacing(4); col.addStretch(1)
        top = QHBoxLayout()
        self.time = _label("25:00", pal, 34, True); top.addWidget(self.time)
        rs = IconButton("rotate-ccw", "Reset\nBack to the start of this session.", 16, color=pal["muted"], box=30); rs.clicked.connect(lambda: (F.reset(), self.refresh()))
        top.addWidget(rs, 0, Qt.AlignVCenter); top.addStretch(1)
        col.addLayout(top)
        self.sub = _label("Focus time", pal, 10, False, "muted"); col.addWidget(self.sub)
        self.today = _label("", pal, 9, False, "muted"); col.addWidget(self.today)
        col.addSpacing(10)
        row = QHBoxLayout(); row.setSpacing(8)
        self.kind_btns = {}
        for k, (label, secs) in F.KINDS.items():
            b = _btn(f"{label.split()[0]}", pal, False, None, 30)
            b.setToolTip(f"{label}\n{secs // 60} minutes.")
            b.clicked.connect(lambda _=False, kk=k: (F.start(kk), self.refresh()))
            row.addWidget(b); self.kind_btns[k] = b
        self.play = _btn("", pal, True, "play", 30); self.play.setFixedWidth(52); self.play.clicked.connect(self._toggle)
        row.insertWidget(1, self.play)
        row.addStretch(1)
        col.addLayout(row); col.addStretch(1)
        h.addLayout(col, 1)
        self._t = QTimer(self); self._t.timeout.connect(self.refresh); self._t.start(500)
        self.refresh()

    def _toggle(self):
        f = F.focus()
        if f["running"]:
            F.pause()
        elif f["left"] > 0 and f["left"] < F.KINDS[f["kind"]][1]:
            F.resume()
        else:
            F.start(f["kind"])
        self.refresh()

    def refresh(self):
        f = F.focus()
        left = F.remaining()
        total = F.KINDS[f["kind"]][1]
        self.time.setText(f"{int(left) // 60:02d}:{int(left) % 60:02d}")
        self.sub.setText(F.KINDS[f["kind"]][0] + (" · running" if f["running"] else " · paused" if 0 < left < total else ""))
        self.today.setText(f"{f.get('done', 0)} focus session{'s' if f.get('done', 0) != 1 else ''} today")
        self.ring.frac, self.ring.running = (left / total if total else 0), f["running"]
        self.ring.color = RED if f["kind"] == "focus" else GREEN
        self.play.setIcon(icons.icon("pause" if f["running"] else "play", "#FFFFFF", 15))
        self.play.setToolTip("Pause" if f["running"] else "Start")
        self.ring.update()


# ================================================================================================= To-do
class TodoModule(Module):
    key = "todo"
    scrolls = True
    opened = pyqtSignal()

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        h = QHBoxLayout(self); h.setContentsMargins(14, 8, 8, 8); h.setSpacing(16)
        left = QVBoxLayout(); left.setSpacing(2)
        self.big = _label("0/0", pal, 30, True); left.addWidget(self.big)
        self.cap = _label("Tasks done today", pal, 9.5, False, "muted"); left.addWidget(self.cap)
        left.addStretch(1)
        self.add_edit = QLineEdit(); self.add_edit.setPlaceholderText("Add a task…"); self.add_edit.setFixedWidth(150)
        self.add_edit.setToolTip("Type a task and press Enter")
        self.add_edit.setStyleSheet(f"QLineEdit{{background:{theme.col('text', 22, pal).name(QColor.HexArgb)}; color:{pal['text']}; border:none;"
                                    f" border-radius:14px; padding:6px 12px;}}")
        self.add_edit.returnPressed.connect(self._add)
        left.addWidget(self.add_edit)
        op = _btn("Open tasks", pal, False, "external-link", 28); op.clicked.connect(self.opened.emit); left.addSpacing(6); left.addWidget(op, 0, Qt.AlignLeft)
        h.addLayout(left)
        sa, self.list = _vscroll(pal); self.list.setSpacing(6)
        h.addWidget(sa, 1)
        self.refresh()

    def _add(self):
        t = self.add_edit.text().strip()
        if t:
            from Backend.productivity import Tasks
            Tasks.add(t)
            self.add_edit.clear()
            self.refresh()

    def _done(self, tid):
        from Backend.productivity import Tasks
        Tasks.set_done(tid, True)
        QTimer.singleShot(250, self.refresh)

    def refresh(self):
        from Backend.productivity import Tasks
        clear_layout(self.list)
        today = dt.date.today().isoformat()
        tasks = Tasks.all_tasks()
        done_today = [t for t in tasks if t.get("status") == "done" and str(t.get("done_at", "")).startswith(today)]
        open_ = Tasks.open_tasks()
        due_today = [t for t in open_ if (t.get("due") or "")[:10] <= today and t.get("due")]
        self.big.setText(f"{len(done_today)}/{len(done_today) + len(due_today)}" if due_today or done_today else str(len(open_)))
        self.cap.setText("Tasks done today" if due_today or done_today else ("open tasks" if open_ else "Nothing to do"))
        for t in open_[:60]:
            b = QPushButton("  " + t["title"]); b.setCursor(Qt.PointingHandCursor); b.setFixedHeight(36)
            b.setIcon(icons.icon("circle", self.pal["muted"], 16))
            b.setToolTip("Mark as done")
            b.setStyleSheet(f"QPushButton{{background:{theme.col('text', 16, self.pal).name(QColor.HexArgb)}; color:{self.pal['text']}; border:none;"
                            f" border-radius:12px; padding:0 12px; text-align:left;}} QPushButton:hover{{background:{QColor(GREEN).darker(160).name()};}}")
            b.clicked.connect(lambda _=False, tid=t["id"], btn=b: (btn.setIcon(icons.icon("check-circle", GREEN, 16)), self._done(tid)))
            self.list.addWidget(b)
        if not open_:
            self.list.addWidget(_label("All done - nice work.", self.pal, 10.5, False, "muted"))
        self.list.addStretch(1)


# ================================================================================================= Shelf
class _FileTile(QWidget):
    removed = pyqtSignal(str)

    def __init__(self, item, pal, parent=None):
        super().__init__(parent)
        self.item, self.pal = item, pal
        self.setFixedSize(96, 112)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(f"{item['path']}\nClick to open · drag to copy it anywhere")
        self._press = None
        self.icon = QFileIconProvider().icon(QFileInfo(item["path"])).pixmap(48, 48)
        x = IconButton("x", "Take off the shelf\nThe file itself is not touched.", 11, color=pal["muted"], box=20, parent=self)
        x.move(74, 0); x.clicked.connect(lambda: self.removed.emit(item["path"]))

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        if self.underMouse():
            p.setPen(Qt.NoPen); p.setBrush(theme.col("text", 18, self.pal)); p.drawRoundedRect(QRectF(self.rect()), 12, 12)
        p.drawPixmap(24, 10, self.icon)
        p.setPen(QColor(self.pal["text"])); p.setFont(theme.font(9, True))
        p.drawText(QRectF(4, 62, 88, 18), Qt.AlignHCenter, p.fontMetrics().elidedText(self.item["name"], Qt.ElideMiddle, 86))
        p.setPen(QColor(self.pal["muted"])); p.setFont(theme.font(8))
        p.drawText(QRectF(4, 80, 88, 16), Qt.AlignHCenter, "Folder" if self.item["folder"] else _human(self.item["size"]))

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()

    def mousePressEvent(self, e):
        self._press = e.pos()

    def mouseMoveEvent(self, e):
        if self._press is not None and (e.pos() - self._press).manhattanLength() > 8:
            md = QMimeData(); md.setUrls([QUrl.fromLocalFile(self.item["path"])])
            d = QDrag(self); d.setMimeData(md); d.setPixmap(self.icon)
            self._press = None
            d.exec_(Qt.CopyAction)

    def mouseReleaseEvent(self, e):
        if self._press is not None:
            self._press = None
            try:
                os.startfile(self.item["path"])                    # noqa: S606 (Windows)
            except Exception:
                log.info("could not open %s", self.item["path"])


class ShelfModule(Module):
    key = "shelf"

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        self.setAcceptDrops(True)
        self._over = False
        self.count = _label("", pal, 9.5, False, "muted"); self.count.setParent(self); self.count.setGeometry(14, 4, 300, 22)
        self.clear_btn = _btn("Clear", pal, False, None, 24); self.clear_btn.setParent(self); self.clear_btn.setToolTip("Empty the shelf (the files stay where they are)")
        self.clear_btn.clicked.connect(lambda: (F.shelf_clear(), self.refresh()))
        self.clear_btn.adjustSize(); self.clear_btn.move(BODY_W - self.clear_btn.width() - 10, 3)
        v = QVBoxLayout(self); v.setContentsMargins(16, 44, 16, 12)
        self.row = QHBoxLayout(); self.row.setSpacing(4)
        v.addLayout(self.row, 1)
        self.refresh()

    def add(self, paths):
        F.shelf_add(paths)
        self.refresh()

    def refresh(self):
        clear_layout(self.row)
        items = F.shelf()
        self.count.setText(f"{len(items)} item{'s' if len(items) != 1 else ''} · {_human(sum(i['size'] for i in items))}" if items else "")
        self.clear_btn.setVisible(bool(items))
        for it in items[-5:][::-1]:
            t = _FileTile(it, self.pal); t.removed.connect(lambda p: (F.shelf_remove(p), self.refresh()))
            self.row.addWidget(t)
        self.row.addStretch(1)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        empty = not F.shelf()
        r = QRectF(8, 34 if not empty else 8, BODY_W - 16, BODY_H - (42 if not empty else 16))
        pen = QPen(QColor(self.pal["accent"]) if self._over else theme.col("text", 60, self.pal), 1.4, Qt.DashLine)
        p.setPen(pen); p.setBrush(theme.col("accent", 30, self.pal) if self._over else Qt.NoBrush); p.drawRoundedRect(r, 16, 16)
        if empty or self._over:
            p.setPen(QColor(self.pal["text"])); p.setFont(theme.font(11, True))
            p.drawText(r.adjusted(0, 0, 0, -16), Qt.AlignCenter, "Release to park it" if self._over else "Drop files here")
            p.setPen(QColor(self.pal["muted"])); p.setFont(theme.font(9))
            p.drawText(r.adjusted(0, 26, 0, 0), Qt.AlignCenter, "Drag them out to use anywhere · click to open")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            self._over = True; self.update(); e.acceptProposedAction()

    def dragLeaveEvent(self, e):
        self._over = False; self.update()

    def dropEvent(self, e):
        self._over = False
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add(paths); e.acceptProposedAction()
        self.update()


def _vscroll(pal):
    """v5.9.2: a transparent vertical scroll area for module lists (clipboard, tasks) - scroll with the wheel / touchpad instead of a cut-off list."""
    from PyQt5.QtWidgets import QFrame, QScrollArea
    sa = QScrollArea(); sa.setWidgetResizable(True); sa.setFrameShape(QFrame.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    inner = QWidget(); inner.setAttribute(Qt.WA_TranslucentBackground); inner.setObjectName("modscroll")
    lay = QVBoxLayout(inner); lay.setContentsMargins(0, 0, 4, 0); lay.setSpacing(5)
    sa.setWidget(inner)
    thumb = theme.col("text", 60, pal).name(QColor.HexArgb)
    sa.setStyleSheet("QScrollArea{background:transparent;} QWidget#modscroll{background:transparent;}"
                     f"QScrollBar:vertical{{background:transparent; width:5px; margin:2px 0;}} QScrollBar::handle:vertical{{background:{thumb}; border-radius:2px; min-height:24px;}}"
                     "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical{height:0;} QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical{background:none;}")
    sa.viewport().setAutoFillBackground(False)
    return sa, lay


# ================================================================================================= Clipboard
class ClipboardModule(Module):
    key = "clipboard"
    scrolls = True

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        v = QVBoxLayout(self); v.setContentsMargins(12, 4, 12, 8); v.setSpacing(5)
        top = QHBoxLayout()
        top.addWidget(_label("Click to copy again · kept in memory only, never saved", pal, 9, False, "muted")); top.addStretch(1)
        cl = _btn("Clear", pal, False, None, 24); cl.clicked.connect(lambda: (CLIPS.clear(), self.refresh())); top.addWidget(cl)
        v.addLayout(top)
        sa, self.list = _vscroll(pal); v.addWidget(sa, 1)
        self.refresh()

    def refresh(self):
        clear_layout(self.list)
        if not CLIPS:
            self.list.addWidget(_label("Nothing copied yet. Copy some text and it shows up here.", self.pal, 10.5, False, "muted", wrap=True))
        for text in CLIPS[:40]:
            one = " ".join(text.split())
            b = QPushButton(one[:200]); b.setCursor(Qt.PointingHandCursor); b.setFixedHeight(32); b.setToolTip(text[:600])
            b.setStyleSheet(f"QPushButton{{background:{theme.col('text', 16, self.pal).name(QColor.HexArgb)}; color:{self.pal['text']}; border:none;"
                            f" border-radius:10px; padding:0 12px; text-align:left;}} QPushButton:hover{{background:{theme.col('accent', 70, self.pal).name(QColor.HexArgb)};}}")
            b.clicked.connect(lambda _=False, t=text: copy_text(t))
            self.list.addWidget(b)
        self.list.addStretch(1)


_SELF_COPY = {"text": None, "ts": 0.0}


def copy_text(text):
    """Copy a clip back - Jarvis putting it there is not announced as a new copy."""
    _SELF_COPY.update(text=text, ts=time.time())
    QApplication.clipboard().setText(text)


# ================================================================================================= Water
class WaterModule(Module):
    key = "water"

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        self.d = F.water_today()
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 8, 12, 10); lay.addStretch(1)
        row = QHBoxLayout(); row.setSpacing(8)
        for ml in (250, 500):
            b = _btn(f"+ {ml} ml", pal, ml == 250, "droplet" if ml == 250 else None, 30); b.clicked.connect(lambda _=False, m=ml: self._drink(m))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)

    def _drink(self, ml):
        self.d = F.drink(ml)
        self.update()

    def refresh(self):
        self.d = F.water_today(); self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        pal, d = self.pal, self.d
        blue = "#40A9FF"
        p.setPen(QColor(pal["text"])); p.setFont(theme.font(30, True))
        p.drawText(QRectF(14, 10, 160, 44), Qt.AlignLeft | Qt.AlignVCenter, (f"{d['ml'] / 1000:.2f}".rstrip("0").rstrip(".") + " L") if d["ml"] else "0 L")
        p.setPen(QColor(pal["muted"])); p.setFont(theme.font(10))
        p.drawText(QRectF(14, 54, 200, 18), Qt.AlignLeft, f"of {d['goal'] / 1000:g} L today")
        frac = min(1.0, d["ml"] / max(1, d["goal"]))
        p.setPen(QColor(GREEN if frac >= 1 else blue)); p.setFont(theme.font(9.5, True))
        p.drawText(QRectF(14, 74, 200, 18), Qt.AlignLeft, "Goal reached" if frac >= 1 else f"{int(frac * 100)}% - {(d['goal'] - d['ml'])} ml to go")
        tr = QRectF(14, 98, 180, 6)
        p.setPen(Qt.NoPen); p.setBrush(theme.col("text", 30, pal)); p.drawRoundedRect(tr, 3, 3)
        p.setBrush(QColor(GREEN if frac >= 1 else blue)); p.drawRoundedRect(QRectF(tr.x(), tr.y(), max(6, tr.width() * frac), tr.height()), 3, 3)
        # bars by hour, 8:00 - 22:00
        chart = QRectF(230, 14, BODY_W - 246, 150)
        hours = list(range(8, 23))
        top = max([d["hours"].get(h, 0) for h in hours] + [500])
        bw = chart.width() / len(hours)
        for i, h in enumerate(hours):
            v = d["hours"].get(h, 0)
            bh = max(3, (chart.height() - 18) * v / top)
            x = chart.x() + i * bw + bw * 0.2
            p.setBrush(QColor(blue) if v else theme.col("text", 26, pal))
            p.drawRoundedRect(QRectF(x, chart.bottom() - 18 - bh, bw * 0.6, bh), 2.5, 2.5)
            if h % 3 == 0:
                p.setPen(QColor(pal["muted"])); p.setFont(theme.font(8)); p.drawText(QRectF(x - 6, chart.bottom() - 14, bw + 12, 14), Qt.AlignHCenter, f"{h:02d}")
                p.setPen(Qt.NoPen)



# ================================================================================================= Downloads (live)
PARTIAL = (".crdownload", ".part", ".partial", ".download", ".opdownload", ".!ut", ".aria2")


def downloads_dirs() -> list:
    dirs = []
    custom = Config.get("DownloadsFolder", "").strip()
    if custom:
        dirs.append(Path(custom))
    home = Path.home()
    dirs += [home / "Downloads", home / "Downloads" / "JARVIS"]
    return [d for d in dirs if d.is_dir()]


class DownloadsModule(Module):
    """Files arriving in Downloads, live: name, size so far, speed, and the ones that just finished (click to open). Scroll for more (v5.9.2)."""
    key = "downloads"
    scrolls = True
    ROW = 52

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        self.seen = {}            # path -> (size, time, speed)
        self.active, self.done = [], []
        self.hits = []
        self.off = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.t = QTimer(self); self.t.timeout.connect(self.refresh); self.t.setInterval(1000)

    def showEvent(self, e):
        self.refresh(); self.t.start(); super().showEvent(e)

    def hideEvent(self, e):
        self.t.stop(); super().hideEvent(e)

    def refresh(self):
        now = time.time()
        active, done = [], []
        try:
            for d in downloads_dirs():
                with os.scandir(d) as it:
                    for f in it:
                        if not f.is_file():
                            continue
                        name = f.name.lower()
                        try:
                            st = f.stat()
                        except OSError:
                            continue
                        if name.endswith(PARTIAL):
                            size = st.st_size
                            prev = self.seen.get(f.path)
                            speed = 0.0
                            if prev and now > prev[1]:
                                inst = max(0.0, (size - prev[0]) / (now - prev[1]))
                                speed = inst if not prev[2] else prev[2] * 0.6 + inst * 0.4
                            self.seen[f.path] = (size, now, speed)
                            stalled = now - st.st_mtime > 30
                            shown = f.name
                            for suf in PARTIAL:
                                if shown.lower().endswith(suf):
                                    shown = shown[: -len(suf)]
                            if shown.lower().startswith("unconfirmed ") or not shown.strip():
                                shown = "Download"
                            active.append({"name": shown, "size": size, "speed": speed, "stalled": stalled, "path": f.path})
                        elif now - st.st_mtime < 600 and not name.startswith(("~", ".")) and not name.endswith(".tmp"):
                            done.append({"name": f.name, "size": st.st_size, "at": st.st_mtime, "path": f.path})
        except Exception:
            log.debug("downloads scan failed", exc_info=True)
        live = {a["path"] for a in active}
        self.seen = {k: v for k, v in self.seen.items() if k in live}
        self.active = sorted(active, key=lambda a: -a["speed"])[:10]
        self.done = sorted(done, key=lambda x: -x["at"])[: max(0, 24 - len(self.active))]
        self.off = min(self.off, self._max_off())
        self.update()

    def _max_off(self):
        n = len(self.active) + len(self.done)
        return max(0.0, 24 + n * self.ROW - self.height() + 6)

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy == 0 or self._max_off() <= 0:
            e.ignore(); return
        self.off = max(0.0, min(self._max_off(), self.off - dy / 2.0))
        self.update(); e.accept()

    def mousePressEvent(self, e):
        for r, path in self.hits:
            if r.contains(e.pos()):
                try:
                    if path.lower().endswith(PARTIAL) or e.button() == Qt.RightButton:
                        import subprocess
                        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
                    else:
                        os.startfile(path)        # noqa - Windows
                except Exception:
                    log.debug("could not open download", exc_info=True)
                return
        try:
            d = downloads_dirs()
            if d:
                os.startfile(str(d[0]))
        except Exception:
            pass

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        pal = self.pal
        self.hits = []
        n = len(self.active)
        p.setPen(QColor(pal["muted"])); p.setFont(theme.font(9.5, True))
        p.drawText(QRectF(10, 2, BODY_W - 20, 18), Qt.AlignRight | Qt.AlignVCenter, f"{n} arriving" if n else "Nothing downloading")
        y = 24
        rows = [("a", a) for a in self.active] + [("d", d) for d in self.done]
        if not rows:
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(11))
            p.drawText(QRectF(0, 0, BODY_W, BODY_H), Qt.AlignCenter | Qt.TextWordWrap, "Downloads show up here while they arrive.\nClick to open the Downloads folder.")
            return
        p.setClipRect(QRectF(0, 22, self.width(), self.height() - 22))
        y -= self.off
        for kind, it in rows:
            if y > self.height():
                break
            if y + 46 < 22:
                y += self.ROW
                continue
            r = QRectF(6, y, BODY_W - 12, 46)
            self.tile(p, r, 12, 14)
            self.hits.append((r, it["path"]))
            ext = Path(it["name"]).suffix.lower()
            col = {".zip": "#F5A524", ".rar": "#F5A524", ".7z": "#F5A524", ".exe": "#FF6B6B", ".msi": "#FF6B6B", ".pdf": "#FF453A", ".mp4": "#BF5AF2",
                   ".mkv": "#BF5AF2", ".mov": "#BF5AF2", ".mp3": "#FF375F", ".jpg": "#30D158", ".png": "#30D158", ".apk": "#30D158"}.get(ext, pal["accent"])
            ic = QRectF(r.x() + 10, r.y() + 9, 28, 28)
            p.setPen(Qt.NoPen); p.setBrush(QColor(col).darker(160)); p.drawRoundedRect(ic, 8, 8)
            p.setPen(QColor(col)); p.setFont(theme.font(7.5, True))
            p.drawText(ic, Qt.AlignCenter, (ext[1:4] or "file").upper())
            p.setPen(QColor(pal["text"])); p.setFont(theme.font(10, True))
            tx = r.x() + 48
            p.drawText(QRectF(tx, r.y() + 5, r.width() - 60, 18), Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(it["name"], Qt.ElideMiddle, int(r.width() - 60)))
            p.setFont(theme.font(8.5)); p.setPen(QColor(pal["muted"]))
            if kind == "a":
                sp = it["speed"]
                line = f"{_human(it['size'])}  ·  " + ("stalled" if it["stalled"] or sp < 1 else f"{_human(sp)}/s")
                p.drawText(QRectF(tx, r.y() + 23, r.width() - 60, 14), Qt.AlignLeft | Qt.AlignVCenter, line)
                bar = QRectF(tx, r.y() + 38, r.width() - 60, 3)
                p.setPen(Qt.NoPen); p.setBrush(theme.col("text", 28, pal)); p.drawRoundedRect(bar, 1.5, 1.5)
                # size of the total is unknown to the file system: an indeterminate shimmer shows it is moving
                phase = (time.time() * 0.6) % 1.0
                w = bar.width() * 0.28
                x = bar.x() + (bar.width() + w) * phase - w
                seg = QRectF(max(bar.x(), x), bar.y(), min(bar.right(), x + w) - max(bar.x(), x), bar.height())
                if seg.width() > 0 and not it["stalled"]:
                    p.setBrush(QColor(col)); p.drawRoundedRect(seg, 1.5, 1.5)
            else:
                ago = int(time.time() - it["at"])
                p.setPen(QColor(GREEN)); p.drawText(QRectF(tx, r.y() + 23, r.width() - 60, 16), Qt.AlignLeft | Qt.AlignVCenter,
                                                    f"Done  ·  {_human(it['size'])}  ·  " + ("just now" if ago < 60 else f"{ago // 60} min ago"))
            y += self.ROW
        if self._max_off() > 0:                           # a slim scroll thumb
            track = self.height() - 30
            th = max(18, track * self.height() / (self.height() + self._max_off()))
            ty = 26 + (track - th) * (self.off / self._max_off())
            p.setClipping(False); p.setPen(Qt.NoPen); p.setBrush(theme.col("text", 60, pal)); p.drawRoundedRect(QRectF(self.width() - 5, ty, 3, th), 1.5, 1.5)
        if self.active:
            QTimer.singleShot(50, self.update)


# ================================================================================================= Stopwatch
_SW = {"start": 0.0, "acc": 0.0, "running": False, "laps": []}       # survives the deck being rebuilt


class StopwatchModule(Module):
    key = "stopwatch"

    def __init__(self, pal, engine=None, parent=None):
        super().__init__(pal, engine, parent)
        lay = QVBoxLayout(self); lay.setContentsMargins(14, 8, 12, 10); lay.addStretch(1)
        row = QHBoxLayout(); row.setSpacing(8)
        self.go_btn = _btn("Start", pal, True, "play", 30); self.go_btn.clicked.connect(self.toggle)
        self.lap_btn = _btn("Lap", pal, False, None, 30); self.lap_btn.clicked.connect(self.lap)
        self.reset_btn = _btn("Reset", pal, False, "rotate-ccw", 30); self.reset_btn.clicked.connect(self.reset)
        row.addWidget(self.go_btn); row.addWidget(self.lap_btn); row.addWidget(self.reset_btn); row.addStretch(1)
        lay.addLayout(row)
        self.t = QTimer(self); self.t.timeout.connect(self.update); self.t.setInterval(47)
        self._sync()

    @staticmethod
    def elapsed():
        return _SW["acc"] + ((time.time() - _SW["start"]) if _SW["running"] else 0.0)

    def _sync(self):
        run = _SW["running"]
        self.go_btn.setText("Pause" if run else ("Resume" if _SW["acc"] else "Start"))
        self.go_btn.setIcon(icons.icon("pause" if run else "play", "#FFFFFF", 15))
        self.lap_btn.setEnabled(run)
        self.reset_btn.setEnabled(bool(_SW["acc"] or run))
        (self.t.start() if run and self.isVisible() else self.t.stop())
        self.update()

    def showEvent(self, e):
        self._sync(); super().showEvent(e)

    def hideEvent(self, e):
        self.t.stop(); super().hideEvent(e)

    def toggle(self):
        if _SW["running"]:
            _SW["acc"] += time.time() - _SW["start"]; _SW["running"] = False
        else:
            _SW["start"] = time.time(); _SW["running"] = True
        self._sync()

    def lap(self):
        if _SW["running"]:
            _SW["laps"].insert(0, self.elapsed()); del _SW["laps"][20:]
            self.update()

    def reset(self):
        _SW.update(start=0.0, acc=0.0, running=False, laps=[])
        self._sync()

    @staticmethod
    def fmt(t, cs=True):
        m, s = divmod(t, 60)
        h, m = divmod(int(m), 60)
        base = (f"{h}:{m:02d}:{int(s):02d}" if h else f"{m:02d}:{int(s):02d}")
        return base + (f".{int((t - int(t)) * 100):02d}" if cs else "")

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        pal = self.pal
        t = self.elapsed()
        p.setPen(QColor(pal["text"])); p.setFont(theme.font(40, True, mono=True))
        p.drawText(QRectF(14, 8, 300, 70), Qt.AlignLeft | Qt.AlignVCenter, self.fmt(t))
        p.setPen(QColor(AMBER if _SW["running"] else pal["muted"])); p.setFont(theme.font(9.5, True))
        p.drawText(QRectF(16, 80, 260, 18), Qt.AlignLeft, "Running" if _SW["running"] else ("Paused" if t else "Ready"))
        laps = _SW["laps"]
        x0 = 320
        self.tile(p, QRectF(x0, 8, BODY_W - x0 - 6, BODY_H - 16), 14, 14)
        p.setFont(theme.font(9, True)); p.setPen(QColor(pal["muted"]))
        p.drawText(QRectF(x0 + 12, 14, 140, 18), Qt.AlignLeft, "LAPS")
        if not laps:
            p.setFont(theme.font(9.5)); p.drawText(QRectF(x0, 40, BODY_W - x0 - 6, 120), Qt.AlignCenter | Qt.TextWordWrap, "Press Lap\nwhile it runs")
            return
        diffs = [laps[i] - (laps[i + 1] if i + 1 < len(laps) else 0) for i in range(len(laps))]
        best, worst = (min(diffs), max(diffs)) if len(diffs) > 1 else (None, None)
        y = 38
        for i, (total, d) in enumerate(zip(laps[:7], diffs[:7])):
            n = len(laps) - i
            c = GREEN if d == best else RED if d == worst else pal["text"]
            p.setPen(QColor(pal["muted"])); p.setFont(theme.font(9))
            p.drawText(QRectF(x0 + 12, y, 50, 22), Qt.AlignLeft | Qt.AlignVCenter, f"Lap {n}")
            p.setPen(QColor(c)); p.setFont(theme.font(9.5, True, mono=True))
            p.drawText(QRectF(x0 + 60, y, BODY_W - x0 - 80, 22), Qt.AlignRight | Qt.AlignVCenter, self.fmt(d))
            y += 23

# ================================================================================================= the deck
class ModuleDeck(QWidget):
    """Header (name · date and time · chat · close), the module page with arrows, dots below."""
    chatRequested = pyqtSignal()
    closeRequested = pyqtSignal()
    openPage = pyqtSignal(str)

    def __init__(self, pal, engine=None, island=None, start=None, parent=None):
        super().__init__(parent)
        self.pal, self.engine, self.island = pal, engine, island
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.keys = enabled_modules()
        v = QVBoxLayout(self); v.setContentsMargins(0, 2, 0, 0); v.setSpacing(4)
        head = QHBoxLayout(); head.setContentsMargins(12, 0, 4, 0); head.setSpacing(6)
        self.title = QLabel(); self.title.setFont(theme.font(12, True)); self.title.setTextFormat(Qt.RichText)
        self.title.setStyleSheet("background:transparent;")
        head.addWidget(self.title); head.addStretch(1)
        self.clock = _label("", pal, 9.5, False, "muted"); head.addWidget(self.clock); head.addStretch(1)
        chat = IconButton("message-circle", "Ask Jarvis\nOpen the chat.", 15, color=pal["muted"], box=28); chat.clicked.connect(self.chatRequested.emit)
        x = IconButton("x", "Close", 14, color=pal["muted"], box=28); x.clicked.connect(self.closeRequested.emit)
        head.addWidget(chat); head.addWidget(x)
        v.addLayout(head)
        mid = QHBoxLayout(); mid.setSpacing(0)
        self.prev = IconButton("chevron-left", "Previous", 16, color=pal["muted"], box=30); self.prev.clicked.connect(lambda: self.step(-1))
        self.next = IconButton("chevron-right", "Next", 16, color=pal["muted"], box=30); self.next.clicked.connect(lambda: self.step(1))
        self.stack = QStackedWidget(); self.stack.setFixedSize(BODY_W, BODY_H); self.stack.setAttribute(Qt.WA_TranslucentBackground)
        self.stack.setStyleSheet("background:transparent;")
        mid.addWidget(self.prev, 0, Qt.AlignVCenter); mid.addWidget(self.stack); mid.addWidget(self.next, 0, Qt.AlignVCenter)
        v.addLayout(mid)
        self.dots = _Dots(pal, len(self.keys)); self.dots.picked.connect(self.go)
        v.addWidget(self.dots, 0, Qt.AlignHCenter)
        self.pages = {}
        for k in self.keys:
            w = self._make(k)
            box = QWidget(); box.setAttribute(Qt.WA_TranslucentBackground)
            bl = QVBoxLayout(box); bl.setContentsMargins(0, 0, 0, 0); bl.addWidget(w, 0, Qt.AlignCenter)
            self.stack.addWidget(box); self.pages[k] = w
        self._clock = QTimer(self); self._clock.timeout.connect(self._tick); self._clock.start(15000); self._tick()
        first = start if start in self.keys else Config.get("IslandDeckPage", self.keys[0])
        self.go(self.keys.index(first) if first in self.keys else 0)

    def sizeHint(self):
        return QSize(BODY_W + 60, BODY_H + 66)

    def _make(self, k):
        pal, e = self.pal, self.engine
        if k == "music":
            from Frontend.GUI.island import islandwidgets
            tr = getattr(e, "track", None)
            card = {"type": "music", "title": getattr(tr, "title", ""), "artist": getattr(tr, "artist", ""), "app": getattr(tr, "app", ""),
                    "status": getattr(tr, "status", "stopped"), "position": getattr(tr, "position", 0), "duration": getattr(tr, "duration", 0)}
            w = islandwidgets.build(card, pal, bare=True)
            if tr is not None:
                try:
                    w.set_track(tr)
                except Exception:
                    pass
            if self.island is not None:
                self.island._music_panel = w
            return w
        if k == "system":
            from Frontend.GUI.island import islandwidgets
            return islandwidgets.build({"type": "system"}, pal, bare=True)
        cls = {"today": TodayModule, "focus": FocusModule, "todo": TodoModule, "shelf": ShelfModule, "clipboard": ClipboardModule, "water": WaterModule,
               "downloads": DownloadsModule, "stopwatch": StopwatchModule}[k]
        w = cls(pal, e)
        if k == "todo":
            w.opened.connect(lambda: self.openPage.emit("productivity"))
        return w

    def _tick(self):
        now = dt.datetime.now()
        self.clock.setText(now.strftime("%a %d %b  ·  ") + f"<b>{now:%H:%M}</b>")
        self.clock.setTextFormat(Qt.RichText)

    def current(self) -> str:
        return self.keys[self.stack.currentIndex()]

    def go(self, i):
        i %= len(self.keys)
        self.stack.setCurrentIndex(i)
        k = self.keys[i]
        a, b = TITLES.get(k, (k.title(), ""))
        self.title.setText(f"<span style='color:{self.pal['text']}'>{a}</span>" + (f" <span style='color:{self.pal['accent']}'>{b}</span>" if b else ""))
        self.dots.set(i)
        w = self.pages.get(k)
        if w is not None and hasattr(w, "refresh"):
            try:
                w.refresh()
            except Exception:
                log.debug("module refresh failed", exc_info=True)
        many = len(self.keys) > 1
        self.prev.setVisible(many); self.next.setVisible(many)
        Config.save({"IslandDeckPage": k}) if k != "music" else None

    def go_key(self, k):
        if k in self.keys:
            self.go(self.keys.index(k))

    def step(self, d):
        self.go(self.stack.currentIndex() + d)

    def wheelEvent(self, e):
        dx, dy = e.angleDelta().x(), e.angleDelta().y()
        page = self.stack.currentWidget()
        sideways = abs(dx) > abs(dy) or bool(e.modifiers() & Qt.ShiftModifier)
        if not sideways and getattr(page, "scrolls", False):
            e.accept(); return                            # v5.9.2: up/down belongs to the list on this page (clipboard, tasks, downloads)
        self._wheel_acc = getattr(self, "_wheel_acc", 0) + (dx if sideways and dx else dy)
        if abs(self._wheel_acc) >= 120:                   # one notch / a real swipe, not every touchpad tick
            self.step(-1 if self._wheel_acc > 0 else 1)
            self._wheel_acc = 0
        e.accept()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Left, Qt.Key_Right):
            self.step(-1 if e.key() == Qt.Key_Left else 1)
        else:
            super().keyPressEvent(e)


class _Dots(QWidget):
    picked = pyqtSignal(int)

    def __init__(self, pal, n, parent=None):
        super().__init__(parent)
        self.pal, self.n, self.i = pal, n, 0
        self.setFixedSize(max(20, n * 14 + 8), 12)
        self.setCursor(Qt.PointingHandCursor)

    def set(self, i):
        self.i = i; self.update()

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
        for k in range(self.n):
            on = k == self.i
            p.setBrush(QColor(self.pal["text"]) if on else theme.col("text", 70, self.pal))
            w = 14 if on else 6
            x = 4 + k * 14 - (4 if on else 0)
            p.drawRoundedRect(QRectF(x, 3, w, 6), 3, 3)

    def mousePressEvent(self, e):
        self.picked.emit(max(0, min(self.n - 1, int((e.pos().x() - 4) // 14))))


# ================================================================================================= live activities
class ActivityWatcher(QObject):
    """Watches the PC for small moments worth a glance and emits activity(dict): {"icon", "title", "sub", "value", "color", "path"}."""
    activity = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._batt = None
        self._low_told = False
        self._audio = None
        self._shots = set()
        self._t = QTimer(self); self._t.timeout.connect(self._poll); self._t.start(4000)
        self._focus_t = QTimer(self); self._focus_t.timeout.connect(self._focus); self._focus_t.start(1000)
        try:
            self._cb = QApplication.clipboard()                 # keep the wrapper; the slot is a decorated method (see Backend/link/host.py)
            self._cb.dataChanged.connect(self._clip)
        except Exception:
            pass
        self._shot_dir = self._screenshots_dir()
        self._shots = set(self._list_shots())
        QTimer.singleShot(1500, self._poll)

    @staticmethod
    def on(key):
        return Config.flag(key, True)

    # ---- battery / charger
    def _battery(self):
        try:
            import psutil
            b = psutil.sensors_battery()
        except Exception:
            return
        if b is None:
            return
        pct, plugged = int(b.percent), bool(b.power_plugged)
        if self._batt is not None and plugged != self._batt and self.on("IslandActCharging"):
            self.activity.emit({"icon": "battery-charging" if plugged else "battery", "title": "Charging" if plugged else "On battery",
                                "sub": "Charger connected" if plugged else "Charger disconnected", "value": f"{pct}%", "color": GREEN if plugged else AMBER})
        if not plugged and pct <= 15 and not self._low_told and self.on("IslandActCharging"):
            self._low_told = True
            self.activity.emit({"icon": "battery", "title": "Battery low", "sub": "Plug in your charger", "value": f"{pct}%", "color": RED})
        if plugged or pct > 20:
            self._low_told = False
        self._batt = plugged

    # ---- headphones / speakers
    def _audio_device(self):
        try:
            from PyQt5.QtMultimedia import QAudioDeviceInfo
            name = QAudioDeviceInfo.defaultOutputDevice().deviceName()
        except Exception:
            return
        if not name:
            return
        if self._audio is not None and name != self._audio and self.on("IslandActDevices"):
            inner = name[name.find("(") + 1:name.rfind(")")] if "(" in name and ")" in name else name
            hp = any(w in name.lower() for w in ("headphone", "headset", "airpods", "buds", "earphone", "hands-free", "bluetooth"))
            self.activity.emit({"icon": "headphones" if hp else "speaker", "title": inner.strip()[:34] or name[:34], "sub": "Connected", "value": "",
                                "color": "#40A9FF"})
        self._audio = name

    # ---- screenshots
    @staticmethod
    def _screenshots_dir():
        home = Path.home()
        for p in (home / "Pictures" / "Screenshots", home / "OneDrive" / "Pictures" / "Screenshots"):
            if p.is_dir():
                return p
        return None

    def _list_shots(self):
        d = self._shot_dir
        if d is None:
            return []
        try:
            return [str(p) for p in d.iterdir() if p.suffix.lower() in (".png", ".jpg", ".jpeg")]
        except OSError:
            return []

    def _screens(self):
        if self._shot_dir is None:
            return
        now = set(self._list_shots())
        new = sorted(now - self._shots, key=lambda p: os.path.getmtime(p) if os.path.exists(p) else 0)
        self._shots = now
        if new and self.on("IslandActScreenshots"):
            self.activity.emit({"icon": "image", "title": "Screenshot saved", "sub": os.path.basename(new[-1]), "value": "", "color": "#BF5AF2", "path": new[-1]})

    def _poll(self):
        self._battery()
        self._audio_device()
        self._screens()

    # ---- focus timer
    def _focus(self):
        try:
            label = F.finished()
        except Exception:
            return
        if label:
            self.activity.emit({"icon": "clock", "title": f"{label} is over", "sub": "Time for a break" if label.startswith("Focus") else "Back to focus",
                                "value": "", "color": RED, "sticky": True})

    # ---- clipboard
    @pyqtSlot()
    def _clip(self):
        try:
            md = QApplication.clipboard().mimeData()
        except Exception:
            return
        if md is None:
            return
        if md.hasText() and md.text() == _SELF_COPY["text"] and time.time() - _SELF_COPY["ts"] < 5:
            return
        kind = ""
        if md.hasImage():
            kind = "Image"
        elif md.hasUrls() and any(u.isLocalFile() for u in md.urls()):
            n = len(md.urls()); kind = f"{n} file{'s' if n != 1 else ''}"
        elif md.hasText():
            t = md.text()
            if not t.strip():
                return
            kind = "Link" if t.strip().startswith(("http://", "https://")) and " " not in t.strip() else "Text"
            if self.on("IslandClipboardHistory") and len(t) <= 20000:
                if t in CLIPS:
                    CLIPS.remove(t)
                CLIPS.insert(0, t)
                del CLIPS[20:]
        if kind and self.on("IslandActCopied"):
            self.activity.emit({"icon": "clipboard", "title": "Copied", "sub": kind, "value": "", "color": AMBER})
