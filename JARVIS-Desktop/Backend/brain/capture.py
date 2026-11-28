# -*- coding: utf-8 -*-
"""Writing and reading memory with plain rules (docs/BRAIN.md §3-4) - no AI needed, so it works offline and with the 0.5B model.

The same rules, with the same test table (docs/tests/brain_cases.json), live in JARVIS Android's core/brain/Capture.kt.
"""
import datetime as dt
import re
from dataclasses import dataclass, field

from Backend.brain.vault import Vault, _norm

# canonical relation -> words people use for it (longest first inside the regex)
RELATIONS = {
    "mom": ["mom", "mother", "mum", "mummy", "mommy", "maa", "mama"],
    "dad": ["dad", "father", "papa", "daddy", "pitaji"],
    "brother": ["brother", "bro", "bhai"],
    "sister": ["sister", "sis", "didi"],
    "wife": ["wife"], "husband": ["husband"], "son": ["son"], "daughter": ["daughter"],
    "girlfriend": ["girlfriend"], "boyfriend": ["boyfriend"], "partner": ["partner"],
    "best friend": ["best friend", "bestie"], "friend": ["friend"],
    "boss": ["boss"], "manager": ["manager"], "colleague": ["colleague", "coworker", "co-worker"],
    "uncle": ["uncle"], "aunt": ["aunt", "aunty", "auntie"], "cousin": ["cousin"],
    "grandmother": ["grandmother", "grandma", "granny", "nani", "dadi"], "grandfather": ["grandfather", "grandpa", "nana", "dada"],
    "teacher": ["teacher"], "doctor": ["doctor"], "roommate": ["roommate", "flatmate"], "neighbour": ["neighbour", "neighbor"],
}
_REL_WORDS = sorted({w for ws in RELATIONS.values() for w in ws}, key=len, reverse=True)
REL = "(" + "|".join(re.escape(w) for w in _REL_WORDS) + ")"
_CANON = {w: k for k, ws in RELATIONS.items() for w in ws}

NOT_NAME = set("""a an the my your his her our their this that it its so very not really just also coming going here there busy sick home
ill fine good bad late early away out back at in on to from with for of and or but is was be been being hungry tired angry happy sad
calling waiting working sleeping online offline gone dead alive okay ok sure yes no maybe
who what where when which how why whose whom""".split())
SECRET = re.compile(r"\b(?:passwords?|passcodes?|passwd|pins?|pin codes?|otps?|one time passwords?|cvv|cvc|security codes?|card numbers?|credit cards?|"
                    r"debit cards?|bank account(?: number)?|account numbers?|ifsc|aadhaa?r|ssn|social security)\b", re.I)
ATTRS = (r"favou?rite \w+(?: \w+)?|birthday|anniversary|nickname|email(?: address)?|blood (?:group|type)|job|profession|company|office|workplace|"
         r"home ?town|city|allerg(?:y|ies)|diet|shoe size")
VERBS = (r"open|close|launch|start|stop|play|pause|resume|set|turn|switch|mute|unmute|lock|send|call|text|message|show|put|take|enable|disable|"
         r"remind|search|increase|decrease|raise|lower|minimi[sz]e|maximi[sz]e|snap|go|read|tell|dim|brighten")
NAME = r"([a-z][a-z.'\-]*(?:\s+[a-z][a-z.'\-]*){0,2})"

