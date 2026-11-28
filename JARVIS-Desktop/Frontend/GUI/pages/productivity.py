# -*- coding: utf-8 -*-
"""PRODUCTIVITY page: everything you have to do, in one place - Schedule, Tasks, Reminders, Notes, Timers and the Trash.

Every list can be viewed, edited and deleted here. "Delete" moves an item to the Trash (a bar offers Undo for a few seconds, and the Trash tab can
restore it any time); only "Delete forever" in the Trash removes something for good, and it asks first.
Dates are typed the way you talk: "tomorrow 5 pm", "fri", "in 20 minutes", "2026-12-01 09:30".
"""
import datetime as dt
import json
import time

from PyQt5.QtCore import QRectF, QSize, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen
from PyQt5.QtWidgets import (QAbstractButton, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea,
                             QStackedWidget, QTextEdit, QVBoxLayout, QWidget)

from Backend.productivity import Agenda, Notes, Scheduler as S, Tasks, TimeParse as TP
from Backend.ai import Tools
from Frontend.GUI import dialogs, icons, theme
from Frontend.GUI.idle import gate
from Frontend.GUI.widgets import IconButton, clear_layout


# ============================================================================================ small widgets
def _col(k, a=None):
    return theme.col(k, a)


class Check(QAbstractButton):
    """Round tick box."""

    def __init__(self, checked=False, tip="", parent=None):
        super().__init__(parent)
        self.setCheckable(True); self.setChecked(checked); self.setFixedSize(28, 28)
        self.setCursor(Qt.PointingHandCursor); self.setToolTip(tip)

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        if self.isChecked():
            p.setBrush(_col("ok")); p.setPen(Qt.NoPen); p.drawEllipse(r)
            p.drawPixmap(int(r.center().x() - 7), int(r.center().y() - 7), icons.pixmap("check", "#FFFFFF", 14, 3))
        else:
            p.setBrush(_col("accent", 40) if self.underMouse() else Qt.NoBrush)
            p.setPen(QPen(_col("muted"), 1.6)); p.drawEllipse(r)

    def enterEvent(self, e):
        self.update()

    def leaveEvent(self, e):
        self.update()


class Chips(QWidget):
    """A row of filter chips; exactly one is selected."""
    changed = pyqtSignal(str)

    def __init__(self, items, current=None, parent=None, icon_names=None):
        super().__init__(parent)
        self.icon_names = icon_names or {}
        self.lay = QHBoxLayout(self); self.lay.setContentsMargins(0, 0, 0, 0); self.lay.setSpacing(6)
        self.btns, self.key = {}, current or items[0][0]
        for k, label in items:
            b = QPushButton(label); b.setCursor(Qt.PointingHandCursor); b.setCheckable(True); b.setProperty("kind", "chip")
            b.clicked.connect(lambda _=False, key=k: self.select(key)); self.lay.addWidget(b); self.btns[k] = b
        self.lay.addStretch(1)
        self._style()

    def select(self, key, emit=True):
        self.key = key
        self._style()
        if emit:
            self.changed.emit(key)

    def set_label(self, key, text):
        if key in self.btns:
            self.btns[key].setText(text)

    def _style(self):
        for k, b in self.btns.items():
            on = k == self.key
            b.setChecked(on)
            if k in self.icon_names:
                b.setIcon(icons.icon(self.icon_names[k], "#FFFFFF" if on else theme.C["muted"], 16)); b.setIconSize(QSize(16, 16))
            b.setStyleSheet(f"QPushButton{{background:{theme.C['accent'] if on else theme.C['panel']}; color:{'white' if on else theme.C['muted']};"
                            f"border:1px solid {theme.C['accent'] if on else theme.C['border']}; border-radius:15px; padding:6px 14px; font-weight:{600 if on else 400};}}"
                            f"QPushButton:hover{{border-color:{theme.C['accent']}; color:{'white' if on else theme.C['accent']};}}")


