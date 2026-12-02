# -*- coding: utf-8 -*-
"""Follow-ups: what "him", "her", "it" and "the 4th one" mean, multi-step requests, and confirmations - deterministic, so it works the same with
the cloud AI, a small local model or none at all. (The same rules run in JARVIS Android: core/.../Followups.kt, tables in docs/tests/followup_cases.json.)

    remember_person("Rahul")            after a message / call / contact lookup
    remember_content("Meeting at 5")    after Jarvis wrote something you may want to send
    remember_list("music", [...])       after a search that showed numbered results (songs, places)
    resolve("call him")              -> "call Rahul"
    resolve("send it to Priya")      -> "send a whatsapp message to Priya saying Meeting at 5"
    resolve("play the 4th one")      -> "play Alan Walker - Alone"
    split("find the best songs of alan walker and play the 4th")  -> [("find_songs", "alan walker best songs"), ("pick", 4)]
    needs_confirmation("whatsapp video call rahul") -> "Start a WhatsApp video call with Rahul?"
"""
import re
import threading
import time

ORD = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4,
       "fifth": 5, "5th": 5, "five": 5, "sixth": 6, "6th": 6, "six": 6, "seventh": 7, "7th": 7, "seven": 7, "eighth": 8, "8th": 8, "eight": 8,
       "ninth": 9, "9th": 9, "nine": 9, "tenth": 10, "10th": 10, "ten": 10, "last": -1}
_ORDW = r"(?:\d{1,2}(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|one|two|three|four|five|six|seven|eight|nine|ten|last)"
TTL = 15 * 60                     # things mentioned more than 15 minutes ago are forgotten


class _State:
    def __init__(self):
        self.lock = threading.Lock()
        self.person = ("", 0.0)
        self.content = ("", 0.0)
        self.items = ("", [], 0.0)          # kind, [{"title":..., "query":..., "url":...}], time
        self.pending = ("", "", 0.0)        # question, command to run on "yes", time


S = _State()


def _fresh(t):
    return time.time() - t < TTL


def remember_person(name: str):
    name = (name or "").strip(" .,!?\"'")
    if name and name.lower() not in ("me", "myself", "him", "her", "them", "it", "someone", "everyone"):
        with S.lock:
            S.person = (name, time.time())


def remember_content(text: str):
    text = (text or "").strip()
    if 2 <= len(text) <= 1500:
        with S.lock:
            S.content = (text, time.time())


def remember_list(kind: str, items: list):
    if items:
        with S.lock:
            S.items = (kind, list(items)[:20], time.time())


def person() -> str:
    return S.person[0] if _fresh(S.person[1]) else ""


def content() -> str:
    return S.content[0] if _fresh(S.content[1]) else ""


def items():
    return (S.items[0], S.items[1]) if _fresh(S.items[2]) else ("", [])


def ordinal(word: str) -> int:
    w = (word or "").lower().strip()
    if w in ORD:
        return ORD[w]
    m = re.match(r"(\d{1,2})", w)
    return int(m.group(1)) if m else 0


def pick(n: int):
    kind, lst = items()
    if not lst or n == 0:
        return None
    if n < 0:
        n = len(lst)
    return lst[n - 1] if 1 <= n <= len(lst) else None


# --------------------------------------------------------------------------------------------- resolving
_PRONOUN = re.compile(r"\b(call|ring|phone|dial|message|text|sms|whats ?app|ping|tell|inform|remind|email|mail|video call|voice call|send (?:it|this|that) to|forward (?:it|this|that) to)\s+"
                      r"(him|her|them)\b", re.I)
_SEND_IT = re.compile(r"^(?:(?:please|now|ok|okay|and|also)\s+)*(?:send|forward|share)\s+(?:it|this|that|the (?:message|text|note|answer|reply))"
                      r"(?:\s+to\s+(?P<to>[\w .'-]+?))?(?:\s+(?:on|via|over|through|in)\s+(?P<app>whats ?app|telegram|sms|text))?\s*[.!?]*$", re.I)
