# -*- coding: utf-8 -*-
"""Health registry: success/failure counters per component (AI providers, STT, TTS, wake word, mic ...).

Used for the fallback error counters, cooldowns (circuit breaker) and the Settings > AI status panel.
"""
import threading
import time

_lock = threading.RLock()
_c = {}
_listeners = []


def _get(name):
    return _c.setdefault(name, {"name": name, "ok": 0, "fail": 0, "consecutive": 0, "last_error": "", "last_kind": "",
                                "last_fail_ts": 0.0, "last_ok_ts": 0.0, "avg_ms": 0.0, "cooldown_until": 0.0,
                                "fallbacks": 0})


def on_change(cb):
    _listeners.append(cb)


def _emit(name):
    for cb in list(_listeners):
        try:
            cb(name, dict(_c[name]))
        except Exception:
            pass


def ok(name, ms=None):
    with _lock:
        c = _get(name)
        c["ok"] += 1
        c["consecutive"] = 0
        c["last_ok_ts"] = time.time()
        c["cooldown_until"] = 0.0
        if ms is not None:
            c["avg_ms"] = ms if not c["avg_ms"] else c["avg_ms"] * 0.7 + ms * 0.3
    _emit(name)


def fail(name, message, kind="error", cooldown=0.0):
    with _lock:
        c = _get(name)
        c["fail"] += 1
        c["consecutive"] += 1
        c["last_error"], c["last_kind"] = str(message)[:300], kind
        c["last_fail_ts"] = time.time()
        if cooldown:
            c["cooldown_until"] = time.time() + cooldown
    _emit(name)


def fell_back(name):
    with _lock:
        _get(name)["fallbacks"] += 1
    _emit(name)


def cooling(name):
    with _lock:
        return _get(name)["cooldown_until"] > time.time()


def cooldown_left(name):
    with _lock:
        return max(0, int(_get(name)["cooldown_until"] - time.time()))


def reset_cooldown(name=None):
    with _lock:
        for k, c in _c.items():
            if name in (None, k):
                c["cooldown_until"] = 0.0


def snapshot():
    with _lock:
        return {k: dict(v) for k, v in _c.items()}


def get(name):
    with _lock:
        return dict(_get(name))