class Row(QFrame):
    """One item: [tick] title / details ........ [buttons]."""

    def __init__(self, title, meta=(), check=None, dim=False, buttons=(), lead_icon=None, strike=False, mono_right=None, parent=None):
        super().__init__(parent)
        self.setObjectName("row")
        lay = QHBoxLayout(self); lay.setContentsMargins(12, 9, 8, 9); lay.setSpacing(10)
        self.check = check
        if check is not None:
            lay.addWidget(check, 0, Qt.AlignVCenter)
        elif lead_icon:
            ic = QLabel(); ic.setPixmap(icons.pixmap(lead_icon, theme.C["accent"] if not dim else theme.C["muted"], 20)); ic.setFixedWidth(26)
            lay.addWidget(ic, 0, Qt.AlignVCenter)
        col = QVBoxLayout(); col.setSpacing(2); col.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(title); self.title.setWordWrap(True); self.title.setFont(theme.font(11))
        self.title.setTextInteractionFlags(Qt.TextSelectableByMouse)
        color = theme.C["muted"] if dim else theme.C["text"]
        self.title.setStyleSheet(f"color:{color}; background:transparent;" + ("text-decoration: line-through;" if strike else ""))
        col.addWidget(self.title)
        if meta:
            m = QLabel("  ·  ".join(f"<span style='color:{c}'>{t}</span>" for t, c in meta))
            m.setTextFormat(Qt.RichText); m.setFont(theme.font(9)); m.setStyleSheet("background:transparent;")
            col.addWidget(m)
        lay.addLayout(col, 1)
        if mono_right is not None:
            lay.addWidget(mono_right)
        self.btns = []
        for ic, tip, fn, *danger in buttons:
            b = IconButton(ic, tip, 17, box=34, danger=bool(danger and danger[0])); b.clicked.connect(lambda _=False, f=fn: f()); lay.addWidget(b); self.btns.append(b)
        self.setMinimumHeight(56 if meta else 46)                    # a list longer than the window is scrolled, never squeezed
        self.setStyleSheet(f"QFrame#row{{background:{theme.C['panel']}; border:1px solid {theme.C['border']}; border-radius:12px;}}"
                           f"QFrame#row:hover{{border-color:{theme.C['accent']};}}")


def _muted():
    return theme.C["muted"]


def _section(text):
    l = QLabel(text.upper()); l.setProperty("role", "section"); l.setContentsMargins(4, 10, 0, 0)
    l.setStyleSheet(f"color:{theme.C['muted']}; font-size:10px; font-weight:700; letter-spacing:1px; background:transparent;")
    return l


def _empty(icon, title, hint):
    w = QWidget(); lay = QVBoxLayout(w); lay.setAlignment(Qt.AlignCenter); lay.setSpacing(6); lay.setContentsMargins(0, 48, 0, 20)
    ic = QLabel(); ic.setPixmap(icons.pixmap(icon, theme.C["muted"], 38, 1.6)); ic.setAlignment(Qt.AlignCenter)
    t = QLabel(title); t.setFont(theme.font(12, True)); t.setAlignment(Qt.AlignCenter)
    h = QLabel(hint); h.setProperty("role", "muted"); h.setAlignment(Qt.AlignCenter); h.setWordWrap(True)
    for x in (ic, t, h):
        lay.addWidget(x)
    return w


def _pri_meta(pri):
    return {"high": ("High priority", theme.C["err"]), "low": ("Low", theme.C["muted"])}.get(pri)


def _due_text(due: str, today: dt.date):
    """('Tomorrow, 17:00', is_overdue) for a task's due string."""
    if not due:
        return "", False
    d = dt.date.fromisoformat(due[:10])
    when = "Today" if d == today else "Tomorrow" if d == today + dt.timedelta(days=1) else "Yesterday" if d == today - dt.timedelta(days=1) else d.strftime("%a %d %b")
    if len(due) > 10:
        when += ", " + due[11:16]
    return when, d < today


def _add_bar(fields, button_text, on_add):
    """Row of inputs (QLineEdit / QComboBox) + a primary button. Enter in the first field adds."""
    bar = QFrame(); bar.setObjectName("addbar")
    bar.setStyleSheet(f"QFrame#addbar{{background:{theme.C['panel']}; border:1px solid {theme.C['border']}; border-radius:14px;}}")
    lay = QHBoxLayout(bar); lay.setContentsMargins(10, 8, 10, 8); lay.setSpacing(8)
    for w, stretch in fields:
        lay.addWidget(w, stretch)
        if isinstance(w, QLineEdit):
            w.returnPressed.connect(on_add)
    btn = QPushButton(button_text); btn.setProperty("kind", "primary"); btn.setCursor(Qt.PointingHandCursor)
    btn.setIcon(icons.icon("plus", "#FFFFFF", 16, 2.4)); btn.setIconSize(QSize(16, 16)); btn.clicked.connect(on_add)
    lay.addWidget(btn)
    return bar


def _line(placeholder, tip=""):
    e = QLineEdit(); e.setPlaceholderText(placeholder); e.setClearButtonEnabled(True)
    if tip:
        e.setToolTip(tip)
    return e


