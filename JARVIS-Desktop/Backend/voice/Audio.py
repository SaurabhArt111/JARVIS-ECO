# -*- coding: utf-8 -*-
"""AudioHub - the ONE owner of the microphone.

* A single persistent capture stream (no re-opening per listen => no lost audio, no mic fights).
* Energy VAD with adaptive noise floor, pre-roll and hysteresis; speech is endpointed locally (~0.7 s of
  silence) and recognised on a separate thread so capture never stalls.
* States (what the whole UI shows, nothing else):  off | standby | listening | error
    off       master switch is off, the OS microphone is released
    standby   mic open, waiting for the wake word (or hotkey / mic button)
    listening mic open, capturing a command
    error     mic could not be opened (auto-retries)
* "paused" (while Jarvis is thinking) is a flag: audio is read but ignored.
* BARGE-IN: while Jarvis speaks the mic keeps listening (set_speaking). Jarvis' own voice coming back through the speakers is measured as an
  "echo level"; when someone speaks clearly louder than that for a quarter of a second (or says the wake word), Jarvis stops talking at once and
  the words are captured as the next request - like interrupting a person. Whatever was recognised is checked against what Jarvis was saying,
  so its own voice is never taken for a command. Headphones make it work best.
* FOLLOW-UP: after answering a spoken request the mic stays open for a few seconds (arm_command(quiet=True)), so you can just carry on talking.
"""
import collections
import os
import threading
import time

import numpy as np

from Backend.core import Config, Health
from Backend.core.Config import log
from Backend.voice.Wake import extract_command, is_dangling, make_engine

RATE, FRAME = 16000, 512
FRAME_S = FRAME / RATE
OFF, STANDBY, LISTENING, ERROR = "off", "standby", "listening", "error"

_portaudio_lock = threading.RLock()
_portaudio = None
_portaudio_module = None
_portaudio_users = 0


def _acquire_portaudio():
    global _portaudio, _portaudio_module, _portaudio_users
    with _portaudio_lock:
        if _portaudio is None:
            import pyaudio
            _portaudio_module = pyaudio
            _portaudio = pyaudio.PyAudio()
        _portaudio_users += 1
        return _portaudio_module, _portaudio


def _release_portaudio():
    global _portaudio, _portaudio_module, _portaudio_users
    with _portaudio_lock:
        _portaudio_users -= 1
        if _portaudio_users < 0:
            _portaudio_users = 0
            raise RuntimeError("PortAudio reference count became negative")
        if _portaudio_users:
            return
        pa = _portaudio
        try:
            if pa is not None:
                pa.terminate()
        except Exception:
            log.exception("Could not terminate PortAudio")
        finally:
            _portaudio = _portaudio_module = None


def list_input_devices():
    """[(index, name)] of input devices, or []."""
    try:
        _, pa = _acquire_portaudio()
        try:
            out = []
            with _portaudio_lock:
                host_api = pa.get_default_host_api_info()["index"]
                for i in range(pa.get_device_count()):
                    d = pa.get_device_info_by_index(i)
                    if d.get("maxInputChannels", 0) > 0 and d.get("hostApi") == host_api:
                        out.append((i, d["name"]))
            return out
        finally:
            _release_portaudio()
    except Exception:
        return []


