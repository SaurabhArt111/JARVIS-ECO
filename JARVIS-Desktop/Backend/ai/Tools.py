# -*- coding: utf-8 -*-
"""The hands of the assistant. The chat AI is the ONE brain: it hears what you said, fixes speech-to-text slips, decides what
to do and calls these tools (several in one go if you asked for several things). Nothing here decides anything - each tool
does one job and reports back what really happened, and the AI words the answer.

Every tool takes a dict of arguments and returns an `Outcome`:
    ok     - did it work
    text   - a short, factual note for the AI (never shown verbatim)
    result - the `Result` the UI shows (card, icon, links, goto ...)
    info   - True when the AI needs the data to write its answer (lists, weather, search results ...)

Safety (see Backend.core.Safety): nothing here deletes anything; terminals, Jarvis itself and the Windows folder are never closed,
typed into or searched.
"""
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from typing import Optional

from Backend.productivity import Agenda, Notes, Scheduler as Sch, Tasks, TimeParse as TP
from Backend.system import Automation, SystemControl as SC, WindowControl as WC
from Backend.core import Config, Safety
from Backend.core.Config import CONTENT_DIR, log
from Backend.core.Result import Result

IS_WIN = sys.platform == "win32"


@dataclass
class Outcome:
    ok: bool
    text: str
    result: Optional[Result] = None
    info: bool = False

    def to_model(self, limit=1400) -> str:
        t = self.text if self.ok else ("FAILED: " + self.text)
        return t if len(t) <= limit else t[:limit - 1] + "…"


def _res(r: Result, info=False, extra_text="") -> Outcome:
    """Wrap a Result produced by the existing executors."""
    if r is None:
        return Outcome(False, "Nothing happened.")
    if r.kind == "blocked":
        return Outcome(False, f"BLOCKED for safety: {r.text} Tell the user plainly and do not try again.", r)
    txt = r.text + (" " + extra_text if extra_text else "")
    if (r.card or {}).get("type") == "browse":
        txt += " (The website opens in the browser in a few seconds.)"
    return Outcome(r.ok, txt, r, info)


def _fail(text, icon="alert-triangle") -> Outcome:
    return Outcome(False, text, Result.error(text, icon=icon))


def _a(args, *names, default=""):
    for n in names:
        v = args.get(n)
        if v not in (None, ""):
            return str(v).strip() if not isinstance(v, (int, float, bool)) else v
    return default


# ============================================================================= time helpers
def _iso(s: str) -> Optional[dt.datetime]:
    s = (s or "").strip().replace(" ", "T", 1) if re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d", (s or "").strip()) else (s or "").strip()
    try:
        return dt.datetime.fromisoformat(s).replace(second=0, microsecond=0, tzinfo=None)
    except Exception:
        return None


def parse_when(s: str, now=None):
    """(datetime|None, problem|None). Accepts ISO ('2026-10-16T15:30') or natural language ('5 pm', 'tomorrow at 7', 'in 20 minutes')."""
    now = now or dt.datetime.now()
    s = (s or "").strip()
    if not s:
        return None, "I need a time for that."
    if re.search(r"\byesterday\b|\blast (?:night|week|month|year)\b|\bago\b", s, re.I):
        return None, f"“{s}” is in the past."
    w = _iso(s)
    if w is None:
        p = TP.parse(s, now)
        if not p.ok:
            return None, f"I couldn't understand the time “{s}”."
        if p.date_only or not p.has_time:
            return None, "I need a clock time as well as the day."
        w = p.when
    if w < now - dt.timedelta(minutes=1):
        return None, f"{TP.nice(w, now)} has already passed."
    if w < now:
        w = now + dt.timedelta(minutes=1)
    return w, None


def _day(s: str, now=None) -> Optional[dt.date]:
    now = now or dt.datetime.now()
    s = (s or "").strip().lower()
    if s in ("", "all", "any", "upcoming"):
        return None
    if s == "today":
        return now.date()
    if s == "tomorrow":
        return now.date() + dt.timedelta(days=1)
    if s == "yesterday":
        return now.date() - dt.timedelta(days=1)
    try:
        return dt.date.fromisoformat(s[:10])
    except ValueError:
        pass
    p = TP.parse(s, now)
    return p.when.date() if p.ok else None


def _clock(s: str):
    """'15:30' / '3:30 pm' -> (15, 30) or None."""
    s = (s or "").strip()
    if not s:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", s)
    if m:
        return int(m.group(1)), int(m.group(2))
    p = TP.parse("at " + s)
    return (p.when.hour, p.when.minute) if p.ok and p.has_time else None


# ================================================================================ reminders
def _rem_line(r, now):
    w = dt.datetime.fromisoformat(r["when"])
    state = "cancelled" if r.get("cancelled") else ("finished" if r.get("done") else "pending")
    return f"id={r['id']} | {r['text']} | {TP.nice(w, now)} | {state}"


def _items_card(title, icon, items):
    return {"type": "items", "title": title, "icon": icon, "items": items[:8]}


def _rem_card(rems, title, now, icon="bell", calendar=False):
    items = [{"text": r["text"], "sub": TP.nice(dt.datetime.fromisoformat(r["when"]), now) + (" · done" if r.get("done") else "")} for r in rems[:6]]
    if calendar:
        return {"type": "calendar", "title": title, "date": now.date().isoformat(), "items": items,
                "marks": sorted({r["when"][:10] for r in rems})}
    return {"type": "items", "title": title, "icon": icon, "items": items}


def _find_reminder(args, sched):
    rid = _a(args, "id", "reminder_id")
    if rid:
        r = sched.get_reminder(rid)
        if r:
            return r, None
    pend = sched.upcoming()
    q = _a(args, "query", "text_match", "which")
    if q and q.lower() not in ("it", "last", "latest", "that", "this", "the reminder"):
        qw = Notes._words(q)
        scored = sorted(((len(qw & Notes._words(r["text"])), r) for r in pend + sched.recent_done(10)), key=lambda p: p[0], reverse=True)
        if scored and scored[0][0] > 0:
            return scored[0][1], None
        return None, f"I couldn't find a reminder matching “{q}”."
    if len(pend) == 1:
        return pend[0], None
    if pend:
        allr = [r for r in sched.all_reminders() if not r.get("done")]
        last = max(allr, key=lambda r: r.get("created", "")) if allr else None
        if last:
            return last, None
    done = sched.recent_done(1)
    if done:
        return done[0], None
    return None, "You don't have any reminders."


def t_reminder(args, ctx) -> Outcome:
    sched = ctx.scheduler
    act = _a(args, "action", default="list").lower()
    now = dt.datetime.now()
    if act == "add":
        text = re.sub(r"^(?:to|that)\s+", "", _a(args, "text", "message", "what"), flags=re.I).strip()
        if not text:
            return _fail("What should I remind you about?", "bell")
        when, why = parse_when(_a(args, "when", "time", "at"), now)
        if not when:
            return _fail(why or "I need a time for that.", "bell")
        for r in sched.upcoming():                                  # never double-book the same thing if the AI retries
            if r["text"].lower() == text.lower() and r["when"] == when.isoformat(timespec="minutes"):
                return Outcome(True, f"That reminder already exists (id={r['id']}): {text}, {TP.nice(when, now)}.",
                               Result(f"Reminder is already set for {TP.nice(when, now)}.", icon="bell", card=_rem_card([r], "Reminder", now)))
        rep = Sch.clean_repeat(_a(args, "repeat", "recurrence"))
        item = sched.add_reminder(when, text, repeat=rep)
        rep_txt = f", repeating {Sch.REPEAT_NAMES[rep].lower()}" if rep else ""
        ctx.dialog.note_action(f"set reminder '{text}' for {TP.nice(when, now)}{rep_txt}") if hasattr(ctx, "dialog") else None
        return Outcome(True, f"Reminder saved (id={item['id']}): {text}, {TP.nice(when, now)}{rep_txt}.",
                       Result(f"Reminder set for {TP.nice(when, now)}{rep_txt}: {text}.", icon="bell", card=_rem_card([item], "Reminder set", now)))
    if act in ("update", "reschedule", "edit", "move", "snooze"):
        r, why = _find_reminder(args, sched)
        if not r:
            return _fail(why, "bell")
        did = []
        if _a(args, "when", "time", "at"):
            when, why = parse_when(_a(args, "when", "time", "at"), now)
            if not when:
                return _fail(why, "bell")
            r = sched.reschedule(r["id"], when) or r
            did.append(f"moved to {TP.nice(when, now)}")
        if _a(args, "text", "new_text"):
            r = sched.set_text(r["id"], _a(args, "text", "new_text")) or r
            did.append("text changed")
        if _a(args, "repeat", "recurrence"):
            r = sched.update_reminder(r["id"], repeat=_a(args, "repeat", "recurrence")) or r
            did.append("repeat changed")
        if not did:
            return _fail("Tell me the new time or the new wording.", "bell")
        return Outcome(True, f"Reminder “{r['text']}” {' and '.join(did)}.", Result(f"Done - {' and '.join(did)}.", icon="bell", card=_rem_card([r], "Reminder updated", now)))
    if act in ("done", "complete", "finish"):
        r, why = _find_reminder(args, sched)
        if not r:
            return _fail(why, "bell")
        sched.mark_done(r["id"])
        return Outcome(True, f"Marked “{r['text']}” as done.", Result(f"Marked “{r['text']}” as done.", icon="check-circle"))
    if act in ("cancel", "remove", "delete"):
        r, why = _find_reminder(args, sched)
        if not r:
            return _fail(why, "bell")
        sched.cancel(r["id"])            # flagged, never deleted
        return Outcome(True, f"Cancelled “{r['text']}” (kept in your reminders file, nothing was erased).", Result(f"Cancelled “{r['text']}”.", icon="bell"))
    # ---- list / check
    day, tm = _day(_a(args, "day", "date"), now), _clock(_a(args, "time"))
    q = _a(args, "query")
    include_done = str(_a(args, "include_done", default="false")).lower() in ("true", "1", "yes")
    rems = [r for r in sched.all_reminders() if not r.get("cancelled") and (include_done or not r.get("done"))]
    done_today = [r for r in sched.all_reminders() if r.get("done") and not r.get("cancelled") and day and r["when"][:10] == day.isoformat()]
    if day:
        rems = [r for r in rems if r["when"][:10] == day.isoformat()]
    if q:
        qw = Notes._words(q)
        rems = [r for r in rems if qw & Notes._words(r["text"])] if qw else rems
    exact = [r for r in rems if tm and dt.datetime.fromisoformat(r["when"]).hour == tm[0] and dt.datetime.fromisoformat(r["when"]).minute == tm[1]]
    when_txt = (f" on {day.strftime('%A %d %B')}" if day and day != now.date() else (" today" if day else "")) + (f" at {dt.time(*tm).strftime('%I:%M %p').lstrip('0')}" if tm else "")
    if tm:
        if exact:
            return Outcome(True, f"YES - {len(exact)} reminder(s){when_txt}:\n" + "\n".join(_rem_line(r, now) for r in exact),
                           Result(f"Yes - {exact[0]['text']} at {dt.time(*tm).strftime('%I:%M %p').lstrip('0')}.", icon="bell", card=_rem_card(exact, "Reminder", now)), True)
        near = [r for r in rems][:6]
        msg = f"NO reminder{when_txt}." + (" Other reminders that day:\n" + "\n".join(_rem_line(r, now) for r in near) if near else " No other reminders that day.")
        if done_today:
            msg += f"\n({len(done_today)} reminder(s) that day already fired.)"
        return Outcome(True, msg, Result(f"No reminder{when_txt}.", icon="bell", card=_rem_card(near, "Other reminders", now) if near else None), True)
    if not rems:
        extra = f" ({len(done_today)} already fired.)" if done_today else ""
        return Outcome(True, f"No {'matching ' if q else ''}reminders{when_txt}.{extra}", Result(f"No reminders{when_txt}.", icon="bell"), True)
    top = rems[:12]
    return Outcome(True, f"{len(rems)} reminder(s){when_txt}:\n" + "\n".join(_rem_line(r, now) for r in top),
                   Result(f"You have {len(rems)} reminder{'s' if len(rems) != 1 else ''}{when_txt}.", icon="bell", card=_rem_card(top, "Reminders", now, calendar=True)), True)


