# -*- coding: utf-8 -*-
"""Timers and reminders. Reminders persist to Data/reminders.json and are only
ever marked as done / cancelled / rescheduled / "deleted" - a deleted one is hidden (and can be restored from the Productivity page's trash); only the
user, from that page, can remove it for good (`purge`). The AI and voice commands never do. The time parser lives in Backend/productivity/TimeParse.py.

Reminders can repeat (daily / weekdays / weekly / monthly): when one fires it moves itself to the next time. Running timers are kept in
Data/timers.json so they survive a restart of Jarvis."""
import calendar
import datetime as dt
import json
import os
import re
import threading
import time
import uuid

from Backend.core.Config import DATA_DIR, REMINDERS_PATH, log

from Backend.productivity.TimeParse import parse_duration, parse_when   # noqa: E402,F401  (re-exported: Skills / Engine use these names)


TIMERS_PATH = DATA_DIR / "timers.json"
REPEATS = ("", "daily", "weekdays", "weekly", "monthly")
REPEAT_NAMES = {"": "Once", "daily": "Every day", "weekdays": "Weekdays", "weekly": "Every week", "monthly": "Every month"}


def clean_repeat(v) -> str:
    v = (v or "").strip().lower().replace("every ", "").replace("each ", "")
    return {"day": "daily", "everyday": "daily", "daily": "daily", "weekday": "weekdays", "weekdays": "weekdays", "week": "weekly", "weekly": "weekly",
            "month": "monthly", "monthly": "monthly", "": "", "once": "", "never": "", "none": "", "no": "", "off": ""}.get(v, "")


def _add_months(d: dt.datetime, n: int, anchor_day: int = None) -> dt.datetime:
    m = d.month - 1 + n
    y, m = d.year + m // 12, m % 12 + 1
    day = min(anchor_day or d.day, calendar.monthrange(y, m)[1])
    return d.replace(year=y, month=m, day=day)


def next_occurrence(when: dt.datetime, repeat: str, after: dt.datetime, anchor_day: int = None):
    """The first time of the repeating series that starts at `when` which lies after `after` (None when it does not repeat)."""
    repeat = clean_repeat(repeat)
    if not repeat:
        return None
    n, k = when, 0
    while n <= after and k < 20000:
        if repeat == "daily":
            n += dt.timedelta(days=1)
        elif repeat == "weekly":
            n += dt.timedelta(days=7)
        elif repeat == "weekdays":
            n += dt.timedelta(days=1)
            while n.weekday() >= 5:
                n += dt.timedelta(days=1)
        else:
            n = _add_months(n, 1, anchor_day or when.day)
        k += 1
    return n


def occurrences(r: dict, start: dt.datetime, end: dt.datetime) -> list:
    """Times a reminder is (or will be) due inside [start, end) - one for a single reminder, several for a repeating one."""
    try:
        w = dt.datetime.fromisoformat(r["when"])
    except (KeyError, ValueError):
        return []
    if not r.get("repeat"):
        return [w] if start <= w < end else []
    out, k = [], 0
    while w < end and k < 400:
        if w >= start:
            out.append(w)
        w = next_occurrence(w, r["repeat"], w, r.get("anchor_day"))
        k += 1
    return out