# ============================================================================================ edit dialog
class EditDialog(QDialog):
    """Edit one item. `fields` = [(key, label, kind, value, hint)], kind: line | text | choice (value = (current, [options]))."""

    def __init__(self, title, fields, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title); self.setModal(True); self.setMinimumWidth(460)
        self.setStyleSheet(f"QDialog{{background:{theme.C['bg']};}}")
        lay = QVBoxLayout(self); lay.setContentsMargins(22, 20, 22, 18); lay.setSpacing(10)
        h = QLabel(title); h.setFont(theme.font(14, True)); lay.addWidget(h)
        self.w = {}
        for key, label, kind, value, hint in fields:
            l = QLabel(label); l.setProperty("role", "muted"); l.setFont(theme.font(9.5)); lay.addWidget(l)
            if kind == "text":
                e = QTextEdit(); e.setPlainText(value or ""); e.setFixedHeight(120); e.setAcceptRichText(False)
            elif kind == "choice":
                e = QComboBox(); cur, opts = value
                for o in opts:
                    e.addItem(o[1] if isinstance(o, tuple) else o, o[0] if isinstance(o, tuple) else o)
                e.setCurrentIndex(max(0, e.findData(cur)))
            else:
                e = QLineEdit(value or "")
                if hint:
                    e.setPlaceholderText(hint)
                if kind == "pin":                                   # digits only, never shown
                    from PyQt5.QtGui import QRegExpValidator
                    from PyQt5.QtCore import QRegExp
                    e.setEchoMode(QLineEdit.Password); e.setMaxLength(8); e.setValidator(QRegExpValidator(QRegExp(r"\d{0,8}"), e))
            lay.addWidget(e); self.w[key] = e
        self.err = QLabel(""); self.err.setWordWrap(True); self.err.setStyleSheet(f"color:{theme.C['err']};"); self.err.hide(); lay.addWidget(self.err)
        row = QHBoxLayout(); row.addStretch(1)
        c = QPushButton("Cancel"); c.setProperty("kind", "ghost"); c.setCursor(Qt.PointingHandCursor); c.clicked.connect(self.reject)
        self.ok = QPushButton("Save"); self.ok.setProperty("kind", "primary"); self.ok.setCursor(Qt.PointingHandCursor); self.ok.setDefault(True)
        self.ok.clicked.connect(self.accept)
        row.addWidget(c); row.addWidget(self.ok); lay.addLayout(row)
        self.validator = None
        dialogs.dark_title_bar(self)

    def value(self, key):
        w = self.w[key]
        return w.toPlainText().strip() if isinstance(w, QTextEdit) else w.currentData() if isinstance(w, QComboBox) else w.text().strip()

    def show_error(self, msg):
        self.err.setText(msg); self.err.show()

    def accept(self):
        if self.validator:
            msg = self.validator(self)
            if msg:
                self.show_error(msg)
                return
        super().accept()


