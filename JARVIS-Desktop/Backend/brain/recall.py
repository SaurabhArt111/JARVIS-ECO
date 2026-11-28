# -*- coding: utf-8 -*-
"""The MEMORY block every AI call receives (docs/BRAIN.md §4): a few short, fixed-shape lines a 0.5B model can use.

Scoring (same as core/brain/Recall.kt): 6 x title/alias found in the request + 3 x tag found + the number of request words found in the note's
facts (BM25-lite, stop words removed), then +1 for notes linked from a hit. Max 5 notes, max `max_chars` characters.
"""
import re

from Backend.brain.capture import command_steps, strip_links
from Backend.brain.vault import Vault, _norm

STOP = set("""a an the and or but if then so to of in on at by for with from up down out over under again is are was were be been being am do does did
doing have has had having i me my mine you your yours he him his she her it its we us our they them their what which who whom this that these those
can could would should will shall may might must please jarvis hey ok okay just also about tell know remember want like get got make give show find
let lets how when where why there here some any all more most much many very really now today tomorrow yesterday time""".split())
HEADER = "MEMORY (what you know about the user from earlier - use it when it helps, never invent more):"
PINNED = ("About me", "Preferences")


def terms(text: str) -> list:
    return [w for w in re.findall(r"[a-z0-9']+", (text or "").lower()) if len(w) >= 2 and w not in STOP]


def note_line(n, max_len: int = 220) -> str:
    if n.type == "command":
        steps = command_steps(n)
        trig = next((ln.split(":", 1)[1].strip() for ln in n.body.split("\n") if ln.lower().startswith("when i say:")), n.title.lower())
        line = f'- {n.title} [command]: when the user says "{trig}" -> ' + "; ".join(steps)
    else:
        facts = [strip_links(f) for f in n.facts][:4]
        line = f"- {n.title} [{n.type}]: " + ("; ".join(facts) if facts else "(no details yet)")
        links = [l for l in n.links][:4]
        if links:
            line += ". Links: " + ", ".join(links)
    return line if len(line) <= max_len else line[: max_len - 1].rstrip() + "…"


def score_notes(vault: Vault, text: str) -> list:
    """[(score, note)] best first, excluding daily notes."""
    low = " " + _norm(text) + " "
    qt = set(terms(text))
    scored = {}
    for n in vault.all():
        if n.type == "daily":
            continue
        s = 0
        if any(len(_norm(x)) >= 2 and f" {_norm(x)} " in low for x in n.names()):
            s += 6
        s += 3 * sum(1 for t in n.tags if _norm(t) in qt)
        if qt:
            ft = set(terms(" ".join(n.facts)))
            s += len(qt & ft)
        if s:
            scored[n.id] = [s, n]
    # one hop along links from real hits
    names, linked = {}, set()
    for n in vault.all():
        for x in n.names():
            names.setdefault(_norm(x), n)
    for nid, (s, n) in [(k, tuple(v)) for k, v in scored.items()]:      # scores as they were before this pass (same as Recall.kt)
        if s < 2:
            continue
        for l in n.links:
            t = names.get(_norm(l))
            if t is not None and t.type != "daily":
                if t.id in scored:
                    scored[t.id][0] += 1
                    linked.add(t.id)
                else:
                    scored[t.id] = [1, t]
                    linked.add(t.id)
    out = sorted(scored.values(), key=lambda p: (-p[0], p[1].title.lower()))
    # a single shared word is noise; a note linked from a real hit is not
    return [(s, n) for s, n in out if s >= 2 or n.id in linked]


def block(vault: Vault, text: str, max_chars: int = 900, max_notes: int = 5) -> str:
    lines, used = [], set()
    budget = max_chars - len(HEADER) - 1
    for title in PINNED:
        n = vault.find(title)
        if n is not None and n.facts:
            ln = note_line(n, 180)
            if len(ln) + 1 <= budget:
                lines.append(ln)
                used.add(n.id)
                budget -= len(ln) + 1
    count = 0
    for s, n in score_notes(vault, text):
        if n.id in used or count >= max_notes:
            continue
        ln = note_line(n)
        if len(ln) + 1 > budget:
            continue
        lines.append(ln)
        used.add(n.id)
        budget -= len(ln) + 1
        count += 1
    return (HEADER + "\n" + "\n".join(lines)) if lines else ""
