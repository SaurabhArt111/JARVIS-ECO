# -*- coding: utf-8 -*-
"""Writes the note-format vector JARVIS Android's VaultTest checks (serialisation and hash must match byte for byte).

    python tests/make_brain_vectors.py  ->  ../JARVIS-Android/core/src/test/resources/brain-vectors.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Backend.brain.vault import Note, content_hash      # noqa: E402


def build() -> dict:
    n = Note(id="0" * 31 + "1", title="Rahul Sharma", type="person", aliases=["my brother", "Rahul, Jr", 'the "boss"'], tags=["family"],
             created="2026-11-28T11:54:00+05:30", rev=1764311040123, device="desktop",
             body="# Rahul Sharma\n- Relation: user's brother\n- Lives in [[Pune]]\n- Likes [[Cricket|cricket]] and chai ☕\n", extra={"color": "blue"})
    text = n.serialize()
    parse_only, parse_path = "---\nid: zz\ntype: weird\nfoo: bar\n---\n- plain fact without heading\n", "Topics/Ideas.md"
    p = Note.parse(parse_only, parse_path)
    return {"note": {"id": n.id, "title": n.title, "type": n.type, "aliases": n.aliases, "tags": n.tags, "created": n.created, "rev": n.rev,
                     "device": n.device, "body": n.body, "extra": n.extra},
            "text": text, "hash": content_hash(text), "parse_only": parse_only, "parse_title": "Ideas", "parse_path": parse_path,
            "parse_expect": {"id": p.id, "type": p.type, "title": p.title, "serialized": p.serialize()}}


if __name__ == "__main__":
    out = ROOT.parent / "JARVIS-Android" / "core" / "src" / "test" / "resources" / "brain-vectors.json"
    out.write_text(json.dumps(build(), indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", out)
