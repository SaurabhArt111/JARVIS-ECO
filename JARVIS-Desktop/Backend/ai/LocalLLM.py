# -*- coding: utf-8 -*-
r"""Jarvis' own local AI: no Ollama, no other application, no account, nothing leaves the PC.

    engine      the llama.cpp runtime (a small program Jarvis downloads by itself - processor, Vulkan (any graphics card) or CUDA (NVIDIA)),
                started and stopped by Jarvis on 127.0.0.1 only, see Backend/ai/Runner.py
    models      three choices, nothing bigger than 3 billion parameters - answers must come quickly:
                  Quick     Qwen2.5 0.5B  (400 MB)  installed automatically; understands every command, runs on 2 GB of memory and an old i3
                  Balanced  Qwen2.5 1.5B  (1.1 GB)  better conversation, 4 GB of memory or more
                  Smart     Qwen2.5 3B    (2.1 GB)  best conversation and reasoning, 8 GB of memory or more
                (any other GGUF file can still be added by hand on the Local AI page)
    roles       "fast"  the Quick model reads every request and turns it into commands (Backend/ai/Interpreter.py)
                "smart" the bigger model, when installed, holds conversations; without it the Quick model talks too
    resources   a model is loaded when needed and unloaded after a few idle minutes; small context and batch on small PCs; helpers run at lower
                priority than the interface; the graphics card is used only for models that benefit from it
"""
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from Backend.addons import Components as C
from Backend.core import Config
from Backend.ai import Runner
from Backend.core.Config import log

HF = os.environ.get("JARVIS_HF_BASE", "https://huggingface.co")
HF_MIRROR = "https://hf-mirror.com"
LLAMA_REPO = "ggml-org/llama.cpp"
IS_WIN = sys.platform == "win32"


class LocalError(Exception):
    def __init__(self, message, kind="error"):
        super().__init__(message)
        self.user_message, self.kind = message, kind


# ------------------------------------------------------------------------------------------------ the models
@dataclass(frozen=True)
class Model:
    id: str
    name: str
    repo: str
    file: str
    params_b: float                  # billions of parameters
    size_mb: int                     # download size (rough)
    ctx_k: int = 8                   # context the model was trained for, in thousands of tokens
    quant: str = "Q4_K_M"
    tools: bool = False              # understands function calling through its chat template
    roles: tuple = ("fast",)
    min_ram_gb: float = 2.0
    blurb: str = ""

    @property
    def params(self) -> str:
        return f"{self.params_b * 1000:.0f}M" if self.params_b < 1 else f"{self.params_b:g}B"

    @property
    def tier(self) -> str:
        return "Tiny" if self.params_b < 0.3 else "Fast" if self.params_b < 1 else "Balanced" if self.params_b < 2.5 else "Smart" if self.params_b < 5 else "Heavy"


CATALOG = [
    Model("qwen2.5-0.5b", "Quick · Qwen2.5 0.5B", "Qwen/Qwen2.5-0.5B-Instruct-GGUF", "qwen2.5-0.5b-instruct-q4_k_m.gguf", 0.5, 400, 32, "Q4_K_M", True, ("fast",), 1.5,
          "Installed automatically. Understands your commands in a blink, even with speech slips. Runs on 2 GB of memory."),
    Model("qwen2.5-1.5b", "Balanced · Qwen2.5 1.5B", "Qwen/Qwen2.5-1.5B-Instruct-GGUF", "qwen2.5-1.5b-instruct-q4_k_m.gguf", 1.5, 1100, 32, "Q4_K_M", True, ("smart",), 4.0,
          "Clearly better conversations, still quick. For PCs with 4 GB of memory or more."),
    Model("qwen2.5-3b", "Smart · Qwen2.5 3B", "Qwen/Qwen2.5-3B-Instruct-GGUF", "qwen2.5-3b-instruct-q4_k_m.gguf", 3.1, 2100, 32, "Q4_K_M", True, ("smart",), 6.0,
          "The best offline conversations and reasoning. For PCs with 8 GB of memory or more."),
]
BY_ID = {m.id: m for m in CATALOG}
DEFAULT_FAST = "qwen2.5-0.5b"


def model_url(m: Model, base: str = None) -> str:
    return f"{base or HF}/{m.repo}/resolve/main/{m.file}"


