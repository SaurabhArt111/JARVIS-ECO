# -*- coding: utf-8 -*-
r"""Fast offline voice: wake word, speech recognition and speech, all on this PC with sherpa-onnx (a C++ speech engine; the same engine runs in
JARVIS Android, so both devices hear and sound alike).

    wake word   a 3.3 M-parameter keyword spotter listening for "Hey Jarvis" / "Jarvis" / "OK Jarvis"   (17 MB)  - no audio leaves the PC,
                nothing is transcribed until the wake word is heard (the old fallback sent every sentence in the room to Google)
    speech in   Moonshine (tiny: 0.15 s for a 3 s command on a laptop CPU; base: more accurate)          (107 / 250 MB)
    speech out  Piper neural voices, ~15x faster than real time (Alan, British - the default Jarvis voice)  (67 MB)

Measured here (laptop CPU, 2 threads): "Hey Jarvis, call Rahul on WhatsApp" -> keyword at 1.4 s, transcript in 0.17 s; Piper real-time factor 0.07.
Everything is a downloadable component (Settings > Local AI & add-ons > Voice); Jarvis fetches the default set by itself on first start.
Needs the `sherpa-onnx` Python package, version 1.12.26 ... 1.13.x: version 2 dropped the espeak-ng phonemizer the Piper voices need.
"""
import os
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from Backend.addons import Components as C
from Backend.core import Config
from Backend.core.Config import log

REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
RATE = 16000


@dataclass(frozen=True)
class Pack:
    id: str
    title: str
    url: str
    size_mb: int
    marker: str          # a file that must exist after unpacking
    blurb: str = ""


KWS = Pack("voice:kws", "Wake word (Hey Jarvis)", f"{REL}/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2", 17,
           "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx", "Listens for \"Hey Jarvis\" on this PC, very low power.")
ASR = {
    "tiny": Pack("voice:asr:moonshine-tiny", "Speech recognition (fast)", f"{REL}/asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2", 107,
                 "encode.int8.onnx", "Moonshine tiny: instant, good for commands (English)."),
    "base": Pack("voice:asr:moonshine-base", "Speech recognition (accurate)", f"{REL}/asr-models/sherpa-onnx-moonshine-base-en-int8.tar.bz2", 250,
                 "encode.int8.onnx", "Moonshine base: better with accents, names and noise (English)."),
}
VOICES = {
    "alan": Pack("voice:tts:alan", "Voice: Alan (British)", f"{REL}/tts-models/vits-piper-en_GB-alan-medium.tar.bz2", 67, "en_GB-alan-medium.onnx",
                 "A calm British male voice - the default Jarvis voice."),
    "northern": Pack("voice:tts:northern", "Voice: Northern English", f"{REL}/tts-models/vits-piper-en_GB-northern_english_male-medium.tar.bz2", 67,
                     "en_GB-northern_english_male-medium.onnx", "British male, warmer."),
    "ryan": Pack("voice:tts:ryan", "Voice: Ryan (American)", f"{REL}/tts-models/vits-piper-en_US-ryan-medium.tar.bz2", 67, "en_US-ryan-medium.onnx",
                 "American male."),
}

# "HEY JARVIS" etc. as the keyword model's BPE tokens (computed once with its bpe.model, so no sentencepiece package is needed at run time).
KEYWORD_TOKENS = {
    "hey_jarvis": "▁HE Y ▁JA R VI S",
    "ok_jarvis": "▁O K ▁JA R VI S",
    "hi_jarvis": "▁HI ▁JA R VI S",
    "jarvis": "▁JA R VI S",
}
SENSITIVITY = {"low": (1.5, 0.35), "medium": (2.0, 0.25), "high": (2.5, 0.15)}      # (boost, threshold)


def _resolver(p: Pack):
    return lambda: ("1", [(p.url, p.url.rsplit("/", 1)[-1])])


