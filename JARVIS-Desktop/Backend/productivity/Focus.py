# -*- coding: utf-8 -*-
"""Island modules' little state: the focus timer (Pomodoro), the water log and the file shelf. Saved in the data folder, so they survive
a restart; nothing here needs a timer of its own - the times are absolute and the island just reads them.

    focus      start(kind) / pause() / resume() / reset() / remaining() / finished()       kinds: focus 25 min, short 5, long 15
    water      drink(ml) / today() -> {"ml", "goal", "hours": {hour: ml}}                 goal from the WaterGoalMl setting (2000)
    shelf      add(paths) / remove(path) / clear() / items()                               files are referenced, never copied or moved
"""
import datetime as dt
import json
import os
import threading
import time
from pathlib import Path

from Backend.core import Config
from Backend.core.Config import DATA_DIR

KINDS = {"focus": ("Focus time", 25 * 60), "short": ("Short break", 5 * 60), "long": ("Long break", 15 * 60)}
_lock = threading.Lock()


def _path(name):
    return Path(os.environ.get("JARVIS_ISLAND_STATE", str(DATA_DIR))) / name


def _load(name, default):
    try:
        return json.loads(_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _save(name, data):
    p = _path(name)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, p)


# ================================================================================================ focus timer
def focus() -> dict:
    with _lock:
        f = _load("focus.json", {})
    f.setdefault("kind", "focus"); f.setdefault("running", False); f.setdefault("end", 0.0); f.setdefault("left", KINDS[f["kind"]][1])
    today = dt.date.today().isoformat()
    if f.get("day") != today:
        f["day"], f["done"] = today, 0
    return f


def _put(f):
    with _lock:
        _save("focus.json", f)


def start(kind="focus", now=None) -> dict:
    now = now or time.time()
    f = focus()
    f.update(kind=kind if kind in KINDS else "focus", running=True)
    f["end"] = now + KINDS[f["kind"]][1]
    f["left"] = KINDS[f["kind"]][1]
    f["announced"] = False
    _put(f)
    return f


def pause(now=None) -> dict:
    f = focus()
    if f["running"]:
        f.update(running=False, left=max(0, f["end"] - (now or time.time())))
        _put(f)
    return f


def resume(now=None) -> dict:
    f = focus()
    if not f["running"] and f["left"] > 0:
        f.update(running=True, end=(now or time.time()) + f["left"], announced=False)
        _put(f)
    return f


def reset(kind=None) -> dict:
    f = focus()
    k = kind if kind in KINDS else f["kind"]
    f.update(kind=k, running=False, end=0.0, left=KINDS[k][1], announced=False)
    _put(f)
    return f


def remaining(now=None) -> float:
    f = focus()
    return max(0.0, f["end"] - (now or time.time())) if f["running"] else float(f["left"])


def finished(now=None):
    """The session that just ran out (once): its label, else None. Counts finished focus sessions for today."""
    f = focus()
    if f["running"] and f["end"] <= (now or time.time()) and not f.get("announced"):
        f.update(running=False, left=0, announced=True)
        if f["kind"] == "focus":
            f["done"] = f.get("done", 0) + 1
        _put(f)
        return KINDS[f["kind"]][0]
    return None


# ================================================================================================ water
def water_goal() -> int:
    g = Config.get("WaterGoalMl", "2000")
    return int(g) if str(g).isdigit() and int(g) > 0 else 2000


def water_today(day=None) -> dict:
    day = (day or dt.date.today()).isoformat()
    with _lock:
        log = _load("water.json", {})
    d = log.get(day, {})
    hours = {int(h): ml for h, ml in d.items()}
    return {"ml": sum(hours.values()), "goal": water_goal(), "hours": hours}


def drink(ml=250, when=None) -> dict:
    when = when or dt.datetime.now()
    with _lock:
        log = _load("water.json", {})
        day = log.setdefault(when.date().isoformat(), {})
        day[str(when.hour)] = day.get(str(when.hour), 0) + int(ml)
        for k in sorted(log)[:-60]:                       # keep two months
            log.pop(k, None)
        _save("water.json", log)
    return water_today(when.date())


# ================================================================================================ file shelf
def shelf() -> list:
    """Parked files and folders that still exist: [{"path", "name", "size", "folder"}]."""
    with _lock:
        items = _load("shelf.json", [])
    out = []
    for p in items:
        try:
            st = os.stat(p)
        except OSError:
            continue
        out.append({"path": p, "name": os.path.basename(p.rstrip("\\/")) or p, "size": 0 if os.path.isdir(p) else st.st_size, "folder": os.path.isdir(p)})
    return out


def shelf_add(paths) -> list:
    with _lock:
        items = _load("shelf.json", [])
        for p in paths:
            p = os.path.abspath(str(p))
            if os.path.exists(p) and p not in items:
                items.append(p)
        _save("shelf.json", items[-40:])
    return shelf()


def shelf_remove(path) -> list:
    with _lock:
        items = [p for p in _load("shelf.json", []) if p != path]
        _save("shelf.json", items)
    return shelf()


def shelf_clear() -> list:
    """Empties the shelf - the files themselves are untouched (they were only referenced)."""
    with _lock:
        _save("shelf.json", [])
    return []
