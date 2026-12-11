# -*- coding: utf-8 -*-
"""Fast brain (v5.6): the quick "decide, then do" approach of the original Jarvis, in front of the bigger agent.

    route(text, ctx) -> Result | None        None = not sure; the caller hands the request to Brain.think (the full agent)

Two stages, the first that answers wins:

  1. INSTANT   high-precision phrases run straight through the tools with no AI at all, in milliseconds: "what are my reminders today",
               "what's on tomorrow", "set volume to 40", "pause", "next song", "set a timer for 5 minutes", "open chrome", "close notepad",
               "take a screenshot", "lock my pc", "what time is it", "battery".
  2. DECIDE    one short call to the fastest AI that is set up (Cohere Command R7B first, as the old Jarvis did, then Groq / Cerebras / Gemini ...)
               sorts the request into categories ("general ...", "realtime ...", "open chrome", "play believer", "reminder 9pm call mom",
               "system volume up", "google search ...", "youtube search ...", "generate image ..."). Each category runs directly; only
               "general" and "realtime" need a second call, to answer in words.

Anything this module isn't sure about (no category matched, several unknown parts, the AI unreachable) returns None, so nothing is lost.
Settings: BrainMode = fast (default) | agent.  DecisionTimeout (seconds, default 4).
"""
import datetime as dt
import json
import re
import time

import requests

from Backend.core import Config
from Backend.core.Config import log
from Backend.core.Result import Result

# ---------------------------------------------------------------------------------------------------- 1. instant phrases
_P = r"^\W*(?:(?:hey|ok|okay)\s+)?(?:jarvis[,\s]+)?(?:please\s+)?(?:(?:can|could|will|would)\s+you\s+)?(?:please\s+)?"
_DAY = r"(?P<day>today|tonight|tomorrow|this week|the week|(?:on\s+)?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday))"

