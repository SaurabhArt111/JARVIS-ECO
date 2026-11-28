# -*- coding: utf-8 -*-
"""Image generation with the best model that is available, and live progress for the UI.

Providers (tried in this order, each with its own model ladder, falling through on any failure):

1. Hugging Face *Inference Providers* (needs HuggingFaceAPIKey). The router picks a fast provider (fal-ai, Together, Nebius ...)
   for each model. Ladder for quality "best":
       Qwen/Qwen-Image-2512            - 20B, the strongest prompt-following and in-image text
       black-forest-labs/FLUX.1-dev    - very high detail and realism
       Tongyi-MAI/Z-Image-Turbo        - fast, good quality
       black-forest-labs/FLUX.1-schnell- 4-step fast fallback
   Quality "fast" starts from FLUX.1-schnell. Set ImageModel in Settings to force one specific model id.
   Uses `huggingface_hub` when installed (pip install huggingface_hub), otherwise plain HTTPS to the hf-inference router.
2. Pollinations (free; works without any key, an optional key raises the limits) - FLUX based.

    available()            -> (ok, reason)       is any provider usable at all
    start(prompt, ...)     -> Job                 runs in the background, calls listeners with progress events
    listeners              -> list of callbacks(event dict): image_start | image_stage | image_partial | image_done | image_error

Files go to Data/Images with unique names (nothing is ever overwritten or deleted).
"""
import datetime
import io
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote

import requests

from Backend.core import Config
from Backend.core.Config import DATA_DIR, PICTURES_DIR, log

IMAGE_FOLDER = PICTURES_DIR                      # Pictures\Jarvis
IMAGE_FOLDER.mkdir(parents=True, exist_ok=True)

LADDER = {
    "best": ["Qwen/Qwen-Image-2512", "black-forest-labs/FLUX.1-dev", "Tongyi-MAI/Z-Image-Turbo", "black-forest-labs/FLUX.1-schnell"],
    "fast": ["black-forest-labs/FLUX.1-schnell", "Tongyi-MAI/Z-Image-Turbo"],
}
# models the plain hf-inference router (no huggingface_hub installed) can serve
HTTP_LADDER = ["black-forest-labs/FLUX.1-schnell", "stabilityai/stable-diffusion-xl-base-1.0"]
STYLES = {
    "photo": "photorealistic, natural lighting, sharp focus, high detail, 85mm photograph",
    "cinematic": "cinematic still, dramatic lighting, shallow depth of field, anamorphic, film grain",
    "anime": "anime illustration, clean line art, vibrant colours, detailed background",
    "3d": "high quality 3D render, soft studio lighting, subsurface scattering, octane render",
    "watercolor": "delicate watercolor painting, soft washes, visible paper texture",
    "illustration": "polished digital illustration, rich colours, detailed",
    "pixel": "pixel art, 16-bit, crisp pixels, limited palette",
}
ASPECTS = {"square": (1.0, 1.0), "wide": (16, 9), "tall": (9, 16), "landscape": (16, 9), "portrait": (9, 16), "vertical": (9, 16), "horizontal": (16, 9),
           "widescreen": (16, 9), "cinematic": (16, 9), "phone": (9, 16), "story": (9, 16), "reel": (9, 16), "banner": (3, 1), "poster": (2, 3), "1:1": (1, 1)}
_RATIO = re.compile(r"(?<![\d.:])(\d{1,2}(?:\.\d+)?)\s*(?:[:/]|x|by)\s*(\d{1,2}(?:\.\d+)?)(?![\d:])", re.I)
_RATIO_PHRASE = re.compile(r"[,;]?\s*(?:in\s+)?(?:an?\s+)?(?:\d{1,2}\s*(?:[:/]|x|by)\s*\d{1,2})\s*(?:aspect\s*ratio|ratio|format)?|"
                           r"[,;]?\s*(?:in\s+)?(?:a\s+)?(?:portrait|landscape|vertical|horizontal|square)\s+(?:aspect\s*ratio|format|orientation|mode)", re.I)

listeners = []               # callbacks(event: dict)


