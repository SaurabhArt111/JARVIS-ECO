# -*- coding: utf-8 -*-
"""Wake-word helpers (text matching, incomplete-sentence detection, optional Porcupine)."""
import re
import time

from Backend.core import Config
from Backend.core.Config import VOICE_DIR, log

_PHONETIC = {"jarvis": ["jarvis", "jarvas", "jervis", "gervis", "jarvice", "jarvus", "jarves", "jarviss", "jarwis", "javis", "jaavis", "charvis",
                        "jarvis's", "jar vis", "jarbis", "jarviz"],
             "null": ["null", "nul", "nol", "knull", "noll"]}
_DANGLING = {"the", "a", "an", "to", "my", "of", "for", "and", "in", "on", "at", "with", "what's", "whats", "is", "are", "from",
             "it", "this", "that", "me", "your", "his", "her", "their", "then", "or", "into", "set", "open", "close", "move",
             "switch", "play", "search", "tell", "what", "how", "who", "where", "when", "can", "could", "please"}


def _variants():
    out = []
    for w in Config.wake_words():
        out += _PHONETIC.get(w, [w])
    # 'service' is only a mis-hearing of jarvis; keep it out unless jarvis is a wake word
    return sorted(set(out), key=len, reverse=True)


def _near(word: str, target: str) -> bool:
    """One letter off ('jarvus', 'jervis', 'jarviz') - only for longer names, so short words never match by accident."""
    if len(target) < 5 or abs(len(word) - len(target)) > 1 or word[:1] not in (target[:1], "g" if target[:1] == "j" else target[:1]):
        return False
    a, b = word, target
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 1


def extract_command(heard: str):
    """Did the user address Jarvis? -> (True, the command without the name), else (False, "").
    The name may open the sentence ("Jarvis, open Chrome"), come a few words in ("okay so Jarvis open Chrome") or close it
    ("open Chrome, Jarvis"); a near miss of a long wake word ("jarvus", "jervis") counts too."""
    h = (heard or "").lower().strip()
    alt = "|".join(re.escape(v) for v in _variants())
    m = re.match(rf"^(?:hey|ok|okay|hi|hello|yo)?[\s,]*(?:{alt})\b[\s,.:!?-]*(.*)$", h)
    if m:
        return True, m.group(1).strip()
    words = re.findall(r"[\w']+|[^\w\s]", h)
    tokens = [(i, w) for i, w in enumerate(words) if re.match(r"[\w']+$", w)]
    names = set(_variants())
    longest = [w for w in Config.wake_words() if len(w) >= 5]

    def is_name(w):
        w = w.rstrip("'s") if w.endswith("'s") else w
        return w in names or any(_near(w, t) for t in longest)
    if not tokens:
        return False, ""
    for k, (i, w) in enumerate(tokens[:4]):                    # a few words in: "okay so jarvis open chrome"
        if is_name(w) and (k == 0 or all(t in ("hey", "ok", "okay", "hi", "hello", "yo", "so", "um", "uh", "well", "and", "please", "oh") for _, t in tokens[:k])):
            rest = " ".join(words[i + 1:])
            return True, re.sub(r"^[\s,.:!?-]+", "", re.sub(r"\s+([,.!?])", r"\1", rest)).strip()
    i, w = tokens[-1]
    if len(tokens) >= 2 and is_name(w):                       # at the end: "open chrome, jarvis"
        rest = " ".join(words[:i])
        return True, re.sub(r"[\s,.:!?-]+$", "", re.sub(r"\s+([,.!?])", r"\1", rest)).strip()
    return False, ""


def is_dangling(text: str) -> bool:
    """True if a command looks cut off mid-sentence ("close the", "what's the")."""
    words = re.findall(r"[\w']+", (text or "").lower())
    return bool(words) and (words[-1] in _DANGLING)


_told = set()


def _once(key: str, msg: str, *args) -> None:
    """Tell the log something ONCE per run. The microphone is re-opened whenever settings change, and each re-open used to repeat the same line."""
    if key not in _told:
        _told.add(key)
        log.info(msg, *args)


class Porcupine:
    """Thin wrapper; fed 512-sample int16 frames by the AudioHub."""

    def __init__(self):
        self.p = None
        self.frame_length = 512

    def start(self) -> bool:
        key = Config.get("PORCUPINE_ACCESS_KEY")
        if not key:
            return False
        try:
            import pvporcupine
            kw = {"keyword_paths": [str(VOICE_DIR / "Jarvis.ppn")]} if (VOICE_DIR / "Jarvis.ppn").exists() else {"keywords": ["jarvis"]}
            self.p = pvporcupine.create(access_key=key, **kw)
            self.frame_length = self.p.frame_length
            return True
        except ImportError:
            _once("porcupine-missing", "Porcupine has an access key but the 'pvporcupine' package is not installed - run:  pip install pvporcupine  "
                                       "(until then the free OpenWakeWord / speech wake word is used)")
            return False
        except Exception as e:
            _once("porcupine-" + str(e)[:60], "Porcupine could not start (%s) - check the access key in Settings > Voice; using the next wake word method", e)
            return False

    def process(self, frame) -> bool:
        try:
            return self.p.process(frame) >= 0
        except Exception:
            return False

    def stop(self):
        try:
            if self.p:
                self.p.delete()
        except Exception:
            pass
        self.p = None