_BAND = r"(?:barn\s?doo?r|bhan?doo?r|bandoo?r|bhandor|bandor)\s+protocol"
_RULES = [
    ("bandoor_on", re.compile(_P + r"(?:activate|start|enable|engage|turn on|initiate|run)\s+(?:the\s+)?" + _BAND + r"\W*$|^" + _P[1:] + _BAND + r"\s+(?:on|activate|now)\W*$", re.I)),
    # agenda / reminders / tasks
    ("agenda", re.compile(_P + r"(?:what(?:'s|\s+is|\s+are)|tell me|show(?: me)?|read(?: me)?|list|any|do i have(?: any)?)\s+(?:my\s+|the\s+|any\s+)?"
                          r"(?:reminders?|schedule|agenda|plans?|appointments?|meetings?|events?)(?:\s+(?:for|on))?\s*" + _DAY + r"?\W*$", re.I)),
    ("agenda", re.compile(_P + r"what(?:'s|\s+is)\s+(?:on\s+)?(?:my\s+)?(?:schedule\s+|agenda\s+|plan\s+)?(?:for\s+)?" + _DAY + r"\W*$", re.I)),
    ("agenda", re.compile(_P + r"(?:do\s+i\s+have\s+)?(?:anything|something)\s+(?:on|planned|scheduled)\s+(?:for\s+)?" + _DAY + r"\W*$", re.I)),
    ("tasks", re.compile(_P + r"(?:what(?:'s|\s+is|\s+are)|show(?: me)?|list|read)\s+(?:my\s+|the\s+)?(?:tasks?|to-?dos?|to do list)\W*$", re.I)),
    # media
    ("media", re.compile(_P + r"(?P<act>pause|resume|stop)(?:\s+(?:the\s+)?(?:music|song|video|playback|it))?(?:\s+on\s+(?:the\s+|my\s+)?(?:pc|computer|laptop))?\W*$", re.I)),
    # v5.9: "turn off the song (on PC)", "switch on the music"
    ("media_onoff", re.compile(_P + r"(?:turn|switch|shut)\s+(?P<dir>off|on)\s+(?:the\s+|this\s+)?(?:music|song|video|track|playback)(?:\s+on\s+(?:the\s+|my\s+)?(?:pc|computer|laptop))?\W*$", re.I)),
    ("media", re.compile(_P + r"(?P<act>next|skip|previous)(?:\s+(?:song|track|video|one))?\W*$", re.I)),
    ("now_playing", re.compile(_P + r"(?:what|which)(?:'s|\s+is)?\s+(?:song|music|track)?\s*(?:is\s+)?(?:this|playing|on)\W*$", re.I)),
    # volume / brightness
    ("volume_set", re.compile(_P + r"(?:(?:set|make|put|change|turn)\s+)?(?:the\s+)?volume\s+(?:to\s+|at\s+)?(?P<n>\d{1,3})\s*(?:%|percent)?\W*$", re.I)),
    ("volume", re.compile(_P + r"(?:turn\s+(?:the\s+)?volume\s+|volume\s+)(?P<dir>up|down)\W*$", re.I)),
    ("volume", re.compile(_P + r"(?P<dir>increase|raise|decrease|lower|reduce)\s+(?:the\s+)?volume\W*$", re.I)),
    # v5.9.2: "connect to phone", "pair my phone", "link with my android" -> the phone link (it used to look for an app called "appropriate software")
    ("phone_link", re.compile(_P + r"(?:connect|link|pair|sync|hook up)(?:\s+up)?\s+(?:to\s+|with\s+)?(?:my\s+|the\s+)?(?:phone|mobile|android|cell(?:phone)?)(?:\s+.{0,40})?$", re.I)),
    ("phone_link", re.compile(_P + r"(?:find|search for|look for)\s+(?:my\s+)?(?:phone|mobile|android)(?:\s+(?:to pair|on (?:the |this )?(?:wifi|wi-fi|network)))\W*$", re.I)),
    # v5.9.1: "make a skill that converts currencies" - Jarvis writes it, you approve it (Backend/ai/SkillMaker.py)
    ("make_skill", re.compile(_P + r"(?:make|create|build|write|add)\s+(?:me\s+)?(?:a\s+|an\s+)?(?:new\s+)?(?:skill|feature|function|ability)\s*(?:that|which|to|for|:|-)?\s*(?P<req>.{4,})$", re.I)),
    # v5.9.1: Jarvis's own microphone ("off mic", "mic on", "mute your mic") - also what the phone sends for "desktop jarvis off mic"
    ("mic", re.compile(_P + r"(?:turn\s+|switch\s+|put\s+)?(?P<dir>off|on)\s+(?:the\s+|your\s+|my\s+)?(?:mic|microphone|listening)\W*$", re.I)),
    ("mic", re.compile(_P + r"(?:turn\s+|switch\s+)?(?:the\s+|your\s+)?(?:mic|microphone)\s+(?P<dir>off|on)\W*$", re.I)),
    ("mic", re.compile(_P + r"(?P<dir>mute|unmute|stop|start)\s+(?:the\s+|your\s+)?(?:mic|microphone|listening)\W*$", re.I)),
    ("mute", re.compile(_P + r"(?P<act>mute|unmute)(?:\s+(?:the\s+)?(?:pc|computer|sound|volume|audio))?\W*$", re.I)),
    ("brightness_set", re.compile(_P + r"(?:set\s+)?(?:the\s+)?brightness\s+(?:to\s+|at\s+)?(?P<n>\d{1,3})\s*%?\W*$", re.I)),
    # timers
    ("timer", re.compile(_P + r"(?:set|start)\s+(?:a\s+)?timer\s+(?:for\s+)?(?P<d>.+?)\W*$", re.I)),
    ("timer", re.compile(_P + r"(?P<d>\d+\s*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s+(?:and\s+)?\d+\s*(?:seconds?|minutes?|mins?))?)\s+timer\W*$", re.I)),
    ("timer_stop", re.compile(_P + r"(?:stop|cancel)\s+(?:the\s+)?timers?\W*$", re.I)),
    # system
    ("screenshot", re.compile(_P + r"(?:take\s+(?:a\s+)?)?screen\s?shot\W*$", re.I)),
    ("lock", re.compile(_P + r"lock\s+(?:my\s+|the\s+)?(?:pc|computer|laptop|screen|windows)\W*$", re.I)),
    ("battery", re.compile(_P + r"(?:what(?:'s|\s+is)\s+(?:my\s+|the\s+)?)?(?:pc'?s?\s+|laptop'?s?\s+)?battery(?:\s+(?:level|status|percentage))?\W*$", re.I)),
    ("time", re.compile(_P + r"what(?:'s|\s+is)\s+the\s+time(?:\s+now)?\W*$|^" + _P[1:] + r"what\s+time\s+is\s+it(?:\s+now)?\W*$", re.I)),
    ("date", re.compile(_P + r"what(?:'s|\s+is)\s+(?:the\s+date|today'?s\s+date)(?:\s+today)?\W*$|^\W*what\s+day\s+is\s+(?:it|today)\W*$", re.I)),
    # apps (short names only; "open youtube and play..." goes on to the decider)
    ("open", re.compile(_P + r"(?:open|launch|start|run)\s+(?P<app>[\w .+&'-]{2,40}?)\W*$", re.I)),
    ("close", re.compile(_P + r"(?:close|quit|exit|kill)\s+(?P<app>[\w .+&'-]{2,40}?)\W*$", re.I)),
]