class _PyAudioSource:
    """Opens the mic at 16 kHz mono if possible, otherwise the device rate (resampled)."""

    def __init__(self, device_pref=""):
        try:
            self._pyaudio, self.pa = _acquire_portaudio()
        except ImportError:
            raise RuntimeError("Voice input needs the PyAudio package. Run: pip install PyAudio  (on Windows: pip install pipwin && pipwin install pyaudio)")
        self._leased = True
        self.stream = None
        try:
            with _portaudio_lock:
                idx = None
                pref = str(device_pref or "").strip().lower()
                if pref:
                    for i in range(self.pa.get_device_count()):
                        d = self.pa.get_device_info_by_index(i)
                        if d.get("maxInputChannels", 0) > 0 and (pref == str(i) or pref in d["name"].lower()):
                            idx = i
                            break
                if idx is None:
                    try:
                        idx = self.pa.get_default_input_device_info()["index"]
                    except Exception:
                        raise RuntimeError("No microphone found. Plug one in or enable it in Windows privacy settings.")
                info = self.pa.get_device_info_by_index(idx)
                self.name, self.rate = info["name"], RATE
                last = None
                for rate in dict.fromkeys([RATE, int(info.get("defaultSampleRate", 48000)), 48000, 44100]):
                    try:
                        self.n = int(rate * FRAME_S)
                        self.stream = self.pa.open(format=self._pyaudio.paInt16, channels=1, rate=rate, input=True,
                                                   input_device_index=idx, frames_per_buffer=self.n)
                        self.rate = rate
                        break
                    except Exception as e:
                        last = e
                if self.stream is None:
                    raise RuntimeError(f"Could not open '{self.name}': {last}")
        except Exception:
            self.close()
            raise

    def read(self):
        with _portaudio_lock:
            raw = self.stream.read(self.n, exception_on_overflow=False)
        data = np.frombuffer(raw, dtype=np.int16)
        if self.rate != RATE:
            data = np.interp(np.linspace(0, len(data) - 1, FRAME), np.arange(len(data)), data).astype(np.int16)
        return data

    def close(self):
        if not self._leased:
            return
        self._leased = False
        try:
            with _portaudio_lock:
                stream, self.stream = self.stream, None
                if stream is not None:
                    try:
                        stream.stop_stream()
                    except Exception:
                        log.exception("Could not stop the microphone stream")
                    try:
                        stream.close()
                    except Exception:
                        log.exception("Could not close the microphone stream")
        except Exception:
            log.exception("Could not release the microphone stream")
        finally:
            _release_portaudio()


_whisper = None
_fw_missing = False
_warned = set()


def _warn_once(key, msg, *a):
    if key not in _warned:
        _warned.add(key)
        log.warning(msg, *a)


