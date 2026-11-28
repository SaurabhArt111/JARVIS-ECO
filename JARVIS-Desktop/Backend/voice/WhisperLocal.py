# -*- coding: utf-8 -*-
r"""Offline speech recognition without Python packages: whisper.cpp, managed by Jarvis.

    engine   whisper.cpp's `whisper-server` (a small program Jarvis downloads from the official release), started on 127.0.0.1 only when you speak and
             stopped after two idle minutes - the same mechanism as the local AI (Backend/ai/Runner.py)
    models   ggml Whisper models from Hugging Face: tiny (75 MB) ... small (466 MB), English-only or multilingual, each its own removable download
    use      Settings > Voice > Speech recognition: Whisper  ->  Jarvis downloads whatever is missing (Backend/addons/Features.py)

If the server program is missing but `whisper-cli` is there, that is used instead (slower: it loads the model for every sentence).
"""
import io
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import requests

from Backend.addons import Components as C
from Backend.core import Config
from Backend.ai import Runner
from Backend.core.Config import log

HF = os.environ.get("JARVIS_HF_BASE", "https://huggingface.co")
HF_MIRROR = "https://hf-mirror.com"
REPO = "ggml-org/whisper.cpp"
HF_REPO = "ggerganov/whisper.cpp"
IS_WIN = sys.platform == "win32"
ENGINE_ID = "engine:whisper"


@dataclass(frozen=True)
class WhisperModel:
    name: str            # as used in the WhisperModel setting: tiny.en, base.en, small.en, base, small ...
    size_mb: int
    blurb: str

    @property
    def id(self) -> str:
        return f"stt:whisper:{self.name}"

    @property
    def file(self) -> str:
        return f"ggml-{self.name}.bin"


MODELS = [
    WhisperModel("tiny.en", 75, "Fastest, fine for clear speech in English."),
    WhisperModel("base.en", 142, "The default: fast and accurate enough for commands (English)."),
    WhisperModel("small.en", 466, "More accurate, also with an accent or noise (English). Needs a stronger PC."),
    WhisperModel("base", 142, "Understands many languages, base accuracy."),
    WhisperModel("small", 466, "Understands many languages, better accuracy."),
]
BY_NAME = {m.name: m for m in MODELS}
DEFAULT_MODEL = "base.en"


def pick_asset(names, platform: str = None) -> list:
    """The whisper.cpp release file for this system (CPU build; GPU builds are larger and Whisper is fast enough without)."""
    platform = platform or ("win" if IS_WIN else "linux")
    out = []
    for n in names:
        low = n.lower()
        if not (low.endswith(".zip") or low.endswith(".tar.gz")) or re.search(r"cublas|cuda|blas|openvino|vulkan|sycl|rocm|hip|win32|arm|android|ios|xcframework|src|source|java|jni|\.jar", low):
            continue
        if platform == "win" and re.search(r"win.*(x64|amd64)|bin-x64", low):
            out.append(n)
        elif platform == "linux" and "linux" in low and re.search(r"x64|amd64|x86_64", low):
            out.append(n)
    out.sort(key=lambda n: (0 if "cpu" in n.lower() else 1, 0 if "bin" in n.lower() else 1, len(n)))
    return out[:1]


def _engine_component() -> C.ArchiveComponent:
    def resolve():
        tag, files = C.find_release(REPO, pick_asset)
        if not files:
            raise C.ComponentError("The recent whisper.cpp releases have no download for this system.")
        return tag, files
    return C.ArchiveComponent(id=ENGINE_ID, title="Speech recognition engine (whisper.cpp)", group="Voice", kind="engine",
                              description="The small program that turns your voice into text on this PC. Downloaded once; no Python needed.", size_mb=10,
                              resolve=resolve, exe_names=("whisper-server.exe", "whisper-server", "server.exe", "whisper-cli.exe", "whisper-cli", "main.exe"))


def _model_component(m: WhisperModel) -> C.Component:
    return C.DownloadComponent(id=m.id, title=f"Whisper {m.name}", group="Voice", kind="model", description=m.blurb, size_mb=m.size_mb,
                               url=f"{HF}/{HF_REPO}/resolve/main/{m.file}", alt_urls=[f"{HF_MIRROR}/{HF_REPO}/resolve/main/{m.file}"], filename=m.file,
                               meta={"version": m.name})


