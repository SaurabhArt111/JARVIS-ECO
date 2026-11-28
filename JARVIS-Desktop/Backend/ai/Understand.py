# -*- coding: utf-8 -*-
"""Understand, then act: every action the command reader proposes is checked against the user's own words before anything runs.

A small model is quick but careless. It once turned "reminder for 2:20 continue on Jarvis Android setup" into a 2:00 PM reminder called "2:20"
(it copied the time from Jarvis' previous answer), and "set reminder for 2:00 p.m. to continue on Jarvis Android and dxc control" into a
reminder whose text was "set reminder for 2:00 p.m.". Here the facts are taken from what was actually said:

    times and durations   parsed from the request itself (Backend/productivity/TimeParse.py) - the model's guess is used only if the request
                          has no time and the guess can be found in it
    reminder / task text  the request minus its command words and its time ("continue on Jarvis Android setup"); the model's wording is kept
                          only when its words really come from the request
    note text             the same
    anything missing      Jarvis asks one short question instead of guessing ("What should I remind you about?")

    ground(tool, args, text, now) -> (args, question or "")
"""
import datetime as dt
import re

from Backend.productivity import TimeParse as TP

_LEAD = re.compile(r"^\W*(?:(?:hey|ok|okay|hi)\s+)?(?:jarvis\W+)?(?:please\s+)?(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?(?:go ahead and\s+)?", re.I)
_REMIND = re.compile(r"^(?:(?:set|create|add|make|put|schedule|give)\s+(?:me\s+)?(?:up\s+)?(?:a|an|the|one|my)?\s*)?"
                     r"(?:reminder|remainder|alarm|remind\s+me|remind)(?:\s+(?:for|to|about|that|of|me|on|at|so))*\b\W*", re.I)
_TASK = re.compile(r"^(?:(?:add|create|make|put|new|set)\s+(?:a|an|the)?\s*)?(?:task|to-?do|todo)(?:\s+(?:item|for|to|about|that|called|:))*\b\W*|"
                   r"^(?:add|put)\s+(?=.+\b(?:to|on|in)\s+(?:my\s+)?(?:tasks?|to-?dos?|to-?do list|list)\b)", re.I)
_TASK_TAIL = re.compile(r"\s+(?:to|on|in|into)\s+(?:my\s+|the\s+)?(?:tasks?|to-?dos?|to-?do list|task list|list)\s*$", re.I)
_NOTE = re.compile(r"^(?:(?:make|take|add|create|write|save|jot)\s+(?:down\s+)?(?:a|an|the)?\s*)?(?:new\s+)?note(?:\s+(?:that|to|about|saying|of|:))*\W*|"
                   r"^(?:note|write)\s+down\s+(?:that\s+)?|^remember\s+that\s+", re.I)
_FILLER_START = re.compile(r"^(?:to|that|about|for|of|so|and|then|:|-|,)\s+", re.I)
_TIME_WORDS = re.compile(r"^(?:at|on|by|for|in|around|about)?\s*[\d:.\s]*(?:a\.?m\.?|p\.?m\.?|o'?clock|hours?|minutes?|mins?|today|tonight|tomorrow)?\s*$", re.I)


