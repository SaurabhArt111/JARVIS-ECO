# -*- coding: utf-8 -*-
"""The assistant engine: one place where text/voice requests become actions.

Pipeline:  safety guard -> pending question -> the brain (Backend/ai/Brain.py): the Quick model on this PC understands the request (fixing
speech-recognition slips) and the tools act; conversation goes to the best AI available (cloud when online, local otherwise); long work goes to
the full agent. If no AI can be reached at all, the offline phrase parser (Backend.ai.Skills) still runs simple commands.
Voice: Jarvis can be interrupted while speaking (barge-in, see Backend/voice/Audio.py) and keeps listening for a moment after it answers, so a
conversation flows without repeating the wake word.
Every turn is written to the shared memory (Backend.ai.Chatbot); the UI only talks to this object through Qt signals.
Long-term memory (Backend.brain) answers and stores facts, runs learned commands and expands "my brother" to a name before the brain thinks;
JARVIS Link (Backend.link) hands requests that belong on the phone ("call Mom", "... on my phone") to it and runs the phone's requests here.
"""
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from PyQt5.QtCore import QObject, pyqtSignal

from Backend.ai import Agent, Brain, Chatbot, LLM, Skills
from Backend import brain as Mem          # long-term memory: the Obsidian-style vault (docs/BRAIN.md)
from Backend import link as Link          # JARVIS Link: the paired phone (docs/LINK_PROTOCOL.md)
from Backend.voice import Audio, Ducking, TextToSpeech
from Backend.system import Automation, Organizer
from Backend.core import Followups, Config, Context, Greeting, Health, Safety, Util
from Backend.integrations import ImageGeneration, NowPlaying
from Backend.core.Dialog import Dialog
from Backend.core.Config import log
from Backend.core.Result import Result
from Backend.productivity.Scheduler import Scheduler
from Backend.voice.Wake import extract_command

IDLE, LISTENING, THINKING, SPEAKING, ERROR = "idle", "listening", "thinking", "speaking", "error"


