# -*- coding: utf-8 -*-
"""Find my phone (v5.9.2): the PC looks for phones with JARVIS open on this Wi-Fi and sends the one you pick a pairing request.

The phone shows "Pair with <this PC>?" and pairs when its user taps Pair - nobody types a PIN. The request goes to that phone only (unicast)
and carries the same short-lived PIN the "Pair a phone" card shows, so the usual pairing rules and expiry apply.
"""
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from Frontend.GUI import theme


class FindPhoneDialog(QDialog):
    def __init__(self, parent, manager, on_pin=None):
        super().__init__(parent)
        self.m, self.on_pin = manager, on_pin
        self.setWindowTitle("Find my phone")
        self.setMinimumWidth(460)
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        t = QLabel("Find my phone"); t.setFont(theme.font(13, True)); v.addWidget(t)
        s = QLabel("Open JARVIS on your phone (same Wi-Fi). It shows up here - press Pair and confirm on the phone.")
        s.setWordWrap(True); s.setProperty("role", "muted"); v.addWidget(s)
        self.list = QVBoxLayout(); self.list.setSpacing(6)
        box = QWidget(); box.setLayout(self.list); v.addWidget(box)
        self.status = QLabel("Looking…"); self.status.setProperty("role", "muted"); self.status.setWordWrap(True); v.addWidget(self.status)
        row = QHBoxLayout(); row.addStretch(1)
        close = QPushButton("Close"); close.setProperty("kind", "ghost"); close.clicked.connect(self.accept); row.addWidget(close)
        v.addLayout(row)
        self._rows = {}
        self._ticks = 0
        self.timer = QTimer(self); self.timer.timeout.connect(self._tick); self.timer.start(1000)
        self._tick()

    def _tick(self):
        d = getattr(self.m, "discovery", None)
        if d is None:
            self.status.setText("The phone link isn't running.")
            return
        if self._ticks % 2 == 0:
            d.find_phones()
        self._ticks += 1
        phones = d.phones_seen()
        ids = {p["id"] for p in phones}
        for pid in list(self._rows):
            if pid not in ids:
                w = self._rows.pop(pid); w.setParent(None); w.deleteLater()
        for p in phones:
            if p["id"] in self._rows:
                continue
            w = QWidget(); h = QHBoxLayout(w); h.setContentsMargins(10, 8, 10, 8)
            w.setStyleSheet(f"background:{theme.C['panel']}; border-radius:10px;")
            lab = QLabel(f"<b>{p['name']}</b><br><span style='color:{theme.C['muted']}'>{p.get('model') or 'Android'} · {p['addr']}</span>")
            h.addWidget(lab, 1)
            b = QPushButton("Paired" if p.get("paired") else "Pair")
            b.setProperty("kind", "ghost" if p.get("paired") else "primary"); b.setCursor(Qt.PointingHandCursor)
            b.setEnabled(not p.get("paired"))
            b.clicked.connect(lambda _=False, pid=p["id"], name=p["name"], btn=b: self._invite(pid, name, btn))
            h.addWidget(b)
            self.list.addWidget(w)
            self._rows[p["id"]] = w
        if not phones:
            self.status.setText("Looking… Make sure JARVIS is open on the phone and both are on the same Wi-Fi (not a guest network).")
        elif not self.status.text().startswith("Sent"):
            self.status.setText(f"{len(phones)} phone(s) found.")

    def _invite(self, pid, name, btn):
        pin = self.m.open_pairing()
        if self.on_pin:
            self.on_pin(pin)
        ok = self.m.discovery.invite(pid, pin)
        btn.setText("Waiting…"); btn.setEnabled(False)
        self.status.setText(f"Sent a pairing request to {name}. Tap Pair on the phone." if ok else "Couldn't reach that phone - use the PIN instead.")