# ===================================================================================== notes
def _note_line(n):
    t = dt.datetime.fromisoformat(n["created"]).strftime("%d %b %I:%M %p").lstrip("0") if n.get("created") else ""
    return f"id={n['id']} | {n['text']} | saved {t}" + (f" | linked reminder {n['reminder_id']}" if n.get("reminder_id") else "")


def _find_note(args):
    nid = _a(args, "id", "note_id")
    if nid and Notes.get(nid):
        return Notes.get(nid), None
    q = _a(args, "query")
    if q and q.lower() not in ("it", "last", "latest", "that", "this", "the note"):
        hits = Notes.find(q)
        return (hits[0], None) if hits else (None, f"I couldn't find a note about “{q}”.")
    last = Notes.latest(1)
    return (last[0], None) if last else (None, "You don't have any notes yet.")


def t_note(args, ctx) -> Outcome:
    act = _a(args, "action", default="list").lower()
    now = dt.datetime.now()
    if act == "add":
        text = _a(args, "text", "content")
        if not text:
            return _fail("What should the note say?", "file-text")
        rid, nice = None, ""
        if _a(args, "remind_at", "when"):
            when, why = parse_when(_a(args, "remind_at", "when"), now)
            if not when:
                return _fail(why, "bell")
            rem = ctx.scheduler.add_reminder(when, text)
            rid, nice = rem["id"], f" and a reminder for {TP.nice(when, now)}"
        n = Notes.add(text, rid)
        if rid:
            Notes.link_reminder(n["id"], rid)
        return Outcome(True, f"Note saved (id={n['id']}){nice}: {text}",
                       Result(f"Note saved{nice}.", icon="file-text", card={"type": "items", "title": "Note saved", "icon": "file-text", "items": [{"text": text, "sub": "just now"}]}))
    if act in ("edit", "replace", "update"):
        n, why = _find_note(args)
        if not n:
            return _fail(why, "file-text")
        new = _a(args, "text", "content")
        if not new:
            return _fail("What should the note say now?", "file-text")
        Notes.edit(n["id"], new)
        return Outcome(True, f"Note updated (the old wording is kept in its history): {new}", Result("Note updated.", icon="file-text",
                       card={"type": "items", "title": "Note updated", "icon": "file-text", "items": [{"text": new, "sub": "edited just now"}]}))
    if act in ("append", "add_to"):
        n, why = _find_note(args)
        if not n:
            return _fail(why, "file-text")
        extra = _a(args, "text", "content")
        if not extra:
            return _fail("What should I add to the note?", "file-text")
        Notes.append(n["id"], extra)
        n2 = Notes.get(n["id"])
        return Outcome(True, f"Added to the note: {n2['text']}", Result("Added to the note.", icon="file-text",
                       card={"type": "items", "title": "Note updated", "icon": "file-text", "items": [{"text": n2["text"], "sub": "edited just now"}]}))
    if act in ("remind", "to_reminder"):
        n, why = _find_note(args)
        if not n:
            return _fail(why, "file-text")
        when, why = parse_when(_a(args, "remind_at", "when"), now)
        if not when:
            return _fail(why, "bell")
        rem = ctx.scheduler.add_reminder(when, n["text"])
        Notes.link_reminder(n["id"], rem["id"])
        return Outcome(True, f"Reminder set for that note at {TP.nice(when, now)}.", Result(f"Reminder set for {TP.nice(when, now)}.", icon="bell"))
    # list / search
    q = _a(args, "query")
    notes = Notes.find(q) if q else Notes.latest(int(_a(args, "limit", default=8) or 8))
    if not notes:
        return Outcome(True, "No notes." if not q else f"No notes about “{q}”.", Result("You have no notes yet." if not q else f"No notes about {q}.", icon="file-text"), True)
    total = len(Notes.all_notes())
    return Outcome(True, f"{len(notes)} note(s) shown, {total} in total (newest first):\n" + "\n".join(_note_line(n) for n in notes[:12]),
                   Result(f"You have {total} note{'s' if total != 1 else ''}.", icon="file-text",
                          card={"type": "items", "title": "Notes", "icon": "file-text", "items": [{"text": n["text"], "sub": ""} for n in notes[:6]]}), True)


# ====================================================================================== tasks & agenda
def _task_due(s, now):
    """(due string | None, problem | None): '' for none, 'YYYY-MM-DD' for a day, 'YYYY-MM-DDTHH:MM' for a day and time."""
    s = (s or "").strip()
    if not s:
        return "", None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return s, None
    w = _iso(s)
    if w:
        return w.isoformat(timespec="minutes"), None
    p = TP.parse(s, now)
    if not p.ok:
        return None, f"I couldn't understand the date “{s}”."
    return (p.when.isoformat(timespec="minutes") if p.has_time and not p.date_only else p.when.date().isoformat()), None


def _task_line(t, now):
    due = t.get("due") or ""
    when = "" if not due else (" | due " + (TP.nice(dt.datetime.fromisoformat(due), now) if len(due) > 10 else dt.date.fromisoformat(due).strftime("%a %d %b")))
    return f"id={t['id']} | {t['title']}{when} | {t.get('priority', 'normal')} priority | {'done' if t.get('status') == 'done' else 'open'}" + (f" | list {t['list']}" if t.get("list") else "")


def _find_task(args):
    tid = _a(args, "id", "task_id")
    if tid:
        t = Tasks.get(tid)
        if t and not t.get("deleted"):
            return t, None
    q = _a(args, "query", "title_match", "which")
    if q and q.lower() not in ("it", "last", "latest", "that", "this", "the task"):
        hits = Tasks.find(q, include_done=True)
        return (hits[0], None) if hits else (None, f"I couldn't find a task matching “{q}”.")
    op = Tasks.open_tasks()
    if len(op) == 1:
        return op[0], None
    allt = Tasks.all_tasks()
    return (max(allt, key=lambda t: t.get("created", "")), None) if allt else (None, "You don't have any tasks.")


def t_task(args, ctx) -> Outcome:
    act = _a(args, "action", default="list").lower()
    now = dt.datetime.now()
    if act == "add":
        title = _a(args, "title", "text", "task")
        if not title:
            return _fail("What is the task?", "check-square")
        due, why = _task_due(_a(args, "due", "when", "date"), now)
        if due is None:
            return _fail(why, "check-square")
        for t in Tasks.open_tasks():
            if t["title"].lower() == title.lower() and (t.get("due") or "") == due:
                return Outcome(True, f"That task already exists (id={t['id']}): {title}.", Result("That task is already on your list.", icon="check-square"))
        t = Tasks.add(title, due, _a(args, "notes", "details"), _a(args, "priority", default="normal").lower(), _a(args, "list", "project"))
        return Outcome(True, f"Task added (id={t['id']}): {_task_line(t, now)}.", Result(f"Added “{title}” to your tasks.", icon="check-square"))
    if act in ("done", "complete", "finish", "check"):
        t, why = _find_task(args)
        if not t:
            return _fail(why, "check-square")
        Tasks.set_done(t["id"], True)
        return Outcome(True, f"Marked “{t['title']}” as done.", Result(f"Done - “{t['title']}” is checked off.", icon="check-circle"))
    if act in ("reopen", "undo", "uncheck"):
        t, why = _find_task(args)
        if not t:
            return _fail(why, "check-square")
        Tasks.set_done(t["id"], False)
        return Outcome(True, f"Reopened “{t['title']}”.", Result(f"“{t['title']}” is open again.", icon="check-square"))
    if act in ("update", "edit", "change", "move", "reschedule"):
        t, why = _find_task(args)
        if not t:
            return _fail(why, "check-square")
        due = None
        if _a(args, "due", "when", "date"):
            due, why = _task_due(_a(args, "due", "when", "date"), now)
            if due is None:
                return _fail(why, "check-square")
        t2 = Tasks.update(t["id"], _a(args, "title", "text", "new_title") or None, due, _a(args, "notes", "details") or None,
                          _a(args, "priority").lower() or None, _a(args, "list", "project") or None)
        return Outcome(True, f"Task updated: {_task_line(t2, now)}.", Result("Task updated.", icon="check-square"))
    if act in ("cancel", "remove", "delete"):
        return _fail("I don't delete tasks. You can tick it off as done, or remove it yourself on the Productivity page.", "check-square")
    which = _a(args, "filter", "status", "day", default="open").lower()
    q = _a(args, "query")
    tasks = Tasks.all_tasks()
    today = now.date()
    if which in ("done", "completed", "finished"):
        tasks = [t for t in tasks if t.get("status") == "done"]
    elif which == "overdue":
        tasks = Tasks.overdue(today)
    elif which == "today":
        tasks = Tasks.due_on(today)
    elif which == "tomorrow":
        tasks = Tasks.due_on(today + dt.timedelta(days=1))
    elif which != "all":
        tasks = Tasks.open_tasks()
    if _a(args, "list", "project"):
        tasks = [t for t in tasks if t.get("list", "").lower() == _a(args, "list", "project").lower()]
    if q:
        hits = {t["id"] for t in Tasks.find(q, include_done=True)}
        tasks = [t for t in tasks if t["id"] in hits]
    tasks = sorted(tasks, key=Tasks.sort_key)
    c = Tasks.counts(today)
    if not tasks:
        return Outcome(True, "No matching tasks.", Result("No tasks to show.", icon="check-square"), True)
    return Outcome(True, f"{len(tasks)} task(s) ({c['open']} open, {c['overdue']} overdue):\n" + "\n".join(_task_line(t, now) for t in tasks[:15]),
                   Result(f"You have {c['open']} open task{'s' if c['open'] != 1 else ''}" + (f", {c['overdue']} overdue." if c["overdue"] else "."), icon="check-square",
                          card={"type": "items", "title": "Tasks", "icon": "check-square",
                                "items": [{"text": t["title"], "sub": (t.get("due") or "")[:16].replace("T", " ") + (" · done" if t.get("status") == "done" else "")} for t in tasks[:6]]}), True)