class OpenWakeWord:
    """Free, fully offline, low-power wake word (https://github.com/dscripka/openWakeWord): a tiny ONNX network that scores every 80 ms of
    audio. Same interface as Porcupine (fed 512-sample int16 frames by the AudioHub, which owns the ONE microphone stream - so there is no
    hand-off fight between the wake engine and the speech-to-text stage). Say "Hey Jarvis". Put your own trained model at
    Frontend/Voice/jarvis.onnx to use another phrase."""
    NAME = "openwakeword"
    CHUNK = 1280                                     # 80 ms at 16 kHz: what the model wants per step
    THRESHOLDS = {"low": 0.70, "medium": 0.50, "high": 0.35}

    def __init__(self):
        self.m = None
        self.frame_length = 512
        self._buf = []
        self._n = 0
        self._last = 0.0
        self._np = None
        self.threshold = 0.5

    def _model_name(self):
        for ext in ("onnx", "tflite"):
            p = VOICE_DIR / f"jarvis.{ext}"
            if p.exists():
                return str(p)
        return "hey_jarvis"

    def start(self) -> bool:
        """Runs openWakeWord's models with ONNX Runtime directly (Backend/voice/OnnxWake.py) - the openwakeword package itself is not needed."""
        try:
            import numpy as np
            self._np = np
            from Backend.voice import OnnxWake
            from Backend.addons import Components as C
        except Exception as e:
            _once("oww-missing", "Offline wake word unavailable (%s)", e)
            return False
        comp = C.manager.get("wake:hey-jarvis")
        found = OnnxWake.find_models(comp.dir() if comp is not None else None)
        if not found:
            _once("oww-models", "Offline wake word: its models are not downloaded yet - switch on 'Offline wake word' on the Local AI page")
            return False
        own = self._model_name()
        models = {"jarvis": own} if own != "hey_jarvis" and own.endswith(".onnx") else {"hey_jarvis": found["hey_jarvis"]}
        self.threshold = self.THRESHOLDS.get(Config.get("WakeSensitivity", "medium").lower(), 0.5)
        try:
            self.m = OnnxWake.OnnxWakeWord(found["mel"], found["emb"], models)
            _once("oww-ready", "wake word: offline model ready (%s, threshold %.2f)", ", ".join(models), self.threshold)
            return True
        except Exception as e:
            _once("oww-fail", "Offline wake word could not start (%s) - using speech wake word", e)
            return False

    def process(self, frame) -> bool:
        np = self._np
        try:
            self._buf.append(np.asarray(frame, dtype=np.int16))
            self._n += len(frame)
            if self._n < self.CHUNK:
                return False
            data = np.concatenate(self._buf)
            audio, rest = data[:self.CHUNK], data[self.CHUNK:]           # keep the remainder: it is one continuous stream
            self._buf, self._n = ([rest] if len(rest) else []), len(rest)
            scores = self.m.predict(audio)
            hit = any(float(v) >= self.threshold for v in scores.values())
            now = time.time()
            if hit and now - self._last > 1.5:             # one wake-up per phrase, not one per 80 ms of it
                self._last = now
                try:
                    self.m.reset()
                except Exception:
                    pass
                return True
        except Exception:
            log.debug("openwakeword process failed", exc_info=True)
        return False

    def stop(self):
        self.m = None


def make_engine():
    """The wake engine to use (or None -> the speech fallback), as (engine, name). Order for 'auto': Jarvis' own keyword spotter (sherpa-onnx, once
    downloaded) -> Porcupine (needs a key) -> OpenWakeWord -> speech."""
    pref = Config.get("WakeEngine", "auto").lower()
    if pref in ("auto", "jarvis"):
        try:
            from Backend.voice import Sherpa
            k = Sherpa.Kws()
            if k.start():
                return k, "jarvis"
        except Exception as e:
            _once("sherpa-wake", "offline wake word could not start: %s", e)
    if pref in ("auto", "porcupine"):
        p = Porcupine()
        if p.start():
            return p, "porcupine"
    if pref in ("auto", "openwakeword", "porcupine"):               # "porcupine" that cannot start (no package / key) still gets the free engine before the speech fallback
        o = OpenWakeWord()
        if o.start():
            return o, "openwakeword"
    if pref not in ("off", "speech"):
        _once("speech-wake", "wake word: using speech recognition (sends short clips to Google). For an offline, low-power wake word switch on 'Offline wake word' on the Local AI page (a 4 MB download)")
    return None, "off" if pref == "off" else "speech"
