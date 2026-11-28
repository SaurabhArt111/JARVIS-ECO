# -*- coding: utf-8 -*-
"""DEVICE page: the complete configuration of this computer + a local-AI recommendation."""
import threading

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QGuiApplication
from PyQt5.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from Backend.system import DeviceInfo
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import Card, IconButton

ICONS = {"System": "monitor", "Processor": "cpu", "Memory": "database", "Graphics": "film", "Storage": "hard-drive", "Displays": "tv",
         "Network": "wifi", "Power": "battery-charging", "Audio": "headphones", "Browsers": "globe"}


class DevicePage(QWidget):
    loaded = pyqtSignal(object)
    goSettings = pyqtSignal()
    toast = pyqtSignal(str, str, str)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine, self.info = engine, None
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 22); root.setSpacing(14)
        head = QHBoxLayout()
        col_ = QVBoxLayout(); col_.setSpacing(2)
        t = QLabel("Device"); t.setProperty("role", "h1")
        self.sub = QLabel("Reading your hardware…"); self.sub.setProperty("role", "muted")
        col_.addWidget(t); col_.addWidget(self.sub); head.addLayout(col_); head.addStretch()
        for ic, tip, fn in (("refresh-cw", "Refresh\nRead the hardware details again.", self.load),
                            ("copy", "Copy report\nCopy the full device report as text.", self._copy),
                            ("save", "Save report\nSave a new text file in Data/Reports (never overwrites).", self._save)):
            b = IconButton(ic, tip, 19, box=40); b.clicked.connect(fn); head.addWidget(b)
        root.addLayout(head)
        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        self.host = QWidget(); self.host.setObjectName("scrollhost"); self.host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.grid = QGridLayout(self.host); self.grid.setSpacing(16); self.grid.setContentsMargins(0, 0, 8, 0)
        self.grid.setColumnStretch(0, 1); self.grid.setColumnStretch(1, 1)
        self.scroll.setWidget(self.host)
        root.addWidget(self.scroll, 1)
        self.loaded.connect(self._show)
        self._first = True

    def showEvent(self, e):
        if self._first:
            self._first = False
            self.load()
        super().showEvent(e)

    def load(self):
        self.sub.setText("Reading your hardware… (a few seconds)")

        def work():
            try:
                self.loaded.emit(DeviceInfo.collect())
            except Exception as e:
                self.loaded.emit(e)
        threading.Thread(target=work, daemon=True).start()

    def _show(self, info):
        if isinstance(info, Exception):
            self.sub.setText("Couldn't read the device details.")
            self.toast.emit("error", "Device info", str(info)[:140])
            return
        self.info = info
        S = info["sections"]
        self.sub.setText(f"Updated {info['generated']}  ·  read in {info['took']} s")
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        # summary banner
        banner = Card(radius=22)
        bl = QHBoxLayout(); bl.setSpacing(18)
        ic = QLabel(); ic.setPixmap(icons.pixmap("monitor", theme.C["accent"], 44)); bl.addWidget(ic)
        col_ = QVBoxLayout(); col_.setSpacing(3)
        n = QLabel(S["System"][0][1] or S["System"][1][1]); n.setFont(theme.font(17, True))
        d = QLabel(f"{S['System'][2][1]}  ·  {S['Processor'][0][1]}"); d.setProperty("role", "muted"); d.setWordWrap(True)
        col_.addWidget(n); col_.addWidget(d)
        bl.addLayout(col_, 1)
        for big, small in ((S["Memory"][0][1], "Memory"), (f"{len(S['Displays'])}", "Displays"), (S["Processor"][1][1], "Cores / threads")):
            v = QVBoxLayout(); v.setSpacing(0)
            a = QLabel(big); a.setFont(theme.font(15, True)); a.setAlignment(Qt.AlignCenter)
            b = QLabel(small); b.setProperty("role", "muted"); b.setAlignment(Qt.AlignCenter); b.setFont(theme.font(9))
            v.addWidget(a); v.addWidget(b); bl.addLayout(v)
        banner.body.addLayout(bl)
        self.grid.addWidget(banner, 0, 0, 1, 2)
        order = ["Processor", "Memory", "Graphics", "Storage", "Displays", "Network", "Power", "Audio", "Browsers", "System"]
        for i, name in enumerate(order):
            rows = S.get(name)
            if not rows:
                continue
            card = Card(name, ICONS.get(name))
            for k, v in rows:
                r = QHBoxLayout(); r.setSpacing(12)
                a = QLabel(k); a.setProperty("role", "muted"); a.setFont(theme.font(9.5)); a.setFixedWidth(120); a.setWordWrap(True)
                b = QLabel(str(v)); b.setWordWrap(True); b.setTextInteractionFlags(Qt.TextSelectableByMouse); b.setFont(theme.font(10))
                r.addWidget(a, 0, Qt.AlignTop); r.addWidget(b, 1)
                card.body.addLayout(r)
            self.grid.addWidget(card, 1 + i // 2, i % 2)
        rec = info["recommend"]
        rc = Card("Local AI recommendation", "zap")
        t = QLabel(f"{rec['tier']} - " + ", ".join(rec["models"])); t.setFont(theme.font(10.5, True)); t.setWordWrap(True)
        n2 = QLabel(rec["note"]); n2.setProperty("role", "muted"); n2.setWordWrap(True)
        go = QPushButton("Set up local AI"); go.setProperty("kind", "primary"); go.setCursor(Qt.PointingHandCursor)
        go.setToolTip("Open Settings > AI\nInstall or start Ollama and download one of these models.")
        go.clicked.connect(self.goSettings.emit)
        rc.body.addWidget(t); rc.body.addWidget(n2); rc.body.addWidget(go, 0, Qt.AlignLeft)
        self.grid.addWidget(rc, 1 + (len(order) + 1) // 2, 0, 1, 2)
        self.grid.setRowStretch(self.grid.rowCount(), 1)

    def _copy(self):
        if self.info:
            QGuiApplication.clipboard().setText(DeviceInfo.as_text(self.info))
            self.toast.emit("success", "Copied", "The device report is on your clipboard.")

    def _save(self):
        if self.info:
            p = DeviceInfo.save_report(self.info)
            self.toast.emit("success", "Report saved", str(p))
