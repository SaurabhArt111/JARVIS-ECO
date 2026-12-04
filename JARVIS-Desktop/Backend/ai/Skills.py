# -*- coding: utf-8 -*-
"""Local, instant skills (work offline, no AI key needed).

`run_local(text, ctx)` returns a Result, or None when the text isn't a local command
and should go to the AI. Compound commands ("open chrome and set a timer for 5
minutes") are split and executed in order.
"""
import ast
import datetime as dt
import os
import operator
import random
import re
import sys
import time
from pathlib import Path

import requests

from Backend.system import Automation, Organizer, SystemControl as SC, WindowControl as WC
from Backend.core import Config, Greeting, Util
from Backend.productivity import Scheduler
from Backend.core.Config import log
from Backend.core.Result import Result

IS_WIN = sys.platform == "win32"

JOKES = [
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I would tell you a UDP joke, but you might not get it.",
    "There are only 10 kinds of people: those who understand binary and those who don't.",
    "A SQL query walks into a bar, walks up to two tables and asks: can I join you?",
    "Why did the developer go broke? Because he used up all his cache.",
    "I told my computer I needed a break, and it said: no problem, I'll go to sleep.",
]

ORD = {"first": 1, "1st": 1, "one": 1, "main": 1, "primary": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3,
       "three": 3, "fourth": 4, "4th": 4, "four": 4}

VERBS = ("switch to", "use", "turn", "open", "launch", "start", "close", "switch", "go to", "focus", "minimi", "maximi", "restore", "move", "snap", "send",
         "set", "start", "stop", "volume", "mute", "unmute", "turn", "increase", "decrease", "lower", "raise", "brightness",
         "take", "show", "list", "lock", "type", "press", "scroll", "play", "pause", "next", "previous", "remind", "what", "tell",
         "search", "google", "youtube", "read", "calculate", "put", "bring", "hide", "pull", "jump", "make", "put")


_FILLER = r"(?:(?:well|so|ok|okay|alright|actually|hmm+|umm*|yeah|yes|right|then|anyway|now)[,.\s]+)*"
_PLAN = (r"(?:i(?:'m| am| will|'ll)?\s*)?(?:(?:plann?ing|going|about|gonna|thinking|trying|ready|willing|plan|want|wanna|need|have|got|gotta|would like|feel like|in the mood|wish)"
         r"\s*(?:to|for|of)?\s*)+|let'?s\s+|lets\s+|time to\s+|time for me to\s+|i(?:'ll| will)\s+")
_INTENT = re.compile(rf"^{_FILLER}(?:{_PLAN})(?P<verb>play|open|launch|start|run|watch|use|listen to|check out|check|try|fire up|load|go to)\s+(?P<obj>.+?)"
                     r"(?:\s+(?:now|today|right now|real quick|tonight|later|for a bit|for a while|please|jarvis))*[.!?\s]*$", re.I)


# ------------------------------------------------------------------ helpers
def _strip(text):
    return Util.strip_wake(text).lower()


def _ordinal_display(s):
    s = s.strip().lower()
    m = re.search(r"\b(\d)\b", s)
    if m:
        return int(m.group(1))
    for k, v in ORD.items():
        if re.search(rf"\b{k}\b", s):
            return v
    return None


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos,
        ast.FloorDiv: operator.floordiv}


def _safe_eval(expr):
    def ev(n):
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            l, r = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(r) > 64:
                raise ValueError("exponent too large")
            return _OPS[type(n.op)](l, r)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.operand))
        raise ValueError("unsupported")
    return ev(ast.parse(expr, mode="eval").body)


