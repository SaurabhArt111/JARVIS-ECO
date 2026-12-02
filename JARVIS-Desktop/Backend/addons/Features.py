# -*- coding: utf-8 -*-
r"""Optional features and what they need. Turn a feature on and Jarvis downloads, installs and configures everything it requires - models,
helper programs, Python add-ons - without you installing anything by hand. Every piece is a component (Backend/addons/Components.py), so it can also be
updated or removed on its own from Settings > Local AI & Add-ons.

    local_ai   Jarvis' own offline AI           engine (CPU / Vulkan / CUDA for this PC) + the small fast model
    smart_ai   Smarter offline conversations    the bigger model recommended for this PC
    voice      Fast offline voice               sherpa-onnx wake word + Moonshine recognition + Piper voice (Backend/voice/Sherpa.py)
    whisper    Offline speech recognition       whisper.cpp + a Whisper model
    wake       Offline wake word                three small ONNX models (3.7 MB) run by Jarvis itself - no Python add-on
    porcupine  Porcupine wake word              pvporcupine (Python add-on; needs a free access key)

Automatic: on the very first start Jarvis downloads its own AI (engine + the Quick model) in the background - nothing to click. When an AI
engine finishes installing and no model is there, the Quick model follows by itself. Otherwise a download starts only when a feature goes from
Off to On (a switch, a voice command) - so a component you removed on purpose stays removed.
"""
import threading
from dataclasses import dataclass, field

from Backend.addons import Components as C
from Backend.core import Config
from Backend.core.Config import log

_ON = ("on", "true", "1", "yes")
listeners = []                     # callbacks(feature_id, event, text) - event: "ready" | "failed" | "progress"; called from worker threads


def _emit(fid, event, text=""):
    for cb in list(listeners):
        try:
            cb(fid, event, text)
        except Exception:
            log.debug("feature listener failed", exc_info=True)


@dataclass
class Feature:
    id: str
    title: str
    description: str
    group: str
    settings_on: dict = field(default_factory=dict)         # what to save when it is switched on
    settings_off: dict = field(default_factory=dict)
    is_on: object = None                                     # callable -> bool
    needs: object = None                                     # callable -> [component ids]
    why_not: object = None                                   # callable -> "" or a reason it cannot be used here
    after: object = None                                     # callable run when it became ready (re-open the microphone ...)

    def enabled(self, values: dict = None) -> bool:
        """Is it switched on - in the saved settings, or in `values` (a settings dict, to compare before / after a save)."""
        if values is None:
            return bool(self.is_on(Config.get))
        return bool(self.is_on(lambda k, d="": d if values.get(k) in (None, "") else str(values.get(k))))

    def components(self) -> list:
        return [i for i in (self.needs() if self.needs else []) if C.manager.get(i) is not None]

    def missing(self) -> list:
        return [i for i in self.components() if not C.manager.get(i).installed()]

    def ready(self) -> bool:
        return not self.missing()

    def blocked(self) -> str:
        return self.why_not() if self.why_not else ""

    def size_mb(self) -> int:
        return sum(C.manager.get(i).size_mb for i in self.missing())


# ------------------------------------------------------------------------------------------------ the features
def _local_ai_ids():
    from Backend.ai import LocalLLM as L
    fast = L.selected("fast")
    return [f"engine:llama:{L.base_variant()}", f"model:{fast.id if fast else L.recommend()['fast']}"]


def _smart_ids():
    from Backend.ai import LocalLLM as L
    want = Config.get("LocalSmartModel", "").strip() or L.recommend().get("smart")
    if not want:
        return []
    m = L.find_model(want)
    variant = L.choose_variant() if (m is None or m.params_b >= 1.5) else L.base_variant()     # a bigger model is worth the graphics-card build
    gpu_ok = variant == "cpu" or (C.manager.get(f"engine:llama:{variant}") is not None and C.manager.get(f"engine:llama:{variant}").installed())
    return [f"model:{want}"] + ([] if gpu_ok else [f"engine:llama:{variant}"])


