# -*- coding: utf-8 -*-
"""Understands the times and dates people actually say.

    parse("remind me about the meeting at 5 o'clock", now) -> Parsed(when=17:00 today, rest="remind me about the meeting", ...)

Rules that matter (they come straight from how Jarvis is used):
  * "in 10 minutes", "in an hour and a half", "half an hour later" are relative to NOW.
  * "5:00 pm", "5 pm", "5 o'clock", "five thirty", "half past five", "quarter to six", "noon", "midnight", "17:30".
  * If AM/PM is NOT said ("at 5", "5 o'clock") and no day is named, the nearest time that is still ahead is used:
        it is 4:00 PM  -> "5 o'clock"  = 5:00 PM today          it is 2:30 PM -> "at 5" = 5:00 PM today
        it is 6:00 PM  -> "5 o'clock"  = tomorrow (5 PM), and the caller is told the time was assumed.
  * If a day is named ("tomorrow at 7", "on friday at 6") a missing AM/PM follows common sense (7-11 = morning, 12 and 1-6 = afternoon).
  * If the user explicitly says "today" and that time has passed, `past_today` is set so the caller can ASK instead of guessing.
  * Dates: "tomorrow", "day after tomorrow", weekdays ("friday", "next monday"), "14 october", "14th of october", "october 14", "14/10".

Nothing here touches the disk, the clock (except when `now` is not given) or the UI, so it is easy to test.
"""
import datetime as dt
import re
from dataclasses import dataclass, field
from typing import List, Optional

_NUMW = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
         "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17,
         "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}
_HOURW = "|".join(sorted([k for k, v in _NUMW.items() if 1 <= v <= 12], key=len, reverse=True))
NUM = rf"(?:\d{{1,2}}|{_HOURW})"
MINW = r"(?:\d{2}|fifteen|thirty|forty[\s-]?five|oh[\s-]?\w+|ten|twenty|fifty)"
_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
MONTH = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_WD_ABBR = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
_AMPM = r"(a\.?\s?m\.?|p\.?\s?m\.?)"


def _num(s: str) -> int:
    s = s.strip().lower()
    return int(s) if s.isdigit() else _NUMW.get(s, 0)


def _minutes(s: Optional[str]) -> int:
    if not s:
        return 0
    s = s.strip().lower().replace("-", " ")
    if s.isdigit():
        return int(s)
    if s.startswith("oh"):
        return _num(s.split()[-1]) if len(s.split()) > 1 else 0
    s = s.replace("forty five", "45")
    return int(s) if s.isdigit() else _NUMW.get(s, 0)


@dataclass
class Parsed:
    when: Optional[dt.datetime] = None
    rest: str = ""
    has_time: bool = False          # a clock time (or a relative duration) was found
    has_date: bool = False          # a day / date was named
    relative: bool = False          # "in 10 minutes"
    date_only: bool = False         # a day but no time: the caller must ask for the time
    past_today: bool = False        # user said "today" but that time has already passed
    assumed: List[str] = field(default_factory=list)   # things we guessed, in plain words ("5 PM", "tomorrow")
    hour12: Optional[int] = None    # the spoken hour when AM/PM was missing (for "make it AM")

    @property
    def ok(self):
        return self.when is not None


# ------------------------------------------------------------------------ duration
def parse_duration(text: str) -> Optional[int]:
    """'5 minutes', '1 hour 30 minutes', 'half an hour', 'an hour and a half', '90 seconds' -> seconds or None."""
    t = (text or "").lower()
    if re.search(r"\bhalf an? hour\b", t):
        return 1800
    if re.search(r"\b(?:an?|one) hour and a half\b|\b1\.5 hours?\b", t):
        return 5400
    if re.search(r"\b(?:a|one) couple of hours\b|\bcouple of hours\b", t):
        return 7200
    units = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600}
    words = r"a|an|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|forty five|fifty|sixty"
    total, found = 0.0, False
    for m in re.finditer(rf"(\d+(?:\.\d+)?|{words})\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?|s|m|h)\b", t):
        n = m.group(1)
        n = float(n) if n.replace(".", "").isdigit() else {"a": 1, "an": 1, "forty five": 45, "sixty": 60}.get(n, _NUMW.get(n, 0))
        u = m.group(2).rstrip("s") if len(m.group(2)) > 1 else m.group(2)
        total += n * units.get(u, units.get(u[:3], 60))
        found = True
    return int(total) if found and total > 0 else None


