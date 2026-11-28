# -*- coding: utf-8 -*-
"""A virtualized chat list: it shows EVERY message you have ever exchanged and stays instant, however long the history is.

Only the messages in (or just outside) the visible area exist as widgets; the rest are plain records. Heights are estimated until a
message has been on screen once, then measured exactly; the scroll position is kept steady while that happens (messages above the
viewport re-measuring never make the view jump). New messages stick to the bottom - unless you scrolled up to read.

    view = VirtualChatView()
    view.load(messages)              # [{"role", "content", "ts"}, ...] oldest first; adds "Today / Yesterday / date" separators
    view.add("assistant", text, card=..., icon=..., ok=...)       # same call the old ChatView had
    view.show_typing("Thinking") / view.hide_typing()
    view.set_filter("weather")       # search: only matching messages (empty text = everything)
"""
import bisect
import datetime as dt
import math
import time

from PyQt5.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QAbstractScrollArea, QFrame, QLabel, QWidget

from Frontend.GUI import theme
from Frontend.GUI.pages.chat import Bubble, Typing

SPACING = 2
MARGIN_X = 16
MARGIN_TOP = 14
MARGIN_BOTTOM = 14
BUFFER = 4                      # widgets kept alive above and below the visible area


def day_label(d: dt.date) -> str:
    today = dt.date.today()
    if d == today:
        return "Today"
    if d == today - dt.timedelta(days=1):
        return "Yesterday"
    if (today - d).days < 7:
        return d.strftime("%A")
    return d.strftime("%d %B %Y").lstrip("0")


def _discard(w):
    """Remove a bubble safely: Qt can crash when a widget is deleted while its fade-in animation / graphics effect is still running."""
    a = getattr(w, "_anim", None)
    if a is not None:
        try:
            a.stop()
        except RuntimeError:
            pass
    try:
        w.setGraphicsEffect(None)
    except RuntimeError:
        pass
    from Frontend.GUI.widgets import discard
    discard(w)


class DaySeparator(QWidget):
    def __init__(self, text):
        super().__init__()
        self.text = text
        self.setFixedHeight(30)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setFont(theme.font(8.5, True))
        fm = p.fontMetrics()
        w = fm.horizontalAdvance(self.text) + 24
        r = QRectF((self.width() - w) / 2, 5, w, 20)
        p.setPen(Qt.NoPen)
        c = QColor(theme.C["panel2"])
        p.setBrush(c)
        p.drawRoundedRect(r, 10, 10)
        p.setPen(QColor(theme.C["muted"]))
        p.drawText(r, Qt.AlignCenter, self.text)
        line = QColor(theme.C["border"])
        p.setPen(line)
        y = r.center().y()
        p.drawLine(int(MARGIN_X), int(y), int(r.left() - 10), int(y))
        p.drawLine(int(r.right() + 10), int(y), int(self.width() - MARGIN_X), int(y))


