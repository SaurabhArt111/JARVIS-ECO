# -*- coding: utf-8 -*-
"""BRAIN page: Jarvis' long-term memory - an Obsidian-compatible vault of linked Markdown notes (docs/BRAIN.md).

Left: every note, searchable and filtered by kind. Right: the note's Markdown (edit and save it), its links and backlinks - or the graph of
how everything is connected. "Open in Obsidian" opens the same folder in Obsidian. Deleting is only possible here (never by voice).
"""
import math
import random
import urllib.parse

from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, QUrl, pyqtSignal
from PyQt5.QtGui import QColor, QDesktopServices, QFont, QPainter, QPen
from PyQt5.QtWidgets import (QComboBox, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                             QPlainTextEdit, QPushButton, QStackedWidget, QVBoxLayout, QWidget)

from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import Card, IconButton

TYPE_COLORS = {"person": "#4C9BFF", "place": "#34D17A", "project": "#FF9F0A", "fact": "#BF5AF2", "preference": "#FF6B9A", "command": "#FFD60A",
               "device": "#64D2FF", "topic": "#9CA3B0", "event": "#FF6259", "daily": "#6A7280"}
TYPE_ICONS = {"person": "user", "place": "globe", "project": "layers", "fact": "info", "preference": "star", "command": "zap", "device": "smartphone",
              "topic": "hash", "event": "calendar", "daily": "calendar"}
FILTERS = [("all", "All notes"), ("person", "People"), ("place", "Places"), ("project", "Projects"), ("fact", "Facts"), ("preference", "Preferences"),
           ("command", "Commands"), ("device", "Devices"), ("topic", "Topics"), ("daily", "Daily log")]


class GraphView(QWidget):
    """Force-directed graph of the notes (nodes = notes, lines = [[links]]). Drag to pan, wheel to zoom, click a node to open it."""
    noteClicked = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.nodes, self.edges, self.pos = [], [], {}
        self.zoom, self.off = 1.0, QPointF(0, 0)
        self._drag, self._moved, self.hover = None, False, None
        self.setMinimumHeight(320)

    def set_graph(self, nodes, edges, show_daily=False):
        self.nodes = [n for n in nodes if show_daily or n["type"] != "daily"]
        ids = {n["id"] for n in self.nodes}
        self.edges = [e for e in edges if e[0] in ids and e[1] in ids]
        self._layout()
        self.update()

    def _layout(self):
        n = len(self.nodes)
        if not n:
            return
        rnd = random.Random(42)
        pos = {x["id"]: [rnd.uniform(-1, 1) * 300, rnd.uniform(-1, 1) * 300] for x in self.nodes}
        k = math.sqrt(360000 / max(n, 1)) * 0.9
        temp = 120.0
        ids = list(pos)
        for _ in range(160 if n < 150 else 80):
            disp = {i: [0.0, 0.0] for i in ids}
            for a in range(n):
                pa = pos[ids[a]]
                for b in range(a + 1, n):
                    pb = pos[ids[b]]
                    dx, dy = pa[0] - pb[0], pa[1] - pb[1]
                    d = math.hypot(dx, dy) or 0.01
                    f = k * k / d
                    disp[ids[a]][0] += dx / d * f; disp[ids[a]][1] += dy / d * f
                    disp[ids[b]][0] -= dx / d * f; disp[ids[b]][1] -= dy / d * f
            for a, b in self.edges:
                pa, pb = pos[a], pos[b]
                dx, dy = pa[0] - pb[0], pa[1] - pb[1]
                d = math.hypot(dx, dy) or 0.01
                f = d * d / k
                disp[a][0] -= dx / d * f; disp[a][1] -= dy / d * f
                disp[b][0] += dx / d * f; disp[b][1] += dy / d * f
            for i in ids:
                dx, dy = disp[i]
                d = math.hypot(dx, dy) or 0.01
                pos[i][0] += dx / d * min(d, temp) - pos[i][0] * 0.01        # a little gravity keeps islands close
                pos[i][1] += dy / d * min(d, temp) - pos[i][1] * 0.01
            temp = max(2.0, temp * 0.95)
        self.pos = {i: QPointF(*p) for i, p in pos.items()}
        self.zoom, self.off = 1.0, QPointF(0, 0)

    def _to_screen(self, p):
        return QPointF(self.width() / 2 + (p.x() + self.off.x()) * self.zoom * 0.8, self.height() / 2 + (p.y() + self.off.y()) * self.zoom * 0.8)

    def _radius(self, n):
        return 5 + min(10, 2 * n.get("degree", 0))

    def _hit(self, pt):
        for n in reversed(self.nodes):
            if n["id"] in self.pos:
                c = self._to_screen(self.pos[n["id"]])
                if (c - pt).manhattanLength() <= self._radius(n) * self.zoom + 6:
                    return n
        return None

    def paintEvent(self, _):
        p = QPainter(self); p.setRenderHint(QPainter.Antialiasing)
        if not self.nodes:
            p.setPen(QColor(theme.C.get("muted", "#888")))
            p.drawText(self.rect(), Qt.AlignCenter, "No notes yet. Tell Jarvis something to remember.")
            return
        hov = self.hover["id"] if self.hover else None
        near = {b if a == hov else a for a, b in self.edges if hov in (a, b)} if hov else set()
        base = QColor(theme.C.get("muted", "#888")); base.setAlpha(70)
        hi = QColor(theme.C.get("accent", "#4C9BFF"))
        for a, b in self.edges:
            if a in self.pos and b in self.pos:
                p.setPen(QPen(hi if hov in (a, b) else base, 1.6 if hov in (a, b) else 1))
                p.drawLine(self._to_screen(self.pos[a]), self._to_screen(self.pos[b]))
        f = QFont(theme.font(8.5)); p.setFont(f)
        for n in self.nodes:
            if n["id"] not in self.pos:
                continue
            c = self._to_screen(self.pos[n["id"]])
            r = self._radius(n) * max(0.6, self.zoom)
            col = QColor(TYPE_COLORS.get(n["type"], "#9CA3B0"))
            if hov and n["id"] != hov and n["id"] not in near:
                col.setAlpha(80)
            p.setPen(QPen(QColor(theme.C.get("panel", "#fff")), 1.5)); p.setBrush(col)
            p.drawEllipse(c, r, r)
            if self.zoom >= 0.7 or n["id"] == hov or n["id"] in near or n.get("degree", 0) >= 3:
                p.setPen(QColor(theme.C.get("text", "#222")) if not hov or n["id"] == hov or n["id"] in near else QColor(theme.C.get("muted", "#888")))
                p.drawText(QRectF(c.x() - 90, c.y() + r + 2, 180, 16), Qt.AlignHCenter | Qt.AlignTop, n["title"][:28])

    def wheelEvent(self, e):
        self.zoom = max(0.3, min(3.5, self.zoom * (1.15 if e.angleDelta().y() > 0 else 1 / 1.15)))
        self.update()

    def mousePressEvent(self, e):
        self._drag, self._moved = e.pos(), False

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            d = e.pos() - self._drag
            if abs(d.x()) + abs(d.y()) > 3:
                self._moved = True
            self.off += QPointF(d.x(), d.y()) / (self.zoom * 0.8)
            self._drag = e.pos()
            self.update()
            return
        h = self._hit(QPointF(e.pos()))
        if (h and h["id"]) != (self.hover and self.hover["id"]):
            self.hover = h
            self.setCursor(Qt.PointingHandCursor if h else Qt.ArrowCursor)
            self.setToolTip(f"{h['title']} ({h['type']})" if h else "")
            self.update()

    def mouseReleaseEvent(self, e):
        if not self._moved:
            h = self._hit(QPointF(e.pos()))
            if h:
                self.noteClicked.emit(h["id"])
        self._drag = None