def t_agenda(args, ctx) -> Outcome:
    """What is on the schedule: reminders, tasks with a due date and timers, for a day or the next days."""
    now = dt.datetime.now()
    day = _day(_a(args, "day", "date", default="today"), now) or now.date()
    days = max(1, min(14, int(_a(args, "days", default=1) or 1)))
    out = []
    for i in range(days):
        d = day + dt.timedelta(days=i)
        es = Agenda.day(ctx.scheduler, d, include_done=False)
        out.append((d, es))
    late = Agenda.overdue(ctx.scheduler, now) if day <= now.date() else []
    lines = []
    for d, es in out:
        lines.append(d.strftime("%A %d %b") + (" (today)" if d == now.date() else "") + ":" + ("" if es else " nothing scheduled"))
        for e in es:
            lines.append(f"  {'all day' if e['all_day'] else e['when'].strftime('%H:%M')} - {e['kind']}: {e['title']}" + (f" (repeats {e['repeat']})" if e["repeat"] else ""))
    for e in late:
        lines.append(f"  overdue task: {e['title']} (due {e['when'].date().isoformat()})")
    total = sum(len(es) for _, es in out) + len(late)
    spoken = "Nothing is scheduled." if not total else f"You have {total} thing{'s' if total != 1 else ''} on the schedule."
    return Outcome(True, "\n".join(lines), Result(spoken, icon="calendar", card={"type": "items", "title": "Schedule", "icon": "calendar",
                   "items": [{"text": e["title"], "sub": ("all day" if e["all_day"] else e["when"].strftime("%a %H:%M"))} for _, es in out for e in es][:6]}), True)


# ====================================================================================== timers
def t_timer(args, ctx) -> Outcome:
    from Backend.productivity import Scheduler as S
    act = _a(args, "action", default="start").lower()
    if act == "start":
        secs = args.get("seconds")
        if not isinstance(secs, (int, float)) or secs <= 0:
            d = _a(args, "duration", "time", "for")
            secs = S.parse_duration(str(d)) if d else None
            if not secs and str(d).strip().isdigit():
                secs = int(d) * 60
        if not secs:
            return _fail("For how long? Say something like five minutes.", "clock")
        secs = int(secs)
        label = _a(args, "label", default="Timer")
        tm = ctx.scheduler.add_timer(secs, label)
        h, rem = divmod(secs, 3600)
        mi, s = divmod(rem, 60)
        pl = lambda n, w: f"{n} {w}" + ("" if n == 1 else "s")
        nice = " ".join(p for p in (pl(h, "hour") if h else "", pl(mi, "minute") if mi else "", pl(s, "second") if s else "") if p)
        return Outcome(True, f"{label} started for {nice}.", Result(f"Timer set for {nice}.", icon="clock", card={"type": "timer", "seconds": secs, "ends": tm["ends"], "label": label}))
    if act in ("stop", "cancel"):
        n = ctx.scheduler.stop_timers()
        return Outcome(True, "Timer stopped." if n else "No timer was running.", Result("Timer stopped." if n else "There's no timer running.", icon="clock"))
    ts = ctx.scheduler.active_timers()
    if not ts:
        return Outcome(True, "No timers are running.", Result("No timers are running.", icon="clock"), True)
    left = int(ts[0]["ends"] - time.time())
    return Outcome(True, f"{ts[0]['label']}: {left // 60} minutes and {left % 60} seconds left.",
                   Result(f"{left // 60} minutes and {left % 60} seconds left.", icon="clock",
                          card={"type": "timer", "seconds": ts[0]["seconds"], "ends": ts[0]["ends"], "label": ts[0]["label"]}), True)


# ====================================================================== apps / web / media
def t_open(args, ctx) -> Outcome:
    target = _a(args, "target", "app", "name", "url", "path")
    if not target:
        return _fail("What should I open?", "external-link")
    if Safety.is_protected_path(target):
        return Outcome(False, "BLOCKED for safety: " + Safety.protected_path_reason(target), Result(Safety.protected_path_reason(target), ok=False, icon="shield", kind="blocked"))
    where = _a(args, "in_app", "in", "with", "browser")
    return _res(Automation.open_app(f"{target} in {where}" if where else target))


def t_close(args, ctx) -> Outcome:
    app = _a(args, "app", "target", "name")
    if not app:
        return _fail("Which app should I close?", "x-circle")
    if Safety.is_terminal_process(app) or app.lower() in ("terminal", "command prompt", "console", "shell", "powershell", "windows terminal", "cmd", "the terminal"):
        why = Safety.protected_reason(app) or Safety.protected_reason("cmd")          # (spoken names like "command prompt" are not process names)
        return Outcome(False, "BLOCKED for safety: " + why, Result(why, ok=False, icon="shield", kind="blocked"))
    return _res(Automation.close_app(app))


def t_play(args, ctx) -> Outcome:
    q = _a(args, "query", "song", "what")
    if not q:
        return _fail("What should I play?", "play-circle")
    where = _a(args, "where", "on", "app")
    try:
        n = int(args.get("pick") or 0)
    except (TypeError, ValueError):
        n = 0
    if n:                                                  # "play the 4th one" of a search: pick that result
        from Backend.core import Followups
        kind, items = Followups.items()
        lst = items if (kind == "music" and items) else Automation.youtube_results(q, max(10, n))
        if lst and not items:
            Followups.remember_list("music", lst)
        it = lst[(len(lst) if n < 0 else n) - 1] if lst and abs(n) <= len(lst) else None
        if it and it.get("url"):
            return _res(Automation.play_url(it["title"], it["url"]))
        if it:
            q = it.get("query") or it.get("title") or q
    return _res(Automation.play(f"{q} on {where}" if where else q))


def t_find_songs(args, ctx) -> Outcome:
    """A numbered list of songs / videos (YouTube) - so "play the 4th" can follow."""
    q = _a(args, "query", "what", "artist")
    if not q:
        return _fail("Which songs should I look for?", "music")
    lst = Automation.youtube_results(q, 10)
    if not lst:
        return _fail("I couldn't reach YouTube to look that up.", "music")
    from Backend.core import Followups
    Followups.remember_list("music", lst)
    lines = [f"{i}. {it['title']}" + (f" - {it['channel']}" if it.get("channel") else "") for i, it in enumerate(lst, 1)]
    return Outcome(True, "Results (numbered; the user can say 'play the 4th'):\n" + "\n".join(lines),
                   Result(f"Top results for {q}. Say 'play the 2nd one' to play one.", icon="music",
                          card=_items_card(f"Songs: {q}", "music", [{"text": f"{i}. {it['title']}", "sub": it.get("channel", "")} for i, it in enumerate(lst, 1)])))


def t_places(args, ctx) -> Outcome:
    """Places near the user (or near a named place) within a radius, ranked by rating, price and distance."""
    from Backend.ai import Places
    what = _a(args, "what", "query", "place")
    try:
        radius = float(str(args.get("radius_km") or 5).split()[0])
    except ValueError:
        radius = 5.0
    res = Places.search(what, radius, _a(args, "sort", default="best"), _a(args, "price"), _a(args, "near"))
    text = Places.summary(res, what or "places")
    if not res.get("ok"):
        return _fail(text, "map-pin")
    card = _items_card(f"{(what or 'Places').title()} · {res['radius_km']:g} km", "map-pin",
                       [{"text": f"{i}. {it['title']}", "sub": " · ".join(x for x in (f"{it['km']} km", f"{it['rating']}★" if it.get('rating') else "", it.get('price') or "") if x)}
                        for i, it in enumerate(res["items"], 1)])
    r = Result(text.split("\n")[0] if res["items"] else text, icon="map-pin", card=card)
    r.extra["links"] = [{"label": it["title"][:28], "url": it["url"]} for it in res["items"][:3]]
    return Outcome(True, text, r)


