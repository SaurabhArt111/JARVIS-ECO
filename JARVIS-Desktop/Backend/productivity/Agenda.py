# -*- coding: utf-8 -*-
"""The schedule: reminders (repeats expanded), tasks with a due date and running timers on one timeline - what is on today, tomorrow, this week."""
import datetime as dt
import time

from Backend.productivity import Tasks
from Backend.productivity.Scheduler import occurrences

KINDS = ("reminder", "task", "timer")


def _entry(kind, id_, title, when, all_day=False, done=False, sub="", repeat="", priority=""):
    return {"kind": kind, "id": id_, "title": title, "when": when, "all_day": all_day, "done": done, "sub": sub, "repeat": repeat, "priority": priority}


def entries(sched, start: dt.datetime, end: dt.datetime, include_done=True) -> list:
    """Everything due in [start, end), earliest first (all-day tasks before timed items of the same day)."""
    out = []
    for r in sched.all_reminders():
        if r.get("cancelled"):
            continue
        if r.get("done") and not include_done:
            continue
        for w in occurrences(r, start, end):
            out.append(_entry("reminder", r["id"], r["text"], w, done=bool(r.get("done")), repeat=r.get("repeat", "")))
    for t in Tasks.all_tasks():
        if t.get("status") == "done" and not include_done:
            continue
        d = t.get("due") or ""
        if not d:
            continue
        timed = len(d) > 10
        w = dt.datetime.fromisoformat(d) if timed else dt.datetime.combine(dt.date.fromisoformat(d), dt.time())
        if start <= w < end:
            out.append(_entry("task", t["id"], t["title"], w, all_day=not timed, done=t.get("status") == "done", priority=t.get("priority", ""),
                              sub=t.get("list", "")))
    for tm in sched.active_timers():
        w = dt.datetime.fromtimestamp(tm["ends"])
        if start <= w < end:
            out.append(_entry("timer", tm["id"], tm["label"], w, sub="timer"))
    return sorted(out, key=lambda e: (e["when"].date(), not e["all_day"], e["when"], e["title"].lower()))


def day(sched, d: dt.date, include_done=True) -> list:
    s = dt.datetime.combine(d, dt.time())
    return entries(sched, s, s + dt.timedelta(days=1), include_done)


def week(sched, start: dt.date, days=7) -> dict:
    """{date: [entries]} for `days` days from `start`."""
    s = dt.datetime.combine(start, dt.time())
    items = entries(sched, s, s + dt.timedelta(days=days))
    out = {start + dt.timedelta(days=i): [] for i in range(days)}
    for e in items:
        out[e["when"].date()].append(e)
    return out


def overdue(sched, now: dt.datetime = None) -> list:
    """Tasks past their due date plus reminders that are still waiting although their time has passed (only possible while Jarvis was closed)."""
    now = now or dt.datetime.now()
    out = [_entry("task", t["id"], t["title"], dt.datetime.combine(Tasks.due_date(t), dt.time()), all_day=True, priority=t.get("priority", ""), sub=t.get("list", ""))
           for t in Tasks.overdue(now.date())]
    return sorted(out, key=lambda e: e["when"])


def summary(sched, now: dt.datetime = None) -> str:
    """A plain-language 'what is on today' for the AI and the greeting."""
    now = now or dt.datetime.now()
    today = [e for e in day(sched, now.date(), include_done=False)]
    late = overdue(sched, now)
    if not today and not late:
        return "Nothing is scheduled for today."
    lines = []
    for e in today:
        when = "all day" if e["all_day"] else e["when"].strftime("%H:%M")
        lines.append(f"{when} - {e['kind']}: {e['title']}" + (f" ({e['repeat']})" if e["repeat"] else ""))
    for e in late:
        lines.append(f"overdue task: {e['title']} (was due {e['when'].date().isoformat()})")
    return "\n".join(lines)