class HFModelComponent(C.DownloadComponent):
    """A catalog model. If the file name on Hugging Face differs from the catalog (they rename files now and then) the repo is searched for it."""

    def install(self, progress, cancel):
        try:
            return super().install(progress, cancel)
        except C.ComponentError as e:
            if "not found" not in str(e):
                raise
        repo, want = self.meta["repo"], self.filename.lower()
        try:
            names = [s["rfilename"] for s in C.get_json(f"{HF}/api/models/{repo}").get("siblings", []) if s["rfilename"].lower().endswith(".gguf")]
        except Exception:
            raise C.ComponentError(f"{self.title} was not found on Hugging Face.")
        quant = self.meta.get("quant", "").lower()
        pick = next((n for n in names if n.lower() == want), None) or next((n for n in names if quant and quant in n.lower() and "-of-" not in n.lower()), None)
        if not pick:
            raise C.ComponentError(f"{self.title}: the repository has no matching file any more.")
        self.url, self.alt_urls = f"{HF}/{repo}/resolve/main/{pick}", []
        return super().install(progress, cancel)


def _model_component(m: Model) -> C.Component:
    return HFModelComponent(id=f"model:{m.id}", title=f"{m.name}", group="AI models", description=m.blurb, size_mb=m.size_mb, kind="model",
                            url=model_url(m), alt_urls=[model_url(m, HF_MIRROR)], filename=m.file,
                            meta={"repo": m.repo, "quant": m.quant, "version": m.quant})


# ---- models the user added himself (a .gguf on disk, or a direct download link)
def _custom_path() -> Path:
    return Config.APP_HOME / "custom_models.json"


def custom_models() -> list:
    try:
        v = json.loads(_custom_path().read_text(encoding="utf-8"))
        return v if isinstance(v, list) else []
    except (OSError, ValueError):
        return []


class LocalFileComponent(C.Component):
    """A .gguf that stays where the user keeps it: Jarvis never copies or removes it, 'remove' only forgets it."""

    def __init__(self, cid, title, path, size_mb=0):
        super().__init__(id=cid, title=title, group="AI models", description="Your own model file.", size_mb=size_mb, kind="model", meta={"custom": True})
        self.file = Path(path)

    def installed(self) -> bool:
        return self.file.is_file()

    def size(self) -> int:
        return 0

    def install(self, progress, cancel):
        raise C.ComponentError("This is a model file on your computer - there is nothing to download.")

    def remove(self):
        data = [c for c in custom_models() if f"model:{c.get('id')}" != self.id]
        _custom_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
        refresh_components()


def custom_model_info(cid: str):
    """Model record for a custom id, assuming a general-purpose small model."""
    c = next((x for x in custom_models() if x.get("id") == cid), None)
    if not c:
        return None
    pb = float(c.get("params_b") or 1.0)
    return Model(cid, c.get("name", cid), "", c.get("file", ""), pb, int(c.get("size_mb") or 0), 8, "", bool(c.get("tools", False)),
                 ("fast", "smart") if pb < 2 else ("smart",), max(2.0, pb * 2.2), "Added by you.")


def add_custom_model(path_or_url: str, name: str = "", params_b: float = 1.0, tools: bool = False) -> str:
    """Register your own model. A local .gguf is used in place; an http(s) link is downloaded like any catalog model. Returns the component id."""
    src = path_or_url.strip().strip('"')
    slug = re.sub(r"[^a-z0-9]+", "-", (name or Path(src).stem).lower()).strip("-")[:40] or "custom"
    cid = f"custom-{slug}"
    entry = {"id": cid, "name": name or Path(src).stem, "params_b": params_b, "tools": tools}
    if re.match(r"https?://", src, re.I):
        entry["url"] = src
        entry["file"] = Path(src.split("?")[0]).name or f"{slug}.gguf"
    else:
        if not src.lower().endswith(".gguf") or not Path(src).is_file():
            raise C.ComponentError("Pick an existing .gguf model file, or paste a direct download link.")
        entry["file"] = src
        entry["size_mb"] = round(Path(src).stat().st_size / 1048576)
    data = [c for c in custom_models() if c.get("id") != cid] + [entry]
    _custom_path().parent.mkdir(parents=True, exist_ok=True)
    _custom_path().write_text(json.dumps(data, indent=2), encoding="utf-8")
    refresh_components()
    return f"model:{cid}"


def _custom_components() -> list:
    out = []
    for c in custom_models():
        if c.get("url"):
            out.append(C.DownloadComponent(id=f"model:{c['id']}", title=c["name"], group="AI models", description="Added by you.", kind="model",
                                           url=c["url"], filename=c["file"], size_mb=int(c.get("size_mb") or 0), meta={"custom": True}))
        else:
            out.append(LocalFileComponent(f"model:{c['id']}", c["name"], c["file"], int(c.get("size_mb") or 0)))
    return out


def find_model(mid: str):
    return BY_ID.get(mid) or custom_model_info(mid)