class VirtualChatView(QAbstractScrollArea):
    retryRequested = pyqtSignal(str)
    countChanged = pyqtSignal(int, int)             # shown, total messages

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setStyleSheet("background: transparent;")
        self.verticalScrollBar().setSingleStep(36)
        self._all = []                              # every record: {"kind": "msg"|"sep", ...}
        self._items = []                            # what is currently listed (all, or the search result)
        self._h = []                                # per item height (estimate or measured)
        self._measured = []
        self._tops = [MARGIN_TOP]                   # prefix sums: top of item i = _tops[i]; _tops[-1] = end of the last item
        self._dirty = 0
        self._live = {}                             # index -> widget
        self._typing = None
        self._typing_h = 0
        self._pinned = True                         # follow new messages
        self._filter = ""
        self._busy = False                          # re-entrancy guard while syncing
        self.last_user = ""
        self._total_msgs = 0
        self.empty = QLabel("Say “Jarvis …” or type a command below.", self.viewport())
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setProperty("role", "muted")
        self.verticalScrollBar().valueChanged.connect(self._on_scroll)

    # ================================================================= public
    def load(self, messages):
        """Replace everything with a stored conversation (oldest first)."""
        self._all = []
        self._total_msgs = 0
        for m in messages:
            self._add_record(m["role"], m["content"], {}, _parse_ts(m.get("ts")))
        self._rebuild()
        self._scroll_bottom()

    def add(self, role, text, **kw):
        self.hide_typing()
        if role == "user":
            self.last_user = text
        ts = kw.pop("ts", None) or dt.datetime.now()
        was_bottom = self._pinned or self._near_bottom()
        self._add_record(role, text, kw, ts)
        rec = self._all[-1]
        rec["born"] = time.time()
        rec["fresh"] = True
        if self._filter and self._filter not in text.lower():
            self.countChanged.emit(sum(1 for r in self._items if r["kind"] == "msg"), self._total_msgs)
            return None
        self._append_visible()
        if was_bottom:
            self._pinned = True
            self._scroll_bottom()
        return None

    def show_typing(self, text="Thinking"):
        if self._typing is None:
            self._typing = Typing()
            self._typing.setParent(self.viewport())
            self._typing.setFixedWidth(max(200, self.viewport().width() - 2 * MARGIN_X))
            self._typing.show()
        self._typing.set_text(text)
        self._typing_h = self._typing.sizeHint().height() + SPACING
        self._typing.setFixedHeight(self._typing_h - SPACING)
        self._pinned = self._pinned or self._near_bottom()
        self._relayout()
        if self._pinned:
            self._scroll_bottom()

    def hide_typing(self):
        if self._typing is not None:
            self._typing.hide()
            self._typing.deleteLater()
            self._typing = None
            self._typing_h = 0
            self._relayout()

    def set_filter(self, text: str):
        self._filter = (text or "").strip().lower()
        self._rebuild()
        self._scroll_bottom()

    def message_count(self):
        return self._total_msgs

    def scroll_to_bottom(self):
        self._pinned = True
        self._scroll_bottom()

    # ================================================================= records
    def _add_record(self, role, text, kw, ts):
        """ts may be None for very old messages saved before times were recorded (they sit under an 'Earlier' heading)."""
        d = ts.date() if ts else None
        prev = next((r for r in reversed(self._all) if r["kind"] == "msg"), None)
        if prev is None or (prev["ts"].date() if prev["ts"] else None) != d:
            self._all.append({"kind": "sep", "text": day_label(d) if d else "Earlier", "date": d})
        self._all.append({"kind": "msg", "role": role, "text": text, "kw": kw, "ts": ts})
        self._total_msgs += 1

    def _visible_records(self):
        if not self._filter:
            return list(self._all)
        out, pending = [], None
        for r in self._all:
            if r["kind"] == "sep":
                pending = r
            elif self._filter in r["text"].lower():
                if pending is not None:
                    out.append(pending)
                    pending = None
                out.append(r)
        return out

    def _estimate(self, rec):
        if rec["kind"] == "sep":
            return 30
        width = max(260, self.viewport().width() - 2 * MARGIN_X - 170)
        per_line = max(20, int(width / 7.4))
        lines = sum(max(1, math.ceil(len(part) / per_line)) for part in rec["text"].split("\n"))
        extra = 0
        card = (rec.get("kw") or {}).get("card")
        if card:
            extra = {"generating": 330, "images": 330, "music": 210, "calendar": 250, "system": 250, "weather": 230}.get(card.get("type"), 120)
        return 58 + lines * 21 + extra

    def _rebuild(self):
        for w in self._live.values():
            _discard(w)
        self._live.clear()
        self._items = self._visible_records()
        self._h = [self._estimate(r) for r in self._items]
        self._measured = [False] * len(self._items)
        self._dirty = 0
        self._recompute_tops()
        self._update_empty()
        self.countChanged.emit(sum(1 for r in self._items if r["kind"] == "msg"), self._total_msgs)
        self._sync()

    def _append_visible(self):
        """A new record was appended to _all: mirror it (and a day separator, if there is one) into the shown list."""
        start = len(self._items)
        want = self._visible_records() if self._filter else self._all
        for r in want[start:]:
            self._items.append(r)
            self._h.append(self._estimate(r))
            self._measured.append(False)
        self._dirty = min(self._dirty, start)
        self._recompute_tops()
        self._update_empty()
        self.countChanged.emit(sum(1 for r in self._items if r["kind"] == "msg"), self._total_msgs)
        self._sync()

    def _recompute_tops(self):
        """tops[i] = top of item i, tops[n] = end of the list. Only the part after the first changed item is recomputed."""
        n = len(self._items)
        tops = self._tops[:min(self._dirty, n) + 1]
        if not tops:
            tops = [MARGIN_TOP]
        for i in range(len(tops) - 1, n):
            tops.append(tops[i] + self._h[i] + SPACING)
        self._tops = tops
        self._dirty = n
        self._update_range()

    def _content_height(self):
        n = len(self._items)
        end = self._tops[n] if n else MARGIN_TOP
        return end + self._typing_h + MARGIN_BOTTOM

    def _update_range(self):
        sb = self.verticalScrollBar()
        vh = self.viewport().height()
        sb.setPageStep(vh)
        sb.setRange(0, max(0, self._content_height() - vh))

    def _update_empty(self):
        self.empty.setVisible(not self._items)
        self.empty.setGeometry(0, 0, self.viewport().width(), self.viewport().height())

    # ================================================================= windowing
    def _near_bottom(self):
        sb = self.verticalScrollBar()
        return sb.value() >= sb.maximum() - 6

    def _on_scroll(self, _v):
        if self._busy:
            return
        self._pinned = self._near_bottom()
        self._sync()

    def _scroll_bottom(self):
        sb = self.verticalScrollBar()
        self._busy = True
        sb.setValue(sb.maximum())
        self._busy = False
        self._sync()
        QTimer.singleShot(0, self._settle)

    def _settle(self):
        """After measuring, the range can change: stay glued to the bottom when pinned."""
        if self._pinned:
            sb = self.verticalScrollBar()
            if sb.value() != sb.maximum():
                self._busy = True
                sb.setValue(sb.maximum())
                self._busy = False
                self._sync()

    def _range_for(self, y0, y1):
        n = len(self._items)
        if not n:
            return 0, -1
        first = max(0, bisect.bisect_right(self._tops, y0, 0, n + 1) - 1)
        last = max(0, bisect.bisect_left(self._tops, y1, 0, n + 1) - 1)
        return first, min(n - 1, last)

    def _make(self, i):
        rec = self._items[i]
        if rec["kind"] == "sep":
            return DaySeparator(rec["text"])
        kw = dict(rec["kw"])
        card = kw.get("card")
        if card and card.get("type") in ("browse", "notify") and time.time() - rec.get("born", 0) > 15:
            kw["card"] = None                              # a countdown from long ago must not come back to life when scrolled to
        kw["ts"] = rec["ts"] or False
        kw["animate"] = bool(rec.pop("fresh", False))
        b = Bubble(rec["role"], rec["text"], **kw)
        b.retry.connect(lambda: self.retryRequested.emit(self.last_user))
        return b

    def _sync(self):
        """Create / destroy / position the widgets for the visible window; measure what is new."""
        if self._busy or not self._items:
            if not self._items:
                for w in self._live.values():
                    _discard(w)
                self._live.clear()
                self._place_typing()
            return
        self._busy = True
        try:
            vw, vh = self.viewport().width(), self.viewport().height()
            width = max(260, vw - 2 * MARGIN_X)
            sb = self.verticalScrollBar()
            y = sb.value()
            first, last = self._range_for(y, y + vh)
            lo, hi = max(0, first - BUFFER), min(len(self._items) - 1, last + BUFFER)
            for i in [k for k in self._live if k < lo or k > hi]:
                _discard(self._live.pop(i))
            shift = 0.0
            for i in range(lo, hi + 1):
                w = self._live.get(i)
                if w is None:
                    w = self._make(i)
                    w.setParent(self.viewport())
                    self._live[i] = w
                    w.setFixedWidth(width)
                    w.show()
                    lay = w.layout()
                    if lay is not None:
                        lay.activate()
                    h = self._natural_height(w, width)
                    w.setFixedHeight(h)
                    if abs(h - self._h[i]) > 0.5:
                        delta = h - self._h[i]
                        if self._tops[i] < y and not self._pinned:
                            shift += delta                 # a message above the viewport changed size: keep what the user reads still
                        self._h[i] = h
                        self._dirty = min(self._dirty, i)
                    self._measured[i] = True
                elif w.width() != width:
                    w.setFixedWidth(width)
                    h = self._natural_height(w, width)
                    w.setFixedHeight(h)
                    self._h[i] = h
                    self._dirty = min(self._dirty, i)
            if self._dirty < len(self._items):
                self._recompute_tops()
            if shift:
                sb.setValue(int(sb.value() + shift))
                y = sb.value()
            for i, w in self._live.items():
                w.move(MARGIN_X, int(self._tops[i] - y))
            self._place_typing()
            if self._pinned and sb.value() != sb.maximum():
                sb.setValue(sb.maximum())
                y = sb.value()
                for i, w in self._live.items():
                    w.move(MARGIN_X, int(self._tops[i] - y))
                self._place_typing()
        finally:
            self._busy = False

    @staticmethod
    def _natural_height(w, width):
        lay = w.layout()
        h = 0
        if lay is not None:
            h = lay.totalHeightForWidth(width) if hasattr(lay, "totalHeightForWidth") else 0
            h = max(h, lay.sizeHint().height(), lay.minimumSize().height())
        return max(h, w.sizeHint().height(), 24)

    def _place_typing(self):
        if self._typing is not None:
            n = len(self._items)
            top = (self._tops[n] if n else MARGIN_TOP) - self.verticalScrollBar().value()
            self._typing.setFixedWidth(max(200, self.viewport().width() - 2 * MARGIN_X))
            self._typing.move(MARGIN_X, int(top))
            self._typing.raise_()

    def _relayout(self):
        self._update_range()
        self._sync()

    # ================================================================= events
    def resizeEvent(self, e):
        super().resizeEvent(e)
        w = self.viewport().width()
        for i in range(len(self._items)):                  # widths changed: every height estimate is stale (measured ones re-measure when shown)
            if self._measured[i]:
                self._h[i] = self._estimate(self._items[i])
                self._measured[i] = False
        self._dirty = 0
        self._recompute_tops()
        self._update_empty()
        self._busy = False
        for wdg in self._live.values():
            _discard(wdg)
        self._live.clear()
        self._sync()
        if self._pinned:
            QTimer.singleShot(0, self._settle)

    def wheelEvent(self, e):
        super().wheelEvent(e)

    def paintEvent(self, _):
        pass


def _parse_ts(s):
    """ISO timestamp -> datetime; missing / unreadable -> None (an old message with no recorded time)."""
    try:
        return dt.datetime.fromisoformat(str(s)) if s else None
    except ValueError:
        return None