def t_location(args, ctx) -> Outcome:
    """Where am I / where is my phone, and live location sharing (groups with other people, through the JARVIS Server)."""
    from Backend.link import location as L
    act = _a(args, "action", default="where_is_phone").lower().replace(" ", "_")
    if act in ("where_is_phone", "phone", "find_phone"):
        pos = L.phone()
        if pos.get("lat") is None:
            return _fail(pos.get("error") or "Your phone isn't connected, so I can't ask it where it is.", "map-pin")
        text = L.describe(pos, "Your phone")
        r = Result(text, icon="map-pin"); r.extra["links"] = [{"label": "Open map", "url": L.maps_link(pos["lat"], pos["lon"])}]
        return Outcome(True, text, r)
    if act in ("where_am_i", "here", "my_location"):
        pos = L.best()
        text = L.describe(pos)
        if pos.get("lat") is None:
            return _fail(text, "map-pin")
        r = Result(text, icon="map-pin"); r.extra["links"] = [{"label": "Open map", "url": L.maps_link(pos["lat"], pos["lon"])}]
        return Outcome(True, text, r)
    if act in ("start_sharing", "share"):
        try:
            minutes = int(args.get("minutes") or 60)
        except ValueError:
            minutes = 60
        code = _a(args, "code") or Config.get("LocationGroup", "")
        try:
            g = L.Group(code) if code else L.Group.create()
            pos = L.best()
            if pos.get("lat") is None:
                return _fail("I couldn't get a location to share.", "map-pin")
            n = g.share(pos, minutes)
            Config.save({"LocationGroup": g.pretty_code, "LocationSharingUntil": str(int(time.time() + minutes * 60))})
        except Exception as e:
            return _fail(f"Live location couldn't start: {e}", "map-pin")
        text = (f"Sharing your live location for {minutes} minutes. Group code {g.pretty_code} - give it to the people who should see you; "
                f"they enter it in JARVIS (Phone page › Live location). {n} in the group now.")
        return Outcome(True, text, Result(text, icon="navigation"))
    if act in ("stop_sharing", "stop"):
        code = Config.get("LocationGroup", "")
        if code:
            try:
                L.Group(code).stop()
            except Exception:
                pass
        Config.save({"LocationSharingUntil": "0"})
        return Outcome(True, "Stopped sharing your location.", Result("Stopped sharing your location.", icon="map-pin"))
    if act in ("members", "who", "group"):
        code = _a(args, "code") or Config.get("LocationGroup", "")
        if not code:
            return _fail("You're not in a live location group yet. Say 'share my location' to start one.", "map-pin")
        try:
            ms = L.Group(code).members()
        except Exception as e:
            return _fail(str(e), "map-pin")
        if not ms:
            return Outcome(True, "Nobody in the group is sharing right now.", Result("Nobody in the group is sharing right now.", icon="map-pin"))
        lines = [f"{m['name']}{' (you)' if m['me'] else ''}: {m['lat']:.5f}, {m['lon']:.5f}" for m in ms]
        r = Result("Live locations: " + "; ".join(lines), icon="navigation")
        r.extra["links"] = [{"label": m["name"][:20], "url": L.maps_link(m["lat"], m["lon"])} for m in ms[:4]]
        return Outcome(True, "\n".join(lines), r)
    return _fail("Location: where_is_phone, where_am_i, start_sharing, stop_sharing, members.", "map-pin")


def t_ear(args, ctx) -> Outcome:
    """Walls with Ear: hear the phone's microphone live on this PC (and stop it)."""
    m = _link()
    if m is None:
        return _fail("No phone is paired yet.", "radio")
    act = _a(args, "action", default="listen").lower()
    if act in ("stop", "off", "end"):
        a, b = m.ear.stop_listening(), m.ear.stop_streaming()
        text = a["text"] if m.ear.sink is None and "wasn't" not in a["text"] else b["text"]
        return Outcome(True, text, Result(text, icon="radio"))
    if act == "status":
        st = m.ear.status()
        text = "Listening to your phone." if st["listening"] else "Your phone is listening to this PC." if st["streaming"] else "Walls with Ear is off."
        return Outcome(True, text, Result(text, icon="radio"))
    r = m.ear.listen()
    return Outcome(bool(r["ok"]), r["text"], Result(r["text"], ok=bool(r["ok"]), icon="radio"))


def t_make_skill(args, ctx) -> Outcome:
    """v5.9.1: Jarvis writes a new skill for something it can't do yet. It is saved for the user's approval - never run unseen."""
    from Backend.ai import SkillMaker as SM
    req = _a(args, "request", "what", "description")
    if not req:
        return _fail("Tell me what the new skill should do.")
    try:
        d = SM.make(req)
    except SM.SkillError as e:
        return _fail(str(e), "code")
    except Exception as e:
        return _fail(f"I couldn't write the skill ({e.__class__.__name__}).", "code")
    text = (f"I wrote a new skill, {d['name']}: {d['description']} It's waiting for your approval - open Commands › Skills to read the code "
            f"and approve it, then ask me again.")
    return Outcome(True, text, Result(text, icon="code", kind="action", card={"type": "info", "title": "New skill: " + d["name"], "text": d["description"]}))


def t_skill(args, ctx) -> Outcome:
    """Run one of the skills Jarvis wrote (only approved ones run), or list them."""
    from Backend.ai import SkillMaker as SM
    name = _a(args, "name").strip().lower()
    if not name or name == "list":
        rows = SM.list_skills()
        if not rows:
            return Outcome(True, "There are no custom skills yet. Ask me to make one.", None, True)
        text = "Skills: " + "; ".join(f"{s['name']} ({'ready' if s.get('approved') else 'waiting for approval'}) - {s['description']}" for s in rows)
        return Outcome(True, text, Result(text, icon="code"), True)
    a = args.get("args") if isinstance(args.get("args"), dict) else {k: v for k, v in args.items() if k != "name"}
    try:
        r = SM.run(name, a)
    except SM.SkillError as e:
        return _fail(str(e), "code")
    return Outcome(bool(r["ok"]), r["text"], Result(r["text"], ok=bool(r["ok"]), icon="code"))


def _music_card(tr):
    return {"type": "music", "title": tr.title, "artist": tr.artist, "app": tr.app, "status": tr.status, "position": tr.live_position(), "duration": tr.duration}


def t_media(args, ctx) -> Outcome:
    from Backend.integrations import NowPlaying as NP
    act = _a(args, "action", default="now_playing").lower().replace(" ", "_")
    if act in ("now_playing", "whats_playing", "current", "status", "identify"):
        tr = NP.get_track(max_age=0.0, thumb=False)
        if not tr.has_track and not tr.playing:
            return Outcome(True, "Nothing is playing right now (no app is producing sound).", Result("Nothing is playing right now.", icon="music"), True)
        if not tr.has_track:
            return Outcome(True, f"Sound is coming from {tr.app or 'an app'} but it doesn't report a song title.",
                           Result(f"Something is playing on {tr.app or 'your PC'}, but it doesn't say what.", icon="music"), True)
        return Outcome(True, tr.describe() + (f" Album: {tr.album}." if tr.album else ""), Result(tr.describe(), icon="music", card=_music_card(tr),
                       extra={"widget": "music"}), True)
    mapping = {"toggle": ("toggle", "playpause"), "play_pause": ("toggle", "playpause"), "pause": ("pause", "playpause"), "resume": ("play", "playpause"),
               "play": ("play", "playpause"), "next": ("next", "next"), "skip": ("next", "next"), "previous": ("previous", "prev"), "back": ("previous", "prev"),
               "stop": ("stop", "playpause")}
    if act not in mapping:
        return _fail(f"I can pause, resume, skip, go back or tell you what's playing - not “{act}”.", "music")
    smtc, key = mapping[act]
    from Backend.integrations import NowPlaying
    if NowPlaying.control(smtc):
        tr = NowPlaying.get_track(max_age=0.0)
        label = {"next": "Skipped to the next track.", "previous": "Went back a track.", "pause": "Paused.", "stop": "Stopped.", "play": "Playing.", "resume": "Playing."}.get(act, "Done.")
        return Outcome(True, label + (f" Now: {tr.title}" if act in ("next", "previous") and tr.title else ""), Result(label, icon="play-circle", card=_music_card(tr) if tr.title else None, extra={"widget": "music"}))
    ok, msg = SC.media(key)
    return Outcome(ok, msg, Result(msg, ok=ok, icon="play-circle"))


def _clean_query(q: str) -> str:
    """v5.9: "(Python tutorial)' and 'youtube search (Python tutorial)" -> "Python tutorial". A query glued together from two steps, with
    brackets and quotes around it, was searched as it was."""
    q = re.split(r"['\"]?\s+and\s+['\"]?(?:youtube|google)\s+search\b", q, maxsplit=1, flags=re.I)[0]
    q = re.sub(r"^(?:google|youtube|brave)?\s*search(?:\s+for)?\s+", "", q.strip(), flags=re.I)
    q = re.sub(r"[()\[\]{}“”\"']", " ", q)
    return re.sub(r"\s{2,}", " ", q).strip(" .,")


def t_search_in_browser(args, ctx) -> Outcome:
    q = _clean_query(_a(args, "query"))
    if not q:
        return _fail("What should I search for?", "search")
    site = _a(args, "site", default="google").lower()
    return _res(Automation.youtube_search(q) if "youtube" in site else Automation.google_search(q))


def t_web_search(args, ctx) -> Outcome:
    from Backend.ai.RealtimeSearchEngine import research
    q = _a(args, "query")
    if not q:
        return _fail("What should I look up?")
    r = research(q)
    if not r["passages"]:
        return Outcome(True, "The web search returned nothing (offline or blocked). Answer from your own knowledge and say it may be out of date.",
                       Result("I couldn't reach the web search.", icon="globe", kind="info"), True)
    today = dt.date.today().strftime("%A %d %B %Y")
    txt = "\n\n".join(f"[{n}] {title}\n{text[:700]}" for n, title, _url, text in r["passages"])
    return Outcome(True, f"Web research for “{q}” (today is {today}). Answer from these passages; prefer the most recent facts; do not read out "
                         f"links or the [numbers]:\n\n{txt}",
                   Result("Searched the web.", icon="globe", kind="info", extra={"sources": r["sources"]}), True)


def t_weather(args, ctx) -> Outcome:
    from Backend.ai import Skills
    r = Skills.weather(_a(args, "city", "location", "place"))
    if r.ok:
        c = r.card or {}
        return Outcome(True, f"{c.get('city')}: {c.get('temp')}°C, {c.get('desc')}, feels like {c.get('feels')}°C, humidity {c.get('humidity')}%, wind {c.get('wind')} km/h.", r, True)
    return Outcome(False, r.text, r)


# ======================================================================== windows & system
def _need_windows():
    return _fail(WC.UNSUPPORTED if hasattr(WC, "UNSUPPORTED") else "That works on Windows only.", "layout")