_I = re.I
RX_FORGET = re.compile(r"^(?:please\s+)?forget\b", _I)
RX_REMEMBER = re.compile(r"^(?:please\s+)?(?:remember|keep in mind)\s+(?:that\s+)?(?!to\s)(.+)$", _I)
RX_REL_A = re.compile(r"^" + NAME + r"\s+is\s+my\s+" + REL + r"$", _I)
RX_REL_B = re.compile(r"^my\s+" + REL + r"(?:'s|s)?(?:\s+name)?\s+is\s+(?:called\s+)?" + NAME + r"$", _I)
RX_ATTR = re.compile(r"^my\s+(" + ATTRS + r")\s+(?:is|are)\s+(.+)$", _I)
RX_CALL_ME = re.compile(r"^(?:please\s+)?(call me|my name is)\s+(.+)$", _I)
RX_PERSON_FACT = re.compile(r"^" + NAME + r"\s+(lives in|lives at|works at|works in|works for|studies at|studies in|is from|was born in|was born on|likes|loves|hates)\s+(.+)$", _I)
RX_CMD_A = re.compile(r"^when(?:ever)?\s+i\s+say\s+[\"“']?(.+?)[\"”']?\s*(?:,|:|\bthen\b|\byou should\b|\bplease\b|\bdo\b)\s*(.+)$", _I)
RX_CMD_B = re.compile(r"^(?:create|make|add|save)\s+(?:a\s+|an\s+)?(?:new\s+)?(?:command|shortcut|routine|macro)\s+(?:called\s+|named\s+)?[\"“']?(.+?)[\"”']?\s+(?:that|which|to)\s+(.+)$", _I)
RX_STEP_SPLIT = re.compile(r"\s*(?:;|,\s*then\s+|\s+and then\s+|\s+then\s+|,\s*and\s+|,\s+(?=(?:" + VERBS + r")\b)|\s+and\s+(?=(?:" + VERBS + r")\b))\s*", _I)
RX_RECALL = re.compile(r"^(?:what do you|do you|what else do you)\s+(?:know|remember)\s+about\s+(.+?)$|^tell me (?:what|everything) you (?:know|remember) about\s+(.+?)$", _I)
RX_WHO_MY = re.compile(r"^who(?:'s| is)\s+my\s+" + REL + r"$", _I)
RX_WHAT_MY = re.compile(r"^what(?:'s| is| are)\s+my\s+(.+?)$", _I)
RX_DAILY = re.compile(r"^what did i (?:do|ask you|ask|say)\s+(yesterday|today|this morning|earlier today)$", _I)
RX_MY_REL = re.compile(r"\bmy\s+" + REL + r"\b(?!'s name| s name)", _I)
RX_RUN_PREFIX = re.compile(r"^(?:run|start|activate|do|begin|launch|switch to|turn on)\s+(?:the\s+|my\s+)?", _I)


@dataclass
class Captured:
    kind: str                     # stored | refused | answer | command
    reply: str
    notes: list = field(default_factory=list)          # titles touched / used
    actions: dict = field(default_factory=dict)        # e.g. {"set_username": "Boss"}


def tidy(text: str) -> str:
    t = re.sub(r"\s+", " ", (text or "").strip())
    return t.rstrip(" .!?").strip()


def titlecase(name: str) -> str:
    return " ".join(w[:1].upper() + w[1:] for w in name.split())


def canon_rel(word: str) -> str:
    return _CANON.get(word.lower(), word.lower())


def looks_like_name(name: str) -> bool:
    words = name.lower().split()
    return 0 < len(words) <= 3 and not any(w in NOT_NAME or w.endswith("ing") for w in words) and not any(w in _CANON for w in words)


def sentence(fact: str) -> str:
    f = fact.strip()
    return f[:1].upper() + f[1:]