_NOT_APP = re.compile(r"\b(and|then|after|timer|reminder|alarm|split|floating|window|on my phone|on (?:the )?phone|mobile|side by side|in (?:a |the )?)\b", re.I)


def _agenda_text(ctx, day_word: str) -> Result:
    from Backend.productivity import Agenda
    now = dt.datetime.now()
    w = (day_word or "today").lower().replace("on ", "").strip()
    names = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    if w in ("tomorrow",):
        d, days, label = now.date() + dt.timedelta(days=1), 1, "Tomorrow"
    elif w in ("this week", "the week"):
        d, days, label = now.date(), 7, "This week"
    elif w in names:
        ahead = (names.index(w) - now.weekday()) % 7
        d, days, label = now.date() + dt.timedelta(days=ahead), 1, w.capitalize()
    else:
        d, days, label = now.date(), 1, "Today"
    items = []
    for i in range(days):
        day = d + dt.timedelta(days=i)
        for e in Agenda.day(ctx.scheduler, day, include_done=False):
            if day == now.date() and not e["all_day"] and e["when"] < now and e["kind"] != "task":
                continue                                           # already went off
            items.append((day, e))
    if not items:
        return Result(f"{label} is clear. Nothing on the schedule.", icon="calendar", kind="action")
    def when(day, e):
        t = "" if e["all_day"] else e["when"].strftime("%I:%M %p").lstrip("0")
        return (day.strftime("%a ") if days > 1 else "") + (t or "any time")
    spoken = "; ".join(f"{when(dy, e)}, {e['title']}" for dy, e in items[:5])
    more = f", and {len(items) - 5} more" if len(items) > 5 else ""
    n = len(items)
    text = f"{label} you have {n} thing{'s' if n != 1 else ''}: {spoken}{more}."
    card = {"type": "items", "title": f"{label}", "icon": "calendar", "items": [{"text": e["title"], "sub": when(dy, e)} for dy, e in items[:8]]}
    return Result(text, icon="calendar", card=card, kind="action")


def _phone_link_status(ctx):
    """What the phone link is doing right now, plus the Phone page (pairing / Find my phone) opened."""
    from Backend.ai import Tools
    try:
        Tools.execute("jarvis", {"action": "goto_page", "value": "phone"}, ctx)
    except Exception:
        pass
    try:
        from Backend import link
        m = link.manager()
        st = m.status() if m is not None else {}
    except Exception:
        st = {}
    peers = st.get("peers") or []
    online = [p for p in peers if p.get("online")]
    if online:
        p = online[0]
        how = "on the same Wi-Fi" if p.get("route") == "lan" else "through your server"
        text = f"Your phone {p.get('name', '')} is connected {how}. Everything between them is end-to-end encrypted."
    elif peers:
        text = (f"{peers[0].get('name', 'Your phone')} is paired but not connected right now. Open JARVIS on the phone (same Wi-Fi) and it reconnects; "
                "I opened the Phone page.")
    else:
        text = ("No phone is paired yet. I opened the Phone page: press “Find my phone” with JARVIS open on the phone (same Wi-Fi) - "
                "or “Pair a phone” and type the PIN on the phone.")
    return Tools.Outcome(True, text, Result(text, icon="smartphone", kind="action"))