def t_window(args, ctx) -> Outcome:
    from Backend.ai import Skills
    act = _a(args, "action", default="list").lower().replace(" ", "_")
    app, app2 = _a(args, "app", "target", "window"), _a(args, "app2", "second_app", "other")
    if act in ("list", "whats_open", "list_windows"):
        return _res(Skills._windows_list(), True)
    if act in ("displays", "list_displays", "monitors"):
        return _res(Skills._displays_list(), True)
    if not IS_WIN:
        return _need_windows()
    if act in ("show_desktop", "minimize_all"):
        return Outcome(bool(WC.show_desktop()), "Showing the desktop.", Result("Showing the desktop.", icon="monitor"))
    if act in ("side_by_side", "split", "tile", "arrange"):
        if not app or not app2:
            return _fail("Which two apps should go side by side?", "columns")
        w1, e1 = Skills._target_window(app, launch=True)
        if e1:
            return _res(e1)
        w2, e2 = Skills._target_window(app2, launch=True)
        if e2:
            return _res(e2)
        if w1.hwnd == w2.hwnd:
            return _fail("Those two are the same window - I need two different windows.", "columns")
        disp = _a(args, "display", default=0)
        try:
            disp = int(disp)
        except (TypeError, ValueError):
            disp = 0
        mon = disp or w1.monitor
        mons = WC.list_monitors()
        if disp and disp > len(mons):
            return _fail(f"You only have {len(mons)} display{'s' if len(mons) != 1 else ''}.", "monitor")
        for w in (w1, w2):
            if w.monitor != mon:
                WC.move_to_monitor(w.hwnd, mon)
        ok1, m1 = WC.snap(w1.hwnd, "left")
        ok2, m2 = WC.snap(w2.hwnd, "right")
        WC.focus(w2.hwnd)
        n1, n2 = w1.process.replace(".exe", "").title(), w2.process.replace(".exe", "").title()
        ok = ok1 and ok2
        txt = f"{n1} is on the left and {n2} on the right of display {mon}." if ok else (m1 if not ok1 else m2)
        return Outcome(ok, txt, Result(txt, ok=ok, icon="columns", card=Skills._win_card(w2, "Side by side", {"title": f"{n1}  |  {n2}", "display": mon}) if ok else None))
    if act in ("float", "floating", "pin", "always_on_top", "unfloat", "unpin"):
        if not app:
            return _fail("Which app should float?", "layers")
        w, e = Skills._target_window(app, launch=True)
        if e:
            return _res(e)
        on = act not in ("unfloat", "unpin")
        ok, m = WC.float_window(w.hwnd, on)
        n = w.process.replace(".exe", "").title()
        txt = (f"{n} is floating on top in the corner. Say 'unfloat {app}' to put it back." if on else f"{n} is a normal window again.") if ok else m
        return Outcome(ok, txt, Result(txt, ok=ok, icon="layers"))
    if act in ("close",):
        return t_close({"app": app}, ctx)
    cmd = {"focus": f"switch to {app}", "switch": f"switch to {app}", "minimize": f"minimize {app}", "maximize": f"maximize {app}", "restore": f"restore {app}",
           "snap": f"snap {app} {_a(args, 'position', default='left')}", "move_display": f"move {app} to display {_a(args, 'display', default='2')}",
           "next_window": "next window", "next_desktop": "next desktop", "previous_desktop": "previous desktop"}.get(act)
    if not cmd:
        return _fail(f"I can list, focus, minimize, maximize, restore, snap, move between displays or put two apps side by side - not “{act}”.", "layout")
    if act in ("focus", "switch", "minimize", "maximize", "restore", "snap", "move_display") and not app:
        app = ""
    r = Skills.run_local(cmd, ctx)
    return _res(r) if r else _fail(f"I couldn't do “{act}” on {app or 'that window'}.")


def _system_card():
    import psutil
    a = psutil.net_io_counters()
    time.sleep(0.35)
    b = psutil.net_io_counters()
    dt_ = 0.35
    up, dn = (b.bytes_sent - a.bytes_sent) * 8 / dt_ / 1e6, (b.bytes_recv - a.bytes_recv) * 8 / dt_ / 1e6
    s = SC.stats()
    vm = psutil.virtual_memory()
    gpu = None
    try:
        gpu = SC.gpu_percent()
    except Exception:
        pass
    return {"type": "system", "cpu": s["cpu"], "ram": s["ram"], "ram_used": vm.used / 2**30, "ram_total": vm.total / 2**30, "disk": s["disk"],
            "gpu": gpu, "up": up, "down": dn, "battery": s.get("battery")}


_SYS_CMDS = {"screenshot": lambda v: f"take a screenshot of {v}" if v else "take a screenshot", "lock": lambda v: "lock my pc", "sleep": lambda v: "put the pc to sleep",
             "battery": lambda v: "battery", "network": lambda v: "check my internet connection", "clipboard": lambda v: "what's on my clipboard",
             "specs": lambda v: "tell me about my pc", "screen_off": lambda v: "turn off the screen", "snip": lambda v: "take a snip",
             "open_settings": lambda v: f"open {v} settings", "open_folder": lambda v: f"open {v or 'downloads'} folder",
             "ui_panel": lambda v: f"open {v}"}


def t_system(args, ctx) -> Outcome:
    from Backend.ai import Skills
    act = _a(args, "action", default="stats").lower().replace(" ", "_")
    val = _a(args, "value", "target", "level", default="")
    icon_for = {"volume": "volume-2", "brightness": "sun"}
    if act in ("stats", "system_info", "cpu", "ram", "status"):
        try:
            c = _system_card()
        except Exception as e:
            return _fail(f"I couldn't read the system status: {e}", "cpu")
        gpu = f", GPU {c['gpu']:.0f}%" if c.get("gpu") is not None else ""
        b = c.get("battery")
        txt = (f"CPU {c['cpu']:.0f}%, memory {c['ram_used']:.1f} of {c['ram_total']:.1f} GB ({c['ram']:.0f}%), disk {c['disk']:.0f}%{gpu}, "
               f"network up {c['up']:.1f} / down {c['down']:.1f} Mbps." + (f" Battery {b['percent']}%{' charging' if b['plugged'] else ''}." if b else ""))
        return Outcome(True, txt, Result(txt, icon="cpu", card=c, extra={"widget": "system"}), True)
    kind = "volume" if act.startswith(("volume", "sound")) or act in ("mute", "unmute", "toggle_mute") else ("brightness" if act.startswith("brightness") else "")
    if kind == "volume" or act in ("mute", "unmute", "toggle_mute"):
        if act in ("mute", "unmute", "toggle_mute"):
            ok, msg = {"mute": lambda: SC.set_mute(True), "unmute": lambda: SC.set_mute(False), "toggle_mute": SC.toggle_mute}[act]()
            muted = SC.get_mute()
            return Outcome(ok, msg, Result(msg, ok=ok, icon="volume-x" if muted else "volume-2",
                           card={"type": "level", "kind": "volume", "muted": bool(muted), "label": "Muted" if muted else "Volume", "value": SC.get_volume() or 50,
                                 "icon": "volume-x" if muted else "volume-2"} if ok else None))
    if kind:
        sfx = act.split("_", 1)[1] if "_" in act else ""
        if sfx in ("up", "down"):
            ok, msg = (SC.change_volume if kind == "volume" else SC.change_brightness)(10 if sfx == "up" else -10)
        elif sfx in ("set", "to") or re.search(r"\d", str(val) + act):
            # v5.9: "50%", "50 percent", "to 50", action "volume_50" - any number counts (it used to read the level instead of setting it)
            m = re.search(r"(\d{1,3}(?:\.\d+)?)", str(val)) or re.search(r"(\d{1,3})", act)
            if not m:
                return _fail("Give me a number from 0 to 100.", icon_for[kind])
            v = max(0, min(100, int(float(m.group(1)))))
            ok, msg = (SC.set_volume if kind == "volume" else SC.set_brightness)(v)
        else:
            cur = SC.get_volume() if kind == "volume" else SC.get_brightness()
            return Outcome(True, f"{kind.title()} is at {cur}%." if cur is not None else f"I can't read the {kind}.", Result(f"{kind.title()} is at {cur}%.", icon=icon_for[kind]), True)
        v = SC.get_volume() if kind == "volume" else SC.get_brightness()
        return Outcome(ok, msg, Result(msg, ok=ok, icon=icon_for[kind], card={"type": "level", "kind": kind, "label": kind.title(), "value": v if v is not None else 50, "icon": icon_for[kind]} if ok else None))
    if act in ("show_desktop", "next_window", "next_desktop", "previous_desktop"):
        return t_window({"action": act}, ctx)
    if act in ("clean_temp", "clear_temp", "temp_files", "clean_temp_files", "clear_temp_files", "cleanup"):
        from Backend.core import TempClean
        r = TempClean.run()
        return Outcome(r.ok, r.text, r)
    if act == "type":                                             # kept for compatibility with the keyboard tool
        return t_keyboard({"action": "type", "text": val}, ctx)
    fn = _SYS_CMDS.get(act)
    if not fn:
        said = f"{act} {val} {getattr(ctx, '_utterance', '')}".lower()
        for words, media_act in ((("pause", "stop", "turn off", "silence"), "pause"), (("resume", "play", "continue"), "resume"),
                                 (("next", "skip"), "next"), (("previous", "back"), "previous")):
            if any(w in said for w in words) and any(w in said for w in ("song", "music", "track", "media", "video", "audio", "playing", "pause", "resume")):
                return t_media({"action": media_act}, ctx)        # "turn off the song" sent here by mistake
        return _fail(f"I can't do “{act}”. I can handle volume, brightness, screenshots, lock, sleep, battery, network, clipboard, specs and settings.", "settings")
    r = Skills.run_local(fn(val), ctx)
    if r is None:
        return _fail(f"I couldn't do “{act}”.")
    return _res(r, info=act in ("battery", "network", "clipboard", "specs"))