_PLAY_NTH = re.compile(r"^(?:(?:please|now|ok|okay|and|then|just)\s+)*(?:play|open|start|put on|show)\s+(?:the\s+)?(?:number\s+|no\.?\s*|#)?(?P<n>" + _ORDW + r")"
                       r"(?:\s+(?:number|no\.?))?(?:\s+(?:one|song|track|video|result|option|place|link))?\s*[.!?]*$", re.I)


def resolve(text: str) -> str:
    """Rewrite references to things said before into plain requests. Unchanged when nothing applies (or nothing is remembered)."""
    t = (text or "").strip()
    if not t:
        return t
    who = person()
    m = _SEND_IT.match(t)
    if m and content():
        to = (m.group("to") or "").strip() or who
        if to and to.lower() in ("him", "her", "them"):
            to = who
        if to:
            app = (m.group("app") or "whatsapp").lower().replace(" ", "")
            app = "sms" if app in ("sms", "text") else app
            remember_person(to)
            return f"send a {app} message to {to} saying {content()}"
    m = _PLAY_NTH.match(t)
    if m:
        it = pick(ordinal(m.group("n")))
        if it:
            kind, _ = items()
            if kind == "music":
                return f"play {it.get('query') or it.get('title')}"
            if it.get("url"):
                return f"open {it['url']}"
            return f"open {it.get('title')}"
    if who:
        t = _PRONOUN.sub(lambda mm: f"{mm.group(1)} {who}", t)
    return t


# --------------------------------------------------------------------------------------------- multi-step
_FIND_THEN_PLAY = re.compile(r"^(?:(?:please|can you|could you|jarvis)\s+)*(?:find|search(?: for)?|look up|show(?: me)?|get(?: me)?|list)\s+(?:me\s+)?(?:the\s+)?"
                             r"(?P<q>.+?)\s*(?:,|\band\b|\bthen\b|\band then\b)+\s*(?:play|open|start|put on)\s+(?:the\s+)?(?:number\s+|no\.?\s*|#)?(?P<n>" + _ORDW +
                             r")(?:\s+(?:number|no\.?))?(?:\s+(?:one|song|track|video|result))?\s*[.!?]*$", re.I)
_MUSICY = re.compile(r"\b(songs?|tracks?|music|albums?|hits?|remix(?:es)?|videos?|playlist)\b", re.I)


def split(text: str):
    """Multi-step requests the AI shouldn't have to guess: returns [("find_songs", query), ("pick", n)] or None."""
    m = _FIND_THEN_PLAY.match((text or "").strip())
    if not m:
        return None
    q = m.group("q").strip()
    if not _MUSICY.search(q):
        return None
    q = re.sub(r"\b(?:the\s+)?(?:best|top|most popular|popular|greatest)\s+(songs?|tracks?|hits?)\s+(?:of|by|from)\s+(.+)", r"\2 best \1", q, flags=re.I)
    q = re.sub(r"\b(songs?|tracks?)\s+(?:of|by|from)\s+(.+)", r"\2 \1", q, flags=re.I)
    return [("find_songs", q.strip()), ("pick", ordinal(m.group("n")))]


# --------------------------------------------------------------------------------------------- confirmation
_CONFIRM = re.compile(r"\b(?:whats ?app|wa)\s+(?:(?P<v>video|voice|audio)\s+)?call\b|\b(?P<v2>video|voice|audio)\s+call\b.*\bwhats ?app\b|\bcall\b.*\bon whats ?app\b", re.I)
_YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|please do|call|start|haan|ha|ji)\b", re.I)
_NO = re.compile(r"^(?:no|nope|nah|cancel|stop|don't|do not|never mind|nevermind|wait)\b", re.I)


def needs_confirmation(text: str) -> str:
    """A question to ask first, or ''. WhatsApp voice / video calls are started only after a yes."""
    t = (text or "").strip()
    m = _CONFIRM.search(t)
    if not m:
        return ""
    video = "video" in t.lower()
    name = re.sub(r"(?i)\b(?:please|jarvis|make|place|start|do|a|an|the|whats ?app|wa|video|voice|audio|call|calling|on|with|to|my|phone|now)\b", " ", t)
    name = re.sub(r"\s+", " ", name).strip(" ,.!?")
    return f"Start a WhatsApp {'video' if video else 'voice'} call{' with ' + name if name else ''}? Say yes to call."


