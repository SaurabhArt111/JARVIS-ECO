# -*- coding: utf-8 -*-
"""Text to speech.

* Jarvis' own offline voice (Piper, Backend/voice/Sherpa.py) once it is downloaded: ~15x faster than real time, no network. Otherwise
* edge-tts neural voices, **pipelined**: the first sentence is synthesised and starts playing while the next
  sentences are synthesised in the background (much lower time-to-first-audio on long answers).
* Fallbacks: Windows built-in SAPI (via PowerShell, no extra packages) or pyttsx3 when edge-tts / the network fails.
* stop() is instant (barge-in) and generation-safe. Everything is logged and counted in Health.
* Short phrases (greetings, confirmations) are cached as audio: instant and offline the next time.
* The audio player is started once (thread-safe) and restarted by itself when the output device changes (headphones plugged in / Bluetooth).
"""
import hashlib
import os
import asyncio
import queue
import re
import subprocess
import sys
import threading
import time

from Backend.core import Config, Health
from Backend.voice import Ducking
from Backend.core.Config import SOUND_DIR, log

CHANNELS = ("replies", "reminders")


def _files(channel):
    """Three rotating files per channel, e.g. Data/Sound/reminders/part_1.mp3 (overwritten in turn, never deleted).
    Three are needed because the next sentence is synthesised while the previous one is still playing."""
    d = SOUND_DIR / (channel if channel in CHANNELS else "replies")
    d.mkdir(parents=True, exist_ok=True)
    return [d / f"part_{i}.mp3" for i in (1, 2, 3)]
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]+")
_lock = threading.Lock()
_gen = 0
_speaking = threading.Event()
_proc = None
_mixer_ok = None
_mixer_lock = threading.Lock()
CACHE_MAX_CHARS, CACHE_FILES = 140, 300
POINTERS = ["The rest of the answer is on your screen.", "You'll find the full answer in the chat."]


def clean_for_speech(text: str) -> str:
    text = _EMOJI.sub("", str(text))
    text = re.sub(r"```.*?```", " code omitted. ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "link", text)
    text = re.sub(r"[*_#`>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def shorten(text: str, max_sentences=7, max_chars=900) -> str:
    sents = re.split(r"(?<=[.!?])\s+", text)
    if len(sents) > max_sentences or len(text) > max_chars:
        out, n = [], 0
        for s in sents:
            if n + len(s) > max_chars * 0.6 or len(out) >= 4:
                break
            out.append(s); n += len(s)
        return " ".join(out or sents[:2]) + " " + POINTERS[len(text) % 2]
    return text


def chunks(text: str):
    """First chunk = first sentence (fast start); later sentences are grouped to ~200 chars."""
    sents = [s for s in re.split(r"(?<=[.!?])\s+", text) if s]
    if not sents:
        return []
    out, cur = [sents[0]], ""
    for s in sents[1:]:
        if len(cur) + len(s) < 200:
            cur = (cur + " " + s).strip()
        else:
            out.append(cur); cur = s
    if cur:
        out.append(cur)
    return out


def is_speaking() -> bool:
    return _speaking.is_set()


def stop():
    global _gen, _proc
    _gen += 1
    try:
        import pygame
        if pygame.mixer.get_init():
            pygame.mixer.music.stop()
    except Exception:
        pass
    p = _proc
    if p and p.poll() is None:
        try:
            p.terminate()
        except Exception:
            pass


def _mixer(reset=False):
    """Start pygame's audio player once (thread-safe: the start-up warm-up and the first greeting used to race here and could leave it
    broken). reset=True restarts it on the current default output device."""
    global _mixer_ok
    with _mixer_lock:
        if reset and _mixer_ok:
            try:
                import pygame
                pygame.mixer.quit()
            except Exception:
                pass
            _mixer_ok = None
        if _mixer_ok is None:
            try:
                import pygame
                try:
                    pygame.mixer.init(24000, -16, 1, 1024)              # matched to edge-tts (24 kHz mono)
                except Exception:
                    pygame.mixer.init()                                 # some devices refuse that format: let SDL pick and resample
                _mixer_ok = True
            except Exception as e:
                log.warning("Audio output unavailable via pygame: %s", e)
                Health.fail("tts", f"pygame mixer: {e}", "error")
                _mixer_ok = False
        return _mixer_ok


def _piper_on() -> bool:
    """Speak with the offline Piper voice (Backend/voice/Sherpa.py)? TTSEngine auto = yes once it is downloaded; edge = never."""
    eng = Config.get("TTSEngine", "auto").lower()
    if eng not in ("auto", "piper"):
        return False
    try:
        from Backend.voice import Sherpa
        return Sherpa.tts_ready()
    except Exception:
        return False


def warmup():
    threading.Thread(target=_mixer, daemon=True, name="tts-warmup").start()
    try:
        from Backend.voice import Sherpa
        Sherpa.warm()
    except Exception:
        pass


async def _synth_once(text, path):
    import edge_tts
    com = edge_tts.Communicate(text, Config.get("AssistantVoice", "en-GB-RyanNeural"), rate="+6%")
    await asyncio.wait_for(com.save(str(path)), timeout=20)


def _cache_path(text):
    from Backend.core.Config import SOUND_DIR
    key = hashlib.sha1(f"{Config.get('AssistantVoice', 'en-GB-RyanNeural')}|{text}".encode("utf-8")).hexdigest()[:20]
    return SOUND_DIR / "cache" / f"{key}.mp3"


def _cache_trim(d):
    try:
        files = sorted(d.glob("*.mp3"), key=lambda p: p.stat().st_mtime)
        for p in files[:-CACHE_FILES]:
            p.unlink()
    except OSError:
        pass


async def _synth(text, path):
    """Speech for `text` into `path`: from the phrase cache when it was said before, else edge-tts (one retry for a dropped connection)."""
    import shutil
    cp = _cache_path(text) if len(text) <= CACHE_MAX_CHARS else None
    if cp is not None and cp.is_file() and cp.stat().st_size > 1000:
        shutil.copyfile(cp, path)
        try:
            os.utime(cp)
        except OSError:
            pass
        return
    try:
        await _synth_once(text, path)
    except Exception as e:
        log.info("edge-tts failed once (%s) - retrying", e.__class__.__name__)
        await asyncio.sleep(0.4)
        await _synth_once(text, path)
    if cp is not None:
        try:
            cp.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, cp)
            _cache_trim(cp.parent)
        except OSError:
            pass


def _play(path, gen) -> bool:
    import pygame
    try:
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
    except Exception as e:                       # the output device changed or vanished: restart the player on the current one, once
        log.info("audio player lost its device (%s) - restarting it", e)
        if not _mixer(reset=True):
            raise
        pygame.mixer.music.load(str(path))
        pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        if gen != _gen:
            pygame.mixer.music.stop()
            return False
        time.sleep(0.03)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass
    return True


def _sapi(text, gen) -> bool:
    """Offline fallback: Windows SAPI through PowerShell (text sent via stdin), else pyttsx3."""
    global _proc
    if sys.platform == "win32":
        try:
            ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                  "$s.Rate = 1; $s.Speak([Console]::In.ReadToEnd())")
            _proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], stdin=subprocess.PIPE,
                                     creationflags=0x08000000, text=True)
            _proc.communicate(text, timeout=60)
            return gen == _gen
        except Exception as e:
            log.info("SAPI fallback failed: %s", e)
    try:
        import pyttsx3
        eng = pyttsx3.init(); eng.say(text); eng.runAndWait()
        return True
    except Exception as e:
        log.info("pyttsx3 fallback failed: %s", e)
    return False


