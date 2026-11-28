# -*- coding: utf-8 -*-
"""Notes & reminders: ONE place that understands everything you can say about them.

    add / list / reschedule / edit / complete / cancel a reminder     add / list / edit / append to a note
    "make a note ... at 5 pm" (the note ALSO becomes a reminder)       "make that note a reminder"
    "reschedule it", "push it by 10 minutes", "make it 5 am"           "reschedule the note", "reschedule again"

It works offline and deterministically - the AI is never asked to guess what is in your notes or reminders,
and nothing here claims to have done something that was not really written to disk.

`handle(raw, ctx)` returns a Result, or None when the text is not about notes / reminders.
`ctx` is the Engine (needs `.scheduler` and `.dialog`).
"""
import datetime as dt
import re
from typing import Optional

from Backend.productivity import Notes, TimeParse as TP
from Backend.core.Config import log
from Backend.core.Result import Result

YES = re.compile(r"^(?:yes|yeah|yep|yup|ya|haan|han|sure|ok|okay|please|do it|go ahead|correct|right|that's right|tomorrow|fine|alright)\b", re.I)
NO = re.compile(r"^(?:no|nope|nah|na|nahi|don't|do not|not)\b", re.I)
_NOISE = set("""reschedule rescheduled re-schedule postpone snooze delay push back move shift change update edit make set the my that this it again
reminder reminders alarm note notes to by for about regarding of called named first last next latest newest recent previous second third
one please minutes minute mins min hours hour hrs seconds later more another extra from now at on in and with a an is was as into turn convert mark save
done complete completed finished cancel skip dismiss drop tick check off""".split())
_LIST_NOISE = set("what whats what's which show list tell read check see open give do does did i have has any how many me you are there on all of when is my the latest last recent".split())
_ORD = {"first": 0, "1st": 0, "earliest": 0, "soonest": 0, "next": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "fourth": 3, "4th": 3,
        "one": 0, "two": 1, "three": 2, "four": 3, "1": 0, "2": 1, "3": 2, "4": 3}
_LAST = re.compile(r"\b(?:last|latest|newest|most recent|recent|previous|just)\b", re.I)


# ----------------------------------------------------------------------------------------------- tiny helpers
def related(text: str) -> bool:
    """Does this text talk about notes / reminders? (used as a safety net so such requests never reach the chat AI blindly)"""
    return bool(re.search(r"\b(?:remind(?:er|ers|me)?|notes?|alarm|re-?schedul\w*|postpone|snooze)\b", text or "", re.I))


def _ask(ctx, text, handler, label, icon="help-circle") -> Result:
    ctx.dialog.ask(handler, label=label)
    return Result(text, icon=icon, kind="chat", extra={"expect_reply": True})