def _factory():
    return [_engine_component()] + [_model_component(m) for m in MODELS]


C.manager.add_factory(_factory)


def model_name() -> str:
    n = Config.get("WhisperModel", DEFAULT_MODEL).strip()
    return n if n in BY_NAME else DEFAULT_MODEL


def required_ids() -> list:
    return [ENGINE_ID, BY_NAME[model_name()].id]


def ready() -> bool:
    """Engine and the chosen model are installed."""
    return all((C.manager.get(i) is not None and C.manager.get(i).installed()) for i in required_ids())


def _paths():
    eng = C.manager.get(ENGINE_ID)
    mod = C.manager.get(BY_NAME[model_name()].id)
    if eng is None or mod is None or not eng.installed() or not mod.installed():
        return None, None
    return eng.exe(), mod.path()


def wav_bytes(pcm: bytes, rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


_NOISE = re.compile(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*|♪+", re.I)               # [BLANK_AUDIO] (silence) [Music] *cough* ♪
_server = None
_lock = threading.Lock()


def _threads() -> int:
    n = os.cpu_count() or 4
    return max(2, min(4, n // 2))


def _get_server(exe: Path, model: Path) -> Runner.ManagedServer:
    global _server
    with _lock:
        if _server is not None and _server.exe == Path(exe) and getattr(_server, "model", None) == str(model):
            return _server
        if _server is not None:
            _server.stop()
        s = Runner.ManagedServer("whisper", exe, lambda port: ["-m", str(model), "--host", "127.0.0.1", "--port", str(port), "-t", str(_threads()), "-l",
                                                              "en" if model.name.endswith(".en.bin") else (Config.get("InputLanguage", "auto") or "auto")],
                                 ready_path="/", idle_s=120, ready_timeout=90)
        s.model = str(model)
        _server = s
        return s


def clean_text(text: str) -> str:
    text = _NOISE.sub(" ", text or "")
    return re.sub(r"\s+", " ", text).strip()


def transcribe(pcm: bytes, rate: int = 16000) -> str:
    """Speech -> text with the installed whisper.cpp. Raises RuntimeError when it is not installed or fails (the caller then falls back)."""
    exe, model = _paths()
    if exe is None:
        raise RuntimeError("Whisper is not installed yet.")
    wav = wav_bytes(pcm, rate)
    if "server" in exe.name.lower():
        s = _get_server(exe, model)
        try:
            s.start()
            s.busy += 1
            try:
                r = requests.post(s.base + "/inference", files={"file": ("speech.wav", wav, "audio/wav")},
                                  data={"response_format": "json", "temperature": "0.0"}, timeout=60)
            finally:
                s.busy -= 1
                s.touch()
        except Runner.ServerError as e:
            raise RuntimeError(str(e))
        except requests.RequestException as e:
            raise RuntimeError(f"Whisper did not answer ({e.__class__.__name__}).")
        if r.status_code != 200:
            raise RuntimeError(f"Whisper returned an error ({r.status_code}).")
        try:
            return clean_text(r.json().get("text", ""))
        except ValueError:
            return clean_text(r.text)
    # command-line fallback
    with tempfile.TemporaryDirectory(prefix="jarvis_stt_") as d:
        f = Path(d) / "speech.wav"
        f.write_bytes(wav)
        cmd = [str(exe), "-m", str(model), "-f", str(f), "-nt", "-np", "-t", str(_threads()), "-l", "en" if model.name.endswith(".en.bin") else "auto"]
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=90, cwd=str(exe.parent), creationflags=0x08000000 if IS_WIN else 0)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError(f"Whisper could not run ({e.__class__.__name__}).")
        if out.returncode != 0:
            raise RuntimeError("Whisper stopped with an error.")
        return clean_text(out.stdout)


def unload() -> None:
    global _server
    with _lock:
        s, _server = _server, None
    if s is not None:
        s.stop()
