# -*- coding: utf-8 -*-
"""Jarvis' Brain: long-term memory as an Obsidian-compatible vault of linked Markdown notes (docs/BRAIN.md).

    from Backend import brain
    b = brain.get()                 # the shared Brain (vault in %LOCALAPPDATA%\\Jarvis\\Data\\Brain, or the BrainPath setting)
    b.capture("Rahul is my brother")            -> Captured("stored", "Got it, Rahul is your brother.")
    b.expand("call my brother")                 -> "call Rahul"
    b.command_for("movie mode")                 -> (note, ["set volume to 30", "open netflix"])
    b.recall("what's Rahul doing")              -> "MEMORY (...):\\n- Rahul [person]: Relation: user's brother ..."
    b.log("call mom", "Calling Mom on your phone.")   -> a line in today's Daily note

Settings: BrainEnabled (On), BrainPath, BrainPromptChars (900), BrainDailyLog (On), BrainAutoLearn (Off).
"""
import json
import re
import threading
from pathlib import Path

from Backend.brain.capture import Capture, Captured, SECRET, command_steps, split_steps, strip_links   # noqa: F401
from Backend.brain.recall import block as _block
from Backend.brain.vault import FOLDERS, Note, Vault, merge_daily   # noqa: F401

_lock = threading.Lock()
_brain = None


class Brain:
    def __init__(self, vault: Vault):
        self.vault = vault
        self.cap = Capture(vault)

    def capture(self, text: str):
        try:
            return self.cap.handle(text)
        except Exception:
            _log().exception("memory capture failed")
            return None

    def expand(self, text: str) -> str:
        try:
            return self.cap.expand(text)
        except Exception:
            return text

    def command_for(self, text: str):
        try:
            return self.cap.command_for(text)
        except Exception:
            return None

    def recall(self, text: str, max_chars: int = 900) -> str:
        try:
            return _block(self.vault, text, max_chars)
        except Exception:
            _log().exception("memory recall failed")
            return ""

    def log(self, user_text: str, reply: str, device: str = None, private: bool = False):
        u = "(private)" if private else re.sub(r"\s+", " ", user_text or "").strip()[:120]
        r = "" if private else re.sub(r"\s+", " ", reply or "").strip()[:140]
        if not u:
            return
        try:
            self.vault.log_line(f'"{u}"' + (f" -> {r}" if r else ""), device=device)
        except Exception:
            _log().debug("daily log failed", exc_info=True)

    def learn(self, user_text: str, reply: str, chat):
        """Optional (BrainAutoLearn): ask the AI for at most 3 durable facts in this exchange and store them. `chat(messages) -> str`."""
        prompt = ("Extract at most 3 DURABLE facts about the user or the people, places and projects in their life from this exchange "
                  "(preferences, relationships, plans, important details). Skip small talk, one-off requests and anything secret. "
                  "Answer ONLY with JSON lines like {\"title\": \"Rahul\", \"type\": \"person\", \"fact\": \"Lives in Pune\"}. "
                  "type is one of person, place, project, preference, fact, topic. If there is nothing durable, answer NONE.")
        try:
            out = chat([{"role": "system", "content": prompt},
                        {"role": "user", "content": f"User: {user_text}\nAssistant: {reply}"}])
        except Exception:
            return 0
        n = 0
        for line in (out or "").splitlines():
            line = line.strip().strip(",")
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            title, fact, typ = str(d.get("title", "")).strip(), str(d.get("fact", "")).strip(), str(d.get("type", "fact")).strip().lower()
            if not title or not fact or len(title) > 60 or len(fact) > 200 or SECRET.search(fact) or SECRET.search(title):
                continue
            if typ not in FOLDERS or typ in ("daily", "command", "device"):
                typ = "fact"
            _, added = self.vault.add_fact(title, fact, typ)
            n += int(added)
            if n >= 3:
                break
        return n


def _log():
    from Backend.core.Config import log
    return log


def vault_path() -> Path:
    from Backend.core import Config
    custom = Config.get("BrainPath", "").strip()
    return Path(custom) if custom else Config.DATA_DIR / "Brain"


def get() -> Brain:
    global _brain
    with _lock:
        if _brain is None:
            v = Vault(vault_path(), device="desktop")
            if not v.all():
                _seed(v)
            _brain = Brain(v)
        return _brain


def reset():
    """After the BrainPath setting changed."""
    global _brain
    with _lock:
        _brain = None


def enabled() -> bool:
    from Backend.core import Config
    return Config.flag("BrainEnabled", True)


def _seed(v: Vault):
    """A first, empty vault gets a short welcome note so the Brain page and Obsidian aren't blank."""
    v.create("Welcome to the Brain", "topic", [
        "This is Jarvis' memory: plain Markdown notes linked with [[wikilinks]] - open this folder in Obsidian to see the graph",
        "Say \"Rahul is my brother\", \"my favourite colour is blue\" or \"when I say movie mode, set volume to 30 and open netflix\"",
        "Ask \"what do you know about Rahul\" - Jarvis answers from these notes, even offline",
        "Nothing here is deleted by voice: edit or remove notes on the Brain page (or in Obsidian)",
    ], tags=["help"])
