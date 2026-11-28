# -*- coding: utf-8 -*-
"""Brain vault + memory rules. Runs the shared case table (docs/tests/brain_cases.json) that JARVIS Android also runs."""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Backend.brain import Brain                          # noqa: E402
from Backend.brain.capture import split_steps            # noqa: E402
from Backend.brain.vault import Note, Vault, content_hash, merge_daily, parse_list, fmt_list   # noqa: E402

CASES = json.loads((ROOT.parent / "docs" / "tests" / "brain_cases.json").read_text(encoding="utf-8"))


def fresh(tmp_path, setup=()):
    b = Brain(Vault(tmp_path / "vault"))
    for line in setup:
        assert b.capture(line) is not None, f"setup line not captured: {line}"
    return b


def test_capture_cases(tmp_path):
    for i, c in enumerate(CASES["capture"]):
        b = fresh(tmp_path / str(i), c.get("setup", ()))
        got = b.capture(c["say"])
        where = f"case {i}: {c['say']!r} -> {got}"
        if c["kind"] is None:
            assert got is None, where
            continue
        assert got is not None and got.kind == c["kind"], where
        if "title" in c:
            n = b.vault.find(c["title"])
            assert n is not None, where + f" (no note {c['title']})"
            if "fact" in c:
                assert c["fact"] in n.facts, where + f" facts={n.facts}"
            if "alias" in c:
                assert c["alias"] in n.aliases, where + f" aliases={n.aliases}"
            if "steps" in c:
                from Backend.brain.capture import command_steps
                assert command_steps(n) == c["steps"], where + f" steps={command_steps(n)}"
        if "reply_contains" in c:
            assert c["reply_contains"] in got.reply, where
        if "action" in c:
            assert c["action"] in got.actions, where


def test_expand_commands_recall_split(tmp_path):
    for i, c in enumerate(CASES["expand"]):
        b = fresh(tmp_path / f"e{i}", c["setup"])
        assert b.expand(c["text"]) == c["expect"], c
    for i, c in enumerate(CASES["commands"]):
        b = fresh(tmp_path / f"c{i}", c["setup"])
        got = b.command_for(c["text"])
        assert (got[1] if got else None) == c["steps"], c
    for i, c in enumerate(CASES["recall"]):
        b = fresh(tmp_path / f"r{i}", c["setup"])
        blk = b.recall(c["text"])
        for s in c["contains"]:
            assert s in blk, (c, blk)
        for s in c["absent"]:
            assert s not in blk, (c, blk)
        assert len(blk) <= 900
    for c in CASES["split"]:
        assert split_steps(c["text"]) == c["steps"], c


def test_note_roundtrip_and_lists():
    assert parse_list(fmt_list(["a", "b, c", 'say "hi"', "[x]"])) == ["a", "b, c", 'say "hi"', "[x]"]
    n = Note(id="0" * 32, title="Rahul", type="person", aliases=["my brother"], tags=["family"], created="2026-11-28T11:54:00+05:30",
             rev=5, device="desktop", body="# Rahul\n- Lives in [[Pune]]\n- Likes [[Cricket|cricket]]\n", extra={"color": "blue"})
    text = n.serialize()
    assert text.startswith("---\nid: " + "0" * 32 + "\ntype: person\naliases: [my brother]\ntags: [family]\n")
    back = Note.parse(text, "People/Rahul.md")
    assert back.serialize() == text
    assert back.links == ["Pune", "Cricket"]
    assert back.facts == ["Lives in [[Pune]]", "Likes [[Cricket|cricket]]"]
    # rev/device don't change the hash
    n2 = Note.parse(text)
    n2.rev, n2.device = 99, "android"
    assert n2.content_hash() == n.content_hash() == content_hash(text)


def test_vault_files_outside_edit_and_tombstone(tmp_path):
    v = Vault(tmp_path)
    n = v.create("Rahul", "person", ["Lives in [[Pune]]"], aliases=["my brother"])
    p = tmp_path / "People" / "Rahul.md"
    assert p.exists() and "id: " + n.id in p.read_text(encoding="utf-8")
    v.create("Pune", "place", ["City in Maharashtra"])
    nodes, edges = v.graph()
    assert len(nodes) == 2 and len(edges) == 1
    assert [b.title for b in v.backlinks(v.find("Pune"))] == ["Rahul"]
    # edited in Obsidian: new rev after rescan
    old_rev = n.rev
    time.sleep(0.01)
    p.write_text(p.read_text(encoding="utf-8") + "- Plays guitar\n", encoding="utf-8")
    v.scan()
    assert v.get(n.id).rev > old_rev and "Plays guitar" in v.get(n.id).facts
    # a plain markdown file without front matter becomes a note
    (tmp_path / "Topics").mkdir(exist_ok=True)
    (tmp_path / "Topics" / "Ideas.md").write_text("- build a robot\n", encoding="utf-8")
    v.scan()
    assert v.find("Ideas").facts == ["build a robot"]
    assert v.delete(n.id) and not p.exists()
    assert v.manifest()[n.id][1] == ""


def test_sync_between_two_vaults(tmp_path):
    a, b = Vault(tmp_path / "a", "desktop"), Vault(tmp_path / "b", "android")
    na = a.create("Rahul", "person", ["Relation: user's brother"])
    nb = b.create("Groceries", "topic", ["Milk"])
    for nid in a.wanted_by(b.manifest()):
        assert b.apply_remote(a.export(nid)) == "stored"
    for nid in b.wanted_by(a.manifest()):
        assert a.apply_remote(b.export(nid)) == "stored"
    assert b.get(na.id).serialize() == na.serialize()
    assert a.get(nb.id).facts == ["Milk"]
    assert a.wanted_by(b.manifest()) == [] and b.wanted_by(a.manifest()) == []
    # newer wins, older is kept out
    time.sleep(0.002)
    b.add_fact("Rahul", "Lives in Pune")
    assert a.apply_remote(b.export(na.id)) == "stored" and "Lives in Pune" in a.get(na.id).facts
    assert b.apply_remote(a.export(na.id)) == "kept"
    # deletes travel as tombstones
    a.delete(nb.id)
    for nid in a.wanted_by(b.manifest()):
        b.apply_remote(a.export(nid))
    assert b.get(nb.id) is None
    # both devices log today: the daily notes merge line by line
    a.log_line("one", device="desktop")
    b.log_line("two", device="android")
    for nid in b.wanted_by(a.manifest()):
        assert b.export(nid)["deleted"] or a.apply_remote(b.export(nid)) in ("stored", "merged")
    day = [n for n in a.all() if n.type == "daily"]
    assert len(day) == 1 and len(day[0].facts) == 2


def test_merge_daily_sorts_by_time():
    a = "# 2026-11-28\n- 09:00 · desktop · a\n- 11:00 · desktop · c\n"
    b = "# 2026-11-28\n- 10:00 · android · b\n- 09:00 · desktop · a\n"
    assert merge_daily(a, b) == "# 2026-11-28\n- 09:00 · desktop · a\n- 10:00 · android · b\n- 11:00 · desktop · c\n"