def _subject(s: str) -> str:
    s = (s or "").strip()
    for _ in range(3):
        s = re.sub(r"^(?:me to|me|to|that|about|for|of|on|regarding|and)\s+", "", s, flags=re.I)
    s = re.sub(r"\b(?:a |the |my )?reminders?\b", "", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip(" ,.;:-")
    return "" if s.lower() in ("", "it", "something", "me", "that", "this", "alarm", "a", "an", "the") else s


def _phrase(text: str) -> str:
    """'call mom' -> 'to call mom'; 'the meeting' -> 'about the meeting'."""
    t = text.strip()
    return ("about " + re.sub(r"^about\s+", "", t, flags=re.I)) if re.match(r"^(?:the|a|an|my|our|your|about)\b", t, re.I) else "to " + t


def _short(item, kind) -> str:
    if kind == "note":
        t = item.get("text", "")
        return t if len(t) <= 60 else t[:58] + "…"
    when = dt.datetime.fromisoformat(item["when"])
    return f"{item['text']} ({TP.nice(when)})"


def _query(t: str) -> str:
    """The words that NAME an item ('the reminder about milk' -> 'milk'), without verbs, ordinals and time words."""
    p = TP.parse(t)
    base = p.rest if (p.has_time or p.date_only) else t
    return " ".join(w for w in re.findall(r"[a-z0-9']+", base.lower()) if w not in _NOISE and not w.isdigit())


def _ordinal(t: str):
    """-> 'last' | int index | None."""
    if _LAST.search(t):
        return "last"
    m = re.search(r"\b(first|1st|earliest|soonest|next|second|2nd|third|3rd|fourth|4th)\b", t)
    return _ORD[m.group(1)] if m else None


def _words(s):
    return {w for w in re.findall(r"[a-z0-9]+", (s or "").lower()) if w not in _NOISE and len(w) > 1}


def _match(pool, query):
    q = _words(query)
    if not q:
        return []
    scored = [(len(q & _words(x.get("text"))) / len(q), x) for x in pool]
    scored = sorted([s for s in scored if s[0] > 0], key=lambda s: s[0], reverse=True)
    if not scored:
        return []
    top = scored[0][0]
    return [x for sc, x in scored if sc == top]


def _pool(ctx, kind):
    if kind == "note":
        return Notes.all_notes()
    return [r for r in ctx.scheduler.all_reminders() if not r.get("done")]


def _select(ctx, kind, t, pronoun):
    """Work out WHICH note / reminder is meant. Returns (item or None, candidates, missing)
    `missing` is the name the user gave when nothing matches it - we then say so instead of guessing another item."""
    pool = _pool(ctx, kind)
    last_id = ctx.dialog.last.get(kind) if ctx.dialog.fresh() else None
    # an explicit ordinal ("the first one", "the last reminder")
    o = _ordinal(t)
    if o == "last":
        if kind == "reminder":
            allr = ctx.scheduler.all_reminders()
            return (max(allr, key=lambda r: r.get("created", "")) if allr else None), [], ""
        return (pool[-1] if pool else None), [], ""
    if isinstance(o, int) and pool:
        return (pool[o] if o < len(pool) else None), [], ""
    # named by its words
    q = _query(t)
    if q:
        hit = _match(pool, q) or (_match(ctx.scheduler.all_reminders(), q) if kind == "reminder" else [])
        if len(hit) == 1:
            return hit[0], [], ""
        if hit:
            return None, hit[:4], ""
        return None, [], q
    # "it / that / again": whatever we were just talking about
    if last_id:
        item = Notes.get(last_id) if kind == "note" else ctx.scheduler.get_reminder(last_id)
        if item:
            return item, [], ""
    if len(pool) == 1:
        return pool[0], [], ""
    return None, pool[:4], ""


def _kind_of(t, ctx, default="reminder"):
    if re.search(r"\bnotes?\b", t) and not re.search(r"\b(?:reminders?|alarm)\b", t):
        return "note"
    if re.search(r"\b(?:reminders?|alarm)\b", t):
        return "reminder"
    return ctx.dialog.last.get("kind", default) if ctx.dialog.fresh() else default


def _choose(ctx, kind, cands, cont) -> Result:
    lines = "; ".join(f"{i + 1}, {_short(c, kind)}" for i, c in enumerate(cands[:4]))

    def handler(raw, c, tries=0):
        t = raw.strip(" .!?,").lower()
        pick = None
        m = re.search(r"\b(first|1st|one|1|second|2nd|two|2|third|3rd|three|3|fourth|4th|four|4)\b", t)
        if m and _ORD[m.group(1)] < len(cands):
            pick = cands[_ORD[m.group(1)]]
        else:
            hit = _match(cands, t)
            pick = hit[0] if len(hit) == 1 else None
        if pick:
            return cont(pick)
        if tries < 1:
            c.dialog.ask(lambda r2, c2: handler(r2, c2, 1), label=f"which {kind}")
            return Result("Sorry, which one? Say the number, like 'the first one'.", icon="help-circle", kind="chat", extra={"expect_reply": True})
        return Result("I'm not sure which one you mean, so I've left everything as it is.", icon="help-circle", kind="chat")
    return _ask(ctx, f"Which {kind} do you mean? {lines}.", handler, f"which {kind}")


def _no_items(kind, missing="") -> Result:
    if missing:
        return Result(f"I couldn't find a {kind} about {missing}. Nothing was changed.", icon="help-circle", kind="chat")
    return Result(f"You don't have any {'upcoming reminders' if kind == 'reminder' else 'notes'} to change.", icon="bell" if kind == "reminder" else "file-text", kind="chat")


def _items_card(title, icon, rows):
    return {"type": "items", "title": title, "icon": icon, "items": [{"text": a, "sub": b} for a, b in rows]}


# ------------------------------------------------------------------------------------- time resolution + asking
def _when_from(text, now, old=None, verb=""):
    """-> (state, when, parsed)  state: ok | past | date | none"""
    p = TP.parse(text, now)
    shift = re.search(rf"\b(?:by|for|another|extra|more)\s+({TP.DURATION})|^\s*({TP.DURATION})\s*$", text.strip(), re.I)
    if shift and old is not None and not p.relative:            # "by 10 minutes" / "for 15 minutes" / "10 minutes" (not "in 10 minutes")
        secs = TP.parse_duration(shift.group(1) or shift.group(2))
        if secs:
            base = max(old, now)
            p.when, p.has_time, p.relative = base + dt.timedelta(seconds=secs), True, True
            return "ok", p.when, p
    if p.past_today:
        return "past", p.when + dt.timedelta(days=1), p
    if p.date_only:
        return "date", p.when, p
    if p.ok and p.has_time:
        w = p.when
        if old is not None and not p.has_date and not p.relative and old.date() > now.date():
            w = dt.datetime.combine(old.date(), w.time())          # "make it 5 am" keeps the reminder's own day
            if w <= now:
                w = p.when
        return "ok", w, p
    return "none", None, p


def _with_time(ctx, text, on_ok, ask_text, label, old=None, verb="", tries=0, date=None):
    """Resolve a time from `text`; ask (and wait for the answer) when it is missing, already past today, or only a date."""
    now = dt.datetime.now()
    st, when, p = _when_from(text, now, old, verb)
    if date is not None and st == "ok":
        when = dt.datetime.combine(date, when.time())
    if st == "ok":
        return on_ok(when, p)
    if st == "past":
        said = TP.nice(when - dt.timedelta(days=1), now - dt.timedelta(days=1)).replace(" today", "")

        def confirm(raw, c):
            if YES.match(raw.strip()):
                return on_ok(when, p)
            if NO.match(raw.strip()):
                return _ask(c, "Okay. What time should I use instead?", lambda r2, c2: _with_time(c2, r2, on_ok, ask_text, label, old, verb), label)
            return _with_time(c, raw, on_ok, ask_text, label, old, verb)
        return _ask(ctx, f"{said} has already passed today. Should I set it for tomorrow instead?", confirm, "confirm tomorrow")
    if st == "date":
        day = when.strftime("%A") if (when.date() - now.date()).days < 7 else when.strftime("%d %B").lstrip("0")
        return _ask(ctx, f"What time on {day}?", lambda r2, c2: _with_time(c2, r2, on_ok, ask_text, label, old, verb, date=when.date()), label)

    def again(raw, c):
        s2, w2, p2 = _when_from(raw, dt.datetime.now(), old, verb)
        if s2 == "none" and tries >= 1:
            return Result("I still couldn't catch a time, so I've left it. Try again with something like 'remind me to call mom at 5 pm'.", icon="help-circle", kind="chat")
        return _with_time(c, raw, on_ok, "Sorry, what time? For example 5 pm, or in 20 minutes.", label, old, verb, tries + 1, date)
    return _ask(ctx, ask_text, again, label)


# ----------------------------------------------------------------------------------------------- reminders: create
def _create(ctx, when, text, note_id=None, assumed=()) -> Result:
    now = dt.datetime.now()
    key = when.isoformat(timespec="minutes")
    dup = next((r for r in ctx.scheduler.upcoming() if r["when"] == key and r["text"].strip().lower() == text.strip().lower()), None)
    nice = TP.nice(when, now)
    if dup:
        ctx.dialog.remember("reminder", dup["id"])
        return Result(f"You already have that reminder, {nice}.", icon="bell", kind="chat")
    item = ctx.scheduler.add_reminder(when, text, note_id)
    ctx.dialog.remember("reminder", item["id"], f"Set a reminder {_phrase(text)} for {nice}")
    msg = f"Okay, I've set an alarm for {nice}." if text in ("Alarm", "Wake up") else f"Okay, I'll remind you {_phrase(text)} at {nice}."
    if "tomorrow" in assumed:
        msg += " That time had already passed today, so it's for tomorrow."
    elif assumed:
        msg += f" I took that as {assumed[0].split()[-1]}. Say 'make it {'AM' if assumed[0].endswith('PM') else 'PM'}' to change it."
    return Result(msg, icon="bell", card={"type": "info", "title": "Reminder set", "subtitle": f"{text}  ·  {nice}", "icon": "bell"}, kind="action")


# ------------------------------------------------------------------------------------------------ handlers
_ADD_REM = re.compile(r"^(?:(?:remind me|remind us)\b(?P<a>.*)|(?:set|add|create|make|schedule|new|put|save)\s+(?:(?:an?|new|another|one|my)\s+)?(?P<pre>[^,]*?)\breminder\b(?P<post>.*)|reminder\b[:,]?(?P<b>.*))$", re.I | re.S)
_ALARM = re.compile(r"^(?:(?:set|create|make)\s+(?:an?\s+)?alarm\b|wake me(?: up)?\b)(?P<rest>.*)$", re.I)


def _h_add_reminder(raw, t, ctx) -> Optional[Result]:
    alarm = _ALARM.match(raw)
    if alarm:
        body, fallback = alarm.group("rest"), ("Wake up" if t.startswith("wake") else "Alarm")
    else:
        m = _ADD_REM.match(raw)
        if not m:
            return None
        body = " ".join(x for x in (m.group("a"), m.group("pre"), m.group("post"), m.group("b")) if x)
        fallback = ""
    p = TP.parse(body)
    if fallback and p.hour12 is not None and not re.search(r"\b(?:a\.?m|p\.?m|morning|afternoon|evening|night|noon)\b", body, re.I):
        body = body.rstrip() + " am"                            # "wake me up at 7" means 7 in the morning
        p = TP.parse(body)
    subject = _subject(p.rest) or fallback

    def make(subj):
        return lambda when, pp: _create(ctx, when, subj, assumed=pp.assumed)

    if not subject:
        def ask_subject(c, known_body, tries):
            def got_subject(ans, c2):
                sp = TP.parse(ans)
                has_when = sp.has_time or sp.date_only
                subj = _subject(sp.rest if has_when else ans)
                src = ans if has_when else known_body
                if not subj:
                    if tries >= 1:
                        return Result("I still don't know what to remind you about, so I've left it. Try 'remind me to call mom at 5 pm'.", icon="help-circle", kind="chat")
                    return ask_subject(c2, src, tries + 1)          # keep the time they already gave
                return _with_time(c2, src, make(subj), f"When should I remind you {_phrase(subj)}?", "reminder time")
            return _ask(c, "What should I remind you about?" if tries == 0 else "Sorry, what should I remind you about?", got_subject, "reminder subject")
        return ask_subject(ctx, body, 0)
    return _with_time(ctx, body, make(subject), f"When should I remind you {_phrase(subject)}? For example at 5 pm, or in 20 minutes.", "reminder time")


def _h_list_reminders(raw, t, ctx) -> Optional[Result]:
    if not re.search(r"\breminders?\b", t):
        return None
    if not re.match(r"^(?:what|whats|what's|which|show|list|tell|read|check|any|do i have|have i|how many|see|give|when|is (?:there|their|they're|it)|are (?:there|their)|my|the|upcoming|today|next|open)\b", t):
        return None
    now = dt.datetime.now()
    done = re.search(r"\b(?:done|completed|finished|past|missed|earlier|old|fired|went off)\b", t)
    items = ctx.scheduler.recent_done(6) if done else ctx.scheduler.upcoming()
    day = None
    if re.search(r"\btoday\b|\btonight\b", t):
        day = now.date()
    elif re.search(r"\btomorrow\b", t):
        day = (now + dt.timedelta(days=1)).date()
    if day and not done:
        items = [r for r in items if dt.datetime.fromisoformat(r["when"]).date() == day]
    label = "today" if day == now.date() else "tomorrow" if day else ""
    kind = "completed" if done else "upcoming"
    pt = TP.parse(t, now)                                      # "is there any reminder at 3:30 pm today?" -> answer yes / no for THAT time
    if pt.ok and pt.has_time and not pt.relative and not done:
        hit = [r for r in items if dt.datetime.fromisoformat(r["when"]).strftime("%H:%M") == pt.when.strftime("%H:%M")]
        at = pt.when.strftime("%I:%M %p").lstrip("0")
        if hit:
            rows = [(r["text"], TP.nice(dt.datetime.fromisoformat(r["when"]), now)) for r in hit[:4]]
            return Result(f"Yes - {'; '.join(a for a, _ in rows)}, at {at}{(' ' + label) if label else ''}.", icon="bell", kind="chat",
                          card=_items_card("Reminder", "bell", rows))
        return Result(f"No, you have no reminder at {at}{(' ' + label) if label else ''}.", icon="bell", kind="chat")
    if not items:
        return Result(f"You have no {kind} reminders{(' for ' + label) if label else ''}." + ("" if done else " Say 'remind me to ... at ...' to add one."),
                      icon="bell", kind="chat")
    rows = [(r["text"], TP.nice(dt.datetime.fromisoformat(r["when"]), now)) for r in items[:6]]
    if len(items) == 1:
        ctx.dialog.remember("reminder", items[0]["id"])
    spoken = "; ".join(f"{a}, {b}" for a, b in rows[:4])
    n = len(items)
    head = f"You have {n} {kind} reminder{'s' if n != 1 else ''}{(' for ' + label) if label else ''}."
    return Result(f"{head[:-1]}: {spoken}." + (" And more." if n > 4 else ""), icon="bell", kind="chat",
                  card=_items_card("Reminders" + (f" · {label}" if label else ""), "bell", rows), extra={"display_text": head})


def _apply_resched(ctx, kind, item, when, p=None) -> Result:
    now = dt.datetime.now()
    if kind == "note":
        rid = item.get("reminder_id")
        rem = ctx.scheduler.get_reminder(rid) if rid else None
        if rem:
            old = dt.datetime.fromisoformat(rem["when"])
            ctx.scheduler.reschedule(rem["id"], when)
            ctx.dialog.remember("reminder", rem["id"]); ctx.dialog.remember("note", item["id"])
            return _resched_result(rem["text"], old, when, now, p)
        rem = ctx.scheduler.add_reminder(when, item["text"], item["id"])
        Notes.link_reminder(item["id"], rem["id"])
        ctx.dialog.remember("reminder", rem["id"]); ctx.dialog.remember("note", item["id"], f"Made a reminder for a note at {TP.nice(when, now)}")
        return Result(f"That note had no reminder yet, so I made one for {TP.nice(when, now)}.", icon="bell",
                      card={"type": "info", "title": "Reminder set", "subtitle": f"{item['text'][:70]}  ·  {TP.nice(when, now)}", "icon": "bell"}, kind="action")
    old = dt.datetime.fromisoformat(item["when"])
    ctx.scheduler.reschedule(item["id"], when)
    ctx.dialog.remember("reminder", item["id"])
    return _resched_result(item["text"], old, when, now, p)


def _resched_result(text, old, new, now, p) -> Result:
    msg = f"Done. I moved '{text}' from {TP.nice(old, now)} to {TP.nice(new, now)}."
    if p is not None and p.assumed and "tomorrow" not in p.assumed:
        msg += f" I took that as {p.assumed[0].split()[-1]}."
    return Result(msg, icon="bell", card={"type": "info", "title": "Rescheduled", "subtitle": f"{text}  ·  {TP.nice(new, now)}", "icon": "bell"}, kind="action")


_RESCHED_VERBS = ("reschedule", "re-schedule", "postpone", "snooze", "delay")
_MOVE_VERBS = ("push", "move", "shift")
_CHANGE_VERBS = ("change", "update", "edit", "make", "set")


def _h_reschedule(raw, t, ctx) -> Optional[Result]:
    t = re.sub(r"\bthe re-?scheduled(?: one| reminder| note)?\b|\bthe reschedule\b", "it", t)
    m = re.match(r"^(?:please\s+)?(reschedule|re-schedule|postpone|snooze|delay|push(?: back)?|move|shift|change|update|edit|make|set)\b(.*)$", t)
    if not m:
        return None
    verb, rest = m.group(1).split()[0], m.group(2)
    noun = re.search(r"\b(reminder|alarm|note)s?\b", rest)
    pron = re.search(r"\b(?:it|that|this|again|one)\b", rest)
    has_last = ctx.dialog.fresh()
    now = dt.datetime.now()
    timed = TP.parse(rest, now)
    shifty = re.search(rf"\b(?:by|for)\s+{TP.DURATION}", rest, re.I)
    has_payload = timed.has_time or timed.date_only or bool(shifty)
    definite = re.search(r"\b(?:the|that|this|last|next|first|latest|same|second|third|my)\s+(?:\w+\s+)?(?:reminder|alarm|note)\b", rest)
    indefinite = re.search(r"\b(?:an?|new|another)\s+(?:\w+\s+)?(?:reminder|alarm|note)\b", rest)
    if re.search(r"\b(?:app|apps|application|download|downloads|window|windows|clock app)\b", rest):
        return None                                           # "snooze the alarm clock app" is not about a reminder
    if verb in _RESCHED_VERBS:
        if not (noun or pron or not rest.strip() or has_payload):
            return None
    elif verb in _MOVE_VERBS:
        if not (noun or (pron and has_last and has_payload)):
            return None
    elif verb in ("change", "update", "edit", "make"):
        if not ((noun and (has_payload or verb != "make") and (definite or verb != "make")) or (pron and has_last and has_payload)):
            return None
    else:   # "set": only the pronoun form ("set it to 6 pm") - "set a reminder ..." is a new reminder
        if not (pron and has_last and has_payload):
            return None
    if indefinite and not definite:
        return None                                         # "make a note ..." / "set a reminder ..." create something new
    kind = _kind_of(rest, ctx)
    item, cands, gone = _select(ctx, kind, rest, bool(pron))

    if kind == "note" and not has_payload and verb in ("change", "update", "edit") and (item or cands):
        def reword(it):
            def got(ans, c):
                Notes.edit(it["id"], ans.strip())
                c.dialog.remember("note", it["id"], "Edited a note")
                return Result(f"Updated the note: {ans.strip()}", icon="file-text", kind="action", card={"type": "info", "title": "Note updated", "subtitle": ans.strip(), "icon": "file-text"})
            return _ask(ctx, "What should the note say instead?", got, "note new text", "file-text")
        return reword(item) if item else _choose(ctx, "note", cands, reword)

    def go(it):
        old = None
        if kind == "note":
            rem = ctx.scheduler.get_reminder(it.get("reminder_id")) if it.get("reminder_id") else None
            old = dt.datetime.fromisoformat(rem["when"]) if rem else None
        else:
            old = dt.datetime.fromisoformat(it["when"])
        pay = rest
        default_snooze = verb == "snooze" and not has_payload
        if default_snooze:
            pay = "10 minutes"
        return _with_time(ctx, pay, lambda w, pp: _apply_resched(ctx, kind, it, w, pp),
                          f"What time should I move {'that ' + kind if kind == 'note' else 'it'} to?", f"{kind} new time", old=old, verb=verb)

    if item:
        return go(item)
    if cands:
        return _choose(ctx, kind, cands, go)
    return _no_items(kind, gone)


def _h_complete(raw, t, ctx) -> Optional[Result]:
    if re.search(r"\b(?:an?|new|another)\s+(?:\w+\s+)?(?:reminder|alarm)\b", t):
        return None
    cancel = re.match(r"^(?:please\s+)?(?:cancel|skip|dismiss|drop)\b", t)
    done = (re.match(r"^(?:please\s+)?(?:mark|set)\b", t) and re.search(r"\b(?:as\s+)?(?:done|complete|completed|finished)\b", t)) \
        or re.match(r"^(?:please\s+)?(?:complete|finish|tick off|check off|done with)\b", t) \
        or re.match(r"^(?:i(?:'ve| have)?\s+)?(?:done|finished|completed)\b.*\breminders?\b", t)
    if not (cancel or done):
        return None
    if re.search(r"\btimers?\b", t):
        return None
    noun = re.search(r"\b(?:reminders?|alarm)\b", t)
    pron = re.search(r"\b(?:it|that|this)\b", t)
    if not (noun or (pron and ctx.dialog.fresh() and ctx.dialog.last.get("kind") == "reminder")):
        return None
    item, cands, gone = _select(ctx, "reminder", t, bool(pron))

    def go(it):
        if cancel:
            ctx.scheduler.cancel(it["id"])
            ctx.dialog.remember("reminder", it["id"])
            return Result(f"Cancelled the reminder '{it['text']}'. It stays in your reminders file in case you want it back.", icon="x-circle",
                          card={"type": "info", "title": "Reminder cancelled", "subtitle": it["text"], "icon": "x-circle"}, kind="action")
        ctx.scheduler.mark_done(it["id"])
        ctx.dialog.remember("reminder", it["id"])
        return Result(f"Marked '{it['text']}' as done.", icon="check-circle", card={"type": "info", "title": "Reminder done", "subtitle": it["text"], "icon": "check-circle"}, kind="action")

    if item:
        return go(item)
    if cands:
        return _choose(ctx, "reminder", cands, go)
    return _no_items("reminder", gone)


def _h_edit_text(raw, t, ctx) -> Optional[Result]:
    m = re.match(r"^(?:please\s+)?(?:edit|change|update|rename|modify|correct|rewrite|fix)\s+(?:the\s+|my\s+|that\s+|this\s+)?(?:(?:last|latest|first|next|previous|recent|second|third)\s+)?(reminder|note)\b(?P<rest>.*)$", raw, re.I | re.S)
    if not m:
        return None
    kind, rest = m.group(1).lower(), m.group("rest")
    mk = re.search(r"\b(?:to say|to read|saying|says|to be|as)\b[\s:]*(?P<new>.+)$|:\s*(?P<new2>.+)$|\bto\s+(?P<new3>.+)$", rest, re.I | re.S)
    if not mk:
        return None
    explicit = bool(re.search(r"\b(?:to say|to read|saying|says)\b|:", rest, re.I))
    new = (mk.group("new") or mk.group("new2") or mk.group("new3") or "").strip()
    if not new:
        return None
    if not explicit:
        np = TP.parse(new)
        if kind == "reminder" and (np.has_time or np.date_only):
            return None                                 # "change the reminder to 5 pm" is a reschedule
        if kind == "note" and re.search(r"\b(?:remind|reschedule)\b", rest, re.I):
            return None
    which = m.group(0)[:len(m.group(0)) - len(rest)] + rest[:mk.start()]
    item, cands, gone = _select(ctx, kind, which.lower(), False)

    def go(it):
        if kind == "note":
            Notes.edit(it["id"], new)
            ctx.dialog.remember("note", it["id"], "Edited a note")
            return Result(f"Updated the note: {new}", icon="file-text", card={"type": "info", "title": "Note updated", "subtitle": new, "icon": "file-text"}, kind="action")
        ctx.scheduler.set_text(it["id"], new)
        ctx.dialog.remember("reminder", it["id"], "Edited a reminder")
        return Result(f"Updated the reminder. It now says: {new}", icon="bell", card={"type": "info", "title": "Reminder updated", "subtitle": new, "icon": "bell"}, kind="action")

    if item:
        return go(item)
    if cands:
        return _choose(ctx, kind, cands, go)
    return _no_items(kind, gone)


# ------------------------------------------------------------------------------------------------ notes
_ADD_NOTE = [
    re.compile(r"^(?:take|make|add|create|write|save|jot|start|new)\s+(?:a\s+|an\s+|one\s+|new\s+)?(?:quick\s+)?note\b\s*(?:that|to|:|about|saying|says|-|,|for)?\s*(?P<body>.*)$", re.I | re.S),
    re.compile(r"^note\s+(?:down\s+)?(?:that\s+)?(?P<body>.+)$", re.I | re.S),
    re.compile(r"^(?:write|jot|put|note)\s+down\s+(?:that\s+)?(?P<body>.+)$", re.I | re.S),
    re.compile(r"^remember\s+(?:that\s+)?(?P<body>.+)$", re.I | re.S),
    re.compile(r"^notes?\s*:\s*(?P<body>.+)$", re.I | re.S),
]


def _save_note(ctx, body) -> Result:
    """Save a note. If it names a date + time, it ALSO becomes a reminder."""
    body = body.strip()
    now = dt.datetime.now()
    p = TP.parse(body, now)
    note = Notes.add(body)
    ctx.dialog.remember("note", note["id"], f"Saved a note: {body[:80]}")
    extra, card_sub = "", body
    if p.ok and p.has_time and not p.date_only:
        if p.past_today:
            extra = f" The time in it has already passed today, so I didn't set a reminder."
        else:
            subj = _subject(p.rest) or body
            key = p.when.isoformat(timespec="minutes")
            rem = next((r for r in ctx.scheduler.upcoming() if r["when"] == key and r["text"].strip().lower() == subj.strip().lower()), None) \
                or ctx.scheduler.add_reminder(p.when, subj, note["id"])
            Notes.link_reminder(note["id"], rem["id"])
            ctx.dialog.remember("reminder", rem["id"]); ctx.dialog.remember("note", note["id"], f"Saved a note and set a reminder for {TP.nice(p.when, now)}")
            extra = f" I also set a reminder for {TP.nice(p.when, now)}."
            if "tomorrow" in p.assumed:
                extra += " That time had already passed today."
            elif p.assumed:
                extra += f" I took it as {p.assumed[0].split()[-1]}."
            card_sub = f"{body}  ·  reminder {TP.nice(p.when, now)}"
    return Result(f"Noted: {body}.{extra}", icon="file-text", card={"type": "info", "title": "Note saved" + (" + reminder" if "reminder for" in extra else ""), "subtitle": card_sub, "icon": "file-text"}, kind="action")


def _h_add_note(raw, t, ctx) -> Optional[Result]:
    body = None
    for rx in _ADD_NOTE:
        m = rx.match(raw)
        if m:
            body = (m.group("body") or "").strip()
            break
    if body is None:
        return None
    if body.lower() in ("", "it", "this"):
        return _ask(ctx, "Sure. What should the note say?", lambda ans, c: _save_note(c, ans), "note text", "file-text")
    return _save_note(ctx, body)


def _h_append_note(raw, t, ctx) -> Optional[Result]:
    m = re.match(r"^(?:add|append|put)\s+(?P<extra>.+?)\s+(?:to|in|into|onto)\s+(?:the\s+|my\s+)?(?:(?:last|latest|previous|recent)\s+)?note(?:\s+(?:about|for)\s+(?P<q>.+))?$", raw, re.I | re.S)
    if not m:
        return None
    extra = m.group("extra").strip()
    item, cands, gone = _select(ctx, "note", ("last note " if not m.group("q") else "note ") + (m.group("q") or "").lower(), False)
    if not item and not cands:
        return _no_items("note", gone)

    def go(it):
        Notes.append(it["id"], extra)
        ctx.dialog.remember("note", it["id"], "Added to a note")
        return Result(f"Added that to your note: {Notes.get(it['id'])['text']}", icon="file-text", kind="action",
                      card={"type": "info", "title": "Note updated", "subtitle": Notes.get(it["id"])["text"], "icon": "file-text"})
    return go(item) if item else _choose(ctx, "note", cands, go)


def _h_note_to_reminder(raw, t, ctx) -> Optional[Result]:
    m = re.match(r"^(?:make|mark|set|turn|convert|save)\s+(?:the\s+|my\s+|this\s+|that\s+)?(?:(?:last|latest|previous|recent|first)\s+)?note\s*(?:about\s+(?P<q>.+?)\s+)?(?:as\s+|into\s+|to\s+be\s+|in to\s+)?(?:a\s+)?reminder(?P<rest>.*)$", t)
    if not m:
        return None
    item, cands, gone = _select(ctx, "note", t.replace("reminder", ""), True)
    rest = m.group("rest") or ""

    def go(it):
        src = rest if TP.parse(rest).has_time or TP.parse(rest).date_only else it["text"]
        return _with_time(ctx, src, lambda w, pp: _apply_resched(ctx, "note", it, w, pp), "When should I remind you about that note?", "note reminder time")
    if item:
        return go(item)
    return _choose(ctx, "note", cands, go) if cands else _no_items("note", gone)


def _h_list_notes(raw, t, ctx) -> Optional[Result]:
    if not re.search(r"\bnotes?\b", t):
        return None
    if not re.match(r"^(?:what|whats|what's|which|show|list|tell|read|check|see|open|give|do i have|have i|any|my|the|latest|last|recent|how many|did i)\b", t):
        return None
    # "what is a note in music?" is a general question; the user's own notes are named with my/the/any/latest... (or "show notes")
    if not (re.search(r"\b(?:my|the|any|all|latest|last|recent|saved|current|these|those|which|what)\s+(?:\w+\s+)?notes?\b", t) or re.search(r"\bnotes? do i have\b", t) or re.match(r"^(?:show|list|read|open|check|see)\s+(?:me\s+)?(?:all\s+)?notes?$", t)):
        return None
    notes = Notes.all_notes()
    if not notes:
        return Result("You don't have any notes yet. Say 'make a note' followed by what to write, and I'll save it.", icon="file-text", kind="chat")
    q = " ".join(w for w in _query(re.sub(r"\bnotes?\b", "", t)).split() if w not in _LIST_NOISE)
    shown = Notes.find(q) if q else []
    only_last = re.search(r"\b(?:last|latest|recent|previous)\s+note\b", t) and not re.search(r"\bnotes\b", t)
    if q and not shown:
        return Result(f"I couldn't find a note about {q}. You have {len(notes)} note{'s' if len(notes) != 1 else ''} in total.", icon="file-text", kind="chat")
    shown = shown or Notes.latest(1 if only_last else 5)
    rows = []
    for n in shown[:6]:
        sub = dt.datetime.fromisoformat(n["created"]).strftime("%d %b, %I:%M %p").lstrip("0") if n.get("created") else ""
        if n.get("reminder_id"):
            r = ctx.scheduler.get_reminder(n["reminder_id"])
            if r:
                sub += f"  ·  reminder {TP.nice(dt.datetime.fromisoformat(r['when']))}"
        rows.append((n["text"], sub))
    if len(shown) == 1:
        ctx.dialog.remember("note", shown[0]["id"])
    total = len(notes)
    if only_last:
        return Result(f"Your last note: {rows[0][0]}", icon="file-text", card=_items_card("Notes", "file-text", rows), kind="chat",
                      extra={"display_text": "Your last note:"})
    spoken = " ... ".join(f"{i + 1}, {a}" for i, (a, _) in enumerate(rows[:4]))
    if q:
        text = f"Here {'is' if len(shown) == 1 else 'are'} what I found about {q}: {spoken}."
    else:
        text = f"You have {total} note{'s' if total != 1 else ''}. {'The latest' if total > 1 else 'It says'}: {spoken}."
    shown_head = text.split(":")[0] + ":" if ":" in text else text
    return Result(text, icon="file-text", card=_items_card("Notes", "file-text", rows), kind="chat", extra={"display_text": shown_head})


# ----------------------------------------------------------------------------------------------------- API
_ORDER = (_h_append_note, _h_note_to_reminder, _h_edit_text, _h_reschedule, _h_complete, _h_add_reminder, _h_add_note, _h_list_reminders, _h_list_notes)


def handle(raw: str, ctx) -> Optional[Result]:
    """Understand a notes / reminders request. None = not about them (let the next layer decide)."""
    raw = (raw or "").strip()
    if not raw or not related(raw) and not re.search(r"\b(?:remember|jot|write down|wake me|snooze|postpone)\b|^(?:reschedule|re-schedule|push|move|shift|make it|change it|set it)\b", raw, re.I):
        return None
    t = raw.lower().strip(" .!?,")
    for h in _ORDER:
        try:
            r = h(raw, t, ctx)
        except Exception:
            log.exception("organizer handler %s failed on %r", h.__name__, raw)
            return Result.error("Sorry, I hit a problem with that. Nothing was changed.")
        if r is not None:
            return r
    return None
