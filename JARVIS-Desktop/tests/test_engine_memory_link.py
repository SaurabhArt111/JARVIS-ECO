# -*- coding: utf-8 -*-
"""The Engine's new steps (Engine._memory_and_link / run_remote), without audio: memory answers, learned commands, alias expansion and
handing requests to the phone through a fake link manager."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("JARVIS_HOME", tempfile.mkdtemp(prefix="jarvis-home-"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pytest                                              # noqa: E402

pytest.importorskip("PyQt5")
from PyQt5.QtCore import QObject                           # noqa: E402

from Backend import brain, link                            # noqa: E402
from Backend.brain.vault import Vault                      # noqa: E402
from Backend.core import Engine as E                       # noqa: E402
from Backend.core.Result import Result                     # noqa: E402


class FakeManager:
    def __init__(self):
        self.sent = []
        self.store = type("S", (), {"peers": lambda s: [{"id": "x"}]})()

    def run_on_phone(self, text, origin="text"):
        self.sent.append(text)
        return {"ok": True, "text": f"Calling {text.split(' ', 1)[1]}."}

    def tool_on_phone(self, tool, args=None):
        self.sent.append(f"tool:{tool}")
        return {"ok": True, "text": "Your phone is ringing."}

    def phone_connected(self):
        return True


@pytest.fixture
def engine(tmp_path, monkeypatch):
    brain._brain = brain.Brain(Vault(tmp_path / "vault"))
    fm = FakeManager()
    monkeypatch.setattr(link, "_manager", fm)
    e = E.Engine.__new__(E.Engine)
    QObject.__init__(e)
    e._source = "voice"
    e._interrupted_at = 0.0
    e.dialog = type("D", (), {"waiting": lambda s: False, "waiting_secret": lambda s: False})()
    thought = []
    e._think = lambda text: (thought.append(text), Result(f"thought about: {text}", kind="chat"))[1]
    yield e, fm, thought
    brain._brain = None


def test_memory_then_alias_then_handover(engine):
    e, fm, thought = engine
    r = e._process("Rahul is my brother")
    assert r.ok and "Rahul is your brother" in r.text
    r = e._process("what do you know about my brother")
    assert "Relation: user's brother" in r.text
    r = e._process("call my brother")                        # alias -> "call Rahul" -> phone
    assert fm.sent == ["call Rahul"] and r.text == "On your phone: Calling Rahul."
    r = e._process("where is my phone")
    assert fm.sent[-1] == "tool:ring" and "ringing" in r.text
    r = e._process("open chrome on my pc")                   # explicit local target: the phrase is removed before thinking
    assert thought[-1] == "open chrome"
    r = e._process("call Mom", remote=True)                  # a request FROM the phone is never handed back
    assert fm.sent[-1] == "tool:ring" and thought[-1] == "call Mom"


def test_learned_command_runs_each_step(engine):
    e, fm, thought = engine
    e._process("when I say movie mode, set volume to 30 and open netflix")
    r = e._process("movie mode")
    assert thought[-2:] == ["set volume to 30", "open netflix"]
    assert r.text.startswith("Movie mode: thought about: set volume to 30.")


def test_world_contains_memory(engine, monkeypatch):
    e, fm, thought = engine
    e._process("Rahul is my brother")
    monkeypatch.setattr(E.Context, "block", lambda *a, **k: "STATE")
    e.scheduler = None
    w = e._world("call rahul")
    assert "MEMORY" in w and "Rahul [person]" in w and "JARVIS Link" in w