def _smart_why():
    from Backend.ai import LocalLLM as L
    return "" if (Config.get("LocalSmartModel", "").strip() or L.recommend().get("smart")) else "This PC has too little memory for a bigger model - the small one is the best fit."


def _whisper_ids():
    from Backend.voice import WhisperLocal as W
    return W.required_ids()


def _pip_ids(cid):
    return lambda: [cid]


hooks = {"audio": None}            # set by the Engine to AudioHub.reload: re-open the microphone with the new speech / wake engine


def _after_audio():
    fn = hooks.get("audio")
    if fn:
        try:
            fn()
        except Exception:
            log.debug("audio reload failed", exc_info=True)


def _voice_ids():
    from Backend.voice import Sherpa
    return Sherpa.required_ids()


def _voice_why():
    from Backend.voice import Sherpa
    return "" if Sherpa.lib() is not None else "The sherpa-onnx package is missing (pip install \"sherpa-onnx<2\"); it is included in the JARVIS.exe build."


def _after_voice():
    from Backend.voice import Sherpa
    Sherpa.warm()
    _after_audio()


def voice_auto_setup() -> list:
    """Called once at start-up: the first time, the fast offline voice (wake word + recognition + Piper voice, about 190 MB) is fetched in the
    background. Jarvis keeps using Google / edge-tts until it is ready, then switches by itself."""
    if Config.get("VoiceSetup", "") == "done" or Config.get("VoiceAutoSetup", "On").lower() in ("off", "false", "0", "no"):
        return []
    f = get("voice")
    if f is None or f.blocked() or not f.enabled():
        return []
    Config.save({"VoiceSetup": "done"})
    if f.ready():
        return []
    log.info("first start: downloading the fast offline voice in the background")
    return C.manager.ensure(f.missing())


def _build():
    from Backend.ai import LocalLLM as L
    return [
        Feature("local_ai", "Offline AI", "Jarvis' own small AI model runs on this PC: system commands, notes and quick answers work offline and nothing is sent anywhere.",
                "AI", {"LocalAI": "On"}, {"LocalAI": "Off"}, lambda g: g("LocalAI", "On").lower() in _ON, _local_ai_ids),
        Feature("smart_ai", "Smarter offline conversations", "A larger model for real conversations and reasoning, picked to fit this PC. Optional - bigger download, more memory.",
                "AI", {}, {"LocalSmartModel": ""}, lambda g: bool(g("LocalSmartModel", "").strip()), _smart_ids, _smart_why),
        Feature("voice", "Fast offline voice", "Jarvis' own wake word, speech recognition and voice on this PC: answers start instantly, nothing is sent to Google, works offline.",
                "Voice", {"STTEngine": "auto", "WakeEngine": "auto", "TTSEngine": "auto"}, {"STTEngine": "google", "WakeEngine": "speech", "TTSEngine": "edge"},
                lambda g: g("STTEngine", "auto").lower() in ("auto", "fast"), _voice_ids, _voice_why, _after_voice),
        Feature("whisper", "Offline speech recognition", "Understands your voice on this PC with Whisper instead of sending short clips to Google.",
                "Voice", {"STTEngine": "whisper"}, {"STTEngine": "google"}, lambda g: g("STTEngine", "google").lower() == "whisper", _whisper_ids, None, _after_audio),
        Feature("wake", "Offline wake word", "Listens for \"Jarvis\" with a tiny on-device model (very low power) instead of speech recognition.",
                "Voice", {"WakeEngine": "openwakeword"}, {"WakeEngine": "auto"}, lambda g: g("WakeEngine", "auto").lower() == "openwakeword",
                _pip_ids(WAKE_ID), None, _after_audio),
        Feature("porcupine", "Porcupine wake word", "Picovoice's wake word engine. Needs a free access key from picovoice.ai.",
                "Voice", {"WakeEngine": "porcupine"}, {"WakeEngine": "auto"}, lambda g: g("WakeEngine", "auto").lower() == "porcupine",
                _pip_ids("pip:pvporcupine"), lambda: "" if Config.get("PicovoiceAccessKey") else "Add your Picovoice access key in Settings > Voice first.", _after_audio),
    ]