def model_file(mid: str):
    """Path of an installed model's file, or None."""
    comp = C.manager.get(f"model:{mid}")
    if comp is None or not comp.installed():
        return None
    return comp.file if isinstance(comp, LocalFileComponent) else comp.path()


# ------------------------------------------------------------------------------------------------ this PC
@dataclass
class Hardware:
    ram_gb: float = 0.0
    free_gb: float = 0.0
    cores: int = 4                    # physical
    threads: int = 4                  # logical
    avx2: bool = True
    gpus: list = field(default_factory=list)       # {"name", "vendor": nvidia|amd|intel|other, "vram_gb", "discrete"}

    @property
    def best_gpu(self):
        d = [g for g in self.gpus if g.get("discrete")]
        return max(d, key=lambda g: g.get("vram_gb", 0)) if d else None

    def summary(self) -> str:
        g = self.best_gpu
        return (f"{self.ram_gb:.0f} GB memory, {self.cores} cores" + (f", {g['name']}" + (f" ({g['vram_gb']:.0f} GB)" if g.get("vram_gb") else "") if g else ", no dedicated graphics card"))


_hw = None
_DISCRETE = re.compile(r"geforce|rtx|gtx|quadro|tesla|radeon (rx|pro|vii)|\barc\b|a[0-9]{3,4}\b|titan", re.I)


def _run(cmd, timeout=6):
    import subprocess
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=0x08000000 if IS_WIN else 0).stdout
    except Exception:
        return ""


def _probe_gpus() -> list:
    gpus = []
    smi = _run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    for line in smi.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1].replace(".", "").isdigit():
            gpus.append({"name": parts[0], "vendor": "nvidia", "vram_gb": float(parts[1]) / 1024, "discrete": True})
    if IS_WIN:
        out = _run(["powershell", "-NoProfile", "-Command", "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name + '|' + $_.AdapterCompatibility }"], 10)
        for line in out.splitlines():
            if "|" not in line:
                continue
            name, vendor = [x.strip() for x in line.split("|", 1)]
            if not name or any(g["name"] == name for g in gpus) or re.search(r"basic|remote|virtual|microsoft", name, re.I):
                continue
            v = "nvidia" if "nvidia" in (vendor + name).lower() else "amd" if re.search(r"amd|radeon|advanced micro", vendor + name, re.I) else "intel" if "intel" in (vendor + name).lower() else "other"
            if v == "nvidia":
                continue                                         # nvidia-smi already gave the exact figures (or the driver is missing: then it is useless to us)
            gpus.append({"name": name, "vendor": v, "vram_gb": 0.0, "discrete": bool(_DISCRETE.search(name))})
    return gpus


def _cpu_avx2() -> bool:
    if IS_WIN:
        try:
            import ctypes
            return bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))      # PF_AVX2_INSTRUCTIONS_AVAILABLE
        except Exception:
            return True
    try:
        return "avx2" in Path("/proc/cpuinfo").read_text()
    except OSError:
        return True


def hardware(refresh=False) -> Hardware:
    global _hw
    if _hw is not None and not refresh:
        return _hw
    import psutil
    vm = psutil.virtual_memory()
    hw = Hardware(vm.total / 2**30, vm.available / 2**30, psutil.cpu_count(logical=False) or 2, psutil.cpu_count() or 4, _cpu_avx2())
    try:
        hw.gpus = _probe_gpus()
    except Exception:
        log.debug("gpu probe failed", exc_info=True)
    _hw = hw
    return hw


def recommend(hw: Hardware = None) -> dict:
    """Best catalog picks for this PC: {"fast": id, "smart": id or None}."""
    hw = hw or hardware()
    if hw.ram_gb >= 7.5:
        smart = "qwen2.5-3b"
    elif hw.ram_gb >= 3.8:
        smart = "qwen2.5-1.5b"
    else:
        smart = None                    # 2-3 GB: the Quick model does everything
    return {"fast": DEFAULT_FAST, "smart": smart}


def fits(m: Model, hw: Hardware = None) -> str:
    """'' when the model fits this PC comfortably, otherwise why not."""
    hw = hw or hardware()
    if hw.ram_gb < m.min_ram_gb:
        return f"needs about {m.min_ram_gb:g} GB of memory (this PC has {hw.ram_gb:.0f} GB)"
    return ""


# ------------------------------------------------------------------------------------------------ the engine program
VARIANTS = ("cpu", "vulkan", "cuda")
_REJECT = re.compile(r"arm64|aarch64|openvino|sycl|hip|rocm|opencl|kompute|musa|s390|ppc|android|macos|xcframework|cudart|-src|source", re.I)