@dataclass
class Job:
    id: str
    prompt: str
    n: int = 1
    status: str = "queued"           # queued | working | done | error
    stage: str = ""
    paths: list = field(default_factory=list)
    error: str = ""
    model: str = ""
    provider: str = ""
    size: tuple = (1024, 1024)
    started: float = field(default_factory=time.time)


_jobs = {}


def _emit(ev):
    for cb in list(listeners):
        try:
            cb(ev)
        except Exception:
            log.debug("image listener failed", exc_info=True)


# ------------------------------------------------------------------------------------ availability
def hf_key() -> str:
    from Backend.ai.LLM import clean_secret
    return clean_secret(Config.get("HuggingFaceAPIKey"))


def available():
    """(True, '') - Pollinations works without a key, so generation is possible whenever the internet is."""
    pref = Config.get("ImageProvider", "auto").lower()
    if pref == "huggingface" and not hf_key():
        return False, "Image generation is set to Hugging Face but no key is saved. Add HuggingFaceAPIKey in Settings > Images, or switch the provider to Automatic."
    return True, ""


def ladder():
    custom = Config.get("ImageModel", "").strip()
    if custom:
        return [custom]
    return list(LADDER["fast" if Config.get("ImageQuality", "best").lower() == "fast" else "best"])


# --------------------------------------------------------------------------------------- helpers
def parse_aspect(text: str):
    """'9:16', '16 by 9', 'tall', 'portrait', 'wide' ... -> (a, b), or None when no shape was asked for. Ratios are kept within 1:3 .. 3:1."""
    t = (text or "").strip().lower()
    if not t:
        return None
    if t in ASPECTS:
        return ASPECTS[t]
    m = _RATIO.search(t)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        if a > 0 and b > 0:
            r = max(1 / 3.0, min(3.0, a / b))
            return (r, 1.0)
    for word, ab in ASPECTS.items():
        if re.search(rf"\b{re.escape(word)}\b", t):
            return ab
    return None


def prompt_aspect(prompt: str):
    """A shape typed inside the prompt itself ('... 9:16 aspect ratio', '... in portrait format') - never plain 'wide view', which describes the scene."""
    m = _RATIO.search(prompt or "")
    if m:
        return parse_aspect(m.group(0))
    m = re.search(r"\b(portrait|landscape|vertical|horizontal|square)\s+(?:aspect\s*ratio|format|orientation|mode)\b", prompt or "", re.I)
    return parse_aspect(m.group(1)) if m else None


def _size(aspect, side: int):
    """Width/height for the requested shape (a name, 'W:H' text or an (a, b) pair), multiples of 64, around `side` px on the long edge."""
    ab = aspect if isinstance(aspect, tuple) else parse_aspect(aspect or "")
    a, b = ab or (1.0, 1.0)
    if a >= b:
        w, h = side, side * b / a
    else:
        h, w = side, side * a / b
    snap = lambda v: max(512, int(round(v / 64.0)) * 64)               # noqa: E731
    return snap(w), snap(h)


def build_prompt(prompt: str, style: str = "") -> str:
    prompt = _RATIO_PHRASE.sub("", prompt or "").strip() or (prompt or "")             # the shape goes in the size, not into the picture
    p = re.sub(r"^(?:generate|create|make|draw)\s+(?:an?\s+)?(?:image|picture|photo|pic)\s+(?:of\s+)?", "", prompt.strip(), flags=re.I) or prompt.strip()
    st = STYLES.get((style or "").lower().strip())
    return f"{p}, {st}" if st else p


def _to_png_bytes(img_or_bytes) -> bytes:
    if isinstance(img_or_bytes, (bytes, bytearray)):
        return bytes(img_or_bytes)
    buf = io.BytesIO()
    img_or_bytes.save(buf, format="PNG")
    return buf.getvalue()


class _Skip(Exception):
    """This model / provider can't be used right now - try the next one."""

    def __init__(self, why, fatal=False):
        super().__init__(why)
        self.why, self.fatal = why, fatal