_DUR_CORE = (r"(?:(?:\d+(?:\.\d+)?|a|an|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|fifty|half|couple)\s*"
             r"(?:and\s*)?(?:a\s+half\s*)?(?:of\s+)?(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)(?:\s*(?:and\s*)?(?:a\s+half)?)?\s*)+")

DURATION = rf"(?:half an? hour|an? hour and a half|(?:a )?couple of hours|{_DUR_CORE})"     # for callers that need to FIND a duration


# ------------------------------------------------------------------------ helpers
def _cut(text: str, span) -> str:
    return text[:span[0]] + " " + text[span[1]:]


_PREP = r"(?:for|of|at|on|by|in|around)"


def _tidy(rest: str) -> str:
    r = re.sub(r"\s+", " ", rest).strip()
    r = re.sub(rf"\b{_PREP}\s+(?={_PREP}\b|to\b|that\b|about\b)", "", r, flags=re.I)      # "reminder of on x" / "for to call"
    for _ in range(3):
        r = re.sub(r"^(?:and|then|at|on|by|for|of|in|to|that|about|around|,|\.)\s+", "", r, flags=re.I)
        r = re.sub(r"\s+(?:and|then|at|on|by|for|of|in|around|,|\.)$", "", r, flags=re.I)
    r = r.strip(" ,.;:-")
    return "" if re.fullmatch(r"(?:and|then|at|on|by|for|of|in|to|that|about|around)", r, re.I) else r


def _guess_meridiem(h12: int) -> int:
    """No AM/PM and a day was named: 7-11 -> morning, 12 and 1-6 -> afternoon/evening. Returns the 24h hour."""
    if h12 == 12:
        return 12
    return h12 if 7 <= h12 <= 11 else h12 + 12


def _find_date(t: str, now: dt.datetime):
    """Return (date or None, span or None, explicit_word) - the word is 'today' / 'tomorrow' / ... for the caller."""
    m = re.search(r"\bday after (?:tomorrow|tmrw)\b|\bovermorrow\b", t)
    if m:
        return (now + dt.timedelta(days=2)).date(), m.span(), "day after tomorrow"
    m = re.search(r"\b(?:tomorrow|tomorow|tmrw|tmr)\b", t)
    if m:
        return (now + dt.timedelta(days=1)).date(), m.span(), "tomorrow"
    m = re.search(r"\bto ?day\b|\bthis (?:morning|afternoon|evening)\b|\btonight\b|\bto ?night\b", t)
    if m:
        return now.date(), m.span() if m.group(0) in ("today", "to day") else None, "today"
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?(?:\s+of)?\s+{MONTH}\b(?:\s+(\d{{4}}))?", t)
    if m:
        d, mon = int(m.group(1)), _MONTHS.index(m.group(2)[:3]) + 1
        y = int(m.group(3)) if m.group(3) else now.year
        try:
            day = dt.date(y, mon, d)
            if day < now.date() and not m.group(3):
                day = dt.date(y + 1, mon, d)
            return day, m.span(), "date"
        except ValueError:
            pass
    m = re.search(rf"\b{MONTH}\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?", t)
    if m:
        d, mon = int(m.group(2)), _MONTHS.index(m.group(1)[:3]) + 1
        y = int(m.group(3)) if m.group(3) else now.year
        try:
            day = dt.date(y, mon, d)
            if day < now.date() and not m.group(3):
                day = dt.date(y + 1, mon, d)
            return day, m.span(), "date"
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})[/-](\d{1,2})(?:[/-](\d{2,4}))?\b", t)
    if m and not re.search(r"\d:\d", m.group(0)):
        d, mon = int(m.group(1)), int(m.group(2))
        y = int(m.group(3)) if m.group(3) else now.year
        y = y + 2000 if y < 100 else y
        try:
            day = dt.date(y, mon, d)
            if day < now.date() and not m.group(3):
                day = dt.date(y + 1, mon, d)
            return day, m.span(), "date"
        except ValueError:
            pass
    wd = "|".join(_WEEKDAYS + list(_WD_ABBR))
    m = re.search(rf"\b(?:(next|this(?:\s+coming)?|coming|on)\s+)?({wd})\b", t)
    if m:
        target = _WEEKDAYS.index(m.group(2)) if m.group(2) in _WEEKDAYS else _WD_ABBR[m.group(2)]
        delta = (target - now.weekday()) % 7
        if m.group(1) == "next" and delta == 0:
            delta = 7
        elif m.group(1) == "next" and delta < 7 and target > now.weekday():
            pass                                   # "next friday" said on a Wednesday: this coming Friday reads naturally
        return (now + dt.timedelta(days=delta)).date(), m.span(), "weekday" if delta else "today-weekday"
    return None, None, ""