def register():
    for p in [KWS, *ASR.values(), *VOICES.values()]:
        if C.manager.get(p.id) is None:
            C.manager.register(C.ArchiveComponent(id=p.id, title=p.title, group="Voice", kind="model", size_mb=p.size_mb, description=p.blurb,
                                                  resolve=_resolver(p), exe_names=(p.marker,)))


_dirs = {}


def _dir(p: Pack):
    """The folder holding the pack's model files, or None when it isn't installed (cached: the voice packs hold thousands of small files)."""
    comp = C.manager.get(p.id)
    if comp is None or p.id not in C.manifest():
        _dirs.pop(p.id, None)
        return None
    hit = _dirs.get(p.id)
    if hit is not None and (hit / p.marker).is_file():
        return hit
    f = C.find_file(comp.dir(), p.marker) if comp.dir().exists() else None
    if f is None:
        return None
    _dirs[p.id] = Path(f).parent
    return _dirs[p.id]


_lib = None


def lib():
    """The sherpa_onnx module, or None (not installed / too new for Piper voices: then only wake word and recognition are used)."""
    global _lib
    if _lib is None:
        try:
            import sherpa_onnx
            _lib = sherpa_onnx
        except Exception as e:
            log.info("sherpa-onnx not available: %s", e)
            _lib = False
    return _lib or None


def tts_supported() -> bool:
    s = lib()
    if s is None:
        return False
    try:
        major = int(str(getattr(s, "__version__", "1")).split(".")[0])
    except ValueError:
        major = 1
    return major < 2


def asr_size() -> str:
    v = Config.get("FastSTTModel", "tiny").lower()
    return v if v in ASR else "tiny"


def voice_name() -> str:
    v = Config.get("JarvisVoice", "alan").lower()
    return v if v in VOICES else "alan"


def required_ids(parts=("kws", "asr", "tts")) -> list:
    out = []
    if "kws" in parts:
        out.append(KWS.id)
    if "asr" in parts:
        out.append(ASR[asr_size()].id)
    if "tts" in parts and tts_supported():
        out.append(VOICES[voice_name()].id)
    return out


def kws_ready() -> bool:
    return lib() is not None and _dir(KWS) is not None


def asr_ready() -> bool:
    return lib() is not None and _dir(ASR[asr_size()]) is not None


def tts_ready() -> bool:
    return tts_supported() and _dir(VOICES[voice_name()]) is not None


