# -*- coding: utf-8 -*-
"""The shared picture of the world that EVERY AI call receives.

Before this existed, Jarvis was really three things that could not see each other: the router (decides what you meant),
the chat AI (talks) and the executors (do things).  The chat AI did not know notes or reminders existed, so it either said
"I don't have any reminders" or - worse - invented a list of notes and claimed to have saved things.

Now the router AND the chat AI are both given:
  * CAPABILITIES - what Jarvis really can do (and what it can not),
  * STATE        - the real time, reminders, notes, timers, and the last thing Jarvis did,
  * RULES        - never describe state that is not listed, never claim an action that did not happen.
"""
import datetime as dt
import re

from Backend.productivity import Notes, TimeParse as TP

CAPABILITIES = """What this assistant (Jarvis) can really do - all of it is done by built-in features, not by you:
- New skills: when nothing built in can do a request but a small Python function could (a converter, a specific calculator, a free web API
  lookup), Jarvis can WRITE that skill (make_skill tool / "make a skill that ..."). It is saved for the user to read and approve on the
  Commands page > My skills; approved skills run with the skill tool in a separate, time-limited process. Never claim a skill ran before approval.
- Notes: save, read, edit, add to, and turn into reminders ("make a note ...", "what's on my notes").
- Reminders & alarms: add, list, reschedule, edit, mark done, cancel ("remind me to ... at 5 pm", "reschedule it to 6").
- Timers, volume, brightness, mute, media keys, screenshots, lock/sleep, weather, calculator, jokes.
- Open apps, files and websites (also "open youtube on brave", "open report.pdf in notepad"); close apps; window and multi-display control.
- Play music/video (pauses whatever is already playing), web search, YouTube search, write content, generate images, WhatsApp/Telegram messages.
- JARVIS Link with the paired phone (end-to-end encrypted; direct on the same Wi-Fi, through the user's JARVIS Server otherwise): run anything on
  the phone (calls, SMS, WhatsApp, alarms, flashlight, phone apps), send files and photos both ways, shared clipboard, ring / find the phone,
  the phone's live location and a shared live-location map, "Walls with Ear" (listen through the other device's microphone).
- Barndoor protocol ("activate Barndoor protocol"): a full-screen lock on every display, opened only with its PIN (Options button > Unlock) or
  from the phone. The phone can start or end it and is told about wrong PINs.
- The phone can see this PC's open windows and minimise, maximise, snap or close them (closing asks the app, so unsaved work is offered for saving).
- Wi-Fi, Bluetooth, hotspot and airplane mode switches (after the Security PIN), Dynamic Island, crash reports to the user's JARVIS Server.
- It can NOT delete anything (files, notes, reminders, history) - that is switched off on purpose."""

RULES = """Rules for answering:
- The STATE section is the truth. If the user asks about their notes, reminders or timers, answer ONLY from it. If it says none, say there are none. Never invent items.
- You can not DO anything from inside a chat reply - not open, launch, play, close, mute, set, send, add, save or move anything. Never say "Opening X", "Launching X", "Playing X" or "I've opened/set/added ...": the commands are run by other parts of the assistant, and if you say it, the user believes it happened when it did not. If the user announces something they are about to do (a game, an app, a song), ask or tell them to say the command, e.g. "open GTA V".
- You can not change notes or reminders from inside a chat reply. Never say you added, saved, set, moved or rescheduled something. If the user wants that, tell them the short phrase to say, e.g. "remind me to call mom at 5 pm" or "make a note buy milk".
- Notes and reminders DO exist in this assistant. Never say you don't know about them."""


def _rem_line(r, now):
    return f"{r['text']} ({TP.nice(dt.datetime.fromisoformat(r['when']), now)}, id={r['id']})"


def state_block(scheduler=None, dialog=None, now=None) -> str:
    now = now or dt.datetime.now()
    lines = [f"Now: {now.strftime('%A %d %B %Y, %I:%M %p').replace(' 0', ' ')}."]
    try:
        if scheduler is not None:
            up = scheduler.upcoming()[:6]
            lines.append("Upcoming reminders: " + ("; ".join(f"{i + 1}) {_rem_line(r, now)}" for i, r in enumerate(up)) if up else "none") + ".")
            done = scheduler.recent_done(3)
            if done:
                lines.append("Recently finished reminders: " + "; ".join(r["text"] for r in done) + ".")
            tm = scheduler.active_timers()
            if tm:
                import time
                lines.append("Running timers: " + "; ".join(f"{t['label']} ({max(0, int(t['ends'] - time.time())) // 60} min left)" for t in tm[:3]) + ".")
        notes = Notes.latest(5)
        total = len(Notes.all_notes())
        lines.append(f"Notes ({total} total), newest first: " + ("; ".join(f"{i + 1}) {n['text'][:90]} (id={n['id']})" for i, n in enumerate(notes)) if notes else "none") + ".")
        try:
            from Backend.integrations import NowPlaying
            tr = NowPlaying.get_track(max_age=6.0)
            if tr.has_track:
                lines.append(f"Now playing: {tr.describe()}")
        except Exception:
            pass
    except Exception:
        pass
    if dialog is not None:
        if dialog.last_action:
            lines.append(f"Last thing Jarvis did: {dialog.last_action}.")
        waiting = dialog.waiting()
        if waiting:
            lines.append(f"Jarvis just asked the user a question ({waiting}) and is waiting for the answer.")
    return "\n".join(lines)