class Engine(QObject):
    stateChanged = pyqtSignal(str)              # assistant activity: idle | listening | thinking | speaking | error
    micStateChanged = pyqtSignal(str, str)      # microphone: off | standby | listening | error  (+ detail)
    levelChanged = pyqtSignal(float)
    userSaid = pyqtSignal(str, str)             # text, source (voice|text|wake)
    assistantSaid = pyqtSignal(object)          # Result
    notify = pyqtSignal(str, str, str)          # level(info|success|warn|error), title, message
    event = pyqtSignal(dict)                    # timer_done / reminder
    wakeStatus = pyqtSignal(str)
    activity = pyqtSignal(str, str, bool)       # icon, text, ok
    thinkingText = pyqtSignal(str)
    aiHealth = pyqtSignal(dict)                 # Health snapshot
    gotoPage = pyqtSignal(str)
    hotkeyTriggered = pyqtSignal()
    nowPlaying = pyqtSignal(object)             # Backend.integrations.NowPlaying.Track whenever the song / state changes
    mutedChanged = pyqtSignal(bool)             # Jarvis's voice muted / allowed (shared by the title bar, the island and the tray)
    imageEvent = pyqtSignal(dict)               # image_start | image_stage | image_partial | image_done | image_error

    def __init__(self):
        super().__init__()
        self.state = IDLE
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="jarvis")
        self.scheduler = Scheduler(self._on_sched)
        self.dialog = Dialog()                      # pending questions + "what we were just talking about"
        self.speak_replies = Config.flag("SpeakReplies", False)
        self.muted = Config.flag("VoiceMuted", False)
        self._active = 0
        self._last_submit = ("", 0.0)
        self._active_lock = threading.Lock()
        self._last_note = {}
        g = self._guard
        self.hub = Audio.AudioHub(on_state=g(self._on_mic_state), on_level=g(lambda v: self.levelChanged.emit(v)),
                                  on_command=g(self._on_heard), on_nospeech=g(self._on_nospeech),
                                  on_error=g(lambda m: self._note("mic", "error", "Microphone", m, 20)),
                                  on_wake_status=g(lambda s: self.wakeStatus.emit(s)), on_barge=g(self._on_barge))
        self._interrupted_at = 0.0
        try:
            from Backend.addons import Features
            Features.hooks["audio"] = self.hub.reload            # a downloaded speech / wake engine is picked up without a restart
        except Exception:
            pass
        LLM.listeners.append(self._on_llm_event)
        Health.on_change(lambda name, snap: self.aiHealth.emit(Health.snapshot()))
        TextToSpeech.warmup()
        self._pool.submit(Ducking.recover)                   # if the last run died while music was ducked, give every app its volume back
        ImageGeneration.listeners.append(self._on_image_event)
        self.track = NowPlaying.Track()
        self._watcher = NowPlaying.Watcher(self._on_track)
        self._watcher.start()

    # ------------------------------------------------------------ plumbing
    @staticmethod
    def _guard(fn):
        """Audio threads may call back while the app is closing; a deleted Qt object must never raise there."""
        def inner(*a, **k):
            try:
                return fn(*a, **k)
            except RuntimeError:
                return None
        return inner

    def start_audio(self):
        from Backend.core import Crash
        if Crash.safe_mode() >= 2:
            log.warning("safe mode %d: the microphone listener stays off this run (hotkey / typing still work)", Crash.safe_mode())
        else:
            self.hub.start()

    def _note(self, key, level, title, msg, every=60):
        """Rate-limited notification (never spam the user with the same problem)."""
        now = time.time()
        if now - self._last_note.get(key, 0) >= every:
            self._last_note[key] = now
            self.notify.emit(level, title, msg)

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.stateChanged.emit(state)

    def is_busy(self):
        return self.state in (THINKING, SPEAKING)

    def reload_config(self):
        self.speak_replies = Config.flag("SpeakReplies", False)
        self.hub.reload()

    def ai_ready(self):
        return LLM.configured()

    def set_muted(self, muted: bool):
        """Mute / allow Jarvis's voice everywhere (replies, reminders, greetings). Remembered between runs."""
        muted = bool(muted)
        changed = muted != self.muted
        self.muted = muted
        if muted:
            TextToSpeech.stop()
        Config.save({"VoiceMuted": "On" if muted else "Off"})
        if changed:
            self.mutedChanged.emit(muted)

    def island_voice(self) -> bool:
        """Does Jarvis speak the answers to messages typed in the island chat?"""
        return (not self.muted) and Config.flag("IslandSpeak", False)

    def set_island_voice(self, on: bool):
        """The speaker button in the island chat: allow speaking (also un-mutes) or stay silent."""
        Config.save({"IslandSpeak": "On" if on else "Off"})
        if on:
            self.set_muted(False)
        else:
            TextToSpeech.stop()
        self.mutedChanged.emit(self.muted)

    def announce(self, text: str, ok: bool = True, speak: bool = True, icon: str = "message-circle"):
        """Report something that finished AFTER the reply (a sent message, a failed automation): shown on the island and in the chat, and spoken
        when asked to. Safe to call from any thread."""
        result = Result(text, ok=ok, icon=icon if ok else "alert-triangle", kind="action" if ok else "error")
        result.speak = speak
        self.activity.emit(result.icon, text[:90], ok)
        self._deliver(result, "voice" if speak else "text")

    def _on_track(self, tr):
        self.track = tr
        self.nowPlaying.emit(tr)

    def _on_image_event(self, ev):
        self.imageEvent.emit(ev)
        if ev["type"] == "image_done":
            self.activity.emit("image", f"Image ready: {ev.get('prompt', '')[:60]}", True)
        elif ev["type"] == "image_error":
            self.activity.emit("image", ev.get("error", "Image failed")[:90], False)

    def set_mic(self, on: bool):
        self.hub.set_enabled(on)

    def _on_sched(self, ev):
        self.event.emit(ev)
        is_timer = ev["type"] == "timer_done"
        self.activity.emit("clock" if is_timer else "bell", f"{ev['label']} finished" if is_timer else f"Reminder: {ev['text']}", True)
        if Config.flag("SpeakReminders", True) and not self.muted:
            text = (f"Your {ev['label'].lower()} is finished." if is_timer else f"Reminder: {ev['text']}.")
            self._pool.submit(self._speak_event, text)

    def _speak_event(self, text, what="reminder", channel="reminders"):
        """Say a reminder / timer / greeting out loud. Waits for any answer that is already being spoken (never cuts it off)."""
        try:
            end = time.time() + 40
            while TextToSpeech.is_speaking() and time.time() < end:
                time.sleep(0.25)
            with self._active_lock:
                self._active += 1
            self.hub.pause(True)                    # don't let the microphone hear Jarvis's own voice
            try:
                if self.state == IDLE:
                    self._set(SPEAKING)
                spoke = TextToSpeech.speak(text, channel=channel)
                if not spoke:
                    self._note("tts", "warn", "Voice output", f"I couldn't speak that {what}. Check your speakers and internet, or test the voice in Settings > Voice.", 300)
            finally:
                if self.state == SPEAKING:
                    self._set(IDLE)
                with self._active_lock:
                    self._active -= 1
                threading.Timer(0.5, self._resume).start()
        except Exception:
            log.exception("speaking an event failed")

    # ------------------------------------------------------------ greeting
    def greet(self, speak: bool = True, wait_for_network: bool = False):
        """Hello by the clock ('Good morning, sir.' / 'You're up late...'), plus what is coming up today. Offline, instant."""
        text = Greeting.startup_message(self.scheduler)
        Chatbot.remember("assistant", text)                        # so the chat log (and the AI) know what Jarvis just said
        self.assistantSaid.emit(Result(text, icon=Greeting.icon(), kind="chat", speak=False, extra={"greeting": True}))
        self.activity.emit(Greeting.icon(), text[:90], True)
        if speak and self.muted:
            log.info("greeting not spoken: Jarvis' voice is muted (title bar / tray)")
        if speak and not self.muted:
            def go():
                if wait_for_network:                                # at login the network comes up a little after us: the natural voice needs it
                    end = time.time() + 20
                    while time.time() < end and not LLM.online(force=True):
                        time.sleep(2)
                self._speak_event(text, "greeting", "replies")
            self._pool.submit(go)

    # ----------------------------------------------------------------- mic
    def _on_barge(self):
        """The user started talking over Jarvis: stop at once and listen (Backend/voice/Audio.py decides it was really them)."""
        self._interrupted_at = time.time()
        TextToSpeech.stop()

    def _on_mic_state(self, state, detail):
        self.micStateChanged.emit(state, detail)
        if state == Audio.LISTENING:
            self._warm_ai()
            if Config.flag("DuckWhileListening", False):
                Ducking.begin("listen")
            self._set(LISTENING)
        else:
            Ducking.end("listen")
            if self.state == LISTENING:
                self._set(IDLE)

    def _warm_ai(self):
        """Someone is about to speak: load the Quick model and let it pre-read its instructions now, so the command is understood at once."""
        try:
            from Backend.ai import Interpreter
            Interpreter.prime()
        except Exception:
            log.debug("warming the AI failed", exc_info=True)

    def _on_heard(self, text, source):
        self.submit(text, source)

    def _on_nospeech(self):
        if self.state == LISTENING:
            self._set(IDLE)
        self.assistantSaid.emit(Result("I didn't catch that. Try again, or type your request.", ok=False, icon="mic-off", kind="info", speak=False))

    def _on_llm_event(self, ev):
        if ev["type"] == "fallback":
            names = ", ".join(LLM.NAMES.get(f, f) for f in ev["failed"])
            self._note("fb:" + ev["to"], "info", "Using backup AI", f"{names} didn't work ({ev['why'][:90]}). Answered by {LLM.NAMES[ev['to']]}.", 120)

    # ------------------------------------------------------ public actions
    def submit(self, text, source="text", echo=True):
        text = (text or "").strip()
        if not text:
            return
        now = time.time()
        if text.lower() == self._last_submit[0] and now - self._last_submit[1] < 1.5:
            log.info("ignored a duplicate submit: %r", text)       # a double click / key repeat / wake + text must not run a command twice
            return
        self._last_submit = (text.lower(), now)
        secret = self.dialog.waiting_secret()
        hit, rest = (False, "") if secret else extract_command(text)
        if hit and not rest:                       # the user only said/typed the name: start listening
            self._wake_ack(text, source)
            self.activate()
            return
        if echo:
            self.userSaid.emit("•" * 6 + "  (PIN)" if secret else text, source)        # a PIN is never shown
        self._pool.submit(self._safe_handle, text, source)

    def _wake_ack(self, text, source):
        """Saying just the name wakes Jarvis. It is shown in the chat and written to the chat log like any other turn."""
        ack = random.choice(["Yes, {a}?", "I'm listening, {a}.", "Go ahead, {a}.", "At your service, {a}."]).format(a=Greeting.address())
        self.userSaid.emit(text, source)
        self.assistantSaid.emit(Result(ack, icon="mic", kind="chat", speak=False, extra={"quiet": True}))
        Chatbot.remember_turn(text, ack)

    def activate(self, command=""):
        """Mic button / hotkey / click on the orb. Toggles listening."""
        if command:
            self.submit(command, "wake")
            return
        if TextToSpeech.is_speaking():
            TextToSpeech.stop()
        if self.hub.state == Audio.LISTENING:      # second press stops listening
            self.hub.cancel()
            return
        self.hub.pause(False)
        self.hub.arm_command()

    def stop_speaking(self):
        TextToSpeech.stop()

    def cancel(self):
        TextToSpeech.stop()
        self.hub.cancel()

    # ------------------------------------------------------------ pipeline
    def _safe_handle(self, text, source):
        try:
            self._handle(text, source)
        except Exception:
            log.exception("worker crashed on %r", "(PIN)" if self.dialog.waiting_secret() else text)
            self._set(IDLE)
            self.assistantSaid.emit(Result.error("Something went wrong. The details are in the log: Data\\Logs\\jarvis.log inside the Jarvis data folder (%LOCALAPPDATA%\\Jarvis)."))

    def _handle(self, text, source):
        with self._active_lock:
            self._active += 1
        self.hub.pause(True)
        secret = self.dialog.waiting_secret()
        shown = "(PIN)" if secret else text
        self._source = source
        try:
            self._set(THINKING)
            self.thinkingText.emit("Checking your PIN…" if secret else text)
            LLM._tls.meta = {}
            t0 = time.time()
            try:
                result = self._process(text)
            except LLM.LLMError as e:
                icon = {"network": "wifi-off", "auth": "key", "no_key": "key", "access": "lock"}.get(e.kind, "alert-triangle")
                result = Result.error(e.user_message, icon=icon)
                result.extra["ai_error"] = e.kind
                self._note("ai-err", "warn" if e.kind in ("rate", "network") else "error", "AI unavailable", e.user_message, 30)
            except Exception as e:
                log.exception("command failed: %s", shown)
                result = Result.error("Something went wrong while doing that. The details are in the log file.")
                self._note("cmd", "error", "Command failed", str(e)[:140], 10)
            meta = LLM.last()
            if meta.get("provider"):
                result.extra["provider"], result.extra["fallback"] = meta["provider"], meta.get("fallback", False)
            log.info("handled %r in %.2fs -> %s", shown, time.time() - t0, result.text[:80])
            self.activity.emit(result.icon, result.text[:90], result.ok)
            if result.extra.get("goto"):
                self.gotoPage.emit(result.extra["goto"])
            if result.kind != "error" and not result.extra.get("ai_error"):
                Chatbot.remember_turn(shown, result.text)          # one shared memory for the router AND the chat AI (never a PIN)
                if result.kind == "chat" and not secret and not result.extra.get("expect_reply"):
                    Followups.remember_reply(result.text)          # "send it to him" sends what Jarvis just wrote
                if result.kind == "action" and result.ok:
                    self.dialog.note_action(result.text[:140].rstrip("."))
                if Mem.enabled():
                    self._pool.submit(self._after_turn, shown, result.text, bool(secret), result.kind)
            self._deliver(result, source)
            bg = result.extra.get("background")                      # work that finishes later and reports its real outcome (messages ...)
            if callable(bg):
                threading.Thread(target=bg, args=(self.announce,), daemon=True, name="background-task").start()
            if source in ("voice", "wake") and not self._was_interrupted(1.5):
                if result.extra.get("expect_reply"):
                    threading.Timer(0.6, self._listen_for_answer).start()       # a question was asked: listen for the answer without the wake word
                elif Config.flag("FollowUp", True) and result.kind != "error":
                    threading.Timer(0.6, lambda: self._listen_for_answer(6.0, quiet=True)).start()   # keep the conversation going
        finally:
            with self._active_lock:
                self._active -= 1
                last = self._active == 0
            if last:
                threading.Timer(0.5, lambda: self._resume()).start()

    def _resume(self):
        with self._active_lock:
            if self._active == 0:
                self.hub.pause(False)

    def _listen_for_answer(self, seconds=10.0, quiet=False):
        with self._active_lock:
            if self._active > 0 or TextToSpeech.is_speaking():
                return
        if self.hub.state == Audio.LISTENING or not self.hub.enabled:
            return
        self.hub.pause(False)
        self.hub.arm_command(seconds, quiet=quiet)

    def _was_interrupted(self, within=15.0) -> bool:
        return time.time() - self._interrupted_at < within

    def _clean_temp(self) -> Result:
        from Backend.core import TempClean
        self.thinkingText.emit("Cleaning temporary files…")
        return TempClean.run()

    def _process(self, text, remote=False, depth=0) -> Result:
        if Safety.is_temp_cleanup_request(text):                    # the one kind of clean-up that is allowed (user's temp folder only, nothing in use)
            return self._clean_temp()
        if Safety.is_delete_request(text):
            return Result(Safety.refusal(text), ok=False, icon="shield-off", kind="blocked")
        if self.dialog.waiting():                                   # only the offline parser ever asks a pending question
            answered = self.dialog.resume(Util.strip_wake(text), self)
            if answered is not None:
                return answered
        clean = Util.strip_wake(text) or text
        if depth == 0:
            fu = self._followups(clean, remote)
            if isinstance(fu, Result):
                return fu
            clean = fu
        self.current_text = clean                                   # tools that reach people check it (Tools.intent_ok)
        pre, clean = self._memory_and_link(clean, remote, depth)
        if pre is not None:
            return pre
        return self._think(clean)

    # ------------------------------------------------------------ follow-ups: him / her / it / the 4th one, multi-step, confirmations
    def _followups(self, clean, remote=False):
        """Returns the request to go on with (pronouns resolved), or a finished Result (a question asked / a multi-step request done)."""
        verdict, cmd = Followups.answer(clean)
        if verdict == "no":
            return Result("Okay, I won't.", icon="x-circle", kind="chat")
        if verdict == "yes":
            Followups.note_request(cmd)
            return self._process(cmd, remote, depth=1)
        resolved = Followups.resolve(clean)
        if resolved != clean:
            log.info("follow-up: %r -> %r", clean, resolved)
            self.thinkingText.emit(resolved[:80])
        steps = Followups.split(resolved)
        if steps:
            return self._multi_step(steps)
        m = re.match(r"(?i)^(?:please\s+)?(?:open|launch|start|show|put)\s+(.+?)\s+(?:in|as|on|into)\s+(?:a\s+|the\s+)?(split(?:\s*screen|\s+view)?|floating(?:\s+window)?|pop[\s-]?up(?:\s+window)?|small window|mini window)\s*[.!?]*$", resolved)
        if m:                                                      # "open Spotify in a floating window" / "... in split screen"
            from Backend.ai import Tools
            app, mode = m.group(1).strip(), m.group(2).lower()
            if mode.startswith("split"):
                o = Tools.execute("window", {"action": "snap", "app": app, "position": "right"}, self)
            else:
                o = Tools.execute("window", {"action": "float", "app": app}, self)
            return o.result or Result(o.text, ok=o.ok, icon="layers", kind="action")
        hit = Followups.direct(resolved)
        if hit and not (remote and hit[0] == "ear"):                # (the phone asks for the PC's mic with ear_start, not with a command)
            from Backend.ai import Tools
            self.thinkingText.emit({"ear": "Connecting to the microphone…", "places": "Searching nearby…"}.get(hit[0], "Checking the location…"))
            o = Tools.execute(hit[0], hit[1], self)
            return o.result or Result(o.text, ok=o.ok, icon="map-pin", kind="action")
        if not remote:                                              # a request from the phone was already confirmed there
            q = Followups.needs_confirmation(resolved)
            if q:
                Followups.ask(q, resolved)
                Followups.note_request(resolved)
                r = Result(q, icon="phone-call", kind="chat")
                r.extra["expect_reply"] = True                     # listen for the "yes" without the wake word
                return r
        Followups.note_request(resolved)
        return resolved

    def _multi_step(self, steps) -> Result:
        """'find the best songs of Alan Walker and play the 4th': search, keep the list, play the picked one."""
        from Backend.ai import Tools
        out, ok = [], True
        for kind, val in steps:
            if kind == "find_songs":
                self.thinkingText.emit(f"Finding {val}…")
                o = Tools.execute("find_songs", {"query": val}, self)
                query = val
            elif kind == "pick":
                self.thinkingText.emit(f"Playing number {val}…")
                o = Tools.execute("play", {"query": query, "pick": val}, self)
            else:
                continue
            ok = ok and o.ok
            if o.result and o.result.text:
                out.append(o.result.text)
            if not o.ok:
                break
        r = Result(" ".join(out[-1:]) if ok else (out[-1] if out else "That didn't work."), ok=ok, icon="music", kind="action")
        return r

    # ------------------------------------------------------------ memory + phone
    def _memory_and_link(self, clean, remote=False, depth=0):
        """(Result or None, text to think about). Memory statements and questions are answered from the vault (no AI needed), a learned
        command runs its steps, "my brother" becomes the name the vault knows, and requests that belong on the phone are handed to it."""
        if Mem.enabled():
            b = Mem.get()
            cap = b.capture(clean)
            if cap is not None:
                if cap.actions.get("set_username"):
                    Config.save({"Username": cap.actions["set_username"]})
                icon = {"refused": "shield", "answer": "database", "command": "zap"}.get(cap.kind, "database")
                return Result(cap.reply, ok=cap.kind != "refused", icon=icon, kind="chat" if cap.kind == "answer" else "action"), clean
            hit = b.command_for(clean) if depth == 0 else None
            if hit:
                note, steps = hit
                parts, ok = [], True
                for step in steps:
                    self.thinkingText.emit(f"{note.title}: {step}")
                    r = self._process(step, remote, depth + 1)
                    ok = ok and r.ok
                    if r.text.strip():
                        parts.append(r.text.strip() if r.text.strip()[-1] in ".!?" else r.text.strip() + ".")
                return Result(f"{note.title}: " + " ".join(parts), ok=ok, icon="zap", kind="action"), clean
            clean = b.expand(clean)
        m = Link.manager()
        if m is not None and not remote and m.store.peers():
            r = Link.route(clean)
            pend = getattr(Link, "phone_asking", 0.0)
            if pend and time.time() < pend:                 # the phone asked a question ("Say yes to confirm"): this reply is the answer
                Link.phone_asking = 0.0
                from Backend.link.handoff import Route as _Route
                r = _Route("phone", clean, "answer", "")
            if r.target == "phone":
                if r.tool:
                    res = m.tool_on_phone(r.tool)
                else:
                    self.thinkingText.emit("Handing over to your phone…")
                    res = m.run_on_phone(r.text, origin=getattr(self, "_source", "text"))
                ok = bool(res.get("ok"))
                text = (res.get("text") or "").strip() or ("Done on your phone." if ok else "Your phone couldn't do that.")
                if res.get("kind") == "ask":                # the phone wants an answer: send the next reply there, listen for it
                    Link.phone_asking = time.time() + 90
                    return Result(text, ok=True, icon="smartphone", kind="chat", extra={"expect_reply": True}), clean
                if ok and not text.lower().startswith(("on your phone", "your phone")):
                    text = f"On your phone: {text}"
                return Result(text, ok=ok, icon="smartphone" if ok else "alert-triangle", kind="action" if ok else "error"), clean
            if r.target == "local" and r.reason == "explicit":
                clean = r.text
        return None, clean

    def _after_turn(self, user_text, reply, private, kind):
        """Today's Daily note gets one line per request; optionally the AI picks durable facts out of a conversation."""
        try:
            b = Mem.get()
            if Config.flag("BrainDailyLog", True):
                b.log(user_text, reply, device="desktop", private=private)
            if not private and kind == "chat" and Config.flag("BrainAutoLearn", False) and LLM.configured():
                b.learn(user_text, reply, lambda msgs: LLM.chat(msgs, temperature=0.2, max_tokens=300, role="background"))
        except Exception:
            log.debug("after-turn memory work failed", exc_info=True)

    def run_remote(self, text, peer_name="phone", speak=False) -> Result:
        """A request handed over by the paired phone through JARVIS Link. Same pipeline (safety, memory, tools), never handed back."""
        text = (text or "").strip()
        self.userSaid.emit(f"{text}  · from {peer_name}", "remote")
        prev = getattr(self, "_source", "text")
        self._source = "remote"
        try:
            result = self._process(text, remote=True)
        except LLM.LLMError as e:
            result = Result.error(e.user_message, icon="key")
        except Exception:
            log.exception("a request from %s failed", peer_name)
            result = Result.error("Something went wrong on the PC while doing that.")
        finally:
            self._source = prev
        if result.kind != "error":
            Chatbot.remember_turn(f"(from {peer_name}) {text}", result.text)
        self.activity.emit(result.icon, f"From {peer_name}: {result.text}"[:90], result.ok)
        self.assistantSaid.emit(result)
        bg = result.extra.get("background")
        if callable(bg):
            threading.Thread(target=bg, args=(self.announce,), daemon=True, name="background-task").start()
        return result

    def _think(self, text) -> Result:
        """The brain answers. No AI reachable at all -> the offline phrase parser still runs simple commands."""
        clean = Util.strip_wake(text) or text
        world = self._world(clean)
        try:
            from Backend.ai import FastBrain                         # instant phrases, then one quick "decide" call (Cohere first), then the agent
            fast = FastBrain.route(clean, self, world=world, on_step=lambda label, name: self.thinkingText.emit(label))
            if fast is not None:
                return fast
        except LLM.LLMError:
            pass
        except Exception:
            log.exception("fast brain failed - using the agent")
        try:
            result = Brain.think(clean, self, on_step=lambda label, name: self.thinkingText.emit(label), world=world)
        except LLM.LLMError as e:
            log.info("no AI available (%s): %s - trying the offline command parser", e.kind, e.user_message)
            local = Skills.run_local(clean, self)
            if local is None:
                raise
            local.extra.pop("rest", None)
            local.extra["offline"] = True
            return local
        Agent.open_pending_links(result)
        if result.text.rstrip().endswith("?") and result.kind != "error":
            result.extra["expect_reply"] = True                      # the AI asked something: listen for the answer without the wake word
        return result

    def _world(self, text=""):
        w = Context.block(self.scheduler, self.dialog)
        if text and Mem.enabled():
            try:
                mem = Mem.get().recall(text, int(Config.get("BrainPromptChars", "900") or 900))
            except ValueError:
                mem = Mem.get().recall(text)
            if mem:
                w += "\n\n" + mem
        m = Link.manager()
        if m is not None and m.phone_connected():
            w += "\n(The user's phone is connected through JARVIS Link: calls, SMS and anything said 'on my phone' are handed to it automatically.)"
        spoken = getattr(self, "_source", "text") in ("voice", "wake")
        w += ("\n(The user is SPEAKING: answer for the ear - plain, short sentences, no Markdown.)" if spoken else
              "\n(The user TYPED this: light Markdown is fine when it makes the answer easier to read.)")
        if self._was_interrupted(20.0):
            w += "\n(The user just interrupted your last answer by speaking over you - respond to what they say now, don't repeat yourself.)"
        return w

    # ------------------------------------------------------------ delivery
    def _deliver(self, result: Result, source: str):
        self.hub.redact = self.dialog.waiting_secret()           # the next thing heard is a PIN: keep it out of the log
        self.assistantSaid.emit(result)
        want = result.speak and not self.muted and (source in ("voice", "wake") or self.speak_replies or (source == "island" and Config.flag("IslandSpeak", False)))
        if want and result.kind != "info":
            self._set(SPEAKING)
            self.hub.set_speaking(True, result.text)           # the mic listens for an interruption while Jarvis talks
            try:
                if not TextToSpeech.speak(result.text) and not self._was_interrupted(2.0):
                    self._note("tts", "warn", "Voice output", "I couldn't speak that reply. Check your speakers and internet, "
                               "or test the voice in Settings > Voice.", 300)
            except Exception:
                log.exception("speech failed")
            finally:
                barged = self.hub._barged
                self.hub.set_speaking(False)
                if not barged:
                    self.hub.pause(True)                       # the tail of its own voice is not a command (resumed a moment later)
            if self.state == SPEAKING:
                self._set(IDLE)
            return
        self._set(IDLE)

    def shutdown(self):
        try:
            Link.stop()
        except Exception:
            pass
        try:
            self._watcher.stop()
            self.hub.stop()
            self.scheduler.shutdown()
            TextToSpeech.stop()
            Ducking.shutdown()
            from Backend.ai import Runner
            Runner.stop_all()                                  # the local AI / speech helper programs end with Jarvis
            self._pool.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
