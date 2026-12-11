# -*- coding: utf-8 -*-
"""The phone's controls as a menu (v5.9.2) - in the tray menu and the island's right-click menu, so the phone is one click away.

Every item runs the same request a person would type (so it goes through the normal checks, logs and phone-side permissions).
"""
from PyQt5.QtWidgets import QAction, QMenu


def _phone():
    try:
        from Backend import link
        m = link.manager()
        st = m.status() if m is not None else {}
        on = [p for p in (st.get("peers") or []) if p.get("online")]
        return (on[0] if on else None), bool(st.get("peers"))
    except Exception:
        return None, False


def fill(menu: QMenu, engine, open_phone_page, source="tray"):
    menu.clear()
    peer, paired = _phone()
    if peer is None:
        a = QAction("No phone connected - open the Phone page" if paired else "Pair a phone…", menu)
        a.triggered.connect(lambda: open_phone_page())
        menu.addAction(a)
        return
    head = QAction(f"{peer.get('name', 'Phone')} · {'same Wi-Fi' if peer.get('route') == 'lan' else 'via server'}", menu)
    head.setEnabled(False)
    menu.addAction(head)
    for text, cmd in (("Ring my phone", "ring my phone"), ("Send clipboard to phone", "send my clipboard to my phone"),
                      ("Phone battery", "what's my phone's battery"), ("Where is my phone?", "where is my phone"),
                      ("Listen through the phone (Walls with Ear)", "listen to phone via wall of ear"),
                      ("Start Barndoor protocol", "activate barndoor protocol")):
        a = QAction(text, menu)
        a.triggered.connect(lambda _=False, c=cmd: engine.submit(c, source, echo=True))
        menu.addAction(a)
    menu.addSeparator()
    a = QAction("Open the Phone page", menu)
    a.triggered.connect(lambda: open_phone_page())
    menu.addAction(a)
