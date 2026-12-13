# -*- coding: utf-8 -*-
"""Report a problem (v5.9): a themed dialog that SENDS the report to your JARVIS Server right away and says whether it arrived.

It replaces the plain Windows input box. The report keeps the recent log (keys and passwords are scrubbed by Backend/core/Crash.py) unless you
untick it, is saved in Data/Logs/crashes either way, and anything still queued goes along with it.
"""
import threading

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout

from Frontend.GUI import theme


class ReportDialog(QDialog):
    done = pyqtSignal(bool, str)

    def __init__(self, parent=None, title_hint: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Report a problem - JARVIS")
        self.setMinimumWidth(520)
        c = theme.C
        self.setStyleSheet(f"QDialog{{background:{c.get('panel', '#16181d')};}} QLabel{{color:{c.get('text', '#e6edf3')};}}"
                           f"QPlainTextEdit{{background:{c.get('bg', '#0d1117')};color:{c.get('text', '#e6edf3')};border:1px solid {c.get('border', '#30363d')};"
                           f"border-radius:8px;padding:8px;}}")
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 20, 22, 18)
        v.setSpacing(10)
        h = QLabel("What went wrong?")
        h.setFont(theme.font(13, True))
        sub = QLabel("What you did, what you expected and what happened. It goes straight to your JARVIS Server with the recent log.")
        sub.setWordWrap(True)
        sub.setProperty("role", "muted")
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("e.g. I said “make volume 50%” and Jarvis said the volume is at 100%.")
        self.text.setMinimumHeight(150)
        if title_hint:
            self.text.setPlainText(title_hint)
        self.logs = QCheckBox("Include the recent log (keys and passwords are removed)")
        self.logs.setChecked(True)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.RichText)
        row = QHBoxLayout()
        self.cancel = QPushButton("Cancel")
        self.cancel.setProperty("kind", "ghost")
        self.cancel.clicked.connect(self.reject)
        self.send = QPushButton("Send to server")
        self.send.setProperty("kind", "primary")
        self.send.setDefault(True)
        self.send.clicked.connect(self._send)
        # v5.9.7: the status gets its own full-width line - squeezed next to the buttons it grew tall and pushed the checkbox over the text box
        row.addStretch(1)
        row.addWidget(self.cancel)
        row.addWidget(self.send)
        for w in (h, sub, self.text, self.logs, self.status):
            v.addWidget(w)
        self.status.hide()
        v.addLayout(row)
        from PyQt5.QtWidgets import QLayout
        v.setSizeConstraint(QLayout.SetMinimumSize)
        self.done.connect(self._finished)

    def _send(self):
        text = self.text.toPlainText().strip()
        if not text:
            self.status.setText("<span style='color:#f85149'>Write a line about what happened first.</span>"); self.status.show()
            return
        self.send.setEnabled(False)
        self.text.setReadOnly(True)
        self.status.setText("Sending…"); self.status.show()
        logs = self.logs.isChecked()

        def work():
            try:
                from Backend.core import Crash
                p = Crash.report("issue", text.splitlines()[0][:120], note=text, with_logs=logs, send=False)
                if not Crash.server_url():
                    self.done.emit(False, f"Saved as {p.name}. No JARVIS Server is set (Settings › Phone & server), so it wasn't sent.")
                    return
                Crash.upload_pending()
                err = Crash.last_upload.get("error")
                if err:
                    why = (f"your JARVIS Server ({Crash.server_url()}) isn't reachable - is it running?" if "Connection" in str(err) or "Timeout" in str(err)
                           else f"the server didn't take it ({err})")
                    self.done.emit(False, f"Saved on this PC, but {why} It is sent by itself later.")
                else:
                    self.done.emit(True, f"Sent to your JARVIS Server. Thank you. ({p.stem})")
            except Exception as e:
                self.done.emit(False, f"Couldn't save the report: {e}")
        threading.Thread(target=work, daemon=True, name="report-send").start()

    def _finished(self, ok: bool, msg: str):
        col = "#3fb950" if ok else "#d29922"
        self.status.setText(f"<span style='color:{col}'>{'✓ ' if ok else ''}{msg}</span>"); self.status.show()
        self.adjustSize()
        self.send.setText("Close" if ok else "Try again")
        self.send.setEnabled(True)
        self.text.setReadOnly(False)
        self.send.clicked.disconnect()
        self.send.clicked.connect(self.accept if ok else self._send)