def pick_engine_assets(names, variant: str, platform: str = None) -> list:
    """Which release files to download for `variant` (cpu | vulkan | cuda). Returns the list of names (the engine zip, plus the CUDA runtime zip)."""
    platform = platform or ("win" if IS_WIN else "linux")
    keep = []
    for n in names:
        low = n.lower()
        if not (low.endswith(".zip") or low.endswith(".tar.gz")):
            continue
        if platform == "win" and not ("win" in low and re.search(r"x64|amd64", low)):
            continue
        if platform == "linux" and not ("ubuntu" in low and re.search(r"x64|amd64", low)):
            continue
        keep.append(n)
    main = [n for n in keep if not _REJECT.search(n)]
    low = lambda n: n.lower()                                               # noqa: E731
    if variant == "vulkan":
        pick = [n for n in main if "vulkan" in low(n)]
    elif variant == "cuda":
        cands = [n for n in main if "cuda" in low(n) or "cu12" in low(n) or "cu13" in low(n)]

        def ver(n):
            m = re.search(r"(?:cuda-?|cu)(\d+)[._]?(\d*)", low(n))
            major, minor = (int(m.group(1)), int(m.group(2) or 0)) if m else (0, 0)
            return (0 if major >= 13 else 1, major if major < 13 else -major, minor)           # prefer 12.x (works with more drivers) over 13
        cands.sort(key=ver, reverse=True)
        pick = cands[:1]
        if pick:
            vtag = re.search(r"(cuda-?\d+\.\d+|cu\d+\.\d+\.\d+|cuda-?\d+)", low(pick[0]))
            rt = [n for n in keep if low(n).startswith("cudart") and (not vtag or vtag.group(1).replace("cuda-", "").replace("cuda", "").replace("cu", "") in low(n).replace("cuda-", "").replace("cu", ""))]
            if not rt:
                rt = [n for n in keep if low(n).startswith("cudart")][:1]
            pick += rt[:1]
    else:
        plain = [n for n in main if not any(w in low(n) for w in ("vulkan", "cuda", "cu12", "cu13"))]
        pref = ("cpu-x64", "avx2", "avx512", "-avx-", "ubuntu-x64", "x64")
        pick = []
        for key in pref:
            pick = [n for n in plain if key in low(n)][:1]
            if pick:
                break
    return pick


def choose_variant(hw: Hardware = None) -> str:
    """cpu | vulkan | cuda for this PC (Local AI page / LocalGPU can override).
    Automatic = Vulkan for any dedicated graphics card (NVIDIA, AMD, Intel Arc): one small download (~60 MB) that works with every driver.
    CUDA (NVIDIA only, ~450 MB, a little faster) is a deliberate choice."""
    pref = Config.get("LocalGPU", "auto").lower()
    if pref in VARIANTS:
        return pref
    if pref == "off":
        return "cpu"
    hw = hw or hardware()
    g = hw.best_gpu
    if g and sys.platform == "win32" and (g.get("vram_gb", 0) == 0 or g.get("vram_gb", 0) >= 2.5):
        return "vulkan"
    return "cpu"


def base_variant() -> str:
    """The engine a first install fetches: the processor build (30 MB) - the small starter model is as quick there - unless a graphics build was chosen."""
    return "cpu" if Config.get("LocalGPU", "auto").lower() in ("auto", "off", "cpu") else choose_variant()


def _engine_component(variant: str) -> C.ArchiveComponent:
    def resolve():
        pin = Config.get(f"LocalEnginePin_{variant}", "").strip()      # a build Windows accepts (see LocalEngine.find_trusted_build)
        if pin:
            tag, assets = C._release_by_tag(LLAMA_REPO, pin)
            want = pick_engine_assets([a[0] for a in assets], variant)
            if want:
                by = dict(assets)
                return tag, [(by[w], w) for w in want]
        return C.find_release(LLAMA_REPO, lambda names: pick_engine_assets(names, variant))
    nice = {"cpu": "Processor (works everywhere)", "vulkan": "Graphics card (Vulkan: AMD, Intel Arc, NVIDIA)", "cuda": "NVIDIA graphics card (CUDA)"}[variant]
    return C.ArchiveComponent(id=f"engine:llama:{variant}", title=f"Local AI engine - {nice}", group="Local AI engine", kind="engine",
                              description="The program that runs the models on this PC (llama.cpp). Downloaded once; updated when you choose.",
                              size_mb={"cpu": 30, "vulkan": 60, "cuda": 450}[variant], resolve=resolve,
                              exe_names=("llama-server.exe", "llama-server"), meta={"variant": variant})