_features = None


def features() -> list:
    global _features
    if _features is None:
        _features = _build()
    return _features


def get(fid: str):
    return next((f for f in features() if f.id == fid), None)


WAKE_ID = "wake:hey-jarvis"


def register_addons():
    """Downloadable add-ons: the offline wake word models (run by Jarvis with ONNX Runtime, Backend/voice/OnnxWake.py) and the Porcupine
    Python package (runs from source only)."""
    from Backend.voice import OnnxWake
    C.manager.register(C.FilesComponent(id=WAKE_ID, title="Offline wake word (Hey Jarvis)", group="Voice", kind="model", size_mb=4,
                                        description="Three tiny models from the openWakeWord project that listen for \"Hey Jarvis\" on this PC.",
                                        files=[(OnnxWake.RELEASE + f, f) for f in OnnxWake.FILES], meta={"version": "0.5.1"}))
    C.manager.register(C.PipComponent(id="pip:pvporcupine", title="Porcupine", group="Add-ons", kind="pip", description="Picovoice wake word engine.",
                                      size_mb=5, package="pvporcupine", import_name="pvporcupine"))


register_addons()
try:
    from Backend.voice import Sherpa as _Sherpa          # registers the voice packs as components
except Exception as _e:                                    # numpy missing etc.: the rest of Jarvis still works
    log.info("voice packs not registered: %s", _e)


def status(f: Feature) -> dict:
    miss = f.missing()
    busy = [i for i in f.components() if C.manager.busy(i)]
    err = next((C.manager.tasks[i].error for i in f.components() if i in C.manager.tasks and C.manager.tasks[i].state == "error"), "")
    return {"id": f.id, "title": f.title, "description": f.description, "group": f.group, "enabled": f.enabled(), "ready": f.ready(),
            "missing": miss, "busy": bool(busy), "error": err, "size_mb": f.size_mb(), "blocked": f.blocked(),
            "state": "downloading" if busy else ("error" if err and miss else ("ready" if f.ready() and f.enabled() else "needs download" if f.enabled() else "off"))}


# ------------------------------------------------------------------------------------------------ switching on / off
_watch_lock = threading.Lock()
_watching = set()


def _listener(task):
    if task.state not in ("done", "error", "cancelled"):
        return
    if task.state == "done" and task.cid.startswith("engine:llama:"):
        _model_follows_engine()
    for f in features():
        if task.cid in f.components() and f.enabled():
            if task.state == "done" and f.ready():
                _emit(f.id, "ready", f"{f.title} is ready.")
                try:
                    if f.after:
                        f.after()
                except Exception:
                    log.debug("after-hook failed", exc_info=True)
            elif task.state == "error":
                _emit(f.id, "failed", task.error)


def _model_follows_engine():
    """The AI engine was just installed: without a model it can do nothing, so the Quick model is fetched right away."""
    try:
        from Backend.ai import LocalLLM as L
        if Config.flag("LocalAI", True) and not L.installed_models():
            cid = f"model:{L.DEFAULT_FAST}"
            if not C.manager.busy(cid):
                log.info("AI engine installed - fetching the Quick model")
                C.manager.install(cid)
    except Exception:
        log.debug("could not start the Quick model download", exc_info=True)


def _hook_manager():
    if _listener not in C.manager.listeners:
        C.manager.listeners.append(_listener)


_hook_manager()


def provision(f: Feature, wait: bool = False) -> list:
    """Start downloading everything the feature still needs. Returns the started tasks."""
    why = f.blocked()
    if why:
        _emit(f.id, "failed", why)
        return []
    ids = f.missing()
    if not ids:
        if f.after:
            try:
                f.after()
            except Exception:
                pass
        _emit(f.id, "ready", f"{f.title} is ready.")
        return []
    _hook_manager()
    log.info("feature %s: installing %s", f.id, ", ".join(ids))
    return C.manager.ensure(ids, wait=wait)