def ask(question: str, command: str):
    with S.lock:
        S.pending = (question, command, time.time())


def answer(text: str):
    """When a confirmation is pending: ('yes', command) | ('no', '') | (None, '') = not an answer, the pending question is dropped."""
    q, cmd, t = S.pending
    if not cmd or time.time() - t > 60:
        return None, ""
    with S.lock:
        S.pending = ("", "", 0.0)
    s = (text or "").strip().lower()
    if _YES.match(s):
        return "yes", cmd
    if _NO.match(s):
        return "no", ""
    return None, ""


def reset():
    global S
    S = _State()


_WHO = re.compile(r"\b(?:call|ring|dial|phone|message|text|sms|whats ?app|ping|tell|inform|email|mail|video call|voice call)\s+(?:to\s+|with\s+)?"
                  r"(?P<n>(?!him\b|her\b|them\b|me\b|it\b|my\b|the\b|a\b|an\b|on\b|back\b|someone\b|everyone\b)[A-Za-z][\w'-]*(?:\s+(?!on\b|that\b|saying\b|and\b|to\b|about\b|at\b|in\b|now\b|please\b|via\b)[A-Z][\w'-]*)?)", re.I)
_NOT_NAME = {"whatsapp", "telegram", "video", "voice", "audio", "phone", "mobile", "number", "please", "now", "up", "jarvis", "sms", "message", "call"}


def note_request(text: str):
    """Remember the person a request is about ("call Rahul", "message Priya that ..."), for a later "him" / "her"."""
    text, pos = text or "", 0
    while True:
        m = _WHO.search(text, pos)
        if not m:
            return ""
        words = m.group("n").split()
        if words[0].lower() not in _NOT_NAME:
            n = " ".join(w for w in words if w.lower() not in _NOT_NAME) or words[0]
            remember_person(n)
            return n
        pos = m.start("n")                     # "whatsapp video call Mom": look again from "video"


def remember_reply(reply: str):
    """Keep what Jarvis just wrote, without a lead-in like "Here's a message for Rahul:", so "send it" sends the text itself."""
    t = (reply or "").strip()
    if not t or t.endswith("?") or len(t) < 12:
        return
    lines = t.splitlines()
    if len(lines) > 1 and lines[0].rstrip().endswith(":"):
        t = "\n".join(lines[1:]).strip()
    t = t.strip().strip('"“”').strip()
    remember_content(t)


# --------------------------------------------------------------------------------------------- direct tools (no AI needed)
_EAR_ON = re.compile(r"\bwalls? with ears?\b|\b(?:turn on|switch on|open|start|enable|activate|use)\b.*\b(?:phone|mobile|pc|computer|laptop|desktop)(?:'?s)?\s+(?:mic|microphone)\b|"
                     r"\b(?:listen|hear)\s+(?:to\s+|through\s+|via\s+)?(?:my\s+|the\s+)?(?:phone|mobile|pc|computer|laptop|desktop)(?:'?s)?(?:\s+(?:mic|microphone))?\b", re.I)
_EAR_OFF = re.compile(r"\b(?:stop|end|turn off|switch off|close|disable)\s+(?:the\s+)?(?:listening|walls? with ears?|ear|live (?:mic|audio)|(?:phone|pc|computer|laptop)(?:'?s)?\s+(?:mic|microphone))\b", re.I)
_WHERE_PHONE = re.compile(r"\b(?:locate|track)\s+(?:my\s+|the\s+)?(?:phone|mobile)\b(?!\s+(?:number|app|case|charger))|"
                          r"\bwhere(?:'s| is)\s+(?:my\s+|the\s+)?(?:phone|mobile)\s+(?:located|right now|now)\b|"
                          r"\b(?:my\s+|the\s+)?(?:phone|mobile)(?:'s)?\s+(?:location|gps|position)\b|\blocation of (?:my|the) (?:phone|mobile)\b", re.I)