def transcribe(pcm: bytes) -> str:
    """Speech -> text. STTEngine=auto (default): Jarvis' own fast offline recognizer (Backend/voice/Sherpa.py, ~0.15 s) once it is downloaded,
    Google until then. STTEngine=whisper runs offline: the whisper.cpp Jarvis downloads itself (Backend/voice/WhisperLocal.py),
    or the faster-whisper Python package when that is installed; if neither works the Google service is the fallback."""
    global _whisper, _fw_missing
    eng = Config.get("STTEngine", "auto").lower()
    if eng in ("auto", "fast") and Config.get("InputLanguage", "en").lower().startswith("en"):
        try:
            from Backend.voice import Sherpa
            if Sherpa.asr_ready():
                t0 = time.time()
                text = Sherpa.transcribe(pcm, RATE)
                Health.ok("stt", (time.time() - t0) * 1000)
                return text
            if eng == "fast":
                _warn_once("fast-missing", "Fast offline speech recognition is selected but not downloaded yet - using Google meanwhile")
        except Exception as e:
            Health.fail("stt", f"Offline recognition failed: {e}", "error")
            _warn_once("sherpa", "Fast offline speech recognition failed (%s); using the next engine", e)
    if eng == "whisper":
        try:
            from Backend.voice import WhisperLocal
            if WhisperLocal.ready():
                t0 = time.time()
                text = WhisperLocal.transcribe(pcm, RATE)
                Health.ok("stt", (time.time() - t0) * 1000)
                return text
        except Exception as e:
            Health.fail("stt", f"Whisper failed: {e}", "error")
            _warn_once("wcpp", "Local Whisper failed (%s); trying the next speech engine", e)
        try:
            if _fw_missing:
                raise ImportError("faster-whisper is not installed")
            if _whisper is None:
                from faster_whisper import WhisperModel
                _whisper = WhisperModel(Config.get("WhisperModel", "base.en"), device="cpu", compute_type="int8",
                                        cpu_threads=max(2, min(4, (os.cpu_count() or 4) // 2)), num_workers=1)      # never grab every core
            audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            segs, _ = _whisper.transcribe(audio, language="en", beam_size=1, vad_filter=False)
            Health.ok("stt")
            return " ".join(s.text for s in segs).strip()
        except Exception as e:
            if isinstance(e, ImportError):
                _fw_missing = True
            else:
                Health.fail("stt", f"Whisper failed: {e}", "error")
            _warn_once("fw", "Offline speech recognition is not ready (%s); using Google. Turn it on in Settings > Voice to download it.", e)
    import speech_recognition as sr
    lang = Config.get("SpeechLocale") or ("en-IN" if Config.get("InputLanguage", "en") == "en" else Config.get("InputLanguage"))
    t0 = time.time()
    try:
        text = sr.Recognizer().recognize_google(sr.AudioData(pcm, RATE, 2), language=lang)
        Health.ok("stt", (time.time() - t0) * 1000)
        return text
    except sr.UnknownValueError:
        Health.ok("stt")
        return ""
    except sr.RequestError as e:
        Health.fail("stt", f"Speech service unreachable: {e}", "network")
        try:                                              # offline: the downloaded Whisper (if any) understands it instead
            from Backend.voice import WhisperLocal
            if WhisperLocal.ready():
                _warn_once("g-off", "Google speech recognition unreachable - using the offline Whisper instead")
                return WhisperLocal.transcribe(pcm, RATE)
        except Exception as e2:
            log.info("offline Whisper fallback failed: %s", e2)
        raise ConnectionError("Speech recognition needs an internet connection right now (or switch on offline speech recognition on the Local AI page).")


def is_echo(heard: str, spoken: str) -> bool:
    """Was this capture just Jarvis' own voice coming back through the speakers? (most of its words are in what Jarvis was saying)"""
    import re as _re
    words = _re.findall(r"[a-z0-9']+", (heard or "").lower())
    if not words:
        return True
    said = set(_re.findall(r"[a-z0-9']+", (spoken or "").lower()))
    if not said:
        return False
    common = sum(1 for w in words if w in said)
    return len(words) >= 2 and common / len(words) >= 0.7


class AudioHub:
    def __init__(self, on_state, on_level, on_command, on_nospeech, on_error=lambda m: None, on_wake_status=lambda s: None,
                 source_factory=None, stt=None, on_barge=None):
        self.on_state, self.on_level, self.on_command = on_state, on_level, on_command
        self.on_nospeech, self.on_error, self.on_wake_status = on_nospeech, on_error, on_wake_status
        self._source_factory = source_factory or (lambda: _PyAudioSource(Config.get("MicDevice", "")))
        self._stt = stt or transcribe
        self.enabled = Config.flag("MicEnabled", True)
        self.state, self.detail = OFF, ""
        self.paused = False
        self._stop = threading.Event()
        self._cap = None
        self._rec = None
        self._q = collections.deque()
        self._q_cv = threading.Condition()
        self.clock = 0.0                 # stream time (seconds of audio processed)
        self._listening_cmd = False
        self._cmd_deadline = 0.0
        self._drop_before = -1.0
        self._prefix = ""
        self._rec_busy = False
        self._porc = None
        self.floor = 0.004
        self.device_name = ""
        self.restarts = 0
        self.on_barge = on_barge or (lambda: None)
        self.speaking = False            # Jarvis is talking: listen for an interruption
        self.spoken_text = ""            # what it is saying (to recognise its own voice in a capture)
        self._echo = 0.0
        self._speak_t0 = 0.0
        self._loud = 0
        self._barged = False
        self._quiet = False              # the current listening window is a follow-up: no "didn't catch that" when nothing is said
        self.redact = False              # the next utterance is a PIN: never written to the log
        self.taps = []                   # callables(frame) that also get the raw microphone audio (Walls with Ear, Backend/link/ear.py)

    # ------------------------------------------------------------------ control
    def start(self):
        self._stop.clear()
        self._cap = threading.Thread(target=self._supervise, daemon=True, name="audio-capture")
        self._rec = threading.Thread(target=self._rec_loop, daemon=True, name="audio-recognise")
        self._cap.start(); self._rec.start()
        if not self.enabled:
            self._set(OFF, "Microphone is off")

    def stop(self):
        self._stop.set()
        with self._q_cv:
            self._q_cv.notify_all()

    def set_enabled(self, on: bool):
        self.enabled = bool(on)
        Config.save({"MicEnabled": "On" if on else "Off"})
        if not on:
            self._listening_cmd = False
            self._set(OFF, "Microphone is off")
        else:
            self._set(STANDBY, "Starting microphone…")

    def reload(self):
        """Settings changed: re-open the stream with the new device / wake engine."""
        self._reopen = True

    _reopen = False

    def pause(self, on: bool):
        self.paused = bool(on)
        if on:
            self._listening_cmd = False
        self.on_level(0.0)

    def barge_enabled(self) -> bool:
        return Config.get("BargeIn", "On").lower() in ("on", "true", "1", "yes")

    def set_speaking(self, on: bool, text: str = ""):
        """Jarvis starts / stops talking. While it talks the mic listens for an interruption (if BargeIn is on), otherwise audio is ignored."""
        on = bool(on)
        if on:
            self.spoken_text = text or ""
            self._echo, self._loud, self._barged = self.floor, 0, False
            self._speak_t0 = self.clock
            self._listening_cmd = False
        self.speaking = on
        if on:
            self.paused = False

    def arm_command(self, timeout=8.0, quiet=False):
        """Mic button / hotkey / wake word: capture the next utterance as a command. quiet = a follow-up window: if nothing is said it simply
        closes again (no "I didn't catch that")."""
        if not self.enabled:
            self.set_enabled(True)
        self._drop_before = self.clock          # ignore audio captured before this moment
        self._prefix = ""
        self._cmd_deadline = self.clock + timeout
        self._quiet = bool(quiet)
        self._listening_cmd = True
        self._set(LISTENING, "Listening…" if not quiet else "Go on…")

    def cancel(self):
        if self._listening_cmd:
            self._listening_cmd = False
            self._prefix = ""
            self._set(STANDBY if self.enabled else OFF, "")
            self.on_level(0.0)

    def _set(self, state, detail=""):
        if state != self.state or detail != self.detail:
            self.state, self.detail = state, detail
            try:
                self.on_state(state, detail)
            except Exception:
                log.exception("on_state callback failed")

    # ----------------------------------------------------------------- capture
    def _supervise(self):
        backoff = 2.0
        while not self._stop.is_set():
            if not self.enabled:
                time.sleep(0.4)                              # microphone off: wake up rarely
                continue
            src = None
            try:
                src = self._source_factory()
                self.device_name = getattr(src, "name", "microphone")
                self._porc, wake_name = make_engine()                      # Porcupine -> OpenWakeWord -> (None: the speech fallback)
                use_porc = self._porc is not None
                eng = Config.get("WakeEngine", "auto").lower()
                self.on_wake_status(wake_name)
                Health.ok("mic")
                backoff = 2.0
                self._set(LISTENING if self._listening_cmd else STANDBY, f"Using {self.device_name}")
                self._capture(src, use_porc, eng)
            except Exception as e:
                msg = str(e) or e.__class__.__name__
                Health.fail("mic", msg, "error")
                log.warning("Microphone error: %s", msg)
                if self.enabled:
                    self._set(ERROR, msg)
                    self.on_error(msg)
                    self.restarts += 1
                    for _ in range(int(backoff * 10)):          # retry, but react quickly to being switched off
                        if self._stop.is_set() or not self.enabled or self._reopen:
                            break
                        time.sleep(0.1)
                    backoff = min(30.0, backoff * 1.7)
            finally:
                try:
                    if self._porc:
                        self._porc.stop()
                    if src:
                        src.close()      # releases the OS microphone (privacy indicator goes off)
                except Exception:
                    pass
                self._reopen = False
                self.on_level(0.0)
            if not self.enabled:
                self._set(OFF, "Microphone is off")

    def _barge_check(self, frame, rms, use_porc) -> bool:
        """While Jarvis talks: is the user talking over it? Learns the level of Jarvis' own voice in the mic (echo) and needs speech clearly
        above it for ~0.25 s - or the wake word."""
        since = self.clock - self._speak_t0
        if use_porc and self._porc is not None:
            try:
                if self._porc.process(frame):
                    return True
            except Exception:
                pass
        if since < 0.35:                                   # the first moments: learn how loud Jarvis' own voice is here
            self._echo = max(self._echo, rms) if since > 0.1 else self._echo
            return False
        thr = max(self.floor * 6.0, self._echo * 3.0, 0.022)        # v5.9: clearly above Jarvis' own voice in the speakers
        if rms > thr:
            self._loud += 1
        else:
            self._loud = max(0, self._loud - 1)
            self._echo = self._echo * 0.97 + rms * 0.03 if rms > self._echo * 0.5 else self._echo   # follows the voice's level slowly
        return self._loud >= 12                                        # ~0.4 s of it

    def _capture(self, src, use_porc, eng):
        pre = collections.deque(maxlen=10)
        recent = collections.deque(maxlen=16)              # ~0.5 s kept while Jarvis talks: the start of an interruption isn't lost
        buf, in_speech, run, silence, voiced = [], False, 0, 0, 0
        seg_cmd = False
        tick = 0
        try:                                               # with the instant offline recognizer a shorter pause is enough to end a command
            from Backend.voice import Sherpa
            cmd_end = 0.6 if (Config.get("STTEngine", "auto").lower() in ("auto", "fast") and Sherpa.asr_ready()) else 0.75
        except Exception:
            cmd_end = 0.75
        while not self._stop.is_set() and self.enabled and not self._reopen:
            frame = src.read()
            self.clock += FRAME_S
            for tap in list(self.taps):
                try:
                    tap(frame)
                except Exception:
                    pass
            rms = float(np.sqrt(np.mean(frame.astype(np.float32) ** 2))) / 32768.0
            if self.speaking and not self._barged:
                recent.append(frame)
                if self.barge_enabled() and self._barge_check(frame, rms, use_porc):
                    self._barged = True
                    # v5.9: Jarvis keeps talking until the words are recognised. It used to stop at once and then find out the "voice" was its
                    # own echo (laptop speakers) - so answers were cut off mid-sentence and it went back to listening for nothing.
                    log.info("barge-in: possible interruption - checking what was said before stopping")
                    self._drop_before = self.clock - len(recent) * FRAME_S - 0.05
                    self._prefix, self._quiet = "", False
                    self._cmd_deadline = self.clock + 8.0
                    self._listening_cmd = True
                    self._set(LISTENING, "Listening…")
                    in_speech, buf, silence, voiced, seg_cmd = True, list(recent), 0, len(recent) // 2, True
                    recent.clear()
                continue
            if self.paused:
                buf, in_speech, run, silence, voiced = [], False, 0, 0, 0
                pre.clear()
                continue
            # --- porcupine wake word works on raw frames
            if use_porc and not self._listening_cmd and self._porc.process(frame):
                self.arm_command(8.0)
                continue
            cmd = self._listening_cmd
            if not in_speech:
                if rms < self.floor * 2.2:
                    self.floor = max(0.0015, self.floor * 0.97 + rms * 0.03)
                thr = max(self.floor * 3.2, 0.009)
                pre.append(frame)
                run = run + 1 if rms > thr else 0
                if run >= 3:
                    in_speech, buf, silence, voiced = True, list(pre), 0, 3
                    seg_cmd = cmd
                if cmd and self.clock > self._cmd_deadline and not self._rec_busy and not self._q:
                    self._listening_cmd = False
                    self._set(STANDBY, "")
                    self.on_level(0.0)
                    if self._quiet:                          # a follow-up window closed without a word: nothing to report
                        self._quiet = False
                    else:
                        try:
                            self.on_nospeech()
                        except Exception:
                            log.exception("on_nospeech failed")
            else:
                buf.append(frame)
                sp = rms > max(self.floor * 2.4, 0.007)
                silence = 0 if sp else silence + 1
                voiced += 1 if sp else 0
                dur = len(buf) * FRAME_S
                seg_cmd = seg_cmd or self._listening_cmd
                end_sil, max_dur = (cmd_end, 15.0) if seg_cmd else (0.55, 6.0)
                if silence * FRAME_S >= end_sil or dur >= max_dur:
                    min_voiced = 0.4 if (seg_cmd and self._quiet) else 0.22          # follow-up windows ignore coughs and clicks
                    if voiced * FRAME_S >= min_voiced and (seg_cmd or eng != "off") and not (use_porc and not seg_cmd):
                        pcm = np.concatenate(buf).astype(np.int16).tobytes()
                        with self._q_cv:
                            self._q.append({"pcm": pcm, "end": self.clock, "cmd": seg_cmd, "dur": dur, "echo_of": self.spoken_text if self._barged else ""})
                            self._q_cv.notify()
                    buf, in_speech, run, silence, voiced = [], False, 0, 0, 0
                    pre.clear()
            tick += 1
            if (in_speech or self._listening_cmd) and tick % 2 == 0:
                self.on_level(min(1.0, rms * 9))

    # ------------------------------------------------------------- recognition
    def _rec_loop(self):
        while not self._stop.is_set():
            with self._q_cv:
                while not self._q and not self._stop.is_set():
                    self._q_cv.wait(0.5)
                if self._stop.is_set():
                    return
                seg = self._q.popleft()
                self._rec_busy = True
            try:
                self._handle(seg)
            except ConnectionError as e:
                self.on_wake_status("offline")
                if seg["cmd"] or self._listening_cmd:
                    self._listening_cmd = False
                    self._set(STANDBY, "")
                    self.on_error(str(e))
            except Exception:
                log.exception("recognition failed")
                Health.fail("stt", "recognition crashed", "error")
            finally:
                self._rec_busy = False

    def _handle(self, seg):
        if seg["end"] <= self._drop_before or self.paused:
            return
        is_cmd = seg["cmd"] or self._listening_cmd
        if not is_cmd and seg["dur"] < 0.3:
            return
        text = self._stt(seg["pcm"])
        if self.paused:
            return
        log.info("heard (%s, %.1fs): %r", "command" if is_cmd else "wake", seg["dur"], "(PIN)" if self.redact and is_cmd else text)
        if is_cmd:
            self.redact = False
        if seg.get("echo_of"):
            if not (text or "").strip() or is_echo(text, seg["echo_of"]):
                log.info("barge-in capture was Jarvis' own voice - ignored, Jarvis carries on")
                self._barged = False
                self._loud = 0
                self._finish_cmd()
                return
            log.info("barge-in confirmed: %r", text)
            try:
                self.on_barge()                          # only now: stop Jarvis and take the command
            except Exception:
                log.exception("on_barge failed")
        if is_cmd:
            full = (self._prefix + " " + text).strip()
            hit, rest = extract_command(full)           # "jarvis open chrome" while already listening
            if hit:
                full = rest
            if not full:
                self._finish_cmd()
                self.on_nospeech()
                return
            if is_dangling(full) and seg["dur"] < 14:   # cut off mid-sentence: keep listening for the rest
                self._prefix = full
                self._cmd_deadline = self.clock + 4.0
                self._listening_cmd = True
                self._set(LISTENING, "Listening…")
                return
            self._finish_cmd()
            self.on_command(full, "voice")
            return
        # wake-word mode
        hit, rest = extract_command(text)
        if not hit:
            return
        self.on_wake_status("heard")
        if rest and not is_dangling(rest):
            self.on_command(rest, "wake")
        else:
            self._prefix = rest
            self._drop_before = seg["end"] - 0.01
            self._cmd_deadline = self.clock + 8.0
            self._listening_cmd = True
            self._set(LISTENING, "Listening…")

    def _finish_cmd(self):
        self._listening_cmd = False
        self._quiet = False
        self._prefix = ""
        self.on_level(0.0)
        self._set(STANDBY if self.enabled else OFF, "")