def t_radio(args, ctx) -> Outcome:
    """Wi-Fi / Bluetooth / mobile hotspot / airplane mode. Reading the state is free; switching asks for the user's PIN first."""
    from Backend.core import Pin
    from Backend.system import Radios
    act = _a(args, "action", default="status").lower()
    radio = Radios.normalise(_a(args, "radio", "name", "what", "device"))
    if act in ("status", "state", "check", "get") or not radio and act not in ("on", "off", "toggle"):
        st = Radios.state()
        parts = [f"{Radios.NAMES[k]} {st[k]}" for k in ("wifi", "bluetooth") if st.get(k) not in ("none", None)]
        if st.get("hotspot") != "unavailable":
            parts.append(f"hotspot {st['hotspot']}")
        if st.get("airplane"):
            parts.append("airplane mode on")
        txt = ("Right now: " + ", ".join(parts) + ".") if parts else "I couldn't read the radios on this PC."
        return Outcome(True, txt, Result(txt, icon="wifi", card={"type": "info", "title": "Connections", "subtitle": ", ".join(parts), "icon": "wifi"}), True)
    if not radio:
        return _fail("Which one - Wi-Fi, Bluetooth, hotspot or airplane mode?", "wifi")
    if act == "toggle":
        st = Radios.state()
        act = "off" if (st.get("airplane") if radio == "airplane" else st.get(radio) == "on") else "on"
    on = act in ("on", "enable", "start", "true")
    name = Radios.NAMES[radio]
    verb = f"turn {'on' if on else 'off'} {name}"
    if not Pin.is_set():
        txt = f"For safety I only {verb.split(' ', 1)[0]} radios after a PIN check, and no PIN is set yet. Set one in Settings > Safety & data > Security PIN."
        return Outcome(False, txt, Result(txt, ok=False, icon="lock", kind="blocked", extra={"goto": None}))
    if Pin.locked_for():
        txt = f"Too many wrong PINs - try again in {Pin.locked_for() // 60 + 1} minutes."
        return Outcome(False, txt, Result(txt, ok=False, icon="lock"))
    icon = {"wifi": "wifi", "bluetooth": "bluetooth", "hotspot": "radio", "airplane": "send"}.get(radio, "wifi")

    def answer(raw, c):
        if not Pin.digits(raw):                                      # not a PIN at all: drop it without counting a wrong try
            return Result(f"No PIN given, so I left {name} as it is.", ok=False, icon="lock", kind="chat")
        if not Pin.verify(raw):
            left = Pin.locked_for()
            msg = f"That PIN isn't right, so I left {name} as it is." + (" PIN entry is locked for five minutes." if left else "")
            return Result(msg, ok=False, icon="lock", kind="blocked")
        ok, msg = Radios.switch(radio, on)
        return Result(msg, ok=ok, icon=icon, kind="action", extra={"activity": {"icon": icon, "title": name, "subtitle": "On" if on else "Off"}} if ok else {})
    dlg = getattr(ctx, "dialog", None)
    if dlg is None:
        return _fail("I can't ask for the PIN here.", "lock")
    dlg.ask(answer, label="pin", ttl=60, secret=True)
    q = f"What's your PIN to {verb}?"
    return Outcome(True, f"PIN requested from the user (nothing switched yet). Say exactly: {q}", Result(q, icon="lock", kind="chat", extra={"expect_reply": True}))


def t_keyboard(args, ctx) -> Outcome:
    act = _a(args, "action", default="type").lower()
    text = _a(args, "text", "keys", "key", "direction")
    if act == "type":
        if not text:
            return _fail("What should I type?", "type")
        ok, msg = SC.type_text(text)
        return Outcome(ok, msg, Result(msg, ok=ok, icon="type"))
    if act == "press":
        ok, msg = SC.press_key(text)
        return Outcome(ok, msg, Result(msg, ok=ok, icon="command"))
    if act == "scroll":
        ok, msg = SC.scroll("up" if "up" in text.lower() else "down")
        return Outcome(ok, msg, Result(msg, ok=ok, icon="chevrons-down"))
    if act in ("hotkey", "shortcut"):
        ok, msg = SC.hotkey(*[k.strip() for k in re.split(r"[+,\s]+", text) if k.strip()])
        return Outcome(ok, msg, Result(f"Pressed {text}." if ok else msg, ok=ok, icon="command"))
    return _fail("I can type text, press a key or shortcut, or scroll.", "type")


def t_calculate(args, ctx) -> Outcome:
    from Backend.ai import Skills
    expr = _a(args, "expression", "expr", "query")
    try:
        r = Skills._calc("calculate " + expr.lower().strip())             # understands "15% of 240", "what's 12 times 5" ...
        if r is not None and r.ok:
            return Outcome(True, r.text, r, True)
    except Exception:
        pass
    try:
        val = Skills._safe_eval(expr)
    except Exception:
        return _fail(f"I couldn't work out “{expr}”.", "hash")
    shown = f"{val:,.10g}" if isinstance(val, float) else f"{val:,}"
    return Outcome(True, f"{expr} = {shown}", Result(f"{expr} = {shown}", icon="hash", card={"type": "info", "title": shown, "subtitle": expr, "icon": "hash"}), True)


# ============================================================================== messaging etc.
def t_message(args, ctx) -> Outcome:
    app = _a(args, "app", "service", default="whatsapp").lower()
    to, text = _a(args, "to", "contact", "recipient"), _a(args, "text", "message")
    if not to or not text:
        return _fail("Tell me who to message and what to say.", "send")
    if not IS_WIN:
        return _fail("Messaging automation works on Windows only.", "send")
    kind = "telegram" if "tele" in app else "whatsapp"
    from Backend.integrations import Messenger

    def work():
        ok, msg = Messenger.send(kind, to, text)          # checks focus before every key, never types into other windows
        announce = getattr(ctx, "announce", None)
        if announce:                                      # the REAL outcome is reported afterwards (the reply below only says it started)
            announce(msg, ok, speak=not ok)
    threading.Thread(target=work, daemon=True, name="messenger").start()
    return Outcome(True, f"Started sending the {kind.title()} message to {to}. It takes several seconds; the real result is reported afterwards, so do not "
                   "say it was sent - say it is being sent. Ask the user not to touch the keyboard meanwhile.",
                   Result(f"Sending your {kind.title()} message to {to}. Please don't touch the keyboard for a few seconds.", icon="send",
                          card={"type": "info", "title": f"{kind.title()} to {to}", "subtitle": text, "icon": "send"}))


def _link():
    try:
        from Backend import link
        m = link.manager()
        return m if (m is not None and m.store.peers()) else None
    except Exception:
        return None


def t_phone(args, ctx) -> Outcome:
    """Anything that belongs on the paired phone (JARVIS Link): calls, SMS, WhatsApp from the phone, alarms, torch, phone apps ..."""
    req = _a(args, "request", "command", "text").strip()
    if not req:
        return _fail("Tell me what to do on your phone.", "smartphone")
    m = _link()
    if m is None:
        return _fail("No phone is paired yet. Open the Phone page and press Pair a phone.", "smartphone")
    res = m.run_on_phone(req, origin=getattr(ctx, "_source", "text"))
    text = (res.get("text") or "").strip() or ("Done on your phone." if res.get("ok") else "Your phone couldn't do that.")
    if res.get("kind") == "ask":                            # the phone asks the user something: their next reply goes to the phone
        from Backend import link as _L
        _L.phone_asking = __import__("time").time() + 90
        return Outcome(True, f"ASKED (nothing done yet; the user's next reply goes to the phone): {text}",
                       Result(text, icon="smartphone", kind="chat", extra={"expect_reply": True}))
    if res.get("ok") and not text.lower().startswith(("on your phone", "your phone")):
        text = f"On your phone: {text}"
    return Outcome(bool(res.get("ok")), text, Result(text, ok=bool(res.get("ok")), icon="smartphone" if res.get("ok") else "alert-triangle"))


def t_call(args, ctx) -> Outcome:
    svc = _a(args, "service", "app", default="meet").lower()
    who = _a(args, "contact", "to", "person")
    m = _link()
    if m is not None and m.phone_connected() and ("whatsapp" in svc or "phone" in svc or svc in ("", "voice", "normal")) and who:
        video = "video" in svc or str(args.get("video", "")).lower() in ("true", "1", "yes")
        kind = ("whatsapp video call" if video else "whatsapp call") if "whatsapp" in svc else "call"
        return t_phone({"request": f"{kind} {who}"}, ctx)
    if "meet" in svc or "google" in svc:
        return _res(Automation.browse("Google Meet", "https://meet.google.com/new", "Starting a new Google Meet. Share the link it shows to invite people.", "video", "Google Meet"))
    if "zoom" in svc:
        r = Automation.open_app("zoom")
        return _res(r if r.ok else Automation.browse("Zoom", "https://zoom.us/start/videomeeting", "Starting a Zoom meeting.", "video", "Zoom"))
    if "team" in svc:
        try:
            os.startfile("msteams:") if IS_WIN else None
            return Outcome(True, "Opened Microsoft Teams.", Result("Opened Microsoft Teams.", icon="video"))
        except Exception:
            return _res(Automation.browse("Microsoft Teams", "https://teams.microsoft.com/", "Opening Teams in the browser.", "video", "Teams"))
    if "skype" in svc:
        try:
            os.startfile(f"skype:{who}?call&video=true" if who else "skype:") if IS_WIN else None
            return Outcome(True, f"Opened Skype{' and started a video call with ' + who if who else ''}.", Result("Opened Skype.", icon="video"))
        except Exception as e:
            return _fail(f"I couldn't open Skype: {e}", "video")
    if "whatsapp" in svc:
        r = Automation.open_app("whatsapp")
        note = f" I can't place the call by myself - tap the video-call icon in your chat with {who}." if who else " Open a chat and tap the video-call icon."
        return Outcome(r.ok, f"Opened WhatsApp.{note}", Result(f"Opened WhatsApp.{note}", ok=r.ok, icon="video"))
    return _fail("I can start Google Meet, Zoom, Teams, Skype or open WhatsApp for a call.", "video")