def _http_error(r, who):
    s = r.status_code
    try:
        j = r.json()
        msg = str(j.get("error") or j.get("message") or "")[:140]
    except Exception:
        msg = (r.text or "")[:140]
    if s in (401, 403):
        return _Skip(f"{who} rejected the key ({s}).", fatal=True)
    if s == 402:
        return _Skip(f"{who} credits are used up (402).")
    if s == 429:
        return _Skip(f"{who} is rate limiting (429).")
    return _Skip(f"{who} error {s}: {msg}")


# ---------------------------------------------------------------------------------- HF providers
def _hf_client_generate(model, prompt, w, h, seed):
    try:
        from huggingface_hub import InferenceClient
    except Exception:
        raise _Skip("huggingface_hub is not installed")
    try:
        client = InferenceClient(api_key=hf_key(), timeout=150)            # provider="auto": the fastest one that serves this model
        try:
            img = client.text_to_image(prompt, model=model, width=w, height=h, seed=seed)
        except TypeError:                                                  # a provider that takes no size / seed
            img = client.text_to_image(prompt, model=model)
        return _to_png_bytes(img)
    except _Skip:
        raise
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "401" in low or "unauthorized" in low or ("invalid" in low and "token" in low):
            raise _Skip("Hugging Face rejected the key.", fatal=True)
        if "402" in low or "credit" in low or "payment" in low:
            raise _Skip("Hugging Face credits are used up.")
        if "429" in low or "rate limit" in low:
            raise _Skip("Hugging Face is rate limiting.")
        raise _Skip(f"{model}: {msg[:120]}")


def _hf_http_generate(model, prompt, w, h, seed):
    try:
        r = requests.post(f"https://router.huggingface.co/hf-inference/models/{model}",
                          headers={"Authorization": f"Bearer {hf_key()}", "Accept": "image/png"},
                          json={"inputs": prompt, "parameters": {"width": w, "height": h, "seed": seed}}, timeout=150)
    except requests.RequestException:
        raise _Skip("I can't reach Hugging Face.")
    if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
        return r.content
    raise _http_error(r, "Hugging Face")


def _try_huggingface(job, prompt, w, h, seed, notes):
    if not hf_key():
        return None
    models = ladder()
    try:
        import huggingface_hub  # noqa: F401
        have_hub = True
    except Exception:
        have_hub = False
    todo = models if have_hub else ([m for m in models if m in HTTP_LADDER] or HTTP_LADDER)
    for model in todo:
        job.stage, job.model, job.provider = f"Rendering with {model.split('/')[-1]}", model, "Hugging Face"
        _emit({"type": "image_stage", "job": job.id, "stage": job.stage})
        try:
            return (_hf_client_generate if have_hub else _hf_http_generate)(model, prompt, w, h, seed)
        except _Skip as s:
            notes.append(s.why)
            log.info("image model %s skipped: %s", model, s.why)
            if s.fatal:
                return None
    return None


# --------------------------------------------------------------------------------------- Pollinations
def _try_pollinations(job, prompt, w, h, seed, notes):
    key = Config.get("PollinationsAPIKey", "").strip()
    job.stage, job.model, job.provider = "Rendering with FLUX (Pollinations)", "flux", "Pollinations"
    _emit({"type": "image_stage", "job": job.id, "stage": job.stage})
    params = f"?model=flux&width={w}&height={h}&seed={seed}&nologo=true&enhance=true"
    urls = []
    if key:
        urls.append((f"https://gen.pollinations.ai/image/{quote(prompt)}{params}", {"Authorization": f"Bearer {key}"}))
    urls.append((f"https://image.pollinations.ai/prompt/{quote(prompt)}{params}", {}))
    for url, hdr in urls:
        try:
            r = requests.get(url, headers={"User-Agent": "Jarvis/2", **hdr}, timeout=150)
        except requests.RequestException:
            notes.append("I can't reach Pollinations.")
            continue
        if r.status_code == 200 and r.headers.get("content-type", "").startswith("image"):
            return r.content
        notes.append(_http_error(r, "Pollinations").why)
    return None