# ("where is my phone" / "find my phone" still ring it - JARVIS Link's handover)
_WHERE_ME = re.compile(r"\b(?:where am i|my (?:current )?location|what(?:'s| is) my location)\b", re.I)
_SHARE_LOC = re.compile(r"\b(?:share|send|start sharing)\s+(?:my\s+)?(?:live\s+)?location\b(?:.*?\bfor\s+(?P<n>\d+)\s*(?P<u>min|minutes?|hours?|hrs?|h)\b)?", re.I)
_STOP_LOC = re.compile(r"\bstop\s+(?:sharing\s+)?(?:my\s+)?(?:live\s+)?location\b", re.I)
_NEAR = re.compile(r"\b(?:near\s*(?:by|me)|nearby|around (?:me|here)|close to me|within\s+\d+(?:\.\d+)?\s*(?:km|kms|kilomet(?:er|re)s?|miles?)|from my location|in my area)\b", re.I)
_RADIUS = re.compile(r"(\d+(?:\.\d+)?)\s*(km|kms|kilomet(?:er|re)s?|miles?)\b", re.I)
_NEAR_PLACE = re.compile(r"\bnear\s+(?!me\b|by\b)(?P<p>[A-Za-z][\w .'-]{2,40}?)\s*(?:$|,|\bwith\b|\bwithin\b|\bfor\b)", re.I)
_FIND = re.compile(r"^(?:(?:please|can you|could you|jarvis|hey jarvis|ok)\s*,?\s*)*(?:find|search(?: for)?|look for|show(?: me)?|get(?: me)?|suggest|recommend|which is the|what is the|what's the|list)?\s*"
                   r"(?:me\s+)?(?:a|an|the|some)?\s*(?P<adj>(?:best|good|top|cheap|cheapest|nearest|closest|affordable|nice)\s+)*(?P<what>.+)$", re.I)


def direct(text: str):
    """Requests that map straight onto one tool, so they work even without an AI: returns (tool, args) or None."""
    t = (text or "").strip()
    if _EAR_OFF.search(t):
        return "ear", {"action": "stop"}
    if _EAR_ON.search(t) and not re.search(r"\b(?:music|song|podcast|radio)\b", t, re.I):
        return "ear", {"action": "listen"}
    if _STOP_LOC.search(t):
        return "location", {"action": "stop_sharing"}
    m = _SHARE_LOC.search(t)
    if m:
        n = int(m.group("n") or 60)
        if m.group("u") and m.group("u").lower().startswith("h"):
            n *= 60
        return "location", {"action": "start_sharing", "minutes": n}
    if _WHERE_PHONE.search(t):
        return "location", {"action": "where_is_phone"}
    if _WHERE_ME.search(t) and not _NEAR.search(t):
        return "location", {"action": "where_am_i"}
    near_place = _NEAR_PLACE.search(t)
    if _NEAR.search(t) or (near_place and re.match(r"^(?:find|search|show|best|good|cheap|nearest|recommend|suggest|look for)\b", t, re.I)):
        r = _RADIUS.search(t)
        radius = float(r.group(1)) * (1.609 if r and r.group(2).lower().startswith("mile") else 1.0) if r else 5.0
        m = _FIND.match(t)
        what = m.group("what") if m else t
        what = _NEAR.sub(" ", what)
        what = _RADIUS.sub(" ", what)
        if near_place:
            what = what.replace(near_place.group(0).rstrip(",").strip(), " ")
        what = re.sub(r"\b(?:from my location|to|of|radius|range|with(?:in)?|in|around|me|my|location|area|a|an|the|good|best|top|nice|price|prices|"
                      r"cheap|cheapest|affordable|budget|and|quality|reviews?|rating|ratings)\b", " ", what, flags=re.I)
        what = re.sub(r"\s+", " ", what).strip(" ,.?!")
        if not what:
            return None
        args = {"what": what, "radius_km": round(radius, 1)}
        if re.search(r"\b(?:cheap|cheapest|affordable|budget|good price|low price|reasonable)\b", t, re.I):
            args["price"] = "cheap"
        if re.search(r"\b(?:nearest|closest)\b", t, re.I):
            args["sort"] = "near"
        if near_place and not _NEAR.search(t):
            args["near"] = near_place.group("p").strip()
        return "places", args
    return None