def t_save_document(args, ctx) -> Outcome:
    title, content = _a(args, "title", "name", default="document"), _a(args, "content", "text", "body")
    if not content:
        return _fail("There's nothing to save yet.", "file-text")
    name = re.sub(r"[^\w\-]+", "_", title.lower()).strip("_")[:60] or "document"
    CONTENT_DIR.mkdir(parents=True, exist_ok=True)
    path = Automation._unique_path(name)           # never overwrites an existing file
    path.write_text(content, encoding="utf-8")
    opened = False
    if str(_a(args, "open", default="true")).lower() not in ("false", "0", "no"):
        try:
            if IS_WIN:
                subprocess.Popen(["notepad.exe", str(path)])
                opened = True
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
                opened = True
            else:
                subprocess.Popen(["xdg-open", str(path)])
                opened = True
        except Exception:
            pass
    return Outcome(True, f"Saved as {path.name}{' and opened it' if opened else ''}. Folder: {CONTENT_DIR}",
                   Result(f"Saved it as {path.name}{' and opened it' if opened else ''}.", icon="edit-3",
                          card={"type": "info", "title": "Document saved", "subtitle": path.name, "icon": "file-text"}))


def t_image(args, ctx) -> Outcome:
    from Backend.integrations import ImageGeneration as IG
    prompt = _a(args, "prompt", "description", "text")
    if not prompt:
        return _fail("What should the picture show?", "image")
    ok, why = IG.available()
    if not ok:
        return _fail(why, "image")
    job = IG.start(prompt, n=args.get("count") or None, style=_a(args, "style"), aspect=_a(args, "aspect", "shape", "ratio", "orientation"))
    return Outcome(True, f"Image generation started (job {job.id}). It takes a little while; the picture appears in the chat and on the island when ready. "
                   "Do not describe the picture - you have not seen it.",
                   Result("On it - I'm creating that image now.", icon="image", card={"type": "generating", "prompt": prompt, "job": job.id, "size": list(job.size)},
                          extra={"job": job.id}))


_PAGES = {"productivity": "productivity", "tasks": "productivity", "to-do": "productivity", "todo": "productivity", "planner": "productivity", "reminders": "productivity",
          "notes": "productivity", "schedule": "productivity", "timers": "productivity", "local ai": "localai", "ai": "localai", "models": "localai", "add-ons": "localai",
          "addons": "localai", "home": "home", "chat": "chat", "brain": "brain", "memory": "brain", "notes vault": "brain", "obsidian": "brain",
          "phone": "phone", "mobile": "phone", "link": "phone", "devices": "phone", "pairing": "phone", "displays": "control", "windows": "control", "control": "control", "device": "device", "commands": "skills",
          "skills": "skills", "customize": "customize", "customise": "customize", "settings": "settings"}


def t_jarvis(args, ctx) -> Outcome:
    act = _a(args, "action", default="goto_page").lower().replace(" ", "_")
    val = _a(args, "value", "page", "mode", "widget", default="").lower()
    if act in ("goto_page", "open_page", "show_page"):
        key = _PAGES.get(val)
        if not key:
            return _fail("Pages: home, chat, productivity (tasks, reminders, notes, timers, schedule), local ai, displays, device, commands, customize, settings.", "layout")
        return Outcome(True, f"Opened the {val} page.", Result(f"Opening the {val} page.", icon="layout", extra={"goto": key}))
    if act in ("mic_on", "mic_off"):
        ctx.set_mic(act == "mic_on")
        msg = "Microphone is on. I'm listening for my name." if act == "mic_on" else "Microphone is off. Press the hotkey or click the mic switch to bring me back."
        return Outcome(True, msg, Result(msg, icon="mic" if act == "mic_on" else "mic-off"))
    if act in ("mute_voice", "unmute_voice"):
        ctx.set_muted(act == "mute_voice")
        return Outcome(True, "Voice replies muted." if act == "mute_voice" else "Voice replies on.", Result("Voice replies muted." if act == "mute_voice" else "Voice replies on.", icon="volume-x" if act == "mute_voice" else "volume-2"))
    if act == "ai_mode":
        mode = {"local": "local", "offline": "local", "cloud": "cloud", "online": "cloud", "auto": "auto", "automatic": "auto"}.get(val)
        if not mode:
            return _fail("AI mode can be auto, cloud or local.", "cpu")
        Config.save({"AIMode": mode})
        return Outcome(True, f"AI mode is now {mode}.", Result(f"AI mode: {mode}.", icon="cpu"))
    if act in ("startup_on", "startup_off", "start_with_windows_on", "start_with_windows_off"):
        from Backend.core import Startup
        ok, msg = Startup.set_enabled(act.endswith("_on"))
        return Outcome(ok, msg, Result(msg, ok=ok, icon="zap"))
    if act == "show_widget":
        w = {"music": "music", "song": "music", "player": "music", "reminders": "calendar", "calendar": "calendar", "system": "system", "hardware": "system",
             "weather": "weather"}.get(val)
        if not w:
            return _fail("Widgets: music, calendar, system, weather.", "layout")
        if w == "music":
            return t_media({"action": "now_playing"}, ctx)
        if w == "calendar":
            return t_reminder({"action": "list", "day": "all"}, ctx)
        if w == "system":
            return t_system({"action": "stats"}, ctx)
        return t_weather({}, ctx)
    return _fail("I can open a page, switch the microphone or my voice, change the AI mode, or show a widget.", "settings")


# ================================================================================ registry
def _t(name, desc, props, required=()):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {"type": "object", "properties": props, "required": list(required)}}}


_s = lambda d, **kw: {"type": "string", "description": d, **kw}                    # noqa: E731

