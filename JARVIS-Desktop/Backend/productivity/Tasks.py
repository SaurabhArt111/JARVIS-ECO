# -*- coding: utf-8 -*-
"""To-do tasks. Stored in Data/tasks.json.

A task has a title, optional details, an optional due date (or date and time), a priority and a list name ("Work", "Home" ...).
Like reminders and notes: the AI and voice commands can add, change and complete tasks but never remove one. "Delete" on the Productivity page
moves it to the trash (hidden, restorable); only `purge` from there removes it for good. Changes keep the old values in `history`.
"""
import datetime as dt
import json
import os
import re
import threading
import uuid

from Backend.core.Config import DATA_DIR, log

PATH = DATA_DIR / "tasks.json"
PRIORITIES = ("low", "normal", "high")
_lock = threading.RLock()


def _now():
    return dt.datetime.now().isoformat(timespec="minutes")


def _read():
    with _lock:
        try:
            data = json.loads(PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except Exception as e:
            log.warning("tasks.json is unreadable (%s); keeping a copy before continuing", e)
            try:
                os.replace(PATH, str(PATH) + f".corrupt-{int(dt.datetime.now().timestamp())}")
            except Exception:
                pass
            return []


def _write(items):
    with _lock:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(PATH) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
        os.replace(tmp, PATH)


def _clean_due(due) -> str:
    """'' | 'YYYY-MM-DD' | 'YYYY-MM-DDTHH:MM' (accepts a date / datetime object too)."""
    if due is None or due == "":
        return ""
    if isinstance(due, dt.datetime):
        return due.isoformat(timespec="minutes") if (due.hour or due.minute) else due.date().isoformat()
    if isinstance(due, dt.date):
        return due.isoformat()
    due = str(due).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", due):
        dt.date.fromisoformat(due)
        return due
    return dt.datetime.fromisoformat(due).isoformat(timespec="minutes")


def due_date(t) -> "dt.date | None":
    d = t.get("due") or ""
    return dt.date.fromisoformat(d[:10]) if d else None


# ------------------------------------------------------------------------------------------------ API
def add(title, due=None, notes="", priority="normal", list_name=""):
    title = (title or "").strip()
    if not title:
        raise ValueError("A task needs a title.")
    with _lock:
        items = _read()
        item = {"id": uuid.uuid4().hex[:8], "title": title, "notes": (notes or "").strip(), "due": _clean_due(due),
                "priority": priority if priority in PRIORITIES else "normal", "list": (list_name or "").strip()[:40], "status": "open", "created": _now()}
        items.append(item)
        _write(items)
        return item


def _update(tid, fn):
    with _lock:
        items = _read()
        for t in items:
            if t.get("id") == tid:
                fn(t)
                _write(items)
                return dict(t)
    return None


def get(tid):
    return next((t for t in _read() if t.get("id") == tid), None)


def update(tid, title=None, due=None, notes=None, priority=None, list_name=None):
    """Change any of the fields (None = leave as it is; due="" clears the date). The old values go to `history`."""
    def fn(t):
        t.setdefault("history", []).append({k: t.get(k) for k in ("title", "due", "notes", "priority", "list")} | {"changed": _now()})
        if title is not None and title.strip():
            t["title"] = title.strip()
        if due is not None:
            t["due"] = _clean_due(due)
        if notes is not None:
            t["notes"] = notes.strip()
        if priority in PRIORITIES:
            t["priority"] = priority
        if list_name is not None:
            t["list"] = list_name.strip()[:40]
    return _update(tid, fn)


def set_done(tid, done=True):
    def fn(t):
        t["status"] = "done" if done else "open"
        if done:
            t["done_at"] = _now()
        else:
            t.pop("done_at", None)
    return _update(tid, fn)


def delete(tid):
    return _update(tid, lambda t: t.__setitem__("deleted", _now()))


def restore(tid):
    return _update(tid, lambda t: t.pop("deleted", None))


def purge(tid) -> bool:
    """Remove a task that is already in the trash for good (refuses anything else)."""
    with _lock:
        items = _read()
        keep = [t for t in items if not (t.get("id") == tid and t.get("deleted"))]
        if len(keep) == len(items):
            return False
        _write(keep)
        return True


def all_tasks(include_deleted=False):
    return [t for t in _read() if include_deleted or not t.get("deleted")]


def trash():
    return sorted([t for t in _read() if t.get("deleted")], key=lambda t: t["deleted"], reverse=True)


def lists() -> list:
    return sorted({t.get("list", "") for t in all_tasks() if t.get("list")})


_PRI = {"high": 0, "normal": 1, "low": 2}


def sort_key(t):
    """Open tasks first; then by due date (no date last), then priority."""
    return (t.get("status") == "done", t.get("due") or "9999", _PRI.get(t.get("priority"), 1), t.get("created", ""))


def open_tasks(today: dt.date = None):
    return sorted([t for t in all_tasks() if t.get("status") != "done"], key=sort_key)


def overdue(today: dt.date = None):
    today = today or dt.date.today()
    return [t for t in open_tasks() if due_date(t) and due_date(t) < today]


def due_on(day: dt.date):
    return [t for t in open_tasks() if due_date(t) == day]


def counts(today: dt.date = None) -> dict:
    today = today or dt.date.today()
    op = open_tasks()
    return {"open": len(op), "overdue": len([t for t in op if due_date(t) and due_date(t) < today]),
            "today": len([t for t in op if due_date(t) == today]), "done": len([t for t in all_tasks() if t.get("status") == "done"])}


_STOP = {"the", "a", "an", "my", "to", "of", "for", "task", "tasks", "todo", "that", "this", "it"}


def _words(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _STOP and len(w) > 1}


def find(query, include_done=False):
    q = _words(query)
    if not q:
        return []
    scored = []
    for t in all_tasks():
        if t.get("status") == "done" and not include_done:
            continue
        overlap = len(q & _words(t["title"] + " " + t.get("notes", "")))
        if overlap:
            scored.append((overlap / len(q), t))
    return [t for _, t in sorted(scored, key=lambda p: p[0], reverse=True)]