def _find_clock(t: str):
    """Locate a clock time. Returns (hour, minute, meridiem|None, span, kind) or None.  meridiem in ('am','pm')."""
    # 1) explicit am/pm:  5pm  5:30 p.m.  5.30 pm  five pm
    m = re.search(rf"\b(?:at\s+|by\s+|around\s+|@\s*)?({NUM})(?:[:.](\d{{2}}))?\s*{_AMPM}(?![a-z])", t)
    if m:
        return _num(m.group(1)), int(m.group(2) or 0), "am" if m.group(3)[0] == "a" else "pm", m.span(), "ampm"
    # 2) noon / midnight
    m = re.search(r"\b(?:at\s+)?(noon|midday|mid-?night)\b", t)
    if m:
        return (12, 0, "pm", m.span(), "named") if m.group(1) in ("noon", "midday") else (12, 0, "am", m.span(), "named")
    # 3) half past / quarter past / quarter to
    m = re.search(rf"\b(?:at\s+)?(half|quarter)\s+(past|to)\s+({NUM})\b", t)
    if m:
        h = _num(m.group(3))
        mins = 30 if m.group(1) == "half" else 15
        if m.group(2) == "to":
            h, mins = (h - 1) or 12, 60 - mins
        return h, mins, None, m.span(), "words"
    # 4) o'clock  (also the garbled "5 a o'clock")
    m = re.search(rf"\b(?:at\s+)?({NUM})(?::(\d{{2}}))?\s*(?:a\s+)?o['’]?\s?clock\b", t)
    if m:
        return _num(m.group(1)), int(m.group(2) or 0), None, m.span(), "oclock"
    # 5) "at 5:30" / "at 5 30" / "at five thirty" / "at 5"
    m = re.search(rf"\b(?:at|by|around)\s+({NUM})\s*[: .]\s*({MINW})\b(?:\s*{_AMPM}(?![a-z]))?", t)
    if m:
        mer = ("am" if m.group(3)[0] == "a" else "pm") if m.group(3) else None
        return _num(m.group(1)), _minutes(m.group(2)), mer, m.span(), "at"
    m = re.search(rf"\b(?:at|by|around)\s+({NUM})\b(?!\s*(?:%|percent|minutes?|mins?|hours?|hrs?|seconds?|secs?|days?|times|people|items?|kg|km|rs|rupees|dollars))", t)
    if m:
        return _num(m.group(1)), 0, None, m.span(), "at"
    # 6) bare 5:30 / 17:30
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", t)
    if m:
        return int(m.group(1)), int(m.group(2)), None, m.span(), "colon"
    return None


_PART_OF_DAY = re.compile(r"\b(?:in the |this |at )?(morning|afternoon|evening|night)\b")