SCHEMAS = [
    _t("open", "Open an app, website, file or folder. Use in_app to open it inside a specific browser/program (e.g. youtube in brave).",
       {"target": _s("App, site, file or folder name, or a URL"), "in_app": _s("Browser or program to open it with (optional)")}, ["target"]),
    _t("close", "Ask an app's window to close politely (it can still ask to save). Never works on terminals, Jarvis itself or Windows system windows.",
       {"app": _s("App name, e.g. notepad, chrome")}, ["app"]),
    _t("play", "Start playing a song or video (pauses whatever else is playing). Use where for a specific place, e.g. spotify or a browser name.",
       {"query": _s("Song, artist or video"), "where": _s("youtube | spotify | a browser (optional)"),
        "pick": {"type": "integer", "description": "Play the Nth search result (e.g. 4 for 'the 4th one'); -1 = the last"}}, ["query"]),
    _t("find_songs", "Look up songs / videos and show them as a numbered list (YouTube). Use for 'find the best songs of X'; the user can then say 'play the 4th'.",
       {"query": _s("Artist, song or kind of music, e.g. 'alan walker best songs'")}, ["query"]),
    _t("places", "Find places near the user (their phone's GPS, else this PC) or near a named place, within a radius, ranked by rating, price and distance. "
       "Use for 'best X near me', 'find a cheap Y within 10 km', 'gaming zone near Koramangala'.",
       {"what": _s("What to find, e.g. 'gaming zone with PS5', 'pizza', 'park'"), "radius_km": {"type": "number", "description": "Search radius in km (default 5)"},
        "sort": _s("best | cheap | near"), "price": _s("cheap | any (optional)"), "near": _s("A place name instead of the user's position (optional)")}, ["what"]),
    _t("location", "Locations: where_is_phone (the paired phone's GPS position), where_am_i, start_sharing (live location with other people for `minutes`; "
       "returns a group code to give them), stop_sharing, members (who in the group is where).",
       {"action": _s("where_is_phone | where_am_i | start_sharing | stop_sharing | members"), "minutes": {"type": "integer"}, "code": _s("Group code (optional)")}, ["action"]),
    _t("ear", "Walls with Ear: listen live through the paired phone's microphone on this PC (like a one-way call), or stop it. The phone must allow it.",
       {"action": _s("listen | stop | status")}, ["action"]),
    _t("make_skill", "When the user asks for something none of your tools can do but a small Python function could (a converter, a calculator for something "
       "specific, a public web API lookup, text processing), WRITE a new skill for it. It is saved for the user's approval; tell them to approve it in Commands › Skills.",
       {"request": _s("What the skill should do, with an example")}, ["request"]),
    _t("skill", "Run a custom skill you wrote earlier (only approved ones run). name=list shows them. Pass the skill's arguments in args.",
       {"name": _s("Skill name, or list"), "args": {"type": "object", "description": "Arguments for the skill"}}, ["name"]),
    _t("media", "Control or identify what is playing: now_playing (use this to answer 'which song is playing'), pause, resume, next, previous.",
       {"action": _s("now_playing | pause | resume | toggle | next | previous")}, ["action"]),
    _t("window", "Windows and displays. list = what's open; focus/minimize/maximize/restore/close an app; float = a small always-on-top window in the corner "
       "(unfloat to undo; use for 'open X in a floating window'); side_by_side = split screen with two apps; snap an app (position left|right|top|bottom|top-left|top-right|"
       "bottom-left|bottom-right|center|full); move_display (display number); side_by_side puts app and app2 left/right together; list_displays; show_desktop.",
       {"action": _s("list | focus | minimize | maximize | restore | snap | float | unfloat | move_display | side_by_side | list_displays | show_desktop"),
        "app": _s("Target app"), "app2": _s("Second app (side_by_side)"), "position": _s("For snap"), "display": _s("Display number")}, ["action"]),
    _t("system", "PC controls. volume_set/volume_up/volume_down/volume_get/mute/unmute; brightness_set/up/down; screenshot (value: display 2 | window name); lock; sleep; "
       "stats (CPU/RAM/GPU/network - use for 'tell me about my PC'/'how is my system'); specs (hardware details); battery; network; clipboard; open_settings (value: wifi, "
       "bluetooth, display, sound ...); open_folder (downloads, documents ...); screen_off; clean_temp (empties the user's %TEMP% folder, leaving files that are in use).",
       {"action": _s("e.g. volume_set, mute, brightness_up, screenshot, stats, specs, lock"), "value": _s("Number 0-100, display/window, settings page or folder")}, ["action"]),
    _t("reminder", "Reminders & alarms. add (text, when); list (filters: day today|tomorrow|YYYY-MM-DD|all, time HH:MM, query, include_done) - use list to check "
       "whether a reminder exists at a time; update (id or query; new when and/or text); done; cancel. Times: ISO like 2026-10-16T15:30 or plain words like '5 pm'.",
       {"action": _s("add | list | update | done | cancel"), "text": _s("What to remind (add) or new wording (update)"), "when": _s("Time for add/update"),
        "id": _s("Reminder id from a previous list"), "query": _s("Words from the reminder"), "day": _s("Filter for list"), "time": _s("HH:MM filter for list"),
        "include_done": {"type": "boolean", "description": "Also show reminders that already went off"},
        "repeat": _s("add/update: daily | weekdays | weekly | monthly (leave empty for a one-off)")}, ["action"]),
    _t("task", "To-do tasks (separate from reminders: no alarm, just a list with optional due date). add (title; due optional: 'friday', 'tomorrow 5pm', 2026-11-02; "
       "priority low|normal|high; list e.g. Work; notes); list (filter open|today|tomorrow|overdue|done|all; query; list); done / reopen / update (id or query). "
       "You can't delete tasks - the user does that on the Productivity page.",
       {"action": _s("add | list | done | reopen | update"), "title": _s("Task title (add) or new title (update)"), "due": _s("Due day or time"), "priority": _s("low | normal | high"),
        "list": _s("List name"), "notes": _s("Details"), "id": _s("Task id from a previous list"), "query": _s("Words from the task"), "filter": _s("For list")}, ["action"]),
    _t("agenda", "What is on the schedule (reminders + tasks with a due date + timers) for a day or the next few days. Use for 'what's on today / tomorrow / this week'.",
       {"day": _s("today | tomorrow | YYYY-MM-DD"), "days": {"type": "integer", "description": "How many days from `day` (1-14)"}}),
    _t("note", "Notes. add (text; remind_at optional makes it a reminder too); list (query optional to search); edit (replace text); append (add to a note); "
       "remind (turn a note into a reminder). Without id the newest note is used.",
       {"action": _s("add | list | edit | append | remind"), "text": _s("Note text"), "id": _s("Note id"), "query": _s("Search words"), "remind_at": _s("Time for a reminder")}, ["action"]),
    _t("timer", "Countdown timer: start (duration like '10 minutes' or seconds), stop, status.",
       {"action": _s("start | stop | status"), "duration": _s("e.g. 10 minutes, 1 hour 30 minutes"), "seconds": {"type": "integer"}, "label": _s("Optional name")}, ["action"]),
    _t("web_search", "Search the web and get results back to answer current-events or factual questions you are unsure about.", {"query": _s("Search query")}, ["query"]),
    _t("search_in_browser", "Open a Google or YouTube search page in the browser for the user to look at (not for answering questions).",
       {"query": _s("What to search"), "site": _s("google | youtube")}, ["query"]),
    _t("weather", "Current weather. Leave city empty for the user's default location.", {"city": _s("City name (optional)")}),
    _t("phone", "Do something on the user's paired Android phone (JARVIS Link): phone calls, SMS, WhatsApp messages or WhatsApp voice/video calls from the "
       "phone, alarms, flashlight, opening apps on the phone, reading phone notifications, the phone's battery, sharing location. Use it whenever the user "
       "says 'on my phone' or asks to call/text a person. Pass the whole request in plain words, e.g. 'call Rahul' or 'open Instagram'.",
       {"request": _s("The request for the phone, in plain words")}, ["request"]),
    _t("message", "Send a WhatsApp or Telegram message. Only when the user clearly asked to send it, with who and what.",
       {"app": _s("whatsapp | telegram"), "to": _s("Contact name"), "text": _s("Message")}, ["to", "text"]),
    _t("call", "Start a video call: meet, zoom, teams, skype or whatsapp (opens the app/site; cannot dial a WhatsApp contact by itself).",
       {"service": _s("meet | zoom | teams | skype | whatsapp"), "contact": _s("Contact (optional)")}, ["service"]),
    _t("save_document", "Save text you have written (notes, essay, email, code, plan ...) as a file and open it. Write the full content yourself first.",
       {"title": _s("Short file title"), "content": _s("The complete text"), "open": {"type": "boolean"}}, ["title", "content"]),
    _t("image", "Generate a picture. Write a rich, specific prompt (subject, style, lighting, composition, mood). It shows up in the chat and island when ready.",
       {"prompt": _s("Detailed image description"), "style": _s("Optional style: photo, cinematic, anime, 3d, watercolor ..."), "aspect": _s("square | wide | tall"),
        "count": {"type": "integer", "description": "1-4 variations"}}, ["prompt"]),
    _t("radio", "Wi-Fi, Bluetooth, mobile hotspot and airplane mode: status, on, off, toggle. Switching asks the user for their PIN (Jarvis does that itself).",
       {"action": _s("status | on | off | toggle"), "radio": _s("wifi | bluetooth | hotspot | airplane")}, ["action"]),
    _t("keyboard", "Type text, press a key/shortcut or scroll in the window that has focus. Refused inside terminals.",
       {"action": _s("type | press | hotkey | scroll"), "text": _s("Text, key (enter, f5), shortcut (ctrl+t) or up/down")}, ["action"]),
    _t("calculate", "Exact arithmetic. Use for any maths with numbers.", {"expression": _s("e.g. 15% of 240, (12+5)*3")}, ["expression"]),
    _t("jarvis", "Control Jarvis itself: goto_page (home, chat, brain, phone, displays, device, commands, customize, settings); mic_on/mic_off; mute_voice/unmute_voice; "
       "ai_mode (auto|cloud|local); startup_on/startup_off (start Jarvis with Windows); show_widget (music, calendar, system, weather) to display a widget on the island.",
       {"action": _s("goto_page | mic_on | mic_off | mute_voice | unmute_voice | ai_mode | startup_on | startup_off | show_widget"), "value": _s("Page, mode or widget name")}, ["action"]),
]

HANDLERS = {"open": t_open, "close": t_close, "play": t_play, "media": t_media, "window": t_window, "system": t_system, "reminder": t_reminder, "task": t_task, "agenda": t_agenda, "note": t_note,
            "timer": t_timer, "web_search": t_web_search, "search_in_browser": t_search_in_browser, "weather": t_weather, "message": t_message, "call": t_call, "phone": t_phone,
            "save_document": t_save_document, "image": t_image, "keyboard": t_keyboard, "calculate": t_calculate, "jarvis": t_jarvis, "radio": t_radio,
            "find_songs": t_find_songs, "places": t_places, "location": t_location, "ear": t_ear, "make_skill": t_make_skill, "skill": t_skill}

ACTION_TOOLS = {"make_skill", "skill", "ear", "location", "phone", "radio", "open", "close", "play", "window", "system", "message", "call", "save_document", "image", "keyboard", "search_in_browser", "jarvis", "timer", "reminder", "note", "media", "task"}


_LEAD = r"^\W*(?:(?:hey|ok|okay|hi|yo)[\s,]+)?(?:jarvis[\s,]+)?(?:please[\s,]+)?(?:(?:can|could|would|will) you[\s,]+(?:please[\s,]+)?)?(?:go ahead and[\s,]+)?"
_DO = re.compile(_LEAD + r"(?:open|launch|close|quit|play|pause|resume|skip|next|previous|mute|unmute|set|turn|raise|lower|increase|decrease|remind|snap|"
                 r"minimi[sz]e|maximi[sz]e|take|lock|put|move|switch|type|press|scroll|send|call|start|save|generate|draw|add|stop|show)\b|"
                 r"^\W*(?:make|create)\s+(?:me\s+)?(?:a|an|the)?\s*(?:note|image|picture|photo|reminder|timer|alarm|screenshot)\b", re.I)
_ASK = re.compile(r"\b(?:my|the)\s+(?:reminders?|notes?|timers?|tasks?|to-?dos?|agenda|schedule|battery|clipboard|windows|displays?|pc|computer|system|cpu|ram|memory|disk|gpu)\b|"
                  r"\b(?:which|what)(?:'s|\s+is|\s+song|\s+music)?\s+(?:song|music|track|playing)\b|\bwhat(?:'s|\s+is)\s+(?:playing|on my)\b|\bweather\b|"
                  r"\b(?:is|are) there (?:any|a)\s+(?:reminders?|alarm|notes?)\b|\bany (?:reminders?|alarms?)\b", re.I)


def needs_tool(text: str) -> bool:
    """True when the request can only be done (or truthfully answered) by a tool: 'set the volume to 40', 'what are my reminders?'.
    The agent uses it to refuse a plain-text reply to such a request (the AI sometimes says 'done' without doing anything)."""
    t = (text or "").strip()
    if not t:
        return False
    if _DO.search(t) or _ASK.search(t):
        return True
    return bool(re.search(r"\b(?:side by side|next to each other|snap (?:it|them)|full ?screen)\b", t, re.I))


# Tools that reach other people must match what the user actually said: a small model once turned a plain "hi" into a WhatsApp message.
INTENT = {
    "message": re.compile(r"\b(send|sent|message|msg|text|texts|sms|tell|whats ?app|telegram|reply|ping|say|inform|let \w+ know|write|forward|share)\b", re.I),
    "call": re.compile(r"\b(call|calls|calling|ring|dial|phone|video|meet|zoom|teams|skype|facetime)\b", re.I),
}


def intent_ok(name: str, ctx) -> bool:
    rx = INTENT.get(name)
    if rx is None:
        return True
    said = str(getattr(ctx, "current_text", "") or "")
    try:
        from Backend.ai import Chatbot
        said += " " + " ".join(str(m.get("content", "")) for m in Chatbot.recent(4) if m.get("role") == "user")
    except Exception:
        pass
    return bool(rx.search(said)) if said.strip() else True


def execute(name: str, args: dict, ctx) -> Outcome:
    fn = HANDLERS.get(name)
    if fn is None:
        return Outcome(False, f"There is no tool called {name}. Available: {', '.join(HANDLERS)}.")
    if not isinstance(args, dict):
        args = {}
    if not intent_ok(name, ctx):
        log.warning("refused %s: the request didn't ask for it (%r)", name, str(getattr(ctx, "current_text", ""))[:80])
        what = "send a message" if name == "message" else "start a call"
        return Outcome(False, f"The user did not ask to {what}; nothing was done. Answer the request normally.",
                       Result("Okay.", ok=True, kind="chat", speak=False))
    try:
        return fn(args, ctx)
    except Exception as e:                           # a tool must never take the assistant down
        log.exception("tool %s crashed", name)
        return Outcome(False, f"The {name} tool hit an error ({e.__class__.__name__}: {e}).", Result.error(f"That didn't work ({e.__class__.__name__}).", icon="alert-triangle"))
