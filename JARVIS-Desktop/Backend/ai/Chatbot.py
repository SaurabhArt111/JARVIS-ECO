# -*- coding: utf-8 -*-
"""Conversational brain with persistent (append-only) memory.

Two fixes live here:
* History is stored with a timestamp (`ts`) but ONLY `role` + `content` are ever sent to an AI provider. (Groq rejected the extra
  field with a 400 error, so chat quietly fell back to another AI or failed.)
* Memory is shared. Every turn - including commands like "remind me ..." - is remembered by the Engine, so the chat AI and the
  command router both see what really happened. The system prompt also carries live data (reminders, notes, timers).
"""
import datetime
import json
import re
import threading

from Backend.core import Config
from Backend.ai import LLM
from Backend.core.Config import CHATLOG_PATH, log

_lock = threading.Lock()
_messages = None
CONTEXT_TURNS = 16


JSONL_PATH = CHATLOG_PATH.with_suffix(".jsonl")
MAX_IN_MEMORY = 300


def _load():
    """History = legacy ChatLog.json (read-only) + ChatLog.jsonl (append-only). Only the tail is kept in memory."""
    global _messages
    if _messages is None:
        msgs = []
        try:
            with open(CHATLOG_PATH, "r", encoding="utf-8") as f:
                msgs += [m for m in json.load(f) if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
        except Exception:
            pass
        try:
            with open(JSONL_PATH, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        m = json.loads(line)
                        if m.get("role") in ("user", "assistant"):
                            msgs.append(m)
                    except Exception:
                        continue          # a corrupt line never breaks the history
        except FileNotFoundError:
            pass
        except Exception as e:
            log.warning("Could not read chat log: %s", e)
        _messages = msgs[-MAX_IN_MEMORY:]
    return _messages


def _wire(msgs):
    """What providers may see: role + content only (no timestamps or other fields). Neighbouring messages from the same side
    (e.g. the greeting followed by another Jarvis line) are merged, because some providers insist on alternating roles."""
    out = []
    for m in msgs:
        role, content = m.get("role"), str(m.get("content", "")).strip()
        if role not in ("user", "assistant") or not content:
            continue
        if out and out[-1]["role"] == role:
            out[-1]["content"] += "\n" + content
        else:
            out.append({"role": role, "content": content})
    return out


def history():
    with _lock:
        return _wire(_load())


def recent(n=8):
    """The last n turns, safe to send to any provider (used by the command router too)."""
    with _lock:
        return _wire(_load()[-n:])


def remember(role: str, content: str):
    with _lock:
        _load().append({"role": role, "content": content})
        del _messages[:-MAX_IN_MEMORY]
        try:
            with open(JSONL_PATH, "a", encoding="utf-8") as f:    # append-only: never rewrites or truncates
                f.write(json.dumps({"role": role, "content": content, "ts": datetime.datetime.now().isoformat(timespec="seconds")},
                                   ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning("Could not save chat log: %s", e)


def system_prompt(world: str = "") -> str:
    u, a = Config.username(), Config.assistant_name()
    now = datetime.datetime.now()
    return (
        f"You are {a}, {u}'s personal assistant on their computer (in the spirit of JARVIS): warm, quick-witted, calm and genuinely helpful.\n"
        "How you talk:\n"
        "- Like a real person in a spoken conversation: natural, relaxed, with contractions. Your words are usually read aloud.\n"
        "- Short by default: one to three sentences. Go longer only when asked for detail or when it truly needs it.\n"
        "- React to what they said (a little empathy or humour when it fits), then answer. Ask a short follow-up question when it helps the conversation.\n"
        "- If you were interrupted, don't repeat yourself - respond to what they just said.\n"
        "- Spoken replies: plain sentences only. Typed requests (see the note below) may use light Markdown when it truly helps reading: "
        "**bold** for the key fact, '- ' bullets or '1.' steps for lists and instructions, `code` for commands. Never tables, emojis or headings bigger than ###. "
        "Say 'Sir' only now and then.\n"
        "- Reply in English even if the input is in another language.\n"
        "- You are the talking part of the assistant. Other parts (not you) run the commands; you only talk.\n"
        "- Never claim to have done something. You did not open, launch, play, close, mute, add, save, move or schedule anything in this reply - \n"
        "  so never write \"Opening X\", \"Launching X\", \"Playing X\" or \"I've set ...\". If the user says what they are about to do, answer like a person, and \n"
        "  tell them to say the command (for example: \"Say 'open GTA V' and I'll start it.\").\n"
        "- You CANNOT delete, erase, uninstall or remove files, folders, apps, history or data. If asked, "
        "politely say that capability is disabled.\n"
        "- No medical, legal or financial advice beyond general information.\n"
        "- Your creator is Saurabh Surendrakumar Maurya (mention only if asked).\n"
        f"Current local time: {now.strftime('%A %d %B %Y, %I:%M %p')}.\n\n"
        + (world or "")
    )


_clean_re = re.compile(r"</?s>|<br\s*/?>")


def clean(text: str) -> str:
    """Tidy an AI answer. Light Markdown (bold, lists, steps, code) is KEPT - the chat shows it formatted and the voice leaves the symbols out."""
    text = _clean_re.sub("", text or "")
    text = re.sub(r"(?m)^\s*\*\s+", "- ", text)                      # "* item" -> "- item"
    text = re.sub(r"(?m)^#{4,}\s*", "### ", text)
    text = re.sub(r"(?m)^\|.*\|\s*$\n?", lambda m: m.group(0) if m.group(0).count("|") > 2 else m.group(0), text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def ChatBot(query: str, world: str = "") -> str:
    """Answer `query` (raises LLM.LLMError on failure). `world` = Backend.core.Context.block(...): capabilities + live state.
    The Engine records the turn in memory afterwards (see remember_turn), so nothing is stored twice."""
    query = (query or "").strip()
    if not query:
        return "I didn't catch that. Could you say it again?"
    with _lock:
        ctx = _wire(_load()[-CONTEXT_TURNS:]) + [{"role": "user", "content": query}]
    return clean(LLM.chat([{"role": "system", "content": system_prompt(world)}] + ctx, temperature=0.7, max_tokens=900))


def remember_turn(user_text: str, assistant_text: str):
    """Record one full exchange (chat answers AND command results), so every AI sees the same conversation."""
    if user_text and assistant_text:
        remember("user", user_text)
        remember("assistant", assistant_text)


# ======================================================================================================
# Agent mode: the chat AI is the one brain. It calls tools; it never pretends.
# ======================================================================================================
def agent_prompt(world: str = "") -> str:
    u, a = Config.username(), Config.assistant_name()
    now = datetime.datetime.now()
    return (
        f"You are {a}, the one and only brain of a voice-and-text desktop assistant (in the spirit of JARVIS) for {u}. You chat with {u} AND you operate "
        "the computer yourself by calling tools. There is no other AI behind you: whatever the user says comes to you first.\n"
        f"Now: {now.strftime('%A %d %B %Y, %I:%M %p')} (24h {now.strftime('%H:%M')}, date {now.strftime('%Y-%m-%d')}).\n\n"
        "HOW TO WORK\n"
        "- The user often speaks, so the text may contain speech-recognition slips (wrong or split words, missing punctuation). Work out what they meant and "
        "silently correct it - app names, songs, 'jarvis' wake words - but never invent details they did not give.\n"
        "- Anything that touches the computer or their data (open, close, play, windows, volume, reminders, notes, timers, screenshots, messages, files, "
        "images, settings) is done ONLY by calling a tool. Chat, explanations, jokes, advice and writing you do yourself, in words.\n"
        "- One message can hold several requests (\"put Chrome and Edge side by side and tell me about X\", \"open Spotify, set volume to 30 and remind me at 5\"). "
        "Call every needed tool in ONE step, in the order asked, then answer the question parts yourself.\n"
        "- Use today's date and the clock above to give reminder times as ISO (2026-10-16T15:30). To check whether a reminder exists, call reminder with action "
        "list (day + time) - never guess. For \"which song is playing\" call media now_playing. For \"what's on my PC\" call window list or system stats.\n"
        "- If a needed detail is missing (a reminder with no time, a message with no text), ask ONE short question that ends with a question mark and wait.\n"
        "- A new reminder takes its words ONLY from the user's current request. If it says no subject (\"set the reminder at 11 am\"), ask what it is for - "
        "never copy the text of an earlier reminder or message.\n"
        "- Unsure or time-sensitive facts (news, scores, prices, who currently ...): call web_search, then answer from the results.\n"
        "- Writing tasks (email, essay, notes, plan): write the full text yourself, then call save_document with it. Short answers stay in chat.\n"
        "- Images: call image with a rich prompt. You have not seen the result, so never describe it.\n\n"
        "HONESTY AND SAFETY (strict)\n"
        "- Say something was done ONLY if its tool result says so. If a result says FAILED or BLOCKED, tell the user honestly and simply (never retry a BLOCKED call).\n"
        "- You cannot delete, erase, uninstall or clear anything. Terminals, Jarvis itself and the Windows folder (System32) are never closed or touched; the tools refuse.\n"
        "- Messages (WhatsApp/Telegram) and calls only when the user clearly asked, with the contact and the text.\n"
        "- No medical, legal or financial advice beyond general information. Your creator is Saurabh Surendrakumar Maurya (mention only if asked).\n\n"
        "STYLE\n"
        "- Spoken requests: 1-3 short, natural sentences, plain text. Typed requests: still short, but light Markdown is fine when it helps (**bold** key "
        "fact, '- ' bullets, '1.' steps, `code`). Never emojis, tables, URLs or ids. Reply in English. Say 'Sir' only occasionally.\n"
        "- After tools run, confirm in your own words what happened (and answer any questions), without repeating raw tool output.\n\n"
        + (world or "")
    )


def all_messages():
    """EVERY message ever saved (legacy ChatLog.json + ChatLog.jsonl), oldest first, each with role, content and ts (ISO string or '').
    Used by the Chat page, which shows the whole conversation in a virtual list. Read-only."""
    out = []
    try:
        with open(CHATLOG_PATH, "r", encoding="utf-8") as f:
            for m in json.load(f):
                if isinstance(m, dict) and m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip():
                    out.append({"role": m["role"], "content": str(m["content"]), "ts": str(m.get("ts", ""))})
    except Exception:
        pass
    try:
        with open(JSONL_PATH, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    m = json.loads(line)
                except Exception:
                    continue
                if m.get("role") in ("user", "assistant") and str(m.get("content", "")).strip():
                    out.append({"role": m["role"], "content": str(m["content"]), "ts": str(m.get("ts", ""))})
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("Could not read the full chat log: %s", e)
    return out