# ------------------------------------------------------------------------ main entry
def parse(text: str, now: Optional[dt.datetime] = None) -> Parsed:
    """Find a date/time in `text`. The matched words are removed from the returned `rest`."""
    now = (now or dt.datetime.now()).replace(second=0, microsecond=0)
    raw = text or ""
    t = raw.lower()
    out = Parsed(rest=_tidy(raw))

    # ---- relative: "in 10 minutes", "after half an hour", "10 minutes later"
    special = r"half an? hour|an? hour and a half|a couple of hours|couple of hours"
    m = (re.search(rf"\b(?:in|after|within)\s+({special}|{_DUR_CORE})", t)
         or re.search(rf"\b({special}|{_DUR_CORE})\s+(?:later|from now)\b", t))
    if m:
        secs = parse_duration(m.group(1))
        if secs:
            out.when = now + dt.timedelta(seconds=secs)
            out.has_time = out.relative = True
            out.rest = _tidy(raw[:m.start()] + " " + raw[m.end():])
            return out

    day, dspan, dword = _find_date(t, now)
    clock = _find_clock(t)
    pod = _PART_OF_DAY.search(t)

    if clock is None:
        if day is not None and dword == "today" and dspan:
            out.rest = _tidy(_cut(raw, dspan))
        if day is not None and dword in ("tomorrow", "day after tomorrow", "date", "weekday"):
            out.has_date, out.date_only = True, True
            out.when = dt.datetime.combine(day, dt.time(9, 0))
            spans = [dspan] if dspan else []
            rest = raw
            for sp in sorted(spans, reverse=True):
                rest = _cut(rest, sp)
            out.rest = _tidy(rest)
        return out

    h, mi, mer, cspan, kind = clock
    if h > 23 or mi > 59:
        return out
    spans = [cspan]
    if dspan:
        spans.append(dspan)

    is24 = kind == "colon" and (h >= 13 or h == 0 or raw[cspan[0]:cspan[1]].lstrip().startswith("0"))
    tonight = re.search(r"\bto ?night\b", t)
    if mer is None and not is24 and h <= 12 and (pod or tonight):
        word = pod.group(1) if pod else "night"
        if word == "morning":
            mer = "am"
        elif word in ("afternoon", "evening"):
            mer = "pm"
        else:                                            # night: 12 and 1-5 are after midnight, 6-11 are evening
            mer = "am" if (h == 12 or h <= 5) else "pm"
    if pod:
        spans.append(pod.span())
    if tonight:
        spans.append(tonight.span())

    out.has_time = True
    out.has_date = day is not None and dword != "today"
    explicit_today = dword == "today" and bool(re.search(r"\btoday\b|\btonight\b|\bthis (?:morning|afternoon|evening)\b", t))

    # ---- build the 24h hour
    if is24:
        mer, h24, ambiguous = "24", h, False                 # 17:30 / 00:15 / 07:30 are unambiguous
    elif mer in ("am", "pm"):
        h24, ambiguous = (h % 12) + (12 if mer == "pm" else 0), False
    else:
        h24, ambiguous = None, True
        if h > 12:                                           # "at 15" etc
            h24, ambiguous = h, False

    def at(d, hh):
        return dt.datetime.combine(d, dt.time(hh, mi))

    if not ambiguous:
        d0 = day or now.date()
        when = at(d0, h24)
        if when <= now:
            if day is not None and dword in ("tomorrow", "day after tomorrow", "date", "weekday"):
                if dword == "weekday" and (now.date() == d0):
                    when += dt.timedelta(days=7)
            elif explicit_today:
                out.past_today = True
            elif day is None or dword == "today-weekday":
                when += dt.timedelta(days=1 if day is None else 7)
                out.assumed.append("tomorrow" if day is None else "next week")
    else:
        out.hour12 = h
        if day is not None and dword in ("tomorrow", "day after tomorrow", "date", "weekday", "today-weekday"):
            d0 = day
            hh = _guess_meridiem(h) if h <= 12 else h
            when = at(d0, hh)
            if when <= now and dword in ("weekday", "today-weekday"):
                when += dt.timedelta(days=7)
            out.assumed.append(dt.time(hh, mi).strftime("%I:%M %p").lstrip("0"))
        else:
            d0 = day or now.date()                          # no day, or "today"
            base = h % 12
            cands = [at(d0, base), at(d0, base + 12)]
            ahead = [c for c in cands if c > now + dt.timedelta(seconds=20)]
            if ahead:
                when = min(ahead)
                if len(cands) == 2 and when == cands[1] and cands[0] <= now:
                    out.assumed.append(when.strftime("%I:%M %p").lstrip("0"))
            elif explicit_today:
                when = at(d0, _guess_meridiem(h))
                out.past_today = True
            else:
                hh = _guess_meridiem(h)
                when = at(d0 + dt.timedelta(days=1), hh)
                out.assumed += [when.strftime("%I:%M %p").lstrip("0"), "tomorrow"]

    out.when = when
    rest = raw
    for sp in sorted(spans, reverse=True):
        rest = _cut(rest, sp)
    out.rest = _tidy(rest)
    return out


def parse_when(text, now=None):
    """Backwards compatible helper: (datetime or None, text_without_time)."""
    p = parse(text, now)
    if p.ok and p.has_time:
        return p.when, p.rest
    return None, text


def nice(when: dt.datetime, now: Optional[dt.datetime] = None) -> str:
    """'5:00 PM today' / '9:30 AM tomorrow' / '6:00 PM on Friday 16 October'."""
    now = now or dt.datetime.now()
    t = when.strftime("%I:%M %p").lstrip("0")
    d = (when.date() - now.date()).days
    if d == 0:
        return f"{t} today"
    if d == 1:
        return f"{t} tomorrow"
    if 1 < d < 7:
        return f"{t} on {when.strftime('%A')}"
    return f"{t} on {when.strftime('%A %d %B')}".replace(" 0", " ")