def instant(text: str, ctx):
    """A finished Result for an unmistakable command, or None. Never calls an AI."""
    from Backend.ai import Tools
    from Backend.core import Util
    t = (Util.strip_wake(text) or text or "").strip()
    if not t or (len(t) > 90 and not re.match(r"(?i)\W*(?:(?:hey|ok)\s+)?(?:jarvis[,\s]+)?(?:please\s+)?(?:make|create|build|write|add)\b.{0,30}\b(?:skill|feature)\b", t)) or len(t) > 400:
        return None
    for kind, rx in _RULES:
        m = rx.match(t)
        if not m:
            continue
        g = m.groupdict()
        try:
            if kind == "bandoor_on":
                from Backend.core import Bandoor
                ok, msg = Bandoor.lock(by="voice on this PC")
                return Result(msg, ok=ok, icon="lock" if ok else "alert-triangle", kind="action" if ok else "error")
            if kind == "agenda":
                return _agenda_text(ctx, g.get("day") or "today")
            if kind == "tasks":
                return _out(Tools.execute("task", {"action": "list", "filter": "open"}, ctx))
            if kind == "media":
                a = g["act"].lower()
                return _out(Tools.execute("media", {"action": {"skip": "next", "stop": "pause"}.get(a, a)}, ctx))
            if kind == "media_onoff":
                return _out(Tools.execute("media", {"action": "pause" if g["dir"].lower() == "off" else "resume"}, ctx))
            if kind == "now_playing":
                return _out(Tools.execute("media", {"action": "now_playing"}, ctx))
            if kind == "volume_set":
                return _out(Tools.execute("system", {"action": "volume_set", "value": str(min(100, int(g["n"])))}, ctx))
            if kind == "volume":
                up = g["dir"].lower() in ("up", "increase", "raise")
                return _out(Tools.execute("system", {"action": "volume_up" if up else "volume_down"}, ctx))
            if kind == "phone_link":
                return _out(_phone_link_status(ctx))
            if kind == "make_skill":
                return _out(Tools.execute("make_skill", {"request": g["req"]}, ctx))
            if kind == "mic":
                on = g["dir"].lower() in ("on", "unmute", "start")
                if not hasattr(ctx, "set_mic"):
                    return None
                ctx.set_mic(on)
                return Result("Microphone on - I'm listening again." if on else
                              "Microphone off. I won't listen until you turn it back on (the mic button, the hotkey, or \"PC Jarvis mic on\" from your phone).",
                              icon="mic" if on else "mic-off", kind="action")
            if kind == "mute":
                return _out(Tools.execute("system", {"action": g["act"].lower()}, ctx))
            if kind == "brightness_set":
                return _out(Tools.execute("system", {"action": "brightness_set", "value": str(min(100, int(g["n"])))}, ctx))
            if kind == "timer":
                from Backend.productivity import Scheduler as S
                if not S.parse_duration(g["d"]):
                    return None
                return _out(Tools.execute("timer", {"action": "start", "duration": g["d"]}, ctx))
            if kind == "timer_stop":
                return _out(Tools.execute("timer", {"action": "stop"}, ctx))
            if kind == "screenshot":
                return _out(Tools.execute("system", {"action": "screenshot"}, ctx))
            if kind == "lock":
                return _out(Tools.execute("system", {"action": "lock"}, ctx))
            if kind == "battery":
                return _out(Tools.execute("system", {"action": "battery"}, ctx))
            if kind == "time":
                return Result("It's " + dt.datetime.now().strftime("%I:%M %p").lstrip("0") + ".", icon="clock", kind="chat")
            if kind == "date":
                return Result("Today is " + dt.datetime.now().strftime("%A, %d %B %Y") + ".", icon="calendar", kind="chat")
            if kind in ("open", "close"):
                app = g["app"].strip()
                if _NOT_APP.search(app) or len(app.split()) > 4:
                    return None
                return _out(Tools.execute(kind, {"target" if kind == "open" else "app": app}, ctx))
        except Exception:
            log.exception("fast path %s failed - the agent takes over", kind)
            return None
    return None


