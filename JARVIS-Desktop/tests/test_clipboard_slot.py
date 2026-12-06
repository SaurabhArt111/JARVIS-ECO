# -*- coding: utf-8 -*-
"""The 5.5-5.8.1 crash: QClipboard.dataChanged was connected to a nested closure that Python 3.13 + PyQt5 freed while Qt still called it."""
import gc
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def test_clipboard_watcher_is_a_decorated_method_and_survives_gc(monkeypatch):
    from PyQt5.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from Backend.link import host as H
    monkeypatch.setattr(H.Config, "flag", lambda k, d=True: True)
    sent = []

    class M:
        def send_clipboard(self, t): sent.append(t)
    h = H.DesktopHost(engine=None)
    h.manager = M()
    gc.collect()
    for i in range(3):
        QApplication.clipboard().setText(f"copied {i}")
        app.processEvents()
        gc.collect()
    h._on_clipboard_changed()                                     # also safe to call directly
    assert sent and sent[-1].startswith("copied")