def _threads() -> int:
    return max(1, min(4, (os.cpu_count() or 4) // 2))


# ================================================================================================ wake word
def keywords_text(names=None, sensitivity: str = None) -> str:
    boost, thr = SENSITIVITY.get((sensitivity or Config.get("WakeSensitivity", "medium")).lower(), SENSITIVITY["medium"])
    names = names or list(KEYWORD_TOKENS)
    return "".join(f"{KEYWORD_TOKENS[n]} :{boost} #{thr} @{n}\n" for n in names if n in KEYWORD_TOKENS)


class Kws:
    """Same interface as the other wake engines (Backend/voice/Wake.py): start() -> bool, process(int16 frame) -> bool, stop()."""

    def __init__(self, model_dir: Path = None, sensitivity: str = None):
        self.model_dir = model_dir
        self.sensitivity = sensitivity
        self.spotter = self.stream = None
        self.last = ""

    def start(self) -> bool:
        s = lib()
        d = self.model_dir or _dir(KWS)
        if s is None or d is None:
            return False
        try:
            kw = Config.DATA_DIR / "Voice" / "keywords.txt"
            kw.parent.mkdir(parents=True, exist_ok=True)
            kw.write_text(keywords_text(sensitivity=self.sensitivity), encoding="utf-8")
            pick = lambda base: str(next(iter(sorted(d.glob(base + "*.int8.onnx"))), d / (base + ".onnx")))       # noqa: E731
            self.spotter = s.KeywordSpotter(tokens=str(d / "tokens.txt"), encoder=pick("encoder"), decoder=pick("decoder"), joiner=pick("joiner"),
                                            keywords_file=str(kw), num_threads=1, provider="cpu")
            self.stream = self.spotter.create_stream()
            return True
        except Exception as e:
            log.warning("sherpa wake word failed to start: %s", e)
            self.spotter = None
            return False

    def process(self, frame) -> bool:
        if self.spotter is None:
            return False
        x = np.asarray(frame)
        if x.dtype != np.float32:
            x = x.astype(np.float32) / 32768.0
        self.stream.accept_waveform(RATE, x)
        hit = False
        while self.spotter.is_ready(self.stream):
            self.spotter.decode_stream(self.stream)
            r = self.spotter.get_result(self.stream)
            if r:
                self.last, hit = r, True
                self.spotter.reset_stream(self.stream)
        return hit

    def stop(self):
        self.spotter = self.stream = None


# ================================================================================================ speech recognition
_asr = None
_asr_key = None
_asr_lock = threading.Lock()


def _recognizer():
    global _asr, _asr_key
    p = ASR[asr_size()]
    d = _dir(p)
    if d is None or lib() is None:
        return None
    if _asr is None or _asr_key != str(d):
        s = lib()
        _asr = s.OfflineRecognizer.from_moonshine(preprocessor=str(d / "preprocess.onnx"), encoder=str(d / "encode.int8.onnx"),
                                                  uncached_decoder=str(d / "uncached_decode.int8.onnx"), cached_decoder=str(d / "cached_decode.int8.onnx"),
                                                  tokens=str(d / "tokens.txt"), num_threads=_threads())
        _asr_key = str(d)
    return _asr


def transcribe(pcm: bytes, rate: int = RATE) -> str:
    """int16 mono PCM -> text, offline. Raises RuntimeError when the model isn't there."""
    with _asr_lock:
        rec = _recognizer()
        if rec is None:
            raise RuntimeError("The offline speech model isn't downloaded yet.")
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        st = rec.create_stream()
        st.accept_waveform(rate, np.concatenate([x, np.zeros(int(rate * 0.2), np.float32)]))   # a little tail silence helps the last word
        rec.decode_stream(st)
        return st.result.text.strip()


def warm():
    """Load the models in the background so the first command isn't slower than the rest."""
    def go():
        try:
            if asr_ready():
                _recognizer()
            if tts_ready():
                _engine()
        except Exception as e:
            log.info("voice warm-up failed: %s", e)
    threading.Thread(target=go, daemon=True, name="voice-warm").start()


# ================================================================================================ speech
_tts = None
_tts_key = None
_tts_lock = threading.Lock()


def _engine():
    global _tts, _tts_key
    p = VOICES[voice_name()]
    d = _dir(p)
    if d is None or not tts_supported():
        return None
    if _tts is None or _tts_key != str(d):
        s = lib()
        cfg = s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(
            vits=s.OfflineTtsVitsModelConfig(model=str(d / p.marker), tokens=str(d / "tokens.txt"), data_dir=str(d / "espeak-ng-data")),
            num_threads=_threads()), max_num_sentences=1)
        _tts = s.OfflineTts(cfg)
        _tts_key = str(d)
    return _tts


def synth(text: str, speed: float = None):
    """text -> (float32 samples, sample rate)."""
    with _tts_lock:
        eng = _engine()
        if eng is None:
            raise RuntimeError("The offline voice isn't downloaded yet.")
        sp = speed if speed is not None else float(Config.get("JarvisVoiceSpeed", "1.05") or 1.05)
        t0 = time.time()
        a = eng.generate(text, sid=0, speed=sp)
        x = np.asarray(a.samples, dtype=np.float32)
        if not len(x):
            raise RuntimeError("The voice produced no audio.")
        log.debug("piper: %.2fs for %.1fs of speech", time.time() - t0, len(x) / a.sample_rate)
        return x, a.sample_rate


def synth_to_wav(text: str, path: Path) -> Path:
    x, sr = synth(text)
    pcm = (np.clip(x, -1, 1) * 32767).astype(np.int16)
    path = Path(path)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


register()