def enable(fid: str, wait: bool = False) -> tuple:
    """Switch a feature on and fetch what it needs. Returns (ok, message)."""
    f = get(fid)
    if f is None:
        return False, "Unknown feature."
    why = f.blocked()
    if why:
        return False, why
    updates = dict(f.settings_on)
    if fid == "smart_ai":
        from Backend.ai import LocalLLM as L
        updates["LocalSmartModel"] = Config.get("LocalSmartModel", "").strip() or L.recommend().get("smart") or ""
    Config.save(updates)
    tasks = provision(f, wait)
    if tasks:
        return True, f"Downloading {f.title.lower()} (about {f.size_mb()} MB) - I'll tell you when it's ready."
    return True, f"{f.title} is on."


def disable(fid: str) -> tuple:
    f = get(fid)
    if f is None:
        return False, "Unknown feature."
    Config.save(f.settings_off)
    if f.after:
        try:
            f.after()
        except Exception:
            pass
    return True, f"{f.title} is off. The downloaded files stay until you remove them in Settings > Local AI & Add-ons."


def on_settings_changed(old: dict, new: dict) -> list:
    """Call after the user saved settings: every feature that went from Off to On starts its downloads. Returns the ids provisioned."""
    started = []
    for f in features():
        try:
            was, now = f.enabled(old), f.enabled(new)
        except Exception:
            continue
        if now and (not was or f.id == "voice") and not f.ready() and not f.blocked():      # voice: a new voice / model size was picked
            provision(f)
            started.append(f.id)
    return started


# ------------------------------------------------------------------------------------------------ first run
def first_run_plan() -> dict:
    """What the first-run offer would install: the engine for this PC and the small fast model."""
    ids = _local_ai_ids()
    comps = [C.manager.get(i) for i in ids]
    return {"ids": ids, "size_mb": sum(c.size_mb for c in comps if c is not None and not c.installed()), "titles": [c.title for c in comps if c is not None]}


def auto_setup() -> list:
    """Called once at start-up: the first time Jarvis runs, its own AI is downloaded without asking (about 430 MB, in the background).
    Returns the started tasks ([] when there is nothing to do or it was done / declined before)."""
    if not first_run_needed() or not Config.flag("LocalAI", True) or Config.get("LocalAutoSetup", "On").lower() in ("off", "false", "0", "no"):
        return []
    log.info("first start: downloading Jarvis' own AI in the background")
    return run_first_run()


def use_ollama(progress=lambda pct, text: None) -> tuple:
    """Make Ollama (whose programs are signed, so Smart App Control usually lets them run) Jarvis' local engine: start it and fetch the small
    model that reads commands. Returns (ok, message). Blocking - call it from a worker thread."""
    from Backend.ai import LLM
    p = LLM.PROVIDERS["ollama"]
    if not p.exe() and not p.running(True):
        return False, "Ollama isn't installed. Get it from ollama.com/download (its installer is signed), then press this again."
    if not p.start(15.0):
        return False, "Ollama is installed but didn't start. Open it once from the Start menu, then press this again."
    Config.save({"UseOllama": "On"})
    want = Config.get("OllamaFastModel", "qwen2.5:0.5b")
    if want in p.discover(True):
        return True, "Ollama is ready - Jarvis uses it to understand your commands."
    ok, msg = p.pull(want, progress)
    return ok, ("Ollama is ready - Jarvis uses it to understand your commands." if ok else msg)


def first_run_needed() -> bool:
    """True once: nothing local is installed and the user has not answered the offer yet."""
    if Config.get("LocalSetup", "") in ("done", "skipped"):
        return False
    try:
        from Backend.ai import LocalLLM as L
        if L.engine.configured():
            Config.save({"LocalSetup": "done"})
            return False
    except Exception:
        return False
    return True


def run_first_run(wait: bool = False) -> list:
    plan = first_run_plan()
    Config.save({"LocalSetup": "done", "LocalAI": "On"})
    return C.manager.ensure(plan["ids"], wait=wait)


def skip_first_run() -> None:
    Config.save({"LocalSetup": "skipped"})
