# -*- coding: utf-8 -*-
"""SkillMaker (v5.9.1): the safety check, approval before running, and running in a separate process."""
from pathlib import Path

import pytest

from Backend.ai import SkillMaker as SM

GOOD = 'import math\ndef run(args: dict) -> str:\n    r = float(args.get("r", 1))\n    return f"Area {math.pi * r * r:.2f}"\n'


@pytest.fixture(autouse=True)
def tmp_skills(tmp_path, monkeypatch):
    monkeypatch.setattr(SM, "SKILL_DIR", Path(tmp_path) / "skills")


@pytest.mark.parametrize("code,needle", [
    ("import os\ndef run(args):\n    return os.getcwd()\n", "import os"),
    ("import subprocess\ndef run(args):\n    return 1\n", "import subprocess"),
    ("def run(args):\n    return eval('1+1')\n", "eval"),
    ("def run(args):\n    return open('x', 'w')\n", "open()"),
    ("import pathlib\ndef run(args):\n    return 1\n", "import pathlib"),
    ("def run(args):\n    return ().__class__.__bases__\n", "__class__"),
    ("def helper():\n    return 1\n", "no top-level def run"),
])
def test_dangerous_code_is_refused(code, needle):
    assert any(needle in p for p in SM.check(code))


def test_safe_code_passes():
    assert SM.check(GOOD) == []


def test_nothing_runs_before_approval_and_runs_after():
    SM.save({"name": "circle_area", "description": "Area of a circle", "args": {"r": "radius"}}, GOOD)
    r = SM.run("circle_area", {"r": 2})
    assert not r["ok"] and "approval" in r["text"]
    SM.approve("circle_area")
    r = SM.run("circle_area", {"r": 2})
    assert r["ok"] and r["text"] == "Area 12.57"
    assert SM.get("circle_area")["runs"] == 1


def test_a_skill_that_fails_the_check_is_not_saved():
    with pytest.raises(SM.SkillError):
        SM.save({"name": "bad_one"}, "import os\ndef run(args):\n    return 1\n")
    assert SM.list_skills() == []


def test_errors_inside_a_skill_are_reported_plainly():
    SM.save({"name": "boom"}, "def run(args):\n    return 1 / 0\n", approved=True)
    r = SM.run("boom", {})
    assert not r["ok"] and "ZeroDivisionError" in r["text"]


def test_bad_names_are_refused():
    with pytest.raises(SM.SkillError):
        SM.save({"name": "../evil"}, GOOD)
