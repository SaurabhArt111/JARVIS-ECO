"""v5.9.7: Bluetooth "Nearby" code (must match the phone), walk-away lock only after a sighting, and Efficiency mode rules."""
import time

from Backend.link import nearby
from Backend.core import Power


def test_token_matches_the_phone():
    assert nearby.token(bytes(range(32)), 1).hex() == "351589e63d782633"


def test_walk_away_locks_only_after_the_phone_was_seen(monkeypatch):
    locked = []
    monkeypatch.setattr(nearby, "_lock_windows", lambda: locked.append(1) or True)
    monkeypatch.setattr(nearby.Config, "flag", lambda k, d=False: True if k == "WalkAwayLock" else d)
    monkeypatch.setattr(nearby.Config, "get", lambda k, d="": "2" if k == "WalkAwayMinutes" else d)
    nearby._state.update(seen={}, armed=False)
    nearby._walk_away_check()
    assert locked == []                                   # never heard: never lock
    nearby._state["seen"]["p"] = time.time()
    nearby._walk_away_check()                             # here: arms
    nearby._state["seen"]["p"] = time.time() - 60
    nearby._walk_away_check()
    assert locked == []                                   # gone 1 min < 2 min
    nearby._state["seen"]["p"] = time.time() - 180
    nearby._walk_away_check()
    assert locked == [1]                                  # gone 3 min: locked once
    nearby._walk_away_check()
    assert locked == [1]                                  # not again until it comes back


def test_efficiency_only_when_idle_and_hidden(monkeypatch):
    applied = []
    monkeypatch.setattr(Power, "_apply", lambda on: applied.append(on))
    monkeypatch.setattr(Power.Config, "flag", lambda k, d=False: True)
    Power.set_window_visible(False); Power.set_busy("idle")
    assert applied[-1] is True
    Power.set_busy("listening")
    assert applied[-1] is False
    Power.set_busy("idle"); Power.set_window_visible(True)
    assert applied[-1] is False