def block(scheduler=None, dialog=None) -> str:
    return f"{CAPABILITIES}\n\nSTATE (live, real data):\n{state_block(scheduler, dialog)}\n\n{RULES}"


# ------------------------------------------------------------------- honesty check on chat answers
_CLAIM = re.compile(
    r"\b(?:i(?:'ve| have| had|'ll| will)?\s+(?:just\s+|now\s+|already\s+)?(?:added|created|set|scheduled|rescheduled|updated|saved|noted|moved|changed|edited|marked|cancell?ed|booked)\b[^.\n]{0,80}\b(?:reminders?|notes?|alarms?|timers?|schedule)\b"
    r"|(?:reminders?|notes?|alarms?)\b[^.\n]{0,40}\b(?:has been|have been|is now|was|were)\s+(?:added|set|created|saved|updated|rescheduled|moved|scheduled))", re.I)

# "Opening GTA V. Enjoy."  /  "Sure, launching Spotify."  /  "I've opened Chrome for you."  - a chat answer saying it did something to the computer
_DONE = re.compile(
    r"\bi(?:'ve| have|'m| am|'ll| will)\s+(?:just\s+|now\s+|already\s+|currently\s+)?(?:opened|opening|launched|launching|started|starting|closed|closing|muted|muting|unmuted|locked|locking|"
    r"played|playing|turned|turning|switched|switching|sent|sending|ran|running|taken|taking|minimi[sz]ed|minimi[sz]ing|maximi[sz]ed|maximi[sz]ing|searched|searching)\b", re.I)
_DOING = re.compile(
    r"^\W*(?:(?:sure|okay|ok|alright|certainly|of course|got it|right away|absolutely|done|yes|yep)[,!.\s]+)*"
    r"(?:opening|launching|starting|closing|playing|muting|unmuting|locking|turning|switching|setting|sending|running|taking|minimi[sz]ing|maximi[sz]ing|searching|"
    r"opened|launched|closed|muted|unmuted|locked|switched|started)\b", re.I)
_TALK = re.compile(r"\b(?:is|are|was|were|can|could|helps?|requires?|means?|makes?|would|should|may|might|usually|often)\b", re.I)


_VERBS = (r"set|changed|raised|lowered|increased|decreased|turned|muted|unmuted|opened|closed|started|stopped|paused|resumed|played|skipped|moved|snapped|"
          r"saved|sent|created|scheduled|added|updated|locked|minimi[sz]ed|maximi[sz]ed|adjusted|switched|launched|cancelled|canceled|removed|written|generated")
# "The volume has been set to 40%." / "Volume is now at 40." / "I've set a timer." / "All set." - claims that need a tool to be true
_PASSIVE = re.compile(rf"\b(?:has|have|had|is|are|was|were)\s+(?:now\s+|been\s+|just\s+|successfully\s+|already\s+)*(?:{_VERBS})\b|"
                      rf"\bI(?:'ve|\s+have|\s+just|'ll\s+have)?\s+(?:now\s+|just\s+)?(?:{_VERBS})\b|\ball set\b|\bnow (?:at|set to) \d+|"
                      rf"\b(?:volume|brightness|timer|reminder|alarm|note)\s+(?:is\s+)?(?:{_VERBS})\b", re.I)


def claims_action(answer: str) -> bool:
    """True when a chat answer says it changed a note / reminder OR did something on the computer (opened, launched, played, muted ...).
    The chat AI can do none of that, so such a claim is false."""
    a = (answer or "").strip()
    if _CLAIM.search(a) or _DONE.search(a) or _PASSIVE.search(a):
        return True
    return len(a) <= 100 and bool(_DOING.match(a)) and not _TALK.search(a)     # short "Opening GTA V. Enjoy." - but not "Playing the piano is relaxing."


HONEST_FALLBACK = ("I haven't actually done that - I can't change anything from a chat answer, and nothing was opened or changed. "
                   "Tell me as a command: 'open GTA V', 'play faded', 'remind me to call mom at 5 pm', 'make a note ...'.")