def _words(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


def grounded(value: str, text: str, need=0.75) -> bool:
    """Do the words of `value` come from `text`? (the model may fix a slip or two, so not all of them have to)"""
    w = [x for x in _words(value) if len(x) > 1]
    if not w:
        return False
    src = set(_words(text))
    return sum(1 for x in w if x in src) / len(w) >= need


def _strip(rest: str, *patterns) -> str:
    s = _LEAD.sub("", (rest or "").strip())
    for p in patterns:
        s = p.sub("", s).strip()
    for _ in range(3):
        s = _FILLER_START.sub("", s).strip()
    s = re.sub(r"\s+", " ", s).strip(" .,;:-")
    return s


def subject_of(text: str, kind: str, now=None) -> tuple:
    """(when or None, has_time, what) - the time and the thing itself, from the request's own words."""
    p = TP.parse(text, now)
    rest = p.rest if p.ok else text
    pats = {"reminder": (_REMIND,), "task": (_TASK, _TASK_TAIL), "note": (_NOTE,)}.get(kind, ())
    what = _strip(rest, *pats)
    if kind == "task":
        what = _TASK_TAIL.sub("", what).strip()
    if _TIME_WORDS.match(what or ""):
        what = ""
    return (p.when if p.ok and p.has_time else None), bool(p.ok and p.has_time), what


_REPEAT = [(re.compile(r"\b(?:every\s+weekday|on\s+weekdays|each\s+weekday|monday\s+to\s+friday)\b", re.I), "weekdays"),
           (re.compile(r"\b(?:every\s*day|daily|each\s+day|every\s+morning|every\s+evening|every\s+night)\b", re.I), "daily"),
           (re.compile(r"\b(?:every\s+week|weekly|each\s+week|every\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b", re.I), "weekly"),
           (re.compile(r"\b(?:every\s+month|monthly|each\s+month)\b", re.I), "monthly")]


def repeat_of(text: str) -> tuple:
    """("daily" | "weekdays" | "weekly" | "monthly" | "", text without those words)."""
    for rx, kind in _REPEAT:
        if rx.search(text or ""):
            keep = re.sub(r"\bevery\s+(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", r"on \1", text, flags=re.I) if kind == "weekly" else text
            return kind, re.sub(r"\s+", " ", rx.sub(" ", keep) if kind != "weekly" or keep == text else keep).strip()
    return "", text


def _iso(w: dt.datetime) -> str:
    return w.isoformat(timespec="minutes")


def _looks_like_command(v: str) -> bool:
    return bool(re.match(r"^\W*(?:set|create|add|make)\b.*\b(?:reminder|task|note)\b|^\W*remind\b|^\W*reminder\b", v or "", re.I))


def ground(tool: str, args: dict, text: str, now=None) -> tuple:
    """Check one proposed action against the request. Returns (args, question) - question is non-empty when something must be asked first."""
    now = now or dt.datetime.now()
    args = dict(args or {})
    act = str(args.get("action", "")).lower()

    if tool == "reminder" and act in ("add", ""):
        rep, plain = repeat_of(text)
        when, has_time, what = subject_of(plain, "reminder", now)
        args["action"] = "add"
        if rep:
            args["repeat"] = rep
        if when is not None:
            args["when"] = _iso(when)                          # the time the user said - never one copied from elsewhere
        elif args.get("when") and not grounded(str(args["when"]), text, 0.5):
            args.pop("when", None)
        model_text = str(args.get("text", ""))
        if what and (not model_text or not grounded(model_text, text) or _looks_like_command(model_text) or _TIME_WORDS.match(model_text)
                     or len(_words(model_text)) < len(_words(what)) * 0.6):
            args["text"] = what
        elif not what and (not model_text or _looks_like_command(model_text) or _TIME_WORDS.match(model_text)):
            args.pop("text", None)
        if not args.get("text"):
            return args, "What should I remind you about?"
        if not args.get("when"):
            return args, f"When should I remind you to {args['text']}?"
        return args, ""

    if tool == "reminder" and act in ("update", "reschedule", "move", "snooze"):
        p = TP.parse(text, now)
        if p.ok and p.has_time:
            args["when"] = _iso(p.when)
        return args, ""

    if tool == "task" and act in ("add", ""):
        p = TP.parse(text, now)
        _, _, what = subject_of(text, "task", now)
        args["action"] = "add"
        title = str(args.get("title", ""))
        if what and (not title or not grounded(title, text) or _looks_like_command(title) or len(_words(title)) < len(_words(what)) * 0.6):
            args["title"] = what
        if p.ok and (p.has_time or p.date_only):
            args["due"] = _iso(p.when) if p.has_time else p.when.date().isoformat()
        elif args.get("due") and not grounded(str(args["due"]), text, 0.5):
            args.pop("due", None)
        if not args.get("title"):
            return args, "What's the task?"
        return args, ""

    if tool == "note" and act in ("add", ""):
        _, _, what = subject_of(text, "note", now)
        args["action"] = "add"
        note = str(args.get("text", ""))
        if what and (not note or not grounded(note, text) or len(_words(note)) < len(_words(what)) * 0.6):
            args["text"] = what
        if not args.get("text"):
            return args, "What should the note say?"
        return args, ""

    if tool == "timer" and act in ("start", ""):
        secs = TP.parse_duration(text)
        if secs:
            args["action"], args["seconds"] = "start", int(secs)
            args.pop("duration", None)
        elif not args.get("duration") and not args.get("seconds"):
            return args, "How long should the timer run?"
        return args, ""

    return args, ""
