# -*- coding: utf-8 -*-
"""Time-aware greetings: "Good morning, sir." / "Still up, sir? It's quite late." - decided by the clock, never by an AI,
so it works offline and instantly.

    00:00-03:59  late night        04:00-04:59  very early         05:00-11:59  morning
    12:00-16:59  afternoon         17:00-20:59  evening            21:00-23:59  night
"""
import datetime as dt
import random
import re
from typing import Optional

from Backend.core import Config
from Backend.productivity import TimeParse as TP


def period(now: Optional[dt.datetime] = None) -> str:
    h = (now or dt.datetime.now()).hour
    if h < 4:
        return "late_night"
    if h < 5:
        return "early"
    if h < 12:
        return "morning"
    if h < 17:
        return "afternoon"
    if h < 21:
        return "evening"
    return "night"


def address(name: Optional[str] = None) -> str:
    n = (name or Config.username() or "Sir").strip()
    return n.lower() if n.lower() == "sir" else n


_LINES = {
    "late_night": ["Hello, {a}. You're up late. Is everything alright?", "It's quite late, {a}. I'm here if you need me.",
                   "Burning the midnight oil, {a}? I'm ready when you are."],
    "early": ["Good early morning, {a}. You're up before the sun.", "Hello, {a}. Up very early today. How can I help?"],
    "morning": ["Good morning, {a}.", "Good morning, {a}. Ready when you are.", "Morning, {a}. What shall we do first?"],
    "afternoon": ["Good afternoon, {a}.", "Good afternoon, {a}. How can I help?", "Hello, {a}. Hope the afternoon is going well."],
    "evening": ["Good evening, {a}.", "Good evening, {a}. How can I help?", "Hello, {a}. Winding down, or still working?"],
    "night": ["Good evening, {a}. It's getting late.", "Hello, {a}. Working late tonight?", "Good night owl hours, {a}. I'm here if you need me."],
}


def greeting(now: Optional[dt.datetime] = None, name: Optional[str] = None) -> str:
    return random.choice(_LINES[period(now)]).format(a=address(name))


def icon(now: Optional[dt.datetime] = None) -> str:
    return "sun" if period(now) in ("morning", "afternoon", "early") else "moon"


def startup_message(scheduler=None, now: Optional[dt.datetime] = None) -> str:
    """The greeting plus one useful line: what is coming up today."""
    now = now or dt.datetime.now()
    text = greeting(now)
    if scheduler is not None:
        try:
            today = [r for r in scheduler.upcoming() if dt.datetime.fromisoformat(r["when"]).date() == now.date()]
        except Exception:
            today = []
        if today:
            nxt = today[0]
            when = TP.nice(dt.datetime.fromisoformat(nxt["when"]), now)
            text += (f" You have {len(today)} reminders today. The next is {nxt['text']}, {when}." if len(today) > 1
                     else f" You have a reminder today: {nxt['text']}, {when}.")
    return text


_HELLO = re.compile(r"^(?:hello|hi+|hey+|yo|hola|namaste|heya|howdy|hello there|hi there|hey there|good (?:morning|afternoon|evening)|gm|morning|evening)(?: there| jarvis| null| sir| buddy)?$")
_BYE = re.compile(r"^(?:good ?night|gn|night night|nighty night|sleep well)(?: jarvis| null| sir)?$")


def reply_to(text: str, now: Optional[dt.datetime] = None) -> Optional[str]:
    """If `text` is just a greeting, the right reply for the time of day; otherwise None."""
    t = (text or "").strip(" .!?,").lower()
    if _BYE.match(t):
        return f"Good night, {address()}. Rest well. I'll be here when you need me."
    if _HELLO.match(t):
        return greeting(now)
    return None