class Scheduler:
    """Background ticker. `on_event(dict)` is called from the scheduler thread."""

    def __init__(self, on_event):
        self.on_event = on_event
        self.timers = {}          # id -> {"label","ends","seconds"}
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._load_timers()
        self._thread = threading.Thread(target=self._run, daemon=True, name="scheduler")
        self._thread.start()

    # ---- timers
    def _load_timers(self):
        """Countdowns that were still running when Jarvis was closed come back (the ones that ran out meanwhile are dropped)."""
        try:
            data = json.loads(TIMERS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        now = time.time()
        for t in data if isinstance(data, list) else []:
            try:
                if float(t["ends"]) > now + 1:
                    self.timers[t["id"]] = {"id": str(t["id"]), "label": str(t.get("label", "Timer")), "seconds": int(t["seconds"]), "ends": float(t["ends"])}
            except (KeyError, ValueError, TypeError):
                continue

    def _save_timers(self):
        try:
            tmp = str(TIMERS_PATH) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(list(self.timers.values()), f)
            os.replace(tmp, TIMERS_PATH)
        except OSError as e:
            log.debug("could not save timers: %s", e)

    def add_timer(self, seconds, label="Timer"):
        tid = uuid.uuid4().hex[:6]
        with self._lock:
            self.timers[tid] = {"id": tid, "label": label, "seconds": int(seconds), "ends": time.time() + seconds}
            self._save_timers()
        return self.timers[tid]

    def stop_timers(self):
        with self._lock:
            n = len(self.timers)
            self.timers.clear()   # countdowns only (a timer is not user content)
            self._save_timers()
        return n

    def stop_timer(self, tid):
        """Stop one running countdown."""
        with self._lock:
            hit = self.timers.pop(tid, None) is not None
            self._save_timers()
            return hit

    def update_timer(self, tid, label=None, seconds_left=None):
        """Rename a running timer and / or change how long is left."""
        with self._lock:
            t = self.timers.get(tid)
            if t is None:
                return None
            if label is not None and label.strip():
                t["label"] = label.strip()[:60]
            if seconds_left is not None and seconds_left > 0:
                t["ends"] = time.time() + seconds_left
                t["seconds"] = max(int(seconds_left), 1)
            self._save_timers()
            return dict(t)

    def mark_done(self, rid):
        """Mark a reminder as done. It stays in reminders.json (nothing is removed)."""
        with self._lock:
            items = self._read()
            hit = False
            for r in items:
                if r.get("id") == rid and not r.get("done"):
                    w0 = dt.datetime.fromisoformat(r["when"])
                    nxt = next_occurrence(w0, r.get("repeat"), max(w0, dt.datetime.now()), r.get("anchor_day")) if r.get("repeat") else None
                    if nxt:                                            # a repeating reminder: this time is done, the next one stays
                        r["when"] = nxt.isoformat(timespec="minutes")
                        hit = True
                        continue
                    r["done"], hit = True, True
                    r["done_at"] = dt.datetime.now().isoformat(timespec="minutes")
            if hit:
                self._write(items)
            return hit

    def active_timers(self):
        with self._lock:
            return sorted(self.timers.values(), key=lambda t: t["ends"])

    # ---- reminders (persisted, append-only; finished ones are flagged done)
    def _read(self):
        try:
            with open(REMINDERS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except FileNotFoundError:
            return []
        except Exception as e:
            log.warning("reminders.json is unreadable (%s); keeping a copy before continuing", e)
            try:
                os.replace(REMINDERS_PATH, str(REMINDERS_PATH) + f".corrupt-{int(time.time())}")
            except Exception:
                pass
            return []

    def _write(self, items):
        tmp = str(REMINDERS_PATH) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2)
        os.replace(tmp, REMINDERS_PATH)

    def add_reminder(self, when: dt.datetime, text: str, note_id: str = None, repeat: str = ""):
        with self._lock:
            items = self._read()
            item = {"id": uuid.uuid4().hex[:8], "when": when.isoformat(timespec="minutes"),
                    "text": text, "done": False, "created": dt.datetime.now().isoformat(timespec="minutes")}
            if note_id:
                item["note_id"] = note_id
            if clean_repeat(repeat):
                item["repeat"], item["anchor_day"] = clean_repeat(repeat), when.day
            items.append(item)
            self._write(items)
        return item

    def upcoming(self):
        return sorted([r for r in self._read() if not r.get("done") and not r.get("deleted")], key=lambda r: r["when"])

    def all_reminders(self, include_deleted=False):
        """Every reminder ever made (done and cancelled ones included), oldest first. Deleted ones only on request (the Productivity trash)."""
        return sorted([r for r in self._read() if include_deleted or not r.get("deleted")], key=lambda r: r.get("when", ""))

    def recent_done(self, n=5):
        done = [r for r in self._read() if r.get("done") and not r.get("deleted")]
        return sorted(done, key=lambda r: r.get("when", ""), reverse=True)[:n]

    def get_reminder(self, rid):
        return next((r for r in self._read() if r.get("id") == rid), None)

    def _update(self, rid, fn):
        with self._lock:
            items = self._read()
            for r in items:
                if r.get("id") == rid:
                    fn(r)
                    self._write(items)
                    return dict(r)
        return None

    def reschedule(self, rid, when: dt.datetime):
        """Move a reminder to a new time. A reminder that already fired comes back to life. The old time is kept in `history`."""
        def fn(r):
            r.setdefault("history", []).append({"when": r.get("when"), "text": r.get("text"), "changed": dt.datetime.now().isoformat(timespec="minutes")})
            r["when"] = when.isoformat(timespec="minutes")
            r["done"] = False
            r.pop("done_at", None)
            r.pop("cancelled", None)
        return self._update(rid, fn)

    def set_text(self, rid, text: str):
        def fn(r):
            r.setdefault("history", []).append({"when": r.get("when"), "text": r.get("text"), "changed": dt.datetime.now().isoformat(timespec="minutes")})
            r["text"] = text
        return self._update(rid, fn)

    def update_reminder(self, rid, text=None, when: dt.datetime = None, repeat=None):
        """Change wording, time and / or repetition in one step (the old values go to `history`). Returns the reminder or None."""
        def fn(r):
            r.setdefault("history", []).append({"when": r.get("when"), "text": r.get("text"), "changed": dt.datetime.now().isoformat(timespec="minutes")})
            if text is not None and text.strip():
                r["text"] = text.strip()
            if when is not None:
                r["when"] = when.isoformat(timespec="minutes")
                r["done"] = False
                r.pop("done_at", None)
                r.pop("cancelled", None)
                if r.get("repeat"):
                    r["anchor_day"] = when.day
            if repeat is not None:
                rp = clean_repeat(repeat)
                if rp:
                    r["repeat"] = rp
                    r["anchor_day"] = dt.datetime.fromisoformat(r["when"]).day
                else:
                    r.pop("repeat", None); r.pop("anchor_day", None)
        return self._update(rid, fn)

    def delete_reminder(self, rid):
        """Move to the trash: hidden and silent, restorable. (Only `purge_reminder`, used by the trash page, removes it for good.)"""
        return self._update(rid, lambda r: r.__setitem__("deleted", dt.datetime.now().isoformat(timespec="minutes")))

    def restore_reminder(self, rid):
        return self._update(rid, lambda r: r.pop("deleted", None))

    def purge_reminder(self, rid) -> bool:
        """Permanently remove a reminder that is already in the trash. Refuses anything that is not."""
        with self._lock:
            items = self._read()
            keep = [r for r in items if not (r.get("id") == rid and r.get("deleted"))]
            if len(keep) == len(items):
                return False
            self._write(keep)
            return True

    def trash(self):
        return sorted([r for r in self._read() if r.get("deleted")], key=lambda r: r["deleted"], reverse=True)

    def cancel(self, rid):
        """Cancel = flag it. The reminder stays in reminders.json (nothing is deleted)."""
        def fn(r):
            r["done"], r["cancelled"] = True, True
            r["done_at"] = dt.datetime.now().isoformat(timespec="minutes")
        return self._update(rid, fn)

    def check_reminders(self, now: dt.datetime = None) -> list:
        """Fire every reminder whose time has come (a repeating one moves on to its next time). Returns what fired."""
        now = now or dt.datetime.now()
        due = []
        with self._lock:
            items = self._read()
            changed = False
            for r in items:
                if r.get("done") or r.get("deleted") or dt.datetime.fromisoformat(r["when"]) > now:
                    continue
                fired = dict(r)
                nxt = next_occurrence(dt.datetime.fromisoformat(r["when"]), r.get("repeat"), now, r.get("anchor_day")) if r.get("repeat") else None
                if nxt:                                    # repeating: move on to the next time, stay active
                    r["when"], r["last_fired"] = nxt.isoformat(timespec="minutes"), fired["when"]
                else:
                    r["done"] = True
                due.append(fired)
                changed = True
            if changed:
                self._write(items)
        for r in due:
            self.on_event({"type": "reminder", "text": r["text"], "when": r["when"], "repeat": r.get("repeat", "")})
        return due

    def _run(self):
        while not self._stop.wait(1.0):
            try:
                now = time.time()
                fired = []
                with self._lock:
                    for tid, t in list(self.timers.items()):
                        if now >= t["ends"]:
                            fired.append(t)
                            del self.timers[tid]
                if fired:
                    with self._lock:
                        self._save_timers()
                for t in fired:
                    self.on_event({"type": "timer_done", "label": t["label"], "seconds": t["seconds"]})
                if int(now) % 5 == 0:
                    self.check_reminders()
            except Exception as e:
                log.warning("scheduler error: %s", e)

    def shutdown(self):
        self._stop.set()