def _out(o):
    if o is None:
        return None
    return o.result or Result(o.text, ok=o.ok, icon="check-circle" if o.ok else "alert-triangle", kind="action" if o.ok else "error")


# ---------------------------------------------------------------------------------------------------- 2. decision model
FUNCS = ("exit", "general", "realtime", "open", "close", "play", "generate image", "system", "content", "google search", "youtube search", "reminder", "timer", "phone")

DECIDE_PROMPT = """You are a Decision-Making Model. You decide what kind of request this is. You do NOT answer it.
Reply with one or more of these lines, separated by commas, nothing else:
-> 'general (query)' : a question or chat an AI can answer without the internet, e.g. 'how are you', 'what is python', 'write a poem'. Also anything you are unsure about, and any request about time or date.
-> 'realtime (query)' : needs up-to-date information: news, today's prices, scores, a living person, recent events, 'who is X'.
-> 'open (app or website)' : e.g. 'open chrome', 'open facebook and telegram' -> 'open chrome' or 'open facebook, open telegram'.
-> 'close (app)' : e.g. 'close notepad'.
-> 'play (song or video)' : e.g. 'play afsanay by ys'.
-> 'generate image (prompt)' : e.g. 'generate image of a lion'.
-> 'reminder (time) (message)' : e.g. 'reminder 9:00pm tomorrow business meeting'.
-> 'timer (duration)' : e.g. 'timer 10 minutes'.
-> 'system (task)' : volume_up, volume_down, mute, unmute, screenshot, lock, brightness_up, brightness_down, battery, stats.
-> 'content (topic)' : write an application, essay, code, email ... to a file.
-> 'google search (topic)' and 'youtube search (topic)' : open a search page.
-> 'phone (request)' : calls, SMS, WhatsApp, anything 'on my phone'.
-> 'exit' : the user says goodbye.
Several tasks in one sentence become several lines in order, e.g. 'open chrome and tell me about mahatma gandhi' -> 'open chrome, general tell me about mahatma gandhi'.
Never invent tasks the user did not ask for."""


def _fast_provider():
    """(name, fn(messages, max_tokens, timeout) -> str) for the quickest configured cloud AI, or None."""
    from Backend.ai import LLM
    order = [p.strip() for p in Config.get("DecisionProviders", "cohere,groq,cerebras,gemini,openrouter,mistral,deepseek,together,openai").split(",") if p.strip()]
    fast_models = {"cohere": "command-r7b-12-2024", "groq": "llama-3.1-8b-instant", "cerebras": "llama3.1-8b", "gemini": "gemini-2.0-flash"}
    for name in order:
        p = LLM.PROVIDERS.get(name)
        if p is None:
            continue
        try:
            if not p.key():
                continue
        except Exception:
            continue
        if name == "cohere":
            def fn(msgs, mt, to, p=p):
                r = requests.post(p.base + "/v2/chat", headers=p._hdr(), timeout=to,
                                  json={"model": Config.get("DecisionModel", fast_models["cohere"]), "messages": msgs, "temperature": 0.1, "max_tokens": mt})
                r.raise_for_status()
                return p._text(r.json().get("message") or {})
            return name, fn
        def fn(msgs, mt, to, p=p):
            return p.chat(msgs, 0.1, mt, to, "background")
        return name, fn
    return None


_cache = {"q": "", "out": [], "ts": 0.0}


def decide(text: str):
    """The categories for `text` (a list of strings) or [] when no fast AI answered in time."""
    if _cache["q"] == text and time.time() - _cache["ts"] < 30:
        return list(_cache["out"])
    fp = _fast_provider()
    if fp is None:
        return []
    name, fn = fp
    try:
        to = float(Config.get("DecisionTimeout", "4") or 4)
    except ValueError:
        to = 4.0
    t0 = time.time()
    try:
        raw = fn([{"role": "system", "content": DECIDE_PROMPT}, {"role": "user", "content": text}], 60, to)
    except Exception as e:
        log.info("decision model (%s) unavailable: %s", name, str(e)[:120])
        return []
    out = parse_decision(raw)
    log.info("decided in %.2fs by %s: %s", time.time() - t0, name, out)
    _cache.update(q=text, out=out, ts=time.time())
    return out