def installed_engine(for_model=None):
    """(variant, component) of the engine to use: the preferred variant if installed, else any installed one.
    A small model (under 1.5 billion parameters) prefers the processor build when it is installed: it is just as quick there, starts at once and
    leaves the graphics card and its memory alone."""
    want = choose_variant()
    if for_model is not None and for_model.params_b < 1.5 and Config.get("LocalGPU", "auto").lower() in ("auto", "off"):
        c = C.manager.get("engine:llama:cpu")
        if c is not None and c.installed():
            want = "cpu"
    order = [want] + [v for v in ("cuda", "vulkan", "cpu") if v != want]
    for v in order:
        c = C.manager.get(f"engine:llama:{v}")
        if c is not None and c.installed():
            return v, c
    return None, None


_comps = {"stamp": None, "list": []}


def refresh_components() -> None:
    """Forget the cached component list (after the user added or removed a model of his own)."""
    _comps["stamp"] = None


def _factory():
    """The components this module offers. Cached - it is asked for many times per request - and rebuilt when custom_models.json changes."""
    try:
        stamp = _custom_path().stat().st_mtime_ns
    except OSError:
        stamp = 0
    if _comps["stamp"] != stamp or not _comps["list"]:
        _comps["list"] = [_engine_component(v) for v in VARIANTS] + [_model_component(m) for m in CATALOG] + _custom_components()
        _comps["stamp"] = stamp
    return _comps["list"]


C.manager.add_factory(_factory)


# ------------------------------------------------------------------------------------------------ choosing models
def installed_models() -> list:
    out = []
    for m in CATALOG + [custom_model_info(c["id"]) for c in custom_models()]:
        if m is not None and model_file(m.id):
            out.append(m)
    return out


def selected(role: str):
    """The model used for 'fast' or 'smart': the one chosen in settings if installed, else the best installed match."""
    cfg = Config.get("LocalFastModel" if role == "fast" else "LocalSmartModel", "").strip()
    if role == "smart" and cfg == "none":
        return None                                  # "Quick model only"
    if cfg and model_file(cfg):
        return find_model(cfg)
    have = [m for m in installed_models() if role in m.roles]
    if role == "fast":
        have = [m for m in have if m.params_b <= 2.0] or have
        have.sort(key=lambda m: (not m.tools, m.params_b))
        return have[0] if have else None
    ok = [m for m in have if not fits(m)]
    ok.sort(key=lambda m: -m.params_b)
    pool = ok or have
    return pool[0] if pool else None


_SIMPLE = re.compile(r"^(please |hey |ok |okay |can you |could you )?(open|close|launch|start|stop|quit|set|turn|switch|mute|unmute|volume|brightness|play|pause|skip|next|previous|"
                     r"resume|screenshot|lock|remind|timer|alarm|minimi[sz]e|maximi[sz]e|snap|move|show|what'?s the time|what time|battery|add|take|increase|decrease|raise|lower)\b", re.I)


def looks_simple(messages) -> bool:
    """A short imperative ('open chrome', 'set a timer for 5 minutes') - the Quick model is enough and answers sooner."""
    for m in reversed(messages or []):
        if m.get("role") == "user":
            text = (m.get("content") or "").strip()
            return len(text.split()) <= 14 and bool(_SIMPLE.match(text))
    return False


def choose(role: str, messages=None, tools: bool = False):
    """Which installed model answers. Commands, background jobs and short requests: the Quick model. Conversation and harder multi-step work:
    the bigger model when it is installed and fits in memory now, else the Quick one."""
    fast, smart = selected("fast"), selected("smart")
    if smart is not None and fast is not None and smart.id == fast.id:
        smart = None
    if smart is not None and fits(smart):
        smart = None
    if role == "interpret":
        # The command reader: the Quick model, or the Balanced 1.5B when it is installed and the PC has room - it understands requests
        # clearly better (still about a second or two). CommandReader = quick | balanced | auto.
        pref = Config.get("CommandReader", "auto").lower()
        bal = find_model("qwen2.5-1.5b")
        if pref != "quick" and bal is not None and model_file(bal.id) and not fits(bal):
            try:
                roomy = hardware().ram_gb >= 6
            except Exception:
                roomy = False
            if pref == "balanced" or roomy:
                return bal
        return fast or smart
    if role in ("decision", "background", "fast") or (tools and looks_simple(messages)):
        order = [fast, smart]
    else:
        order = [smart, fast]
    order = [m for m in order if m is not None]
    if tools:
        order = [m for m in order if m.tools] or order
    return order[0] if order else None