def speak(text: str, on_start=lambda: None, on_end=lambda: None, channel: str = "replies") -> bool:
    """Blocking. Returns True if something was spoken. Never raises. channel: replies | reminders"""
    global _gen
    text = shorten(clean_for_speech(text))
    parts = chunks(text)
    if not parts:
        return False
    stop()                                   # interrupt anything still talking
    with _lock:
        gen = _gen
        _speaking.set()
        t0 = time.time()
        started = False
        Ducking.begin("speech")                  # every other app's sound fades down while Jarvis talks ...
        try:
            on_start()
            if not _mixer():
                return _sapi(text, gen)
            q = queue.Queue(maxsize=1)
            files = _files(channel)

            use_piper = _piper_on()
            if Config.get("TTSEngine", "auto").lower() == "windows":
                return _sapi(text, gen)

            def producer():
                nonlocal use_piper
                for i, part in enumerate(parts):
                    if gen != _gen:
                        break
                    try:
                        path = files[i % 3]
                        if use_piper:
                            try:
                                from Backend.voice import Sherpa
                                q.put((Sherpa.synth_to_wav(part, path.with_suffix(".wav")), part))
                                continue
                            except Exception as e:
                                use_piper = False
                                log.warning("offline voice failed (%s) - using edge-tts", e)
                        asyncio.run(_synth(part, path))
                        q.put((path, part))
                    except Exception as e:
                        Health.fail("tts", f"edge-tts: {e}", "network")
                        log.warning("edge-tts failed (%s: %s)", e.__class__.__name__, e)
                        q.put((None, " ".join(parts[i:])))      # hand the rest to the fallback voice
                        return
                q.put(None)

            threading.Thread(target=producer, daemon=True, name="tts-producer").start()
            spoke = False
            while True:
                item = q.get()
                if item is None or gen != _gen:
                    break
                path, rest = item
                if path is None:
                    spoke = _sapi(rest, gen) or spoke
                    Health.fell_back("tts")
                    break
                if not started:
                    started = True
                    log.info("TTS first audio after %.2fs", time.time() - t0)
                if not _play(path, gen):
                    break
                spoke = True
            if spoke:
                Health.ok("tts", (time.time() - t0) * 1000)
            return spoke
        except Exception as e:
            Health.fail("tts", str(e), "error")
            log.exception("TTS failed")
            return False
        finally:
            _speaking.clear()
            Ducking.end("speech")                # ... and fades back to exactly where it was (after a short hold)
            on_end()
