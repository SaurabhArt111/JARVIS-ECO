# -*- coding: utf-8 -*-
"""Which device should do this? (docs/LINK_PROTOCOL.md §8). Same rules and test table (docs/tests/handoff_cases.json) as core/link/Handoff.kt.

    route("call Mom", here="desktop")             -> Route("phone", "call Mom", "capability")
    route("open youtube on my phone", "desktop")  -> Route("phone", "open youtube", "explicit")
    route("snap chrome left", here="android")     -> Route("pc", ...)
"""
import re
from dataclasses import dataclass

_I = re.I
PHONE_WORDS = r"(?:phone|mobile|android|cell ?phone|smartphone)"
PC_WORDS = r"(?:pc|computer|laptop|desktop|windows)"
RX_ON_PHONE = re.compile(r"(?:^|[\s,])(?:on|from|using|via|in)\s+(?:my\s+|the\s+)?" + PHONE_WORDS + r"\b[\s,]*", _I)
# v5.9.1: the device as the one spoken to - "desktop jarvis off mic", "PC Jarvis, lock", "tell my phone to ring", "ask the laptop to ..."
RX_TO_PHONE = re.compile(r"^\W*(?:(?:hey|ok|okay)\s+)?(?:(?:tell|ask)\s+(?:my\s+|the\s+)?" + PHONE_WORDS + r"(?:\s+jarvis)?\s+to\s+|(?:my\s+|the\s+)?"
                         + PHONE_WORDS + r"(?:'s)?\s+jarvis[,:\s]+)", _I)
RX_TO_PC = re.compile(r"^\W*(?:(?:hey|ok|okay)\s+)?(?:(?:tell|ask)\s+(?:my\s+|the\s+)?" + PC_WORDS + r"(?:\s+jarvis)?\s+to\s+|(?:my\s+|the\s+)?"
                      + PC_WORDS + r"(?:'s)?\s+jarvis[,:\s]+)", _I)
RX_ON_PC = re.compile(r"(?:^|[\s,])(?:on|from|using|via|in)\s+(?:my\s+|the\s+)?" + PC_WORDS + r"\b[\s,]*", _I)

VIDEO = r"(?:zoom|meet|google meet|teams|microsoft teams|skype|discord|whatsapp video)"
POLITE = r"^(?:(?:please|can you|could you|would you|will you|jarvis|hey jarvis|ok|okay|now|just)[\s,]+)*"
PHONE_ONLY = [re.compile(p, _I) for p in (
    POLITE + r"(?:call|dial|ring up|phone)\s+(?!me\b)(?!.*\b(?:on|via|using|with|in|through)\s+" + VIDEO + r"\b)\S",
    POLITE + r"(?:make|place|start|do|give)\s+(?:a\s+)?(?:phone\s+|voice\s+|quick\s+)?call\s+(?:to|with|for)\s+(?!.*\b" + VIDEO + r"\b)\S",
    POLITE + r"give\s+\S+(?:\s+\S+)?\s+a\s+(?:call|ring)\b",
    r"\bwhats ?app\s+(?:voice\s+|video\s+|audio\s+)?call",
    r"\b(?:video|voice|audio)\s+call\s+.*\bon\s+whats ?app\b",
    r"\bcall\s+.*\bon\s+whats ?app\b",
    POLITE + r"(?:send\s+(?:an?\s+)?)?(?:sms|text message|text)\s+\S",
    r"\bsms\b",
    r"^(?:please\s+)?(?:answer|pick up|accept|reject|decline|end)\s+(?:the\s+|this\s+)?(?:call|phone)\b",
    r"^(?:please\s+)?hang up\b",
    r"\b(?:flash ?light|torch)\b",
    r"\bread\s+(?:out\s+)?(?:my\s+)?(?:notifications|messages|texts)\b",
    r"\b(?:phone|mobile)(?:'s)?\s+(?:battery|notifications|volume|storage)\b",
)]
RING = re.compile(r"\b(?:find|ring|locate|where(?:'s| is)|lost)\s+my\s+(?:phone|mobile)\b", _I)
PC_ONLY = [re.compile(p, _I) for p in (
    r"\b(?:snap|side by side|next to each other|minimi[sz]e|maximi[sz]e)\b",
    r"\b(?:second|other|external|main|primary|left|right)\s+(?:display|monitor)\b",
    r"^(?:please\s+)?(?:type|press|hit)\s+\S",
    r"^(?:please\s+)?(?:lock|sleep|shut ?down|turn off|restart|reboot|log ?off|log out of|sign out of|hibernate)\s+(?:the\s+|my\s+)?" + PC_WORDS + r"\b",
    r"^(?:please\s+)?(?:close|quit|exit|kill)\s+\S",
    r"\b" + PC_WORDS + r"(?:'s)?\s+(?:volume|brightness|battery|screen|stats|specs|cpu|ram|memory|storage|disk|gpu)\b",
    r"\b(?:cpu|gpu|ram)\s+usage\b",
)]


@dataclass
class Route:
    target: str            # local | phone | pc
    text: str              # what to run there
    reason: str = ""       # explicit | capability | ""
    tool: str = ""         # a direct tool for the peer instead of text ("ring")


def _strip(rx, text):
    out = rx.sub(" ", text, count=1)
    out = re.sub(r"\s{2,}", " ", out).strip(" ,")
    return out or text


def route(text: str, here: str) -> Route:
    """here: 'desktop' or 'android'."""
    t = (text or "").strip()
    other = "phone" if here == "desktop" else "pc"
    me = "pc" if here == "desktop" else "phone"
    if RING.search(t) and here == "desktop":
        return Route("phone", t, "capability", "ring")
    for rx, target in ((RX_TO_PHONE, "phone"), (RX_TO_PC, "pc")):
        if rx.search(t):
            out = rx.sub("", t, count=1).strip(" ,") or t
            return Route("local" if target == me else target, out, "explicit")
    if RX_ON_PHONE.search(t):
        target = "phone"
        out = _strip(RX_ON_PHONE, t)
        return Route("local" if target == me else target, out, "explicit")
    if RX_ON_PC.search(t):
        target = "pc"
        out = _strip(RX_ON_PC, t)
        return Route("local" if target == me else target, out, "explicit")
    rules = PHONE_ONLY if here == "desktop" else PC_ONLY
    if any(r.search(t) for r in rules):
        return Route(other, t, "capability")
    return Route("local", t)