# ------------------------------------------------------------------------------------------------ running models
def _ctx_for(m: Model, hw: Hardware) -> int:
    """Context window: small on small PCs (the memory it needs grows with it)."""
    ctx = 8192 if hw.ram_gb >= 7.5 else 4096 if hw.ram_gb >= 3.5 else 2048
    return min(ctx, m.ctx_k * 1024)


def _batch(hw: Hardware) -> int:
    return 512 if hw.ram_gb >= 6 else 256


def _threads(m: Model, hw: Hardware) -> int:
    cfg = Config.get("LocalThreads", "auto")
    if cfg.isdigit() and int(cfg) > 0:
        return int(cfg)
    if m.params_b <= 1.0:
        return max(2, min(4, hw.cores))                       # small models do not scale: keep the other cores free
    return max(2, min(hw.cores, 8) if hw.cores <= 4 else hw.cores - 1)


def _gpu_layers(m: Model, variant: str, hw: Hardware) -> int:
    if variant == "cpu":
        return 0
    g = hw.best_gpu
    if g and g.get("vram_gb"):
        return 99 if m.size_mb * 1.3 / 1024 <= g["vram_gb"] * 0.9 else (24 if g["vram_gb"] * 0.9 > m.size_mb / 2048 else 0)
    return 99


class LocalEngine:
    def __init__(self):
        self._servers = {}          # model id -> Runner.ManagedServer
        self._lock = threading.RLock()
        self.last_error = ""
        self.tools_ok = {}

    # --- state
    def configured(self) -> bool:
        return Config.flag("LocalAI", True) and installed_engine()[1] is not None and bool(installed_models()) and not self.blocked()

    def blocked(self) -> dict:
        """{} normally; when Windows refused the installed engine build: {"variant", "build", "file", "app_control"}."""
        v, comp = installed_engine()
        if comp is None:
            return {}
        b = Config.get("LocalEngineBlocked", "")
        if not b or b != f"{v}:{comp.version()}":
            return {}
        return {"variant": v, "build": comp.version(), "file": Config.get("LocalEngineBlockedFile", ""), "app_control": Runner.app_control_state(),
                "searching": self._searching}

    _searching = False

    def _mark_blocked(self, variant, comp, err):
        Config.save({"LocalEngineBlocked": f"{variant}:{comp.version()}", "LocalEngineBlockedFile": getattr(err, "file", "") or ""})
        tried = [t for t in Config.get("LocalBlockedBuilds", "").split(",") if t]
        if comp.version() and comp.version() not in tried:
            Config.save({"LocalBlockedBuilds": ",".join((tried + [comp.version()])[-12:])})
        log.warning("Windows blocked the AI engine %s (%s): %s", comp.version(), variant, err)
        _notify("blocked", f"Windows blocked the AI engine ({getattr(err, 'file', '') or 'unsigned program'}).")
        if Config.flag("LocalTryOtherBuilds", True):
            self.find_trusted_build(variant)

    def find_trusted_build(self, variant="cpu", max_tries=4, wait=False):
        """Windows' Smart App Control trusts some llama.cpp builds and not others (it decides per file, by reputation). Look through recent
        builds for one whose files Windows lets run, install it and pin it. Runs in the background; reports through `listeners`."""
        if self._searching:
            return

        def work():
            self._searching = True
            try:
                comp = C.manager.get(f"engine:llama:{variant}")
                tried = set(t for t in Config.get("LocalBlockedBuilds", "").split(",") if t)
                tried.add(comp.version() if comp is not None else "")
                n = 0
                for tag, assets in C._recent_releases(LLAMA_REPO, 20):
                    if tag in tried or not pick_engine_assets([a[0] for a in assets], variant):
                        continue
                    if n >= max_tries:
                        break
                    n += 1
                    _notify("searching", f"Trying engine build {tag}…")
                    Config.save({f"LocalEnginePin_{variant}": tag})
                    t = C.manager.install(f"engine:llama:{variant}", wait=True)
                    if t.state != "done":
                        continue
                    ok, why = engine_runs(C.manager.get(f"engine:llama:{variant}"))
                    if ok:
                        Config.save({"LocalEngineBlocked": "", "LocalEngineBlockedFile": ""})
                        log.info("engine build %s runs on this PC - pinned", tag)
                        _notify("unblocked", f"Found an engine build Windows allows ({tag}). Offline AI is working again.")
                        return
                    tried.add(tag)
                    Config.save({"LocalBlockedBuilds": ",".join(sorted(tried - {""}))[-400:],
                                 "LocalEngineBlocked": f"{variant}:{tag}", "LocalEngineBlockedFile": why})
                Config.save({f"LocalEnginePin_{variant}": ""})
                _notify("still_blocked", "Windows blocked every recent engine build. See the Local AI page for your options.")
            except Exception:
                log.exception("searching for a trusted engine build failed")
            finally:
                self._searching = False
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True, name="trusted-build").start()

    def clear_block(self):
        """Forget a block (after the user turned Smart App Control off, say) so the engine is tried again."""
        Config.save({"LocalEngineBlocked": "", "LocalEngineBlockedFile": "", "LocalBlockedBuilds": ""})

    def runtime_ready(self) -> bool:
        return installed_engine()[1] is not None

    def loaded(self) -> list:
        return [mid for mid, s in self._servers.items() if s.alive()]

    def status(self) -> dict:
        v, comp = installed_engine()
        rows = {}
        for mid, s in self._servers.items():
            if s.alive():
                rows[mid] = {"memory_mb": s.memory() // 1048576, "idle_s": int(s.idle_for()), "pid": s.pid()}
        return {"engine": v, "engine_version": comp.version() if comp else "", "loaded": rows, "fast": getattr(selected("fast"), "id", ""),
                "smart": getattr(selected("smart"), "id", ""), "last_error": self.last_error}

    # --- lifecycle
    def _keep_alive_s(self, m: Model) -> int:
        mins = Config.get("LocalKeepAliveMin", "10")
        base = int(mins) * 60 if mins.isdigit() else 600
        return 0 if base == 0 else (base if m.params_b < 2.0 else max(120, base // 2))

    def _make_server(self, m: Model, variant: str, comp, path: Path, minimal: bool) -> Runner.ManagedServer:
        hw = hardware()
        threads, ctx, ngl = _threads(m, hw), _ctx_for(m, hw), _gpu_layers(m, variant, hw)

        def cmd(port):
            a = ["-m", str(path), "--host", "127.0.0.1", "--port", str(port), "-c", str(ctx), "-t", str(threads), "-np", "1",
                 "-b", str(_batch(hw)), "-ub", str(_batch(hw))]
            if ngl:
                a += ["-ngl", str(ngl)]
            if not minimal:
                a += ["--jinja", "--no-webui"]
            return a
        env = {}
        if variant == "cuda":
            env["CUDA_VISIBLE_DEVICES"] = os.environ.get("CUDA_VISIBLE_DEVICES", "0")
        return Runner.ManagedServer(f"llama-{m.id}", comp.exe(), cmd, "/health", idle_s=self._keep_alive_s(m), env=env, ready_timeout=180)

    def _free_for(self, m: Model):
        """Make room: if the model would not fit in the memory that is free, unload the others first; if it still would not, say so."""
        import psutil
        need = m.size_mb * 1.15 + (150 if m.params_b < 1 else 400)          # weights (memory-mapped) + context; 0.5B ~ 610 MB - fits a 2 GB PC
        if psutil.virtual_memory().available / 1048576 >= need:
            return
        for mid in list(self.loaded()):
            self._servers[mid].stop()
            if psutil.virtual_memory().available / 1048576 >= need:
                return
        if psutil.virtual_memory().available / 1048576 < need * 0.85:
            raise LocalError(f"There isn't enough free memory to load {m.name} (needs about {need / 1024:.1f} GB). Close some programs or pick a smaller model in Settings > Local AI.", "memory")

    def ensure(self, m: Model) -> Runner.ManagedServer:
        with self._lock:
            s = self._servers.get(m.id)
            if s is not None and s.alive():
                s.touch()
                return s
            variant, comp = installed_engine(m)
            if comp is None:
                raise LocalError("The local AI engine isn't installed yet. Open Settings > Local AI to install it.", "setup")
            path = model_file(m.id)
            if path is None:
                raise LocalError(f"{m.name} isn't downloaded. Open Settings > Local AI.", "setup")
            self._free_for(m)
            Runner.start_reaper()
            last = None
            for minimal in (False, True):
                s = self._make_server(m, variant, comp, path, minimal)
                try:
                    s.start()
                    self.tools_ok[m.id] = not minimal
                    self._servers[m.id] = s
                    self.last_error = ""
                    return s
                except Runner.BlockedError as e:
                    self._mark_blocked(variant, comp, e)
                    raise LocalError(BLOCKED_TEXT, "blocked")
                except Runner.ServerError as e:
                    last = e
                    if variant != "cpu" and re.search(r"cuda|vulkan|gpu|device|ggml|driver", str(e) + s.log_tail(), re.I) and not re.search(r"unknown|invalid argument", str(e), re.I):
                        log.warning("the %s engine could not start (%s) - switching to the processor engine", variant, e)
                        return self._fallback_cpu(m, e)
                    if not re.search(r"unknown|invalid|unrecognized|usage", s.log_tail() + str(e), re.I):
                        break
            self.last_error = str(last)
            raise LocalError(f"The local AI engine could not start: {last}", "engine")

    def _fallback_cpu(self, m, err):
        Config.save({"LocalGPU": "off"})
        c = C.manager.get("engine:llama:cpu")
        if c is not None and not c.installed():
            C.manager.install("engine:llama:cpu")
            raise LocalError("Your graphics card couldn't run the AI engine, so I'm downloading the processor version (about 30 MB). Try again in a minute.", "setup")
        return self.ensure(m)

    def unload(self, mid: str = None) -> None:
        for k, s in list(self._servers.items()):
            if mid is None or k == mid:
                s.stop()

    def shutdown(self):
        Runner.stop_all()

    # --- asking
    def warm(self, role: str = "fast") -> None:
        """Load a model in the background (the wake word was heard: the Quick model is ready by the time the sentence ends)."""
        m = choose(role)
        if m is None or not self.configured():
            return
        s = self._servers.get(m.id)
        if s is not None and s.alive():
            s.touch()
            return

        def go():
            try:
                self.ensure(m)
            except Exception as e:
                log.info("warming %s failed: %s", m.id, e)
        threading.Thread(target=go, daemon=True, name="llm-warm").start()

    def complete(self, role: str, messages, tools=None, temperature=0.4, max_tokens=512, timeout=90, force=False, schema=None):
        """One chat completion. Returns (Model, OpenAI-style response dict).
        schema = a JSON schema: the answer is forced to be JSON of that shape (llama.cpp turns it into a grammar), which makes even the
        0.5B model reliable at reading commands."""
        m = choose(role, messages, bool(tools))
        if m is None:
            raise LocalError("No local model is installed yet. Open the Local AI page.", "setup")
        s = self.ensure(m)
        body = {"model": "local", "messages": messages, "temperature": temperature, "max_tokens": max_tokens, "stream": False, "cache_prompt": True}
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
        elif tools and self.tools_ok.get(m.id, True) and m.tools:
            body["tools"] = tools
            body["tool_choice"] = "required" if force else "auto"
        s.busy += 1
        try:
            s.touch()
            r = requests.post(s.base + "/v1/chat/completions", json=body, timeout=(5, max(timeout, 90)))
        except requests.RequestException as e:
            if not s.alive():
                raise LocalError("The local AI engine stopped unexpectedly. Try again.", "engine")
            raise LocalError(f"The local AI engine didn't answer ({e.__class__.__name__}).", "engine")
        finally:
            s.busy -= 1
            s.touch()
        if r.status_code != 200:
            try:
                msg = (r.json().get("error") or {}).get("message", "")
            except Exception:
                msg = r.text[:150]
            raise LocalError(f"The local model returned an error ({r.status_code}): {msg[:150]}", "model")
        return m, r.json()


BLOCKED_TEXT = ("Windows blocked my offline AI engine (Smart App Control doesn't trust its unsigned files yet). I'm looking for a build Windows "
                "accepts - meanwhile I use the cloud or Ollama if you have them, and simple commands still work.")
listeners = []          # callbacks(event, text): blocked | searching | unblocked | still_blocked  (from worker threads)


def _notify(event, text):
    for cb in list(listeners):
        try:
            cb(event, text)
        except Exception:
            log.debug("local AI listener failed", exc_info=True)


def engine_runs(comp) -> tuple:
    """(ok, blocked file) - does Windows let this engine build load at all? `llama-server --version` loads every DLL it needs and exits."""
    import subprocess
    exe = comp.exe() if comp is not None else None
    if exe is None:
        return False, ""
    try:
        p = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=30, cwd=str(exe.parent),
                           creationflags=0x08000000 if IS_WIN else 0)
    except OSError as e:
        if getattr(e, "winerror", None) in Runner._BLOCK_WINERR:
            return False, exe.name
        return False, ""
    except subprocess.TimeoutExpired:
        return True, ""
    if Runner.is_block_exit(p.returncode):
        return False, Runner.blocked_file(p.stdout + p.stderr) or "a DLL"
    return True, ""


engine = LocalEngine()


def engine_setup_needed() -> bool:
    """The engine or the Quick model is missing (or still downloading)."""
    return installed_engine()[1] is None or not installed_models()


def auto_setup_ids() -> list:
    """What a first run installs: the processor engine and the Quick model."""
    return [f"engine:llama:{base_variant()}", f"model:{DEFAULT_FAST}"]