def _calc(t):
    m = re.match(r"^(?:calculate|compute|what(?:'s| is)|how much is|solve|whats)\s+(.+)$", t)
    if not m:
        return None
    e = m.group(1)
    pm = re.match(r"^(\d+(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d+(?:\.\d+)?)$", e)
    if pm:
        v = float(pm.group(1)) * float(pm.group(2)) / 100
        return Result(f"{pm.group(1)} percent of {pm.group(2)} is {v:g}.", icon="hash")
    for a, b in ((r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bmultiplied by\b|\btimes\b|\bx\b", "*"),
                 (r"\bdivided by\b|\bover\b", "/"), (r"\bto the power of\b|\bpower\b", "**"), (r"\bmod(?:ulo)?\b", "%")):
        e = re.sub(a, b, e)
    e = e.replace("^", "**").replace(",", "")
    if not re.fullmatch(r"[\d\s+\-*/().%]+", e) or not re.search(r"\d", e) or not re.search(r"[+\-*/%]", e):
        return None
    try:
        v = _safe_eval(e.strip())
        return Result(f"That's {v:,.10g}.", icon="hash", card={"type": "info", "title": f"{v:,.10g}", "subtitle": e.strip(), "icon": "hash"})
    except ZeroDivisionError:
        return Result.error("I can't divide by zero.")
    except Exception:
        return None


# ------------------------------------------------------------------ weather
def weather(city=""):
    city = city or Config.get("WeatherCity")
    try:
        r = requests.get(f"https://wttr.in/{requests.utils.quote(city)}?format=j1", timeout=8,
                         headers={"User-Agent": "curl/8"})
        r.raise_for_status()
        j = r.json()
        cur = j["current_condition"][0]
        area = j["nearest_area"][0]["areaName"][0]["value"]
        desc = cur["weatherDesc"][0]["value"]
        temp, feels = cur["temp_C"], cur["FeelsLikeC"]
        card = {"type": "weather", "city": area, "temp": temp, "desc": desc, "feels": feels,
                "humidity": cur["humidity"], "wind": cur["windspeedKmph"]}
        return Result(f"It's {temp} degrees and {desc.lower()} in {area}, feels like {feels}. Humidity {cur['humidity']} percent.",
                      icon="cloud", card=card)
    except Exception as e:
        log.info("weather failed: %s", e)
        return Result.error("I couldn't fetch the weather. Check your internet connection.", icon="cloud-off")


# ----------------------------------------------------------------- windows
_THIS = ("", "this", "it", "this window", "current", "current window", "active window", "that", "that window", "this app")


def _target_window(name, launch=False):
    if not IS_WIN:
        return None, Result.error(WC.UNSUPPORTED)
    name = (name or "").strip().lower()
    if name in _THIS:
        w = WC.active_window()
        return (w, None) if w else (None, Result.error("I can't tell which window is active."))
    if not WC.clean_query(name):
        return None, Result.error("Which window do you mean? Say the app's name, for example 'close Chrome'.", icon="help-circle")
    w = WC.find_window(name)
    if w:
        return w, None
    if launch:                                     # not running yet: open it, wait for its window, then continue
        r = Automation.open_app(name)
        if r.ok and (r.card or {}).get("type") != "browse":
            w = WC.wait_for_window(name, 9.0)
            if w:
                w.launched = True
                return w, None
    return None, Result.error(f"I don't see {name} open. Say 'open {name}' first.", icon="search")


def _win_card(w, verb, extra=None):
    c = {"type": "window", "title": w.title, "process": w.process, "display": w.monitor, "verb": verb, "exe": getattr(w, "exe", "")}
    c.update(extra or {})
    return c


def _windows_list():
    if not IS_WIN:
        return Result.error(WC.UNSUPPORTED)
    ws = WC.list_windows()
    if not ws:
        return Result("I don't see any open windows.", icon="layout")
    items = [{"title": w.title, "process": w.process.replace(".exe", ""), "display": w.monitor, "min": w.minimized, "exe": getattr(w, "exe", "")} for w in ws[:12]]
    names = ", ".join(sorted({i["process"].title() for i in items})[:8])
    return Result(f"You have {len(ws)} windows open: {names}.", icon="layout", card={"type": "windows", "items": items})


def _displays_list():
    if not IS_WIN:
        return Result.error(WC.UNSUPPORTED)
    ms = WC.list_monitors()
    items = [{"index": m.index, "w": m.w, "h": m.h, "primary": m.primary} for m in ms]
    n = len(ms)
    return Result(f"You have {n} display{'s' if n != 1 else ''} connected.", icon="monitor", card={"type": "displays", "items": items})


# ----------------------------------------------------------- volume / brightness follow-up
def _ask_adjust(what, ctx):
    """'adjust the volume' alone is not enough to act on - ask, then do exactly what the answer says."""
    def handler(raw, c, tries=0):
        t = raw.strip(" .!?,").lower()
        m = re.search(r"\b(\d{1,3})\b", t)
        if m:
            return _one(f"set {what} to {m.group(1)}", c)
        if re.search(r"\b(up|higher|more|increase|raise|louder|brighter)\b", t):
            return _one(f"{what} up", c)
        if re.search(r"\b(down|lower|less|decrease|reduce|quieter|dimmer)\b", t):
            return _one(f"{what} down", c)
        if re.search(r"\b(max|maximum|full)\b", t):
            return _one(f"set {what} to 100", c)
        if re.search(r"\b(half|middle)\b", t):
            return _one(f"set {what} to 50", c)
        if tries < 1:
            c.dialog.ask(lambda r2, c2: handler(r2, c2, 1), label=what)
            return Result(f"Sorry, say up, down, or a number from 0 to 100.", icon="help-circle", kind="chat", extra={"expect_reply": True})
        return Result("Okay, I've left it as it is.", icon="help-circle", kind="chat")
    ctx.dialog.ask(handler, label=what)
    return Result(f"Sure. Should I turn the {what} up, down, or set it to a number?", icon="volume-2" if what == "volume" else "sun", kind="chat", extra={"expect_reply": True})


# ----------------------------------------------------------- one command
def _one(t, ctx, raw=None):
    """Try to execute a single normalised command. Returns Result or None.
    `t` is lower-case; `raw` is the same text with the user's capitalisation (notes and reminders keep it)."""
    raw = raw or t
    # ---- time / date
    if re.fullmatch(r"(?:what(?:'s| is) the |what time is it|tell me the |whats the )?(?:current )?time(?: is it)?(?: now| right now)?", t) or t in ("what time is it", "time please"):
        n = dt.datetime.now()
        return Result(f"It's {n.strftime('%I:%M %p').lstrip('0')}.", icon="clock", card={"type": "info", "title": n.strftime("%I:%M %p").lstrip("0"), "subtitle": n.strftime("%A, %d %B"), "icon": "clock"})
    if re.search(r"\b(what(?:'s| is) (?:the )?(?:today'?s )?date|what day is (?:it|today)|today'?s date)\b", t):
        n = dt.datetime.now()
        return Result(f"Today is {n.strftime('%A, %d %B %Y')}.", icon="calendar", card={"type": "info", "title": n.strftime("%A"), "subtitle": n.strftime("%d %B %Y"), "icon": "calendar"})

    # ---- "I'm going to play GTA V now", "let's open youtube", "I wanna watch netflix": what the user ANNOUNCES is a request to do it
    m = _INTENT.match(t)
    if m:
        verb = m.group("verb")
        obj = re.sub(r"^(?:the|my|a|some)\s+", "", m.group("obj").strip(" .!?,"))
        if verb == "listen to":
            return None if obj in ("music", "songs", "some music", "something", "a song", "song") else Automation.play(obj)
        if obj and Automation.resolves(obj):             # only when it names something real - "I want to play with my dog" is just talk
            return Automation.open_app(obj)

    # ---- greetings ("hello", "good morning", "good night") - answered by the clock, not by the AI
    g = Greeting.reply_to(t)
    if g:
        return Result(g, icon=Greeting.icon(), kind="chat")

    # ---- help / identity / jokes
    if re.search(r"\b(what can you do|what you can do|help me|show (?:me )?(?:your )?(?:commands|features|capabilities)|your capabilities)\b", t):
        return Result("I can open apps, files and websites (even in a browser you name), control windows across your displays, play music "
                      "and pause what's already playing, adjust volume and brightness, set timers, reminders and alarms, keep notes "
                      "(a note with a time in it becomes a reminder too), reschedule or edit them, check the weather, search the web, "
                      "write content and answer questions. I never delete anything.", icon="zap", kind="info")
    if re.search(r"\btell me a joke\b|\bmake me laugh\b|^joke$", t):
        return Result(random.choice(JOKES), icon="smile", kind="chat")

    # ---- calculator
    r = _calc(t)
    if r:
        return r

    # ---- weather ("weather today of Surat", "what's the weather in pune tomorrow", "will it rain")
    if re.search(r"\bweather\b|\bforecast\b|\btemperature\b", t) and not re.search(r"\b(?:open|settings|app|widget)\b", t) or \
            re.match(r"^(?:is it|will it) (?:going to )?(?:rain|raining|hot|cold|sunny)", t):
        city = ""
        m = re.search(r"\b(?:in|at|for|of|near)\s+([a-z][a-z .'-]{1,40}?)(?=\s+(?:today|now|tonight|tomorrow|right now|please)\b|$)", t)
        if m and m.group(1) not in ("the", "my area", "here", "this place"):
            city = m.group(1).strip()
        return weather(city)

    # ---- timers
    m = re.match(r"^(?:set|start|create)\s+(?:a\s+|an\s+)?(?:timer|countdown)(?:\s+for)?\s+(.+)$", t) or re.match(r"^timer\s+(?:for\s+)?(.+)$", t)
    if m:
        secs = Scheduler.parse_duration(m.group(1))
        if not secs:
            return Result.error("For how long? Say something like five minutes.")
        tm = ctx.scheduler.add_timer(secs, "Timer")
        h, rem = divmod(secs, 3600)
        mi, s = divmod(rem, 60)
        pl = lambda n, w: f"{n} {w}" + ("" if n == 1 else "s")
        nice = " ".join(p for p in (pl(h, "hour") if h else "", pl(mi, "minute") if mi else "", pl(s, "second") if s else "") if p)
        return Result(f"Timer set for {nice}.", icon="clock", card={"type": "timer", "seconds": secs, "ends": tm["ends"], "label": "Timer"})
    if re.match(r"^(?:stop|cancel|end)\s+(?:the\s+|my\s+|all\s+)?timers?$", t):
        n = ctx.scheduler.stop_timers()
        return Result("Timer stopped." if n else "There's no timer running.", icon="clock")
    if re.match(r"^(?:how much time (?:is )?left|check (?:the )?timer|timer status)", t):
        ts = ctx.scheduler.active_timers()
        if not ts:
            return Result("No timers are running.", icon="clock")
        left = int(ts[0]["ends"] - time.time())
        return Result(f"{left // 60} minutes and {left % 60} seconds left.", icon="clock",
                      card={"type": "timer", "seconds": ts[0]["seconds"], "ends": ts[0]["ends"], "label": ts[0]["label"]})

    # ---- reminders & notes (add / list / reschedule / edit / complete) - one place, shared with the AI via Backend.core.Context
    r = Organizer.handle(raw, ctx)
    if r is not None:
        return r

    # ---- volume / brightness / media
    if re.match(r"^(?:toggle mute|mute/unmute)$", t):
        ok, msg = SC.toggle_mute()
        muted = SC.get_mute()
        return Result(msg, ok=ok, icon="volume-x" if muted else "volume-2", card={"type": "level", "kind": "volume", "muted": bool(muted), "label": "Muted" if muted else "Volume", "value": SC.get_volume() or 50, "icon": "volume-x" if muted else "volume-2"} if ok else None)
    if re.match(r"^(?:mute|silence)(?: (?:the )?(?:volume|sound|audio|pc|computer|laptop))?$|^(?:volume|sound) mute$|^turn off (?:the )?(?:sound|volume)$", t):
        ok, msg = SC.set_mute(True)
        return Result("Muted." if ok else msg, ok=ok, icon="volume-x", card={"type": "level", "kind": "volume", "muted": True, "label": "Muted", "value": SC.get_volume() or 50, "icon": "volume-x"} if ok else None)
    if re.match(r"^unmute(?: (?:the )?(?:volume|sound|audio))?$|^(?:volume|sound) unmute$|^turn on (?:the )?(?:sound|volume)$", t):
        ok, msg = SC.set_mute(False)
        v = SC.get_volume()
        return Result("Unmuted." if ok else msg, ok=ok, icon="volume-2", card={"type": "level", "kind": "volume", "label": "Volume", "value": v if v is not None else 50, "icon": "volume-2"} if ok else None)
    m = re.match(r"^(?:adjust|change|modify|fix|control)\s+(?:the\s+|my\s+)?(volume|brightness|sound)$", t)
    if m:
        return _ask_adjust("volume" if m.group(1) == "sound" else m.group(1), ctx)
    m = re.match(r"^(?:set )?(?:the )?(volume|brightness)(?: to| at)?\s+(\d{1,3})\s*(?:%|percent)?$", t) or re.match(r"^(?:set|change|turn)\s+(?:the\s+)?(volume|brightness)\s+(?:to|at)\s+(\d{1,3})", t)
    if m:
        what, v = m.group(1), int(m.group(2))
        ok, msg = (SC.set_volume(v) if what == "volume" else SC.set_brightness(v))
        return Result(msg, ok=ok, icon="volume-2" if what == "volume" else "sun",
                      card={"type": "level", "kind": what, "label": what.title(), "value": min(v, 100), "icon": "volume-2" if what == "volume" else "sun"} if ok else None)
    m = re.match(r"^(?:turn |make it |bring )?(?:the )?(volume|sound|brightness)\s+(up|down)$|^(increase|decrease|raise|lower|reduce)\s+(?:the )?(volume|sound|brightness)$|^(louder|quieter|brighter|dimmer)$", t)
    if m:
        g = [x for x in m.groups() if x]
        up = any(x in ("up", "increase", "raise", "louder", "brighter") for x in g)
        is_b = any(x in ("brightness", "brighter", "dimmer") for x in g)
        fn = SC.change_brightness if is_b else SC.change_volume
        ok, msg = fn(10 if up else -10)
        val = SC.get_brightness() if is_b else SC.get_volume()
        icon = "sun" if is_b else ("volume-2" if up else "volume-1")
        return Result(msg, ok=ok, icon=icon, card={"type": "level", "kind": "brightness" if is_b else "volume", "label": "Brightness" if is_b else "Volume", "value": val if val is not None else 50, "icon": icon} if ok else None)
    if re.match(r"^(?:play|pause|resume)(?: the)?(?: music| media| song| video)?$|^play pause$|^(?:pause|resume) (?:music|media|song|video)$", t):
        ok, msg = SC.media("playpause")
        return Result(msg, ok=ok, icon="play-circle", card={"type": "info", "title": "Play / Pause", "icon": "play-circle"} if ok else None)
    if re.match(r"^(?:next|skip)(?: (?:track|song|video))?$|^skip (?:this )?(?:track|song)$", t):
        ok, msg = SC.media("next")
        return Result(msg, ok=ok, icon="skip-forward", card={"type": "info", "title": "Next track", "icon": "skip-forward"} if ok else None)
    if re.match(r"^(?:previous|go back|last)(?: (?:track|song))?$|^previous (?:track|song)$", t):
        ok, msg = SC.media("prev")
        return Result(msg, ok=ok, icon="skip-back", card={"type": "info", "title": "Previous track", "icon": "skip-back"} if ok else None)

    # ---- system
    m = re.match(r"^(?:take|capture|grab|get|make)?\s*(?:a |an |the )?(?:screen\s?shot|screen capture|snapshot)(?: of| for| on)?\s*(.*)$", t)
    if m and (t.startswith(("take", "capture", "grab", "get", "make", "screenshot", "screen shot", "screen capture", "snapshot")) or m.group(1)):
        what = m.group(1).strip().strip(".")
        if re.search(r"\b(?:region|area|selection|part|snip)\b", what):
            try:
                os.startfile("ms-screenclip:") if IS_WIN else None
            except Exception:
                pass
            return Result("Drag to select the area you want to capture.", icon="crop", card={"type": "info", "title": "Select an area", "subtitle": "Snipping overlay is open", "icon": "crop"})
        dn = re.search(r"\b(?:display|screen|monitor)\s*(\w+)\b", what)
        if dn and (_ordinal_display(dn.group(1)) or _ordinal_display(what)):
            ok, msg, path = SC.screenshot("display", _ordinal_display(dn.group(1)) or _ordinal_display(what))
        elif re.search(r"\b(?:second|2nd|other|external|next)\b", what) and re.search(r"\b(?:display|screen|monitor)\b", what):
            ok, msg, path = SC.screenshot("display", 2)
        elif what and not re.search(r"^(?:everything|all|my screen|the screen|screen|full screen|all screens|all displays)$", what):
            w, err = _target_window(what.replace("window", "").strip())
            if err:
                return err
            ok, msg, path = SC.screenshot("window", hwnd=w.hwnd)
        else:
            ok, msg, path = SC.screenshot("all")
        if not ok:
            return Result.error(msg, icon="camera")
        return Result("Screenshot saved. It's in Pictures, Screenshots.", icon="camera",
                      card={"type": "shot", "path": path, "title": "Screenshot saved", "subtitle": os.path.basename(path)})
    if re.match(r"^(?:take |make |start )?(?:a |an )?(?:snip|snipping tool|screen ?clip)$", t):
        os.startfile("ms-screenclip:") if IS_WIN else None
        return Result("Drag to select the area you want to capture.", icon="crop")
    if re.match(r"^(?:what(?:'s| is) on my clipboard|read (?:my )?clipboard|what did i copy|show (?:my )?clipboard)$", t):
        txt = SC.get_clipboard_text()
        if txt is None:
            return Result.error("I can't read the clipboard on this system.", icon="clipboard")
        return Result(("Your clipboard says: " + txt[:300]) if txt else "Your clipboard is empty.", icon="clipboard", kind="info" if not txt else "action")
    if re.search(r"\b(?:my ip(?: address)?|am i (?:online|connected)|internet (?:status|connection)|check (?:my )?(?:internet|connection)|wi-?fi status)\b", t):
        up, ms, ip = SC.network_status()
        msg = (f"You're online. Latency about {ms} milliseconds. Your local IP is {ip}." if up else f"You're offline. Local IP: {ip or 'none'}.")
        return Result(msg, icon="wifi" if up else "wifi-off", ok=up, card={"type": "info", "title": "Online" if up else "Offline", "subtitle": f"{ip}  ·  {ms} ms" if up else ip, "icon": "wifi" if up else "wifi-off"})
    m = re.match(r"^open (?:my |the )?(downloads|documents|pictures|desktop|music|videos|home)(?: folder)?$", t)
    if m:
        p = Path.home() / ("" if m.group(1) == "home" else m.group(1).title())
        try:
            os.startfile(str(p)) if IS_WIN else None
            return Result(f"Opening your {m.group(1)} folder.", icon="folder", card={"type": "info", "title": f"{m.group(1).title()} folder", "subtitle": str(p), "icon": "folder"})
        except Exception as e:
            return Result.error(f"I couldn't open that folder: {e}", icon="folder")
    m = re.match(r"^(?:open|show|launch|bring up) (?:the )?(start menu|search|quick settings|notifications|notification center|action center|clipboard history|emoji(?: picker| panel)?|run(?: dialog)?|widgets|task view|snap layouts|game bar|project(?:ion)?(?: menu)?|display modes?)$", t)
    if m:
        key = {"notification center": "notifications", "action center": "notifications", "emoji picker": "emoji", "emoji panel": "emoji",
               "run dialog": "run", "projection menu": "project", "projection": "project", "project menu": "project", "display mode": "project",
               "display modes": "project"}.get(m.group(1), m.group(1))
        if not IS_WIN or not WC.win_hotkey(key):
            return Result.error(WC.UNSUPPORTED)
        return Result(f"Opened {m.group(1)}." + (" Choose Duplicate, Extend or Second screen only." if key == "project" else ""), icon="layers")
    if re.match(r"^(?:turn off|switch off|sleep) (?:the )?(?:screen|display|monitors?)$", t):
        return Result("Turning the display off. Move the mouse to wake it.", icon="moon") if (IS_WIN and WC.screen_off()) else Result.error(WC.UNSUPPORTED)
    if re.match(r"^lock(?: (?:the |my )?(?:screen|pc|computer|laptop))?$", t):
        ok, msg = SC.lock()
        return Result(msg, ok=ok, icon="lock")
    if re.match(r"^(?:go to sleep|sleep(?: (?:the |my )?(?:pc|computer|laptop))?|put (?:the |my )?(?:pc|computer|laptop) to sleep)$", t):
        ok, msg = SC.sleep_pc()
        return Result(msg, ok=ok, icon="moon")
    if re.search(r"\b(battery|system status|system info|how(?:'s| is) my (?:pc|computer|system)|cpu usage|ram usage|memory usage)\b", t):
        s = SC.stats()
        b = s["battery"]
        extra = f" Battery {b['percent']} percent{' and charging' if b['plugged'] else ''}." if b else ""
        return Result(f"CPU is at {s['cpu']:.0f} percent, memory {s['ram']:.0f} percent, disk {s['disk']:.0f} percent.{extra}",
                      icon="cpu", card={"type": "stats", **{k: v for k, v in s.items()}})
    _R = r"(wi-?fi|bluetooth|blue tooth|(?:mobile )?hotspot|air ?plane mode|aeroplane mode|flight mode|airplane)"
    m = re.match(rf"^(?:turn|switch|put)\s+(on|off)\s+(?:the\s+|my\s+)?{_R}$", t) or re.match(rf"^(?:turn|switch|put)\s+(?:the\s+|my\s+)?{_R}\s+(on|off)$", t)
    if m:
        on, what = (m.group(1), m.group(2)) if m.group(1) in ("on", "off") else (m.group(2), m.group(1))
        from Backend.ai import Tools
        o = Tools.execute("radio", {"action": on, "radio": what.replace("blue tooth", "bluetooth").replace(" ", "")}, ctx)
        return o.result or Result(o.text, ok=o.ok, icon="wifi")
    m = re.match(r"^(?:open|show|go to) (wi-?fi|bluetooth|display|sound|network|battery|apps|windows update|privacy|notifications) settings$", t)
    if m:
        page = {"wifi": "network-wifi", "wi-fi": "network-wifi", "bluetooth": "bluetooth", "display": "display", "sound": "sound",
                "network": "network", "battery": "batterysaver", "apps": "appsfeatures", "windows update": "windowsupdate",
                "privacy": "privacy", "notifications": "notifications"}[m.group(1)]
        ok, msg = SC.open_settings(page)
        return Result(msg, ok=ok, icon="settings")

    # ---- keyboard helpers
    m = re.match(r"^type\s+(.+)$", t)
    if m:
        raw = m.group(1)
        ok, msg = SC.type_text(raw)
        return Result(msg, ok=ok, icon="type")
    m = re.match(r"^press\s+(.+)$", t)
    if m:
        ok, msg = SC.press_key(m.group(1))
        return Result(msg, ok=ok, icon="command")
    m = re.match(r"^scroll\s+(up|down)$", t)
    if m:
        ok, msg = SC.scroll(m.group(1))
        return Result(msg, ok=ok, icon="chevrons-" + m.group(1))
    keys = {"new tab": ("ctrl", "t"), "refresh": ("f5",), "refresh page": ("f5",), "reload": ("f5",), "go back": ("alt", "left"),
            "next tab": ("ctrl", "tab"), "previous tab": ("ctrl", "shift", "tab"), "undo": ("ctrl", "z"), "redo": ("ctrl", "y"),
            "copy": ("ctrl", "c"), "paste": ("ctrl", "v"), "cut": ("ctrl", "x"), "select all": ("ctrl", "a"), "save": ("ctrl", "s"),
            "find": ("ctrl", "f"), "zoom in": ("ctrl", "+"), "zoom out": ("ctrl", "-")}
    if t in keys:
        ok, msg = SC.hotkey(*keys[t])
        return Result(f"Done: {t}.", ok=ok, icon="command")

    # ---- device information
    if re.search(r"\b(?:tell me about|show|what(?:'s| is| are)|check|give me|read)\b.*\b(?:my )?(?:pc|device|computer|laptop|system|machine)\b.*\b(?:specs?|specifications|configuration|config|info|information|details|hardware)\b", t) \
            or re.search(r"\b(?:my )?(?:pc|device|computer|laptop|system) (?:specs?|specifications|configuration|config|info|information|details|hardware)\b", t) \
            or re.match(r"^(?:tell me about|describe|about|show me) (?:my |this )?(?:pc|device|computer|laptop|system|machine)$", t) \
            or re.match(r"^(?:what(?:'s| is) my|which) (?:cpu|processor|gpu|graphics card|ram|memory|operating system|os)\b", t) or t in ("device info", "system specs", "my specs", "pc specs"):
        from Backend.system import DeviceInfo
        info = DeviceInfo.collect()
        S = info["sections"]
        rows = [("Device", S["System"][0][1]), ("OS", S["System"][2][1]), ("CPU", S["Processor"][0][1]),
                ("Memory", S["Memory"][0][1]), ("Graphics", S["Graphics"][0][0]), ("Displays", f"{len(S['Displays'])} connected")]
        return Result(DeviceInfo.summary(info), icon="cpu", card={"type": "device", "rows": rows}, extra={"goto": "device"})
    if re.match(r"^(?:open|show|go to) (?:the )?device(?: info(?:rmation)?)?(?: page)?$", t):
        return Result("Opening the device page.", icon="cpu", extra={"goto": "device"})

    # ---- AI mode / status
    m = re.match(r"^(?:switch to|use|go|turn on|enable|set ai to)\s+(?:the\s+)?(local|offline|cloud|online|auto|automatic)(?: ai| mode| model)?$", t) or \
        re.match(r"^(?:switch to|use|go|turn on|enable)\s+(?:the\s+)?(local|offline|cloud|online) (?:ai|llm|model|mode)$", t)
    if m:
        mode = {"local": "local", "offline": "local", "cloud": "cloud", "online": "cloud", "auto": "auto", "automatic": "auto"}[m.group(1)]
        Config.save({"AIMode": mode})
        txt = {"local": "Local AI mode is on. Everything stays on this computer.",
               "cloud": "Cloud AI mode is on.", "auto": "Automatic AI mode: commands on this PC, conversation in the cloud when you're online."}[mode]
        return Result(txt, icon="cpu", card={"type": "info", "title": "AI mode: " + mode.title(), "subtitle": txt, "icon": "cpu"})
    if re.search(r"\b(?:ai status|which ai|what ai|ai health|is the ai working|are you online)\b", t):
        from Backend.core import Health
        from Backend.ai import LLM
        bits = []
        for n in ("builtin", "groq", "openai", "ollama"):
            if not LLM.PROVIDERS[n].configured():
                continue
            h = Health.get(n)
            st = "cooling down" if Health.cooling(n) else ("working" if h["consecutive"] == 0 else "failing")
            bits.append(f"{LLM.NAMES[n]} {st} ({h['ok']} ok, {h['fail']} failed)")
        return Result("AI status: " + ("; ".join(bits) or "no AI provider is connected yet") + ".", icon="cpu", kind="info")

    # ---- microphone & browsers
    if re.match(r"^(?:turn off|switch off|disable|mute|stop) (?:the |my )?(?:mic|microphone|listening)$|^stop listening$", t):
        ctx.set_mic(False)
        return Result("Microphone is off. Press Ctrl+Shift+Space, click the mic switch, or type 'turn on the microphone' to bring me back.", icon="mic-off", speak=True)
    if re.match(r"^(?:turn on|switch on|enable|unmute) (?:the |my )?(?:mic|microphone)$|^start listening$", t):
        ctx.set_mic(True)
        return Result("Microphone is on. I'm listening for my name.", icon="mic")
    if re.match(r"^(?:which|what|list) (?:browsers|web browsers)(?: do i have| are installed| are available)?$|^list (?:my )?browsers$", t):
        from Backend.integrations import Browsers
        names = [b["name"] + (" (default)" if b.get("default") else "") for b in Browsers.list_browsers()]
        return Result("Browsers: " + (", ".join(names) or "none found") + ".", icon="globe", kind="info")

    # ---- windows & displays
    if re.match(r"^(?:list|show|what)(?: me)?(?: all)?(?: the| my)? (?:open )?(?:windows|apps|applications)(?: are open| do i have open)?$|^what(?:'s| is) open$|^what(?:'s| is) running$|^what apps are open$", t):
        return _windows_list()
    if re.match(r"^(?:list|show|how many|what)(?: me)?(?: all)?(?: the| my| of my)? (?:displays|monitors|screens)(?: do i have| are connected| are there)?$|^how many (?:displays|monitors|screens)", t):
        return _displays_list()
    if re.match(r"^(?:show|go to|minimi[sz]e all(?: windows)?(?: and show)?) (?:the )?desktop$", t):
        return Result("Showing the desktop.", icon="monitor") if (IS_WIN and WC.show_desktop()) else Result.error(WC.UNSUPPORTED)
    if re.match(r"^(?:next|switch)(?: to the previous)?(?: window| app)$|^alt tab$|^switch (?:window|app)s?$", t):
        return Result("Switching window.", icon="repeat") if (IS_WIN and WC.alt_tab()) else Result.error(WC.UNSUPPORTED)
    m = re.match(r"^(?:go to |switch to |move to )?(next|previous|left|right) (?:virtual )?desktop$", t)
    if m:
        d = "right" if m.group(1) in ("next", "right") else "left"
        return Result(f"Switched to the {m.group(1)} desktop.", icon="columns") if (IS_WIN and WC.virtual_desktop(d)) else Result.error(WC.UNSUPPORTED)

    m = re.match(r"^(?:move|send|throw|push|put|drag|bring)\s+(.+?)\s+(?:over\s+)?(?:to|on|onto)\s+(?:the\s+)?(.*?)\s*(?:display|screen|monitor)(?:\s*(\w+))?$", t) \
        or re.match(r"^(?:move|send|put)\s+(.+?)\s+(?:to|on)\s+(?:the\s+)?(?:(next|other|another|second|first|third|main|primary|left|right)\s+)(?:display|screen|monitor)$", t)
    if m:
        name = m.group(1)
        which = " ".join(x for x in m.groups()[1:] if x)
        w, err = _target_window(re.sub(r"\b(window|the)\b", "", name).strip(), launch=True)
        if err:
            return err
        mons = WC.list_monitors()
        if len(mons) < 2:
            return Result.error("I only see one display connected.", icon="monitor")
        idx = _ordinal_display(which)
        if idx is None:
            if re.search(r"next|other|another", which):
                idx = (w.monitor % len(mons)) + 1
            elif "left" in which:
                idx = 1
            elif "right" in which:
                idx = len(mons)
        if idx is None:
            return Result.error("Which display? Say display 1, 2, or next.")
        ok, msg = WC.move_to_monitor(w.hwnd, idx)
        return Result(f"Moved {w.process.replace('.exe', '').title()} to {msg}." if ok else msg, ok=ok, icon="monitor",
                      card=_win_card(w, "Moved", {"display": idx}) if ok else None)

    m = re.match(r"^(?:snap|put|dock|tile|arrange)\s+(.+?)\s+(?:to |on |at )?(?:the )?(top[- ]left|top[- ]right|bottom[- ]left|bottom[- ]right|left|right|top|bottom|center|centre|full(?: screen)?)(?: half| side| corner)?$", t)
    if m:
        w, err = _target_window(m.group(1), launch=True)
        if err:
            return err
        where = m.group(2).replace(" ", "-").replace("centre", "center").replace("full-screen", "full")
        ok, msg = WC.snap(w.hwnd, where)
        return Result(f"Snapped {w.process.replace('.exe', '').title()} to the {msg}." if ok else msg, ok=ok, icon="columns",
                      card=_win_card(w, "Snapped") if ok else None)

    m = re.match(r"^(minimi[sz]e|maximi[sz]e|restore|hide|full ?screen)\s+(?:the\s+)?(.*)$", t)
    if m:
        verb, name = m.group(1), m.group(2)
        if verb.startswith("minimi") and re.fullmatch(r"all(?: windows)?|everything", name):
            return Result("Showing the desktop.", icon="monitor") if (IS_WIN and WC.show_desktop()) else Result.error(WC.UNSUPPORTED)
        w, err = _target_window(name)
        if err:
            return err
        fn, past, icon = {"mi": (WC.minimize, "Minimized", "minimize-2"), "ma": (WC.maximize, "Maximized", "maximize-2"),
                          "re": (WC.restore, "Restored", "refresh-cw"), "hi": (WC.minimize, "Minimized", "minimize-2"),
                          "fu": (WC.maximize, "Maximized", "maximize-2")}[verb[:2]]
        fn(w.hwnd)
        return Result(f"{past} {w.process.replace('.exe', '').title()}.", icon=icon, card=_win_card(w, past))

    m = re.match(r"^(?:switch to|switch over to|go to|jump to|focus(?: on)?|bring up|bring|activate|show me|pull up|take me to)\s+(?:the\s+)?(.+?)(?:\s+window)?$", t)
    if m and not re.search(r"desktop|settings$", m.group(1)):
        w, err = _target_window(m.group(1))
        if w:
            WC.focus(w.hwnd)
            return Result(f"Switched to {w.process.replace('.exe', '').title()} on display {w.monitor}.", icon="external-link", card=_win_card(w, "Switched to"))
        if re.match(r"^(?:switch|go|jump|take)", t) and m.group(1) not in ("it", "this", "that", "sleep", "bed"):
            return Automation.open_app(m.group(1))   # not running yet -> launch it
        return None
    m = re.match(r"^close\s+(?:the\s+)?(.+?)(?:\s+window)?$", t)
    if m and not re.search(r"\b(tab|file|folder)\b", m.group(1)):
        w, err = _target_window(m.group(1))
        if err:
            return err
        why = WC.close_block_reason(w.hwnd)
        if why:                                         # terminals, Jarvis itself and Windows system windows are never closed
            return Result(why, ok=False, icon="shield", kind="blocked")
        WC.close_window(w.hwnd)
        return Result(f"Asked {w.process.replace('.exe', '').title()} to close. It will ask first if you have unsaved work.", icon="x-circle", card=_win_card(w, "Closing"))
    if t in ("close tab", "close this tab"):
        ok, msg = SC.hotkey("ctrl", "w")
        return Result("Tab closed.", ok=ok, icon="x")

    # ---- open / play / search
    m = re.match(r"^(?:open|launch|start|run)\s+(.+)$", t)
    if m:
        return Automation.open_app(m.group(1))
    m = re.match(r"^(?:play)\s+(.+)$", t)
    if m:
        return Automation.play(m.group(1))
    m = re.match(r"^(?:search|google|look up|look for|find)\s+(?:for\s+)?(.+?)(?:\s+(?:on|in) google)?$", t)
    if m and not re.search(r"\b(?:on|in) youtube$", t) and not re.match(r"^find (?:my|the) ", t):
        return Automation.google_search(m.group(1))
    m = re.match(r"^(?:search|find|look up)\s+(.+?)\s+(?:on|in) youtube$|^youtube(?: search)?\s+(.+)$", t)
    if m:
        return Automation.youtube_search(m.group(1) or m.group(2))
    return None


def _verb_re():
    alts = []
    for v in sorted(set(VERBS), key=len, reverse=True):
        alts.append(re.escape(v) + (r"\w*" if v in ("minimi", "maximi") else r"\b"))
    return re.compile(r"^(?:" + "|".join(alts) + ")", re.I)


_VERB_RE = _verb_re()
_SEP = re.compile(r"(\s*(?:,\s*and then|,\s*then|\band then\b|\bthen\b|\band also\b|\balso\b|\bplus\b|;|&|\band\b|,)\s+)", re.I)
_STRONG = re.compile(r"then|also|plus|;", re.I)
_FREE_TEXT = re.compile(r"^(?:remind|make a note|take a note|add a note|add a reminder|set a reminder|note\b|remember|search|google|youtube|play|write|tell|what|who|how|why|"
                        r"calculate|type|send|message|text\b|whatsapp|telegram)", re.I)
_OBJECT_VERBS = {"open", "launch", "start", "run", "close", "quit", "exit", "minimize", "minimise", "maximize", "maximise", "restore", "focus", "hide"}


def _window_exists(name):
    try:
        return bool(Automation.IS_WIN and WC.find_window(Automation._clean_app(name)))
    except Exception:
        return False


def split_commands(raw):
    """Split "open chrome and spotify, then set volume to 30 and brightness to 50" into separate commands.
    A piece starts a new command only if it really is one (starts with a command word, or - after open/close/... - names something real,
    or is "volume/brightness ..." after "set"). Anything else stays with the command before it, so "make a note buy milk and eggs",
    "play simon and garfunkel" and "open tom and jerry" are never cut in half."""
    pieces = _SEP.split(raw)
    if len(pieces) < 3:
        return [raw.strip()]
    parts = [pieces[0].strip()]
    for sep, nxt in zip(pieces[1::2], pieces[2::2]):
        nxt = nxt.strip()
        if not nxt:
            continue
        cur = parts[-1]
        if _FREE_TEXT.match(cur) and not _STRONG.search(sep):
            parts[-1] = cur + sep + nxt                       # the rest belongs to the note / search / song name
            continue
        if _VERB_RE.match(nxt):
            parts.append(nxt)
            continue
        verb = cur.split()[0].lower() if cur.split() else ""
        if verb in _OBJECT_VERBS and (Automation.resolves(nxt) or (verb not in ("open", "launch", "start", "run") and _window_exists(nxt))):
            parts.append(f"{verb} {nxt}")                     # "open chrome and spotify" -> "open spotify"
        elif verb == "set" and re.match(r"(?:the\s+)?(?:volume|brightness)\b", nxt, re.I):
            parts.append("set " + nxt)                        # "set volume to 30 and brightness to 50"
        else:
            parts[-1] = cur + sep + nxt
    return parts


def run_local(text, ctx):
    """Return Result for a local command (possibly compound) or None to defer to the AI."""
    greet = Greeting.reply_to((text or "").strip(" .!?,").lower())      # "hey jarvis", "hello", "good morning"
    if greet:
        return Result(greet, icon=Greeting.icon(), kind="chat")
    raw = Util.strip_wake(text)
    t = raw.lower()
    if not t:
        return None
    parts_raw = split_commands(raw)
    if len(parts_raw) >= 2:
        results, rest = [], []
        for i, pr in enumerate(parts_raw):
            r = _one(pr.lower(), ctx, pr)
            if r is None:
                rest = parts_raw[i:]                          # this part and the ones after it are for the AI - nothing already done is repeated
                break
            results.append(r)
        if not results:
            return None                                       # the first part isn't local: the AI router reads the whole sentence
        merged = Automation.combine(results)
        merged.extra = dict(merged.extra)
        if rest:
            merged.extra["rest"] = rest
        return merged
    return _one(t, ctx, raw)
