# -*- coding: utf-8 -*-
"""Structured preferences that do not belong in .env (per-orb options, Commands-page pins and recents ...).

Stored in Data/prefs.json. Writes are atomic and values are merged over defaults, so an old or hand-edited file can
never break the app. Nothing is ever deleted from the file by the app except the single value you reset.
"""
import json
import os
import threading

from Backend.core.Config import DATA_DIR, log

PATH = DATA_DIR / "prefs.json"
_lock = threading.RLock()
_cache = None


def _load() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            try:
                with open(PATH, "r", encoding="utf-8") as f:
                    data = json.load(f)
                _cache = data if isinstance(data, dict) else {}
            except FileNotFoundError:
                _cache = {}
            except Exception as e:
                log.warning("prefs.json unreadable (%s); starting from defaults (the old file is kept)", e)
                try:
                    os.replace(PATH, str(PATH) + ".corrupt")
                except Exception:
                    pass
                _cache = {}
        return _cache


def _save():
    with _lock:
        try:
            tmp = str(PATH) + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(_cache, f, indent=2, ensure_ascii=False)
            os.replace(tmp, PATH)
        except Exception as e:
            log.warning("could not save prefs.json: %s", e)


def get(path: str, default=None):
    """get("orb.Glass.bubble", True) - dotted path into the JSON."""
    with _lock:
        cur = _load()
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur


def set(path: str, value):          # noqa: A001  (module-level name on purpose: Prefs.set)
    with _lock:
        cur = _load()
        parts = path.split(".")
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = cur[part] = {}
            cur = nxt
        cur[parts[-1]] = value
        _save()


def unset(path: str):
    """Forget one saved value (used by 'Reset to defaults' - it only affects settings, never user content)."""
    with _lock:
        cur = _load()
        parts = path.split(".")
        for part in parts[:-1]:
            cur = cur.get(part)
            if not isinstance(cur, dict):
                return
        if parts[-1] in cur:
            del cur[parts[-1]]
            _save()


def section(path: str, defaults: dict) -> dict:
    """The saved dict at `path` merged over `defaults` (unknown saved keys are dropped, wrong types fall back)."""
    saved = get(path, {})
    out = dict(defaults)
    if isinstance(saved, dict):
        for k, dv in defaults.items():
            if k in saved and isinstance(saved[k], type(dv)) or (k in saved and isinstance(dv, float) and isinstance(saved[k], int)):
                out[k] = saved[k]
    return out
