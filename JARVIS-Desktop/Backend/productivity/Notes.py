# -*- coding: utf-8 -*-
"""Notes. Stored in Data/Notes/notes.json (the single source of truth that EVERY part of Jarvis reads,
including the chat AI - so nobody has to guess what is in your notes).

* Nothing is deleted by Jarvis' AI or voice. Editing keeps the old wording in `history`. "Delete" on the Productivity page moves a note to the trash
  (hidden, restorable); only `purge` from that page removes it for good.
* A note may be linked to a reminder (`reminder_id`) - that is how "reschedule the note" knows which reminder to move.
* Your old Data/Notes/notes.txt is imported once and then left exactly as it was.
"""
import datetime as dt
import json
import os
import re
import threading
import uuid

from Backend.core.Config import NOTES_DIR, log

PATH = NOTES_DIR / "notes.json"
LEGACY = NOTES_DIR / "notes.txt"
_lock = threading.RLock()
_STOP = {"the", "a", "an", "my", "of", "to", "about", "that", "this", "note", "notes", "for", "on", "at", "in", "and", "is", "it"}


def _write(items):
    tmp = str(PATH) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, indent=2, ensure_ascii=False)
    os.replace(tmp, PATH)


def _import_legacy():
    items = []
    try:
        for line in LEGACY.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            m = re.match(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2})\]\s*(.*)$", line)
            created = f"{m.group(1)}T{m.group(2)}" if m else dt.datetime.now().isoformat(timespec="minutes")
            items.append({"id": uuid.uuid4().hex[:8], "text": (m.group(3) if m else line).strip(), "created": created})
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("could not import notes.txt: %s", e)
    return items


def _read():
    with _lock:
        if not PATH.exists():
            items = _import_legacy()
            if items:
                _write(items)
            return items
        try:
            with open(PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except Exception as e:
            log.warning("notes.json is unreadable (%s); keeping a copy before continuing", e)
            try:
                os.replace(PATH, str(PATH) + f".corrupt-{int(dt.datetime.now().timestamp())}")
            except Exception:
                pass
            return []


# ------------------------------------------------------------------------------------ API
def all_notes(include_deleted=False):
    """Oldest first. Notes in the trash only on request."""
    return [x for x in _read() if include_deleted or not x.get("deleted")]


def latest(n=5):
    return all_notes()[-n:][::-1]


def trash():
    return sorted([x for x in _read() if x.get("deleted")], key=lambda x: x["deleted"], reverse=True)


def get(nid):
    return next((x for x in _read() if x.get("id") == nid), None)


def add(text, reminder_id=None):
    with _lock:
        items = _read()
        item = {"id": uuid.uuid4().hex[:8], "text": text.strip(), "created": dt.datetime.now().isoformat(timespec="minutes")}
        if reminder_id:
            item["reminder_id"] = reminder_id
        items.append(item)
        _write(items)
        return item


def _update(nid, fn):
    with _lock:
        items = _read()
        for x in items:
            if x.get("id") == nid:
                fn(x)
                _write(items)
                return dict(x)
    return None


def edit(nid, text):
    def fn(x):
        x.setdefault("history", []).append({"text": x.get("text"), "changed": dt.datetime.now().isoformat(timespec="minutes")})
        x["text"] = text.strip()
    return _update(nid, fn)


def append(nid, extra):
    def fn(x):
        x.setdefault("history", []).append({"text": x.get("text"), "changed": dt.datetime.now().isoformat(timespec="minutes")})
        x["text"] = (x.get("text", "").rstrip(". ") + ". " + extra.strip()).strip()
    return _update(nid, fn)


def set_pinned(nid, on=True):
    return _update(nid, lambda x: x.__setitem__("pinned", bool(on)) if on else x.pop("pinned", None))


def delete(nid):
    """To the trash (hidden, restorable)."""
    return _update(nid, lambda x: x.__setitem__("deleted", dt.datetime.now().isoformat(timespec="minutes")))


def restore(nid):
    return _update(nid, lambda x: x.pop("deleted", None))


def purge(nid) -> bool:
    """Remove a note that is already in the trash for good (refuses anything else)."""
    with _lock:
        items = _read()
        keep = [x for x in items if not (x.get("id") == nid and x.get("deleted"))]
        if len(keep) == len(items):
            return False
        _write(keep)
        return True


def link_reminder(nid, rid):
    return _update(nid, lambda x: x.__setitem__("reminder_id", rid))


def _words(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _STOP and len(w) > 1}


def find(query):
    """Notes whose text shares words with `query`, best match first."""
    q = _words(query)
    if not q:
        return []
    scored = []
    for x in all_notes():
        overlap = len(q & _words(x.get("text")))
        if overlap:
            scored.append((overlap / len(q), x))
    return [x for _, x in sorted(scored, key=lambda p: p[0], reverse=True)]