class BrainPage(QWidget):
    toast = pyqtSignal(str, str, str)
    _refresh = pyqtSignal()

    def __init__(self, engine=None, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.current = None
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 22); root.setSpacing(14)
        head = QHBoxLayout()
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel("Brain"); t.setProperty("role", "h1")
        self.sub = QLabel(""); self.sub.setProperty("role", "muted")
        col.addWidget(t); col.addWidget(self.sub); head.addLayout(col, 1)
        self.view_btn = QPushButton("  Graph"); self.view_btn.setIcon(icons.icon("share-2", theme.C.get("text", "#888"), 15))
        self.view_btn.setProperty("kind", "ghost"); self.view_btn.setCursor(Qt.PointingHandCursor); self.view_btn.clicked.connect(self._toggle_view)
        head.addWidget(self.view_btn)
        for ic, tip, fn in (("plus", "New note\nCreate a note by hand.", self._new),
                            ("refresh-cw", "Reload\nRead the vault again (after editing in Obsidian).", self._rescan),
                            ("folder", "Open the vault folder", self._open_folder),
                            ("external-link", "Open in Obsidian\nOpens this vault in Obsidian (install it from obsidian.md).", self._open_obsidian)):
            b = IconButton(ic, tip, 19, box=40); b.clicked.connect(fn); head.addWidget(b)
        root.addLayout(head)

        body = QHBoxLayout(); body.setSpacing(16)
        left = Card(); left.setFixedWidth(300)
        self.search = QLineEdit(); self.search.setPlaceholderText("Search memory…"); self.search.textChanged.connect(self._fill)
        self.filter = QComboBox(); [self.filter.addItem(label, key) for key, label in FILTERS]; self.filter.currentIndexChanged.connect(self._fill)
        self.list = QListWidget(); self.list.setFrameShape(QFrame.NoFrame); self.list.currentItemChanged.connect(self._pick)
        c = theme.C
        self.list.setStyleSheet(f"QListWidget{{background:transparent;color:{c['text']};border:none;outline:0;}}"
                                f"QListWidget::item{{padding:6px 4px;border-radius:8px;}}"
                                f"QListWidget::item:selected{{background:{c.get('user', c['panel2'])};color:{c['text']};}}"
                                f"QListWidget::item:hover{{background:{c['hover']};}}")
        left.body.addWidget(self.search); left.body.addWidget(self.filter); left.body.addWidget(self.list, 1)
        body.addWidget(left)

        self.stack = QStackedWidget()
        ed = Card()
        self.title = QLabel("Pick a note"); self.title.setFont(theme.font(15, True))
        self.meta = QLabel(""); self.meta.setProperty("role", "muted"); self.meta.setWordWrap(True)
        self.editor = QPlainTextEdit(); self.editor.setFont(theme.font(10, mono=True)); self.editor.setPlaceholderText("Markdown with [[links]]")
        self.editor.setStyleSheet(f"QPlainTextEdit{{background:{theme.C['panel2']};color:{theme.C['text']};border:1px solid {theme.C['border']};"
                                  f"border-radius:10px;padding:8px;selection-background-color:{theme.C['accent']};}}")
        self.links = QLabel(""); self.links.setWordWrap(True); self.links.setTextFormat(Qt.RichText); self.links.linkActivated.connect(self._open_link)
        row = QHBoxLayout()
        self.save_btn = QPushButton("Save"); self.save_btn.setProperty("kind", "primary"); self.save_btn.setCursor(Qt.PointingHandCursor); self.save_btn.clicked.connect(self._save)
        self.del_btn = QPushButton("Delete note"); self.del_btn.setProperty("kind", "ghost"); self.del_btn.setCursor(Qt.PointingHandCursor); self.del_btn.clicked.connect(self._delete)
        row.addWidget(self.save_btn); row.addStretch(); row.addWidget(self.del_btn)
        for w in (self.title, self.meta):
            ed.body.addWidget(w)
        ed.body.addWidget(self.editor, 1); ed.body.addWidget(self.links); ed.body.addLayout(row)
        self.stack.addWidget(ed)
        gcard = Card()
        self.graph = GraphView(); self.graph.noteClicked.connect(self._open_id)
        legend = QLabel("  ".join(f"<span style='color:{c}'>●</span> {k}" for k, c in TYPE_COLORS.items() if k != "daily"))
        legend.setTextFormat(Qt.RichText); legend.setProperty("role", "muted")
        gcard.body.addWidget(self.graph, 1); gcard.body.addWidget(legend)
        self.stack.addWidget(gcard)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        self._refresh.connect(self.reload)
        self._hooked = False
        self._first = True

    # ------------------------------------------------------------------ data
    @staticmethod
    def _brain():
        from Backend import brain
        return brain.get() if brain.enabled() else None

    def showEvent(self, e):
        if not self._hooked:
            b = self._brain()
            if b is not None:
                b.vault.listeners.append(lambda ev, nid: self._refresh.emit())
                self._hooked = True
        if self._first:
            self._first = False
        self.reload()
        super().showEvent(e)

    def reload(self):
        b = self._brain()
        if b is None:
            self.sub.setText("Memory is off (Settings › Brain).")
            self.list.clear()
            return
        nodes, edges = b.vault.graph()
        self.sub.setText(f"{len(nodes)} notes · {len(edges)} links · {b.vault.root}")
        self._fill()
        if self.stack.currentIndex() == 1:
            self.graph.set_graph(nodes, edges, show_daily=self.filter.currentData() == "daily")
        if self.current and b.vault.get(self.current):
            self._show(b.vault.get(self.current), keep_text=self.editor.document().isModified())

    def _fill(self):
        b = self._brain()
        if b is None:
            return
        q = self.search.text().strip().lower()
        f = self.filter.currentData() or "all"
        notes = b.vault.all()
        if f != "all":
            notes = [n for n in notes if (n.type == f or (f == "fact" and n.type == "fact"))]
        else:
            notes = [n for n in notes if n.type != "daily"]
        if q:
            notes = [n for n in notes if q in n.title.lower() or any(q in a.lower() for a in n.aliases) or q in n.body.lower()]
        notes.sort(key=lambda n: (-n.rev if f == "daily" else 0, n.title.lower()))
        self.list.blockSignals(True)
        self.list.clear()
        for n in notes[:1000]:
            it = QListWidgetItem(icons.icon(TYPE_ICONS.get(n.type, "hash"), TYPE_COLORS.get(n.type, "#9CA3B0"), 16), n.title)
            it.setData(Qt.UserRole, n.id)
            it.setToolTip(f"{n.type} · {len(n.facts)} facts" + (f" · aka {', '.join(n.aliases)}" if n.aliases else ""))
            self.list.addItem(it)
            if n.id == self.current:
                self.list.setCurrentItem(it)
        self.list.blockSignals(False)

    def _pick(self, item, _prev=None):
        if item is not None:
            self._open_id(item.data(Qt.UserRole))

    def _open_id(self, nid):
        b = self._brain()
        n = b.vault.get(nid) if b else None
        if n is None:
            return
        self.current = nid
        if self.stack.currentIndex() == 1:
            self._toggle_view()
        self._show(n)

    def _show(self, n, keep_text=False):
        b = self._brain()
        self.title.setText(n.title)
        back = b.vault.backlinks(n)
        self.meta.setText(f"{n.type} · {n.path} · last change by {n.device or '?'}" + (f" · also called {', '.join(n.aliases)}" if n.aliases else ""))
        if not keep_text:
            self.editor.setPlainText(n.serialize())
            self.editor.document().setModified(False)
        accent = theme.C.get("accent", "#4C9BFF")
        out = [f"<a style='color:{accent}' href='{urllib.parse.quote(l)}'>{l}</a>" for l in n.links]
        inc = [f"<a style='color:{accent}' href='{urllib.parse.quote(x.title)}'>{x.title}</a>" for x in back]
        self.links.setText((f"<b>Links:</b> {' · '.join(out)}<br>" if out else "") + (f"<b>Linked from:</b> {' · '.join(inc)}" if inc else ""))

    def _open_link(self, href):
        title = urllib.parse.unquote(href)
        b = self._brain()
        n = b.vault.find(title)
        if n is None:
            if QMessageBox.question(self, "Create note", f"There is no note called “{title}” yet. Create it?") != QMessageBox.Yes:
                return
            n = b.vault.create(title, "topic")
        self._open_id(n.id)

    # ------------------------------------------------------------------ actions
    def _toggle_view(self):
        graph = self.stack.currentIndex() == 0
        self.stack.setCurrentIndex(1 if graph else 0)
        self.view_btn.setText("  Notes" if graph else "  Graph")
        self.view_btn.setIcon(icons.icon("list" if graph else "share-2", theme.C.get("text", "#888"), 15))
        if graph:
            b = self._brain()
            if b is not None:
                nodes, edges = b.vault.graph()
                self.graph.set_graph(nodes, edges, show_daily=self.filter.currentData() == "daily")

    def _new(self):
        b = self._brain()
        if b is None:
            return
        title, ok = QInputDialog.getText(self, "New note", "Title (a person, place, project, topic …):")
        if ok and title.strip():
            kinds = [k for k, _ in FILTERS if k not in ("all", "daily")]
            kind, ok2 = QInputDialog.getItem(self, "New note", "Kind:", kinds, kinds.index("topic"), False)
            n = b.vault.find(title.strip()) or b.vault.create(title.strip(), kind if ok2 else "topic")
            self._fill()
            self._open_id(n.id)

    def _save(self):
        b = self._brain()
        if b is None or not self.current:
            return
        try:
            n = b.vault.save_text(self.current, self.editor.toPlainText())
            self.current = n.id
            self.toast.emit("ok", "Saved", f"{n.title} is updated (and synced to your phone when it is connected).")
            self.editor.document().setModified(False)
            self.reload()
        except Exception as e:
            self.toast.emit("error", "Couldn't save", str(e)[:140])

    def _delete(self):
        b = self._brain()
        if b is None or not self.current:
            return
        n = b.vault.get(self.current)
        if n and QMessageBox.question(self, "Delete note", f"Delete “{n.title}” from Jarvis' memory? This also removes it from your phone.") == QMessageBox.Yes:
            b.vault.delete(n.id)
            self.current = None
            self.title.setText("Pick a note"); self.editor.clear(); self.meta.clear(); self.links.clear()
            self.reload()

    def _rescan(self):
        b = self._brain()
        if b is not None:
            b.vault.scan()
            b.vault.write_index_note()
            self.reload()
            self.toast.emit("ok", "Reloaded", "Changes made outside Jarvis (for example in Obsidian) are picked up.")

    def _open_folder(self):
        b = self._brain()
        if b is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(b.vault.root)))

    def _open_obsidian(self):
        b = self._brain()
        if b is None:
            return
        b.vault.write_index_note()
        url = "obsidian://open?path=" + urllib.parse.quote(str(b.vault.root))
        if not QDesktopServices.openUrl(QUrl(url)):
            self.toast.emit("info", "Obsidian not found", "Install Obsidian from obsidian.md, then use “Open folder as vault” on this folder.")
            self._open_folder()