class UndoBar(QFrame):
    """'“x” moved to Trash  [Undo]' for a few seconds."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("undo"); self.hide()
        lay = QHBoxLayout(self); lay.setContentsMargins(16, 8, 10, 8); lay.setSpacing(12)
        self.text = QLabel(); self.text.setStyleSheet("background:transparent;")
        self.btn = QPushButton("Undo"); self.btn.setProperty("kind", "primary"); self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.clicked.connect(self._undo)
        lay.addWidget(self.text, 1); lay.addWidget(self.btn)
        self.setStyleSheet(f"QFrame#undo{{background:{theme.C['panel2']}; border:1px solid {theme.C['accent']}; border-radius:14px;}}")
        self._fn = None
        self._t = QTimer(self); self._t.setSingleShot(True); self._t.timeout.connect(self.hide)

    def offer(self, text, fn, ms=8000):
        self.text.setText(text); self._fn = fn; self.show(); self._t.start(ms)

    def _undo(self):
        fn, self._fn = self._fn, None
        self.hide()
        if fn:
            fn()


# ============================================================================================ the page
TABS = [("schedule", "Schedule", "calendar"), ("tasks", "Tasks", "check-square"), ("reminders", "Reminders", "bell"),
        ("notes", "Notes", "file-text"), ("timers", "Timers", "clock"), ("trash", "Trash", "trash-2")]


class ProductivityPage(QWidget):
    toast = pyqtSignal(str, str, str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.sched = engine.scheduler
        self.tab = "tasks"
        self.week_start = self._monday(dt.date.today())
        self.filters = {"tasks": "open", "reminders": "upcoming", "notes": "", "tasks_q": ""}
        self._sig = {}
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 18); root.setSpacing(12)
        head = QHBoxLayout()
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel("Productivity"); t.setProperty("role", "h1")
        self.sub = QLabel(""); self.sub.setProperty("role", "muted")
        col.addWidget(t); col.addWidget(self.sub); head.addLayout(col); head.addStretch()
        root.addLayout(head)
        self.tabs = Chips([(k, label) for k, label, _ in TABS], self.tab, icon_names={k: ic for k, _, ic in TABS})
        self.tabs.changed.connect(self.show_tab)
        root.addWidget(self.tabs)
        self.stack = QStackedWidget(); root.addWidget(self.stack, 1)
        self.panes = {}
        for k, _, _ in TABS:
            sc = QScrollArea(); sc.setWidgetResizable(True); sc.setFrameShape(QFrame.NoFrame)
            host = QWidget(); host.setObjectName("scrollhost"); host.setStyleSheet("QWidget#scrollhost{background:transparent;}"); v = QVBoxLayout(host); v.setContentsMargins(0, 4, 8, 12); v.setSpacing(8)
            sc.setWidget(host); self.stack.addWidget(sc); self.panes[k] = (sc, v)
        self.undo = UndoBar(self); self.undo.setFixedHeight(46)
        self._timer = QTimer(self); self._timer.timeout.connect(self._tick); self._timer.start(1000); gate(self, self._timer, on_show=self.refresh)
        self.show_tab("tasks")

    # ------------------------------------------------------------------------ plumbing
    @staticmethod
    def _monday(d):
        return d - dt.timedelta(days=d.weekday())

    def resizeEvent(self, e):
        self.undo.setGeometry(26, self.height() - 62, self.width() - 52, 46)
        super().resizeEvent(e)

    def show_tab(self, key):
        self.tab = key
        self.tabs.select(key, emit=False)
        self.stack.setCurrentWidget(self.panes[key][0])
        self.refresh(force=True)

    def go_to(self, key):
        self.show_tab(key)

    def _tick(self):
        """Once a second: timers count down on screen; everything else is rebuilt only if the data changed (the AI or a voice command may have changed it)."""
        if self.tab == "timers":
            self._tick_timers()
        if int(time.time()) % 4 == 0:
            self.refresh()

    def _clear(self, layout):
        clear_layout(layout)                       # off the page at once, freed safely later (see widgets.discard)

    def _snapshot(self):
        t = self.tab
        if t == "timers":
            return json.dumps([(x["id"], x["label"]) for x in self.sched.active_timers()])
        if t == "schedule":
            return json.dumps([self.week_start.isoformat(), self.sched.all_reminders(), Tasks.all_tasks(), [x["id"] for x in self.sched.active_timers()]], default=str)
        return json.dumps([self.sched.all_reminders(include_deleted=True), Tasks.all_tasks(include_deleted=True), Notes.all_notes(include_deleted=True),
                           [x["id"] for x in self.sched.active_timers()]], default=str)

    def refresh(self, force=False):
        if not self.isVisible() and not force:
            return
        sig = self._snapshot()
        self._update_header()
        if not force and self._sig.get(self.tab) == sig:
            return
        self._sig[self.tab] = sig
        sc, lay = self.panes[self.tab]
        keep = sc.verticalScrollBar().value()
        self._clear(lay)
        getattr(self, "_build_" + self.tab)(lay)
        lay.addStretch(1)
        QTimer.singleShot(0, lambda: sc.verticalScrollBar().setValue(keep))

    def _update_header(self):
        c = Tasks.counts()
        rem = len(self.sched.upcoming())
        bits = [f"{c['open']} open task{'s' if c['open'] != 1 else ''}" + (f" ({c['overdue']} overdue)" if c["overdue"] else ""),
                f"{rem} reminder{'s' if rem != 1 else ''}", f"{len(Notes.all_notes())} note{'s' if len(Notes.all_notes()) != 1 else ''}"]
        self.sub.setText("  ·  ".join(bits))
        n_trash = len(Tasks.trash()) + len(self.sched.trash()) + len(Notes.trash())
        self.tabs.set_label("trash", f"Trash ({n_trash})" if n_trash else "Trash")
        self.tabs.set_label("tasks", f"Tasks ({c['open']})" if c["open"] else "Tasks")
        self.tabs.set_label("reminders", f"Reminders ({rem})" if rem else "Reminders")
        nt = len(self.sched.active_timers())
        self.tabs.set_label("timers", f"Timers ({nt})" if nt else "Timers")

    def _say(self, level, title, text=""):
        self.toast.emit(level, title, text)

    def _changed(self):
        self._sig.clear()
        self.refresh(force=True)

    def _trashed(self, what, restore_fn):
        self._changed()
        self.undo.offer(f"“{what[:48]}” moved to the Trash.", lambda: (restore_fn(), self._changed()))

    def _confirm_purge(self, what, fn):
        if QMessageBox.question(self, "Delete forever?", f"“{what[:60]}” will be removed for good. This can't be undone.", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            fn()
            self._changed()

    # ------------------------------------------------------------------------ tasks
    def _build_tasks(self, lay):
        f = self.filters["tasks"]
        title, due, pri = _line("Add a task…  (press Enter)"), _line("Due: tomorrow, fri 5 pm, 2026-12-01", "When it is due. Leave empty for no date."), QComboBox()
        for k, label in (("normal", "Normal"), ("high", "High"), ("low", "Low")):
            pri.addItem(label, k)
        pri.setToolTip("Priority")

        def add():
            if not title.text().strip():
                return
            d, why = Tools._task_due(due.text(), dt.datetime.now())
            if d is None:
                self._say("warn", "Due date", why); return
            Tasks.add(title.text(), d, "", pri.currentData())
            self._changed()
        lay.addWidget(_add_bar([(title, 3), (due, 2), (pri, 0)], "Add", add))
        c = Tasks.counts()
        chips = Chips([("open", f"Open {c['open']}"), ("today", f"Today {c['today']}"), ("overdue", f"Overdue {c['overdue']}"), ("done", f"Done {c['done']}"), ("all", "All")], f)
        chips.changed.connect(lambda k: (self.filters.__setitem__("tasks", k), self._changed()))
        q = _line("Search tasks"); q.setText(self.filters["tasks_q"]); q.setFixedWidth(220)
        top = QHBoxLayout(); top.addWidget(chips, 1); top.addWidget(q); lay.addLayout(top)
        box = QVBoxLayout(); box.setSpacing(8); lay.addLayout(box)

        def fill():
            self._clear(box)
            self._fill_tasks(box, f)
        q.textChanged.connect(lambda t: (self.filters.__setitem__("tasks_q", t), fill()))
        fill()

    def _fill_tasks(self, lay, f):
        today = dt.date.today()
        items = Tasks.all_tasks()
        if f == "open":
            items = [t for t in items if t.get("status") != "done"]
        elif f == "today":
            items = [t for t in items if t.get("status") != "done" and Tasks.due_date(t) == today]
        elif f == "overdue":
            items = Tasks.overdue(today)
        elif f == "done":
            items = [t for t in items if t.get("status") == "done"]
        if self.filters["tasks_q"].strip():
            hits = {t["id"] for t in Tasks.find(self.filters["tasks_q"], include_done=True)}
            items = [t for t in items if t["id"] in hits]
        items.sort(key=Tasks.sort_key)
        if not items:
            lay.addWidget(_empty("check-square", "Nothing here", "Add a task above, or just tell Jarvis: “add a task to call the bank on Friday”."))
            return
        last = None
        for t in items:
            d = Tasks.due_date(t)
            grp = "Done" if t.get("status") == "done" else "Overdue" if d and d < today else "Today" if d == today else "Upcoming" if d else "No date"
            if f in ("open", "all") and grp != last:
                lay.addWidget(_section(grp)); last = grp
            lay.addWidget(self._task_row(t, today))

    def _task_row(self, t, today):
        done = t.get("status") == "done"
        chk = Check(done, "Mark as not done" if done else "Mark as done")
        chk.clicked.connect(lambda _=False, tid=t["id"], d=not done: (Tasks.set_done(tid, d), self._changed()))
        meta = []
        when, late = _due_text(t.get("due", ""), today)
        if when:
            meta.append((("Overdue · " if late and not done else "") + when, theme.C["err"] if late and not done else theme.C["muted"]))
        if (m := _pri_meta(t.get("priority"))):
            meta.append(m)
        if t.get("list"):
            meta.append((t["list"], theme.C["accent"]))
        if t.get("notes"):
            meta.append((t["notes"].splitlines()[0][:60], theme.C["muted"]))
        return Row(t["title"], meta, chk, dim=done, strike=done, buttons=[
            ("edit", "Edit this task", lambda tid=t["id"]: self._edit_task(tid)),
            ("trash-2", "Delete\nMoves it to the Trash. You can undo.", lambda tid=t["id"], tt=t["title"]: (Tasks.delete(tid), self._trashed(tt, lambda: Tasks.restore(tid))), True)])

    def _edit_task(self, tid):
        t = Tasks.get(tid)
        if not t:
            return
        d = EditDialog("Edit task", [("title", "Task", "line", t["title"], ""), ("notes", "Details", "text", t.get("notes", ""), ""),
                                     ("due", "Due (empty = no date)", "line", (t.get("due") or "").replace("T", " "), "tomorrow, fri 5 pm, 2026-12-01"),
                                     ("priority", "Priority", "choice", (t.get("priority", "normal"), [("normal", "Normal"), ("high", "High"), ("low", "Low")]), ""),
                                     ("list", "List", "line", t.get("list", ""), "Work, Home …")], self)

        def check(dlg):
            if not dlg.value("title"):
                return "A task needs a title."
            due, why = Tools._task_due(dlg.value("due"), dt.datetime.now())
            return why if due is None else ""
        d.validator = check
        if d.exec_() == QDialog.Accepted:
            due, _ = Tools._task_due(d.value("due"), dt.datetime.now())
            Tasks.update(tid, d.value("title"), due, d.value("notes"), d.value("priority"), d.value("list"))
            self._changed()

    # ------------------------------------------------------------------------ reminders
    def _build_reminders(self, lay):
        f = self.filters["reminders"]
        text, when, rep = _line("Remind me to…  (press Enter)"), _line("When: in 20 minutes, tomorrow 8 am, fri 17:30", "A day and a time."), QComboBox()
        for k in S.REPEATS:
            rep.addItem(S.REPEAT_NAMES[k], k)
        rep.setToolTip("Repeat")

        def add():
            if not text.text().strip():
                return
            w, why = Tools.parse_when(when.text(), dt.datetime.now())
            if not w:
                self._say("warn", "Reminder time", why or "I need a time for that."); return
            self.sched.add_reminder(w, text.text().strip(), repeat=rep.currentData())
            self._changed()
        lay.addWidget(_add_bar([(text, 3), (when, 2), (rep, 0)], "Add", add))
        pend = self.sched.upcoming()
        allr = self.sched.all_reminders()
        chips = Chips([("upcoming", f"Upcoming {len(pend)}"), ("done", "Done"), ("all", "All")], f)
        chips.changed.connect(lambda k: (self.filters.__setitem__("reminders", k), self._changed()))
        lay.addWidget(chips)
        items = pend if f == "upcoming" else [r for r in allr if r.get("done")][::-1] if f == "done" else allr
        if not items:
            lay.addWidget(_empty("bell", "No reminders", "Add one above, or say “remind me to stretch in 30 minutes”."))
            return
        now = dt.datetime.now()
        for r in items:
            lay.addWidget(self._reminder_row(r, now))

    def _reminder_row(self, r, now):
        w = dt.datetime.fromisoformat(r["when"])
        done, cancelled = bool(r.get("done")), bool(r.get("cancelled"))
        meta = [(TP.nice(w, now), theme.C["err"] if (not done and w < now) else theme.C["muted"])]
        if r.get("repeat"):
            meta.append(("↻ " + S.REPEAT_NAMES[r["repeat"]], theme.C["accent"]))
        if cancelled:
            meta.append(("Cancelled", theme.C["muted"]))
        elif done:
            meta.append(("Done", theme.C["ok"]))
        chk = Check(done, "Done" if not r.get("repeat") else "Done for this time (it repeats)")
        if done:
            chk.setEnabled(False)
        else:
            chk.clicked.connect(lambda _=False, rid=r["id"]: (self.sched.mark_done(rid), self._changed()))
        return Row(r["text"], meta, chk, dim=done, strike=done, buttons=[
            ("edit", "Edit text, time or repeat", lambda rid=r["id"]: self._edit_reminder(rid)),
            ("trash-2", "Delete\nMoves it to the Trash. You can undo.", lambda rid=r["id"], t=r["text"]: (self.sched.delete_reminder(rid), self._trashed(t, lambda: self.sched.restore_reminder(rid))), True)])

    def _edit_reminder(self, rid):
        r = self.sched.get_reminder(rid)
        if not r:
            return
        d = EditDialog("Edit reminder", [("text", "Reminder", "line", r["text"], ""), ("when", "When", "line", r["when"].replace("T", " "), "tomorrow 8 am, 2026-12-01 09:30"),
                                         ("repeat", "Repeat", "choice", (r.get("repeat", ""), [(k, S.REPEAT_NAMES[k]) for k in S.REPEATS]), "")], self)

        def check(dlg):
            if not dlg.value("text"):
                return "A reminder needs some text."
            if dlg.value("when") == r["when"].replace("T", " "):
                return ""
            w, why = Tools.parse_when(dlg.value("when"), dt.datetime.now())
            return "" if w else (why or "I need a time for that.")
        d.validator = check
        if d.exec_() == QDialog.Accepted:
            new_when = None
            if d.value("when") != r["when"].replace("T", " "):
                new_when, _ = Tools.parse_when(d.value("when"), dt.datetime.now())
            self.sched.update_reminder(rid, d.value("text"), new_when, d.value("repeat"))
            self._changed()

    # ------------------------------------------------------------------------ notes
    def _build_notes(self, lay):
        text = _line("Write a note…  (press Enter)")

        def add():
            if text.text().strip():
                Notes.add(text.text()); self._changed()
        lay.addWidget(_add_bar([(text, 1)], "Add", add))
        q = _line("Search notes"); q.setText(self.filters["notes"])
        lay.addWidget(q)
        box = QVBoxLayout(); box.setSpacing(8); lay.addLayout(box)

        def fill():
            self._clear(box)
            self._fill_notes(box)
        q.textChanged.connect(lambda t: (self.filters.__setitem__("notes", t), fill()))
        fill()

    def _fill_notes(self, lay):
        notes = Notes.find(self.filters["notes"]) if self.filters["notes"].strip() else Notes.all_notes()[::-1]
        notes.sort(key=lambda n: not n.get("pinned"))
        if not notes:
            lay.addWidget(_empty("file-text", "No notes", "Write one above, or say “take a note: the wifi password is on the fridge”."))
            return
        for n in notes:
            star = IconButton("star", "Unpin" if n.get("pinned") else "Pin to the top", 17, box=34, color=theme.C["warn"] if n.get("pinned") else None)
            star.clicked.connect(lambda _=False, nid=n["id"], on=not n.get("pinned"): (Notes.set_pinned(nid, on), self._changed()))
            first, *rest = (n["text"].strip().splitlines() or [""])
            meta = [(n.get("created", "").replace("T", " "), theme.C["muted"])]
            if n.get("reminder_id"):
                meta.append(("has a reminder", theme.C["accent"]))
            if rest:
                meta.append((" ".join(rest)[:70], theme.C["muted"]))
            row = Row(first, meta, buttons=[("edit", "Edit this note", lambda nid=n["id"]: self._edit_note(nid)),
                                            ("trash-2", "Delete\nMoves it to the Trash. You can undo.", lambda nid=n["id"], t=first: (Notes.delete(nid), self._trashed(t, lambda: Notes.restore(nid))), True)],
                      lead_icon="file-text")
            row.layout().insertWidget(row.layout().count() - 2, star)
            lay.addWidget(row)

    def _edit_note(self, nid):
        n = Notes.get(nid)
        if not n:
            return
        d = EditDialog("Edit note", [("text", "Note", "text", n["text"], "")], self)
        d.w["text"].setFixedHeight(200)
        d.validator = lambda dlg: "" if dlg.value("text") else "A note can't be empty."
        if d.exec_() == QDialog.Accepted:
            Notes.edit(nid, d.value("text"))
            self._changed()

    # ------------------------------------------------------------------------ timers
    def _build_timers(self, lay):
        label, dur = _line("Name (optional)"), _line("How long: 10 minutes, 1 h 30 m, 45 s")

        def add():
            secs = TP.parse_duration(dur.text()) if dur.text().strip() else None
            if not secs:
                self._say("warn", "Timer", "Tell me how long, for example “10 minutes”."); return
            self.sched.add_timer(secs, label.text().strip() or "Timer")
            self._changed()
        lay.addWidget(_add_bar([(label, 2), (dur, 2)], "Start", add))
        ts = self.sched.active_timers()
        self._timer_labels = {}
        if not ts:
            lay.addWidget(_empty("clock", "No timers running", "Start one above, or say “set a timer for 10 minutes”."))
            return
        top = QHBoxLayout(); top.addStretch(1)
        stop_all = QPushButton("Stop all"); stop_all.setProperty("kind", "ghost"); stop_all.setCursor(Qt.PointingHandCursor)
        stop_all.clicked.connect(lambda: (self.sched.stop_timers(), self._changed())); top.addWidget(stop_all); lay.addLayout(top)
        for t in ts:
            big = QLabel(self._fmt(t["ends"] - time.time())); big.setFont(theme.font(15, True, mono=True)); big.setStyleSheet(f"color:{theme.C['accent']}; background:transparent;")
            self._timer_labels[t["id"]] = big
            lay.addWidget(Row(t["label"], [(f"of {self._fmt(t['seconds'])}", theme.C["muted"])], lead_icon="clock", mono_right=big, buttons=[
                ("edit", "Rename or change the time left", lambda tid=t["id"]: self._edit_timer(tid)),
                ("x", "Stop this timer", lambda tid=t["id"]: (self.sched.stop_timer(tid), self._changed()), True)]))

    @staticmethod
    def _fmt(sec):
        sec = max(0, int(sec))
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"

    def _tick_timers(self):
        live = {t["id"]: t for t in self.sched.active_timers()}
        if set(live) != set(getattr(self, "_timer_labels", {})):
            self._changed(); return
        for tid, lab in self._timer_labels.items():
            try:
                lab.setText(self._fmt(live[tid]["ends"] - time.time()))
            except RuntimeError:
                pass

    def _edit_timer(self, tid):
        t = next((x for x in self.sched.active_timers() if x["id"] == tid), None)
        if not t:
            return
        left = int(t["ends"] - time.time())
        d = EditDialog("Edit timer", [("label", "Name", "line", t["label"], ""),
                                      ("left", "Time left", "line", f"{left // 60} minutes" if left >= 60 else f"{max(left, 1)} seconds", "10 minutes, 1 h 30 m")], self)

        def check(dlg):
            return "" if (TP.parse_duration(dlg.value("left")) or 0) > 0 else "Tell me how long, for example “10 minutes”."
        d.validator = check
        if d.exec_() == QDialog.Accepted:
            self.sched.update_timer(tid, d.value("label"), TP.parse_duration(d.value("left")))
            self._changed()

    # ------------------------------------------------------------------------ schedule
    def _build_schedule(self, lay):
        today = dt.date.today()
        nav = QHBoxLayout()
        end = self.week_start + dt.timedelta(days=6)
        title = QLabel(f"{self.week_start.strftime('%d %b')} – {end.strftime('%d %b %Y')}"); title.setFont(theme.font(12, True))
        back, fwd = QPushButton("‹  Previous"), QPushButton("Next  ›")
        for b in (back, fwd):
            b.setProperty("kind", "ghost"); b.setCursor(Qt.PointingHandCursor)
        now_btn = QPushButton("This week"); now_btn.setProperty("kind", "ghost"); now_btn.setCursor(Qt.PointingHandCursor)
        back.clicked.connect(lambda: self._shift(-7)); fwd.clicked.connect(lambda: self._shift(7)); now_btn.clicked.connect(lambda: self._shift(0))
        nav.addWidget(title); nav.addStretch(1); nav.addWidget(back); nav.addWidget(now_btn); nav.addWidget(fwd)
        lay.addLayout(nav)
        late = Agenda.overdue(self.sched) if self.week_start <= today <= end else []
        if late:
            lay.addWidget(_section("Overdue"))
            for e in late:
                lay.addWidget(self._agenda_row(e, today, late=True))
        week = Agenda.week(self.sched, self.week_start)
        anything = bool(late)
        for d, es in week.items():
            lay.addWidget(_section(("Today · " if d == today else "Tomorrow · " if d == today + dt.timedelta(days=1) else "") + d.strftime("%A %d %b")))
            if not es:
                n = QLabel("Nothing scheduled"); n.setProperty("role", "muted"); n.setContentsMargins(4, 0, 0, 0); lay.addWidget(n)
            for e in es:
                if d < today and e["kind"] == "task" and not e["done"]:
                    continue                                            # an unfinished task from a past day is listed under "Overdue"
                anything = True
                lay.addWidget(self._agenda_row(e, today))
        if not anything:
            lay.insertWidget(1, _empty("calendar", "A free week", "Reminders, tasks with a date and timers show up here."))

    def _shift(self, days):
        self.week_start = self._monday(dt.date.today()) if days == 0 else self.week_start + dt.timedelta(days=days)
        self._changed()

    def _agenda_row(self, e, today, late=False):
        icon = {"reminder": "bell", "task": "check-square", "timer": "clock"}[e["kind"]]
        meta = [("All day" if e["all_day"] else e["when"].strftime("%H:%M"), theme.C["muted"]), (e["kind"].title(), theme.C["accent"])]
        if e["repeat"]:
            meta.append(("↻ " + S.REPEAT_NAMES[e["repeat"]], theme.C["accent"]))
        if e["sub"] and e["kind"] == "task":
            meta.append((e["sub"], theme.C["muted"]))
        if late:
            meta[0] = (f"Was due {e['when'].strftime('%a %d %b')}", theme.C["err"])
        return Row(e["title"], meta, lead_icon=icon, dim=e["done"], strike=e["done"])

    # ------------------------------------------------------------------------ trash
    def _build_trash(self, lay):
        items = ([("Task", t["title"], t["deleted"], lambda i=t["id"]: Tasks.restore(i), lambda i=t["id"]: Tasks.purge(i)) for t in Tasks.trash()] +
                 [("Reminder", r["text"], r["deleted"], lambda i=r["id"]: self.sched.restore_reminder(i), lambda i=r["id"]: self.sched.purge_reminder(i)) for r in self.sched.trash()] +
                 [("Note", n["text"].splitlines()[0] if n["text"].strip() else "(empty)", n["deleted"], lambda i=n["id"]: Notes.restore(i), lambda i=n["id"]: Notes.purge(i)) for n in Notes.trash()])
        items.sort(key=lambda x: x[2], reverse=True)
        info = QLabel("Deleted items wait here until you remove them for good. Jarvis's voice and AI never empty the Trash."); info.setProperty("role", "muted"); info.setWordWrap(True)
        top = QHBoxLayout(); top.addWidget(info, 1)
        if items:
            empty = QPushButton("Empty Trash"); empty.setProperty("kind", "ghost"); empty.setCursor(Qt.PointingHandCursor)

            def purge_all():
                if QMessageBox.question(self, "Empty the Trash?", f"{len(items)} item{'s' if len(items) != 1 else ''} will be removed for good. This can't be undone.",
                                        QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                    for *_, p in items:
                        p()
                    self._changed()
            empty.clicked.connect(purge_all); top.addWidget(empty)
        lay.addLayout(top)
        if not items:
            lay.addWidget(_empty("trash-2", "The Trash is empty", "Things you delete in Tasks, Reminders and Notes show up here."))
            return
        for kind, title, when, restore, purge in items:
            lay.addWidget(Row(title, [(kind, theme.C["accent"]), ("deleted " + when.replace("T", " "), theme.C["muted"])], lead_icon="trash-2", dim=True, buttons=[
                ("rotate-ccw", "Restore", lambda r=restore: (r(), self._changed())),
                ("x", "Delete forever\nThis can't be undone.", lambda p=purge, t=title: self._confirm_purge(t, p), True)]))