class Capture:
    def __init__(self, vault: Vault):
        self.v = vault

    # ================================================================== write
    def handle(self, raw: str):
        """Captured when `raw` was a memory statement or question that memory can answer by itself, else None."""
        text = tidy(raw)
        if not text:
            return None
        low = text.lower()
        if RX_FORGET.match(low):
            return Captured("refused", "I can't delete memories by voice. Open the Brain page to remove or edit what I remember.")
        m = RX_REMEMBER.match(text)
        if m:
            inner = tidy(m.group(1))
            if SECRET.search(inner):
                return Captured("refused", "I won't keep passwords, PINs or card numbers in my memory.")
            return self._statement(inner, explicit=True) or self._plain_fact(inner)
        if SECRET.search(text) and re.match(r"^my\s", low):
            return None                # "my wifi password is ..." is not stored (and not answered from memory)
        stmt = self._statement(text, explicit=False)
        if stmt:
            return stmt
        return self._question(text)

    def _statement(self, text: str, explicit: bool):
        m = RX_REL_A.match(text)
        if m and looks_like_name(m.group(1)):
            return self._relation(titlecase(m.group(1)), m.group(2))
        m = RX_REL_B.match(text)
        if m and looks_like_name(m.group(2)):
            return self._relation(titlecase(m.group(2)), m.group(1))
        m = RX_CALL_ME.match(text)
        if m and len(m.group(2).split()) <= 3 and not SECRET.search(m.group(2)):
            name = titlecase(tidy(m.group(2)))
            if m.group(1).lower() == "call me":
                self.v.add_fact("About me", f"Call the user: {name}", "fact", tags=["me"])
                return Captured("stored", f"Okay, I'll call you {name}.", ["About me"], {"set_username": name})
            self.v.add_fact("About me", f"Name: {name}", "fact", tags=["me"])
            return Captured("stored", f"Nice to meet you, {name}. I'll remember that.", ["About me"])
        m = RX_ATTR.match(text)
        if m:
            attr, value = m.group(1).lower(), tidy(m.group(2))
            attr = attr.replace("favorite", "favourite")
            title = "Preferences" if attr.startswith("favourite") else "About me"
            self.v.add_fact(title, f"{sentence(attr)}: {value}", "preference" if title == "Preferences" else "fact", tags=["me"])
            return Captured("stored", f"Got it: your {attr} is {value}.", [title])
        m = RX_PERSON_FACT.match(text)
        if m:
            who = titlecase(m.group(1))
            person = self.v.find(who, types=("person",)) or self._person_by_alias(m.group(1))
            if person is not None or (explicit and looks_like_name(m.group(1))):
                rel, value = m.group(2).lower(), tidy(m.group(3))
                linked = f"[[{titlecase(value)}]]" if rel in ("lives in", "is from", "was born in", "works at", "works for", "studies at") and len(value.split()) <= 4 else value
                title = person.title if person else who
                self.v.add_fact(title, f"{sentence(rel)} {linked}", "person")
                return Captured("stored", f"Noted: {title} {rel} {value}.", [title])
        m = RX_CMD_A.match(text) or RX_CMD_B.match(text)
        if m:
            trigger, steps = tidy(m.group(1)).strip("\"'“”"), split_steps(m.group(2))
            if trigger and steps:
                return self._command(trigger, steps)
        return None

    def _plain_fact(self, inner: str):
        """'remember my car is parked on level 2' -> the note it mentions, else 'my X' -> note X, else 'Things to remember'."""
        mentioned = self.mentions(inner)
        if mentioned:
            n = mentioned[0]
            self.v.add_fact(n.title, sentence(inner), n.type)
            return Captured("stored", "Got it, I'll remember that.", [n.title])
        m = re.match(r"^my\s+([a-z]+(?:\s+[a-z]+)?)\s+(?:is|are|was|were|has|have)\b", inner, re.I)
        title = sentence(m.group(1).lower()) if m and m.group(1).lower() not in NOT_NAME else "Things to remember"
        self.v.add_fact(title, sentence(inner), "fact")
        return Captured("stored", "Got it, I'll remember that.", [title])

    def _relation(self, name: str, rel_word: str):
        rel = canon_rel(rel_word)
        alias = f"my {rel}"
        existing = self._person_by_alias(rel_word)
        if existing is not None and _norm(existing.title) != _norm(name):
            existing.aliases = [a for a in existing.aliases if _norm(a) != _norm(alias)]
            self.v.save(existing)
        self.v.add_fact(name, f"Relation: user's {rel}", "person", aliases=[alias], tags=["people"])
        return Captured("stored", f"Got it, {name} is your {rel}.", [name])

    def _command(self, trigger: str, steps: list):
        title = sentence(trigger.lower())
        body = f"# {title}\nWhen I say: {trigger.lower()}\nDo:\n" + "".join(f"{i}. {s}\n" for i, s in enumerate(steps, 1))
        n = self.v.find(title, types=("command",))
        if n is None:
            n = self.v.create(title, "command", aliases=[trigger.lower()] if _norm(trigger) != _norm(title) else [], tags=["command"])
        n.body = body
        self.v.save(n)
        return Captured("command", f"Done. When you say \"{trigger.lower()}\", I'll " + "; then ".join(steps) + ".", [title])

    # ================================================================== read
    def _question(self, text: str):
        m = RX_RECALL.match(text)
        if m:
            subject = tidy(m.group(1) or m.group(2))
            notes = self.about(subject)
            if not notes:
                return Captured("answer", f"I don't have anything about {subject} in my memory yet.")
            parts = []
            for n in notes[:2]:
                facts = [strip_links(f) for f in n.facts][:6]
                parts.append(f"{n.title}: " + ("; ".join(facts) if facts else "I only know the name."))
            return Captured("answer", "Here's what I remember. " + " ".join(p.rstrip(".") + "." for p in parts), [n.title for n in notes[:2]])
        m = RX_WHO_MY.match(text)
        if m:
            p = self._person_by_alias(m.group(1))
            if p is not None:
                extra = [strip_links(f) for f in p.facts if not f.lower().startswith("relation:")][:3]
                return Captured("answer", f"Your {canon_rel(m.group(1))} is {p.title}." + (" " + "; ".join(extra) + "." if extra else ""), [p.title])
            return None
        m = RX_WHAT_MY.match(text)
        if m:
            key = _norm(m.group(1)).replace("favorite", "favourite")
            rm = re.match(r"^" + REL.lower() + r"(?:'s| s)? name$", key)
            if rm:
                p = self._person_by_alias(rm.group(1))
                return Captured("answer", f"Your {canon_rel(rm.group(1))}'s name is {p.title}.", [p.title]) if p else None
            for title in ("About me", "Preferences"):
                n = self.v.find(title)
                for f in (n.facts if n else []):
                    k, sep, val = f.partition(":")
                    if sep and _norm(k) == key:
                        return Captured("answer", f"Your {key} is {val.strip()}.", [title])
            return None
        m = RX_DAILY.match(text)
        if m:
            day = dt.date.today() - (dt.timedelta(days=1) if m.group(1).lower() == "yesterday" else dt.timedelta())
            n = self.v.find(day.isoformat(), types=("daily",))
            lines = n.facts if n else []
            if not lines:
                return Captured("answer", f"I have nothing logged for {m.group(1).lower()}.")
            shown = lines[-8:]
            return Captured("answer", f"Here's {m.group(1).lower()} ({len(lines)} requests): " + " | ".join(l.split(" · ", 2)[-1] for l in shown), [n.title])
        return None

    # ================================================================== helpers used by the engine
    def _person_by_alias(self, rel_word: str):
        want = f"my {canon_rel(rel_word)}"
        for n in self.v.all():
            if n.type == "person" and any(_norm(a) == want for a in n.aliases):
                return n
        return None

    def about(self, subject: str) -> list:
        s = tidy(subject)
        s = re.sub(r"^(?:the|a|an)\s+", "", s, flags=re.I)
        rm = re.match(r"^my\s+" + REL + r"$", s, re.I)
        if rm:
            p = self._person_by_alias(rm.group(1))
            return [p] if p else []
        if s.lower() in ("me", "myself", "the user", "user"):
            return [n for n in (self.v.find("About me"), self.v.find("Preferences")) if n]
        n = self.v.find(s)
        if n:
            return [n]
        return [x for x in self.mentions(s)][:2]

    def mentions(self, text: str) -> list:
        """Notes whose title or alias appears in `text` (whole words), longest name first; daily notes excluded."""
        low = " " + re.sub(r"'s\b", "", _norm(text)) + " "
        hits = []
        for n in self.v.all():
            if n.type == "daily":
                continue
            for name in n.names():
                k = _norm(name)
                if len(k) >= 3 and f" {k} " in low:
                    hits.append((len(k), n))
                    break
        hits.sort(key=lambda t: -t[0])
        return [n for _, n in hits]

    def expand(self, text: str) -> str:
        """'call my brother' -> 'call Rahul' when a person note has the alias 'my brother'."""
        def sub(m):
            p = self._person_by_alias(m.group(1))
            return p.title if p else m.group(0)
        return RX_MY_REL.sub(sub, text)

    def command_for(self, text: str):
        """(note, steps) when `text` is a learned command's trigger ('movie mode', 'run movie mode'), else None."""
        t = _norm(tidy(text))
        if not t:
            return None
        cands = {t, _norm(RX_RUN_PREFIX.sub("", t))}
        for n in self.v.all():
            if n.type == "command" and any(_norm(x) in cands for x in n.names()):
                steps = command_steps(n)
                if steps:
                    return n, steps
        return None


def command_steps(note) -> list:
    steps, after_do = [], False
    for ln in note.body.split("\n"):
        s = ln.strip()
        if re.match(r"^do:?$", s, re.I):
            after_do = True
            continue
        m = re.match(r"^\d+[.)]\s+(.+)$", s)
        if m:
            steps.append(m.group(1).strip())
        elif after_do and s.startswith("- "):
            steps.append(s[2:].strip())
    return [x for x in steps if x]


def split_steps(text: str) -> list:
    parts = [tidy(p) for p in RX_STEP_SPLIT.split(tidy(text))]
    return [p for p in parts if p][:10]


def strip_links(s: str) -> str:
    return re.sub(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", lambda m: m.group(2) or m.group(1), s)
