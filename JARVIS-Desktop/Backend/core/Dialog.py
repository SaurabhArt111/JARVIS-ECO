# -*- coding: utf-8 -*-
"""Conversation state that every part of Jarvis shares.

Two things used to be missing, and both made Jarvis look forgetful:

1. FOLLOW-UP QUESTIONS.  When Jarvis asks "What should I remind you about?" the next thing you say is the ANSWER,
   not a brand-new command.  `ask()` registers a handler for exactly that.  (Answers are recognised; but if you
   clearly start a new command - "open chrome" - the question is dropped and the command runs.)

2. WHAT WE WERE JUST TALKING ABOUT.  After "remind me to call mom at 5", "reschedule it to 6" must know what *it* is.
   `remember()` records the last reminder / note that was created, shown or changed.
"""
import re
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from Backend.core.Result import Result

CANCEL = re.compile(r"^(?:never ?mind|nevermind|cancel(?: that| it)?|forget (?:it|that)|stop|no thanks|no thank you|skip(?: it)?|leave it|drop it|abort|nothing)$", re.I)
# Things that are clearly a NEW command, so a pending question must not swallow them.
FRESH = re.compile(
    r"^(?:(?:hey |ok |okay )?(?:jarvis|null)\b|open\b|launch\b|close\b|play\b|pause\b|resume\b|search\b|google\b|youtube\b|volume\b|mute\b|unmute\b|"
    r"brightness\b|screenshot\b|take a (?:screenshot|note)\b|set (?:a |an |the )?(?:timer|reminder|volume|brightness|alarm)\b|remind me\b|"
    r"what(?:'s| is| are)\b|whats\b|which\b|who\b|how\b|when\b|where\b|why\b|show\b|list\b|switch to\b|move\b|snap\b|turn (?:on|off|up|down)\b|"
    r"tell me\b|make a note\b|add a (?:note|reminder)\b|read\b|lock\b|do i\b|did i\b|have i\b|is there\b|are there\b|check\b|reschedule\b|postpone\b|snooze\b)", re.I)


@dataclass
class Pending:
    handler: Callable
    expires: float
    label: str = ""
    secret: bool = False              # the answer is a PIN: never shown, logged or remembered


class Dialog:
    TTL = 120.0

    def __init__(self):
        self._lock = threading.Lock()
        self._pending: Optional[Pending] = None
        self.last = {}                 # {"kind": "reminder"|"note", "reminder": id, "note": id}
        self.last_ts = 0.0
        self.last_action = ""          # one plain sentence about the last thing Jarvis DID (fed to every AI)

    # ------------------------------------------------------------ follow-up questions
    def ask(self, handler, label="", ttl=None, secret=False):
        with self._lock:
            self._pending = Pending(handler, time.time() + (ttl or self.TTL), label, secret)

    def waiting_secret(self) -> bool:
        with self._lock:
            p = self._pending
            return bool(p and p.secret and p.expires > time.time())

    def clear(self):
        with self._lock:
            self._pending = None

    def waiting(self) -> Optional[str]:
        """Label of the question Jarvis is waiting on (None when nothing is pending)."""
        with self._lock:
            p = self._pending
            return p.label if p and p.expires > time.time() else None

    def resume(self, raw: str, ctx) -> Optional[Result]:
        """Return a Result if `raw` answered the pending question; None when it did not (a new command)."""
        with self._lock:
            p, self._pending = self._pending, None
        if not p or p.expires < time.time():
            return None
        t = (raw or "").strip(" .!?,").lower()
        if CANCEL.match(t):
            return Result("Okay, I've dropped that.", icon="x-circle", kind="chat")
        if FRESH.match(t) and not p.secret:
            return None
        return p.handler(raw, ctx)

    # ------------------------------------------------------------ what we were just talking about
    FRESH_SECS = 15 * 60       # "it" / "that" only refers to something from the last 15 minutes

    def fresh(self) -> bool:
        return bool(self.last.get("kind")) and time.time() - self.last_ts < self.FRESH_SECS

    def remember(self, kind: str, item_id: str, action: str = ""):
        self.last = {**self.last, "kind": kind, kind: item_id}
        self.last_ts = time.time()
        if action:
            self.last_action = action

    def note_action(self, sentence: str):
        self.last_action = sentence
