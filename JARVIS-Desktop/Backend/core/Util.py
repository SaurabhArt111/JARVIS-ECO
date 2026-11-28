# -*- coding: utf-8 -*-
"""Small shared text helpers."""
import re

from Backend.core import Config


def strip_wake(text: str) -> str:
    """Remove the wake word and polite filler from the START/END of a request, KEEPING the user's capitalisation
    (notes and reminders should read the way the user said them)."""
    t = (text or "").strip()
    for w in Config.wake_words() + ["hey", "ok", "okay", "yo"]:
        t = re.sub(rf"^(?:hey\s+|ok\s+|okay\s+)?{re.escape(w)}[\s,:.!-]*", "", t, flags=re.I)
    t = re.sub(r"^(?:please|can you|could you|would you|will you|i want you to|i need you to)\s+", "", t, flags=re.I)
    t = re.sub(r"\s+(?:please|for me|now)[.!?]*$", "", t, flags=re.I)
    return t.strip(" .!?,")