def parse_decision(raw: str) -> list:
    out = []
    for part in re.split(r"[,\n]", (raw or "").replace("->", "")):
        p = part.strip().strip("'\"`.- ").strip()
        if not p:
            continue
        low = p.lower()
        for f in sorted(FUNCS, key=len, reverse=True):
            if low == f or low.startswith(f + " "):
                out.append(p)
                break
        else:
            if out:                                               # "open facebook, telegram" -> "open telegram"
                prev = out[-1].lower().split(" ")[0]
                if prev in ("open", "close", "play"):
                    out.append(f"{prev} {p}")
    return out


def _run_one(task: str, text: str, ctx, world: str):
    """(Result or None, needs_words). None = this part can't be done here."""
    from Backend.ai import Chatbot, Tools
    low = task.lower()
    arg = lambda f: task[len(f):].strip()
    if low.startswith("open "):
        return _out(Tools.execute("open", {"target": arg("open")}, ctx))
    if low.startswith("close "):
        return _out(Tools.execute("close", {"app": arg("close")}, ctx))
    if low.startswith("play "):
        return _out(Tools.execute("play", {"query": arg("play")}, ctx))
    if low.startswith("generate image"):
        return _out(Tools.execute("image", {"prompt": arg("generate image") or text}, ctx))
    if low.startswith("google search"):
        return _out(Tools.execute("search_in_browser", {"query": arg("google search"), "site": "google"}, ctx))
    if low.startswith("youtube search"):
        return _out(Tools.execute("search_in_browser", {"query": arg("youtube search"), "site": "youtube"}, ctx))
    if low.startswith("timer"):
        return _out(Tools.execute("timer", {"action": "start", "duration": arg("timer")}, ctx))
    if low.startswith("phone"):
        return _out(Tools.execute("phone", {"request": arg("phone") or text}, ctx))
    if low.startswith("system"):
        a = arg("system").lower().replace(" ", "_")
        return _out(Tools.execute("system", {"action": a}, ctx))
    if low.startswith("reminder"):
        from Backend.productivity import TimeParse
        body = arg("reminder")
        p = TimeParse.parse(body)
        when = getattr(p, "when", None)
        if when is None or getattr(p, "date_only", False) or getattr(p, "past_today", False):
            return None                                           # no clear time: the agent asks
        what = (getattr(p, "rest", "") or body).strip() or body
        return _out(Tools.execute("reminder", {"action": "add", "text": what, "when": when.isoformat(timespec="minutes")}, ctx))
    if low == "exit":
        return Result("Goodbye. I'm here when you need me.", icon="log-out", kind="chat")
    if low.startswith("general"):
        q = arg("general") or text
        ans = Chatbot.ChatBot(q, world)
        r = Result(ans, icon="message-circle", kind="chat")
        if ans.rstrip().endswith("?"):
            r.extra["expect_reply"] = True
        return r
    if low.startswith("realtime"):
        from Backend.ai import Brain
        return Brain.agent(arg("realtime") or text, ctx, None, world)  # the agent searches first, then answers with sources
    return None                                                   # "content": the agent writes and saves it


def route(text: str, ctx, world: str = "", on_step=None):
    """Result, or None to let the full agent handle it."""
    if Config.get("BrainMode", "fast").lower() != "fast":
        return None
    t0 = time.time()
    r = instant(text, ctx)
    if r is not None:
        log.info("answered instantly in %.0f ms", (time.time() - t0) * 1000)
        return r
    tasks = decide(text)
    if not tasks:
        return None
    if any(t.lower().startswith("content") for t in tasks):
        return None
    results = []
    for task in tasks:
        if on_step:
            try:
                on_step(task[:60], "decide")
            except Exception:
                pass
        res = _run_one(task, text, ctx, world)
        if res is None:
            return None if not results else _merge(results)
        results.append(res)
    return _merge(results)


def _merge(results):
    if len(results) == 1:
        return results[0]
    from Backend.system import Automation
    try:
        return Automation.combine(results)
    except Exception:
        texts = [r.text.strip() for r in results if r.text.strip()]
        return Result(" ".join(texts), ok=all(r.ok for r in results), icon=results[-1].icon, kind="action")
