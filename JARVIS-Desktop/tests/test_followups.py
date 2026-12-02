# -*- coding: utf-8 -*-
import json
from pathlib import Path

import pytest

from Backend.core import Followups as F

CASES = json.loads((Path(__file__).resolve().parents[2] / "docs" / "tests" / "followup_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("c", CASES["resolve"], ids=lambda c: c["in"])
def test_resolve(c):
    F.reset()
    if c.get("person"):
        F.remember_person(c["person"])
    if c.get("content"):
        F.remember_content(c["content"])
    if c.get("items"):
        kind, titles = c["items"]
        F.remember_list(kind, [{"title": t, "query": t} for t in titles])
    assert F.resolve(c["in"]) == c["out"]


@pytest.mark.parametrize("c", CASES["split"], ids=lambda c: c["in"])
def test_split(c):
    got = F.split(c["in"])
    assert (None if got is None else [list(x) for x in got]) == c["out"]


@pytest.mark.parametrize("c", CASES["confirm"], ids=lambda c: c["in"])
def test_confirm(c):
    assert bool(F.needs_confirmation(c["in"])) == c["ask"]


def test_confirmation_flow():
    F.reset()
    F.ask("Start a WhatsApp video call with Rahul?", "whatsapp video call Rahul")
    assert F.answer("yes please") == ("yes", "whatsapp video call Rahul")
    assert F.answer("yes") == (None, "")                   # used up
    F.ask("q", "cmd")
    assert F.answer("no") == ("no", "")
    F.ask("q", "cmd")
    assert F.answer("what's the weather") == (None, "")


@pytest.mark.parametrize("c", CASES["note"], ids=lambda c: c["in"])
def test_note_request(c):
    F.reset()
    assert F.note_request(c["in"]) == c["who"]


@pytest.mark.parametrize("c", CASES["direct"], ids=lambda c: c["in"])
def test_direct(c):
    got = F.direct(c["in"])
    assert (got[0] if got else None) == c["tool"]
    if got:
        assert got[1] == c["args"]
