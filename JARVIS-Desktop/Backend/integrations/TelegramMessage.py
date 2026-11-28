# -*- coding: utf-8 -*-
"""Kept for older imports. The real work (with focus checks, the mouse fail-safe and honest results) is in Backend/integrations/Messenger.py."""
from Backend.integrations import Messenger


def send_telegram_message(contact_name, message):
    ok, text = Messenger.send("telegram", contact_name, message)
    print(("OK " if ok else "FAILED ") + text)
    return ok