# ------------------------------------------------------------------------------------------- the job
def _save(data: bytes, prompt: str, i: int):
    slug = re.sub(r"[^\w\-]+", "_", prompt.lower()).strip("_")[:48] or "image"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    ext = "jpg" if data[:3] == b"\xff\xd8\xff" else ("webp" if data[:4] == b"RIFF" else "png")
    path = IMAGE_FOLDER / f"{slug}_{stamp}_{i}.{ext}"
    n = 1
    while path.exists():                                    # never overwrite
        n += 1
        path = IMAGE_FOLDER / f"{slug}_{stamp}_{i}_{n}.{ext}"
    path.write_bytes(data)
    return path


def _run(job: Job, style: str, aspect: str):
    job.status = "working"
    try:
        side = max(512, min(1536, int(Config.get("ImageSize", "1024"))))
    except ValueError:
        side = 1024
    w, h = job.size = _size(aspect or prompt_aspect(job.prompt) or "", side)
    full = build_prompt(job.prompt, style)
    pref = Config.get("ImageProvider", "auto").lower()
    notes = []
    for i in range(1, job.n + 1):
        seed = uuid.uuid4().int % 2_000_000_000
        job.stage = "Dreaming it up…" if job.n == 1 else f"Dreaming up image {i} of {job.n}…"
        _emit({"type": "image_stage", "job": job.id, "stage": job.stage, "index": i, "of": job.n})
        data = None
        if pref in ("auto", "huggingface"):
            data = _try_huggingface(job, full, w, h, seed, notes)
        if data is None and pref in ("auto", "pollinations"):
            data = _try_pollinations(job, full, w, h, seed, notes)
        if data is None:
            break
        path = _save(data, job.prompt, i)
        job.paths.append(str(path))
        _emit({"type": "image_partial", "job": job.id, "path": str(path), "index": i, "of": job.n})
    if job.paths:
        job.status, job.stage = "done", "Done"
        _emit({"type": "image_done", "job": job.id, "paths": list(job.paths), "prompt": job.prompt, "model": job.model, "provider": job.provider, "size": job.size})
        if Config.flag("ImageAutoOpen", False):
            _open_first(job.paths[0])
    else:
        job.status = "error"
        why = next((n for n in notes if n), "No image service answered.")
        job.error = why + ("" if "key" in why.lower() else " Check your internet connection, add or fix the Hugging Face key in Settings > Images, or try again in a minute.")
        _emit({"type": "image_error", "job": job.id, "error": job.error, "prompt": job.prompt})


def _open_first(path):
    try:
        import os
        import subprocess
        import sys
        if sys.platform == "win32":
            os.startfile(path)                                # noqa
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
    except Exception:
        pass


def start(prompt: str, n=None, style: str = "", aspect: str = "") -> Job:
    try:
        count = int(n) if n else int(Config.get("ImageCount", "1"))
    except (TypeError, ValueError):
        count = 1
    job = Job(uuid.uuid4().hex[:8], prompt.strip(), n=max(1, min(4, count)))
    try:
        side = max(512, min(1536, int(Config.get("ImageSize", "1024"))))
    except ValueError:
        side = 1024
    job.size = _size(aspect or prompt_aspect(job.prompt) or "", side)                  # known up front: the UI draws the right shape while it waits
    _jobs[job.id] = job
    _emit({"type": "image_start", "job": job.id, "prompt": job.prompt, "n": job.n, "size": job.size})

    def work():
        try:
            _run(job, style, aspect)
        except Exception as e:
            log.exception("image job crashed")
            job.status, job.error = "error", f"Image generation hit an error ({e.__class__.__name__})."
            _emit({"type": "image_error", "job": job.id, "error": job.error, "prompt": job.prompt})
    threading.Thread(target=work, daemon=True, name="image-gen").start()
    return job


def job(job_id: str):
    return _jobs.get(job_id)


def GenerateImages(prompt: str):
    """Blocking helper kept for older callers: returns the saved paths."""
    j = start(prompt)
    while j.status in ("queued", "working"):
        time.sleep(0.2)
    return [Path(p) for p in j.paths]
