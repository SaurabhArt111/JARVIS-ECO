# -*- coding: utf-8 -*-
"""AI gateway - one place that knows every AI Jarvis can use and switches between them by itself.

    builtin   Jarvis' own AI on this PC (Backend/ai/LocalLLM.py) - the default, offline, private
    groq      fast cloud AI (free key at console.groq.com)
    gemini    Google AI (Gemini) - free key at aistudio.google.com, through Google's OpenAI-compatible endpoint
    cohere    Cohere Command models (Chat API v2) - dashboard.cohere.com
    openrouter / mistral / deepseek / cerebras / together   more clouds, each with its own key (OpenAI-compatible APIs)
    openai    any OpenAI-compatible cloud (OpenAI, LM Studio, a self-hosted server ...): base URL + key + model
    ollama    used only when Ollama is already running on this PC - nothing to set up

Where a request goes is decided by order(): AIMode local / cloud / auto. In auto, commands and background work stay on the PC, and conversation
goes to the cloud when you are online and a key is set (it is quicker and smarter there), else to the local model. A provider that fails is
cooled down for a while (Backend/core/Health.py) and the next one answers - so going offline or running out of quota just switches over.

    chat(messages, role="chat"|"background"|...)  -> text
    chat_tools(messages, tools)                    -> AIMessage (text + tool calls)
    last()                                         -> metadata about the last call in this thread
"""
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass, field

import requests

from Backend.core import Config, Health
from Backend.core.Config import log

_tls = threading.local()
listeners = []          # callbacks(event: dict)  e.g. {"type":"fallback","from":"groq","to":"cohere","why":"..."}
ZW = dict.fromkeys(map(ord, "\u200b\u200c\u200d\ufeff\u00a0"), None)


def clean_secret(s) -> str:
    return re.sub(r"\s+", "", str(s or "").translate(ZW)).strip("'\"")


def _emit(ev):
    for cb in list(listeners):
        try:
            cb(ev)
        except Exception:
            pass


class LLMError(Exception):
    def __init__(self, user_message, kind="error", provider="", status=0):
        super().__init__(user_message)
        self.user_message, self.kind, self.provider, self.status = user_message, kind, provider, status


NAMES = {"groq": "Groq", "ollama": "Ollama (local)", "openai": "OpenAI-compatible", "builtin": "Jarvis AI (on this PC)", "cohere": "Cohere",
         "gemini": "Google Gemini", "openrouter": "OpenRouter", "mistral": "Mistral", "deepseek": "DeepSeek", "cerebras": "Cerebras",
         "together": "Together AI"}
_NON_CHAT = re.compile(r"whisper|tts|guard|embed|playai|orpheus|safeguard|compound|rerank|moderation|vision-preview|"
                       r"classify|summarize|arabic|translate|reasoning|vision", re.I)


def _err_message(resp):
    try:
        j = resp.json()
        e = j.get("error", j)
        return (e.get("message") if isinstance(e, dict) else str(e)) or resp.text[:200]
    except Exception:
        return (resp.text or "")[:200]


def _raise_http(provider, resp, model=""):
    s, msg = resp.status_code, _err_message(resp)
    nm = NAMES[provider]
    low = msg.lower()
    if s in (401, 403):
        raise LLMError(f"{nm} rejected the API key ({s}). Re-copy the key in Settings > AI.", "auth", provider, s)
    if s == 404:
        raise LLMError(f"{nm} says model '{model}' is not available to this key (404).", "model", provider, s)
    if s == 429:
        quota = any(w in low for w in ("month", "quota", "trial", "billing", "daily"))
        raise LLMError(f"{nm} is {'out of quota' if quota else 'rate limiting me'} (429).", "quota" if quota else "rate", provider, s)
    if s >= 500:
        raise LLMError(f"{nm} is having server trouble ({s}).", "network", provider, s)
    raise LLMError(f"{nm} error {s}: {msg[:120]}", "error", provider, s)


def _net_error(provider, e):
    return LLMError(f"I can't reach {NAMES[provider]}. Check your internet connection.", "network", provider)


def _strip_think(t):
    return re.sub(r"<think>.*?</think>", "", t or "", flags=re.S).strip()


# ------------------------------------------------------------------------------ tool calling (the "one brain")
@dataclass
class ToolCall:
    name: str
    args: dict
    id: str = ""

    def __post_init__(self):
        self.id = self.id or ("call_" + uuid.uuid4().hex[:10])


@dataclass
class AIMessage:
    """One assistant turn: some text, some tool calls, or both."""
    content: str = ""
    tool_calls: list = field(default_factory=list)
    plan: str = ""                                  # Cohere's "tool_plan" (kept so the conversation stays valid)

    def canonical(self) -> dict:
        """The OpenAI-shaped assistant message to append to the conversation before the tool results."""
        m = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            m["tool_calls"] = [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args, ensure_ascii=False)}}
                               for c in self.tool_calls]
        return m


def _parse_args(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        v = json.loads(raw)
        return v if isinstance(v, dict) else {}
    except Exception:
        m = re.search(r"\{.*\}", str(raw), re.S)
        if m:
            try:
                v = json.loads(m.group(0))
                return v if isinstance(v, dict) else {}
            except Exception:
                pass
    return {}


def _calls_from_openai(msg: dict) -> list:
    out = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        if fn.get("name"):
            out.append(ToolCall(fn["name"], _parse_args(fn.get("arguments")), tc.get("id") or ""))
    return out


_FAILED_GEN = re.compile(r"<function=([\w\-\.]+)[^{<]*(\{.*?\})\s*\)?\s*(?:</function>|$)", re.S)


def _recover_failed_generation(text: str) -> list:
    """Groq's models sometimes emit a call as `<function=name{...}</function>` text and the API rejects it
    (tool_use_failed). The call itself is fine - read it back out instead of failing the whole request."""
    calls = []
    for name, raw in _FAILED_GEN.findall(text or ""):
        args = _parse_args(raw)
        calls.append(ToolCall(name, args))
    return calls


def _to_ollama(messages):
    out = []
    for m in messages:
        if m["role"] == "assistant" and m.get("tool_calls"):
            out.append({"role": "assistant", "content": m.get("content") or "",
                        "tool_calls": [{"function": {"name": c["function"]["name"], "arguments": _parse_args(c["function"]["arguments"])}} for c in m["tool_calls"]]})
        elif m["role"] == "tool":
            out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
        else:
            out.append({"role": m["role"], "content": m.get("content") or ""})
    return out


# --------------------------------------------------------------------------------------------- base
class Provider:
    name = ""
    _models = None
    _models_ts = 0.0
    _bad = None

    def __init__(self):
        self._bad = {}

    def key(self):
        return ""

    def configured(self):
        return bool(self.key())

    def rank(self, model, role):
        return 0

    def discover(self, force=False):
        """List usable chat models (cached 10 min). Returns [] when discovery isn't possible."""
        if self._models is not None and not force and time.time() - self._models_ts < 600:
            return self._models
        try:
            self._models = [m for m in self._list_models() if not _NON_CHAT.search(m)]
            self._models_ts = time.time()
        except LLMError:
            raise
        except Exception as e:
            log.info("%s model discovery failed: %s", self.name, e)
            return self._models or []
        return self._models

    def candidates(self, role):
        found = self.discover()
        cfg = self.configured_model()
        ranked = sorted(found, key=lambda m: self.rank(m, role))
        out = []
        for m in ([cfg] if cfg and role != "decision" else []) + ranked:
            if m and m not in out and self._bad.get(m, 0) < time.time() and (not found or m in found or m == cfg):
                out.append(m)
        if cfg and found and cfg not in found:   # configured model not offered by the API: skip it
            out = [m for m in out if m != cfg]
        return out[:4] or ([cfg] if cfg else [])

    def configured_model(self):
        return ""

    def mark_bad(self, model, seconds=1800):
        self._bad[model] = time.time() + seconds

    def reset(self):
        self._models, self._bad = None, {}

    def chat(self, messages, temperature, max_tokens, timeout, role):
        raise NotImplementedError

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        raise LLMError(f"{NAMES.get(self.name, self.name)} can't call tools.", "model", self.name)


def _openai_tools_request(provider, base, headers, model, messages, tools, temperature, max_tokens, timeout, extra=None, force=False):
    """Shared by Groq and OpenAI-compatible services. Returns an AIMessage (text and/or tool calls). force=True: the model MUST call a tool."""
    body = {"model": model, "messages": messages, "tools": tools, "tool_choice": "required" if force else "auto", "temperature": temperature, "max_tokens": max_tokens}
    body.update(extra or {})
    try:
        r = requests.post(base + "/chat/completions", headers=headers, json=body, timeout=timeout)
        if r.status_code == 400 and "reasoning_effort" in body and "reasoning" in _err_message(r).lower():
            body.pop("reasoning_effort")
            r = requests.post(base + "/chat/completions", headers=headers, json=body, timeout=timeout)
    except requests.RequestException as e:
        raise _net_error(provider, e)
    if r.status_code == 200:
        ch = (r.json().get("choices") or [{}])[0]
        msg = ch.get("message") or {}
        calls = _calls_from_openai(msg)
        text = _strip_think(msg.get("content"))
        if calls or text:
            return AIMessage(text, calls)
        raise LLMError(f"{NAMES[provider]} returned an empty answer.", "error", provider)
    if r.status_code == 400:                                       # Groq: the model wrote the call as text
        try:
            fg = (r.json().get("error") or {}).get("failed_generation") or ""
        except Exception:
            fg = ""
        calls = _recover_failed_generation(fg)
        if calls:
            log.info("%s: recovered %d tool call(s) from a malformed generation", provider, len(calls))
            return AIMessage("", calls)
        if "tool" in _err_message(r).lower():
            raise LLMError(f"{NAMES[provider]} could not use tools with {model}.", "model", provider, 400)
    _raise_http(provider, r, model)


class Groq(Provider):
    name = "groq"
    base = "https://api.groq.com/openai/v1"
    PREF = {"chat": [r"gpt-oss-120b", r"llama-3\.3-70b", r"llama-4-maverick", r"qwen", r"kimi", r"gpt-oss-20b", r"llama-4-scout", r"llama-3\.1-8b"],
            "decision": [r"llama-3\.3-70b", r"gpt-oss-20b", r"llama-3\.1-8b", r"llama-4", r"gpt-oss-120b", r"qwen"],
            # tool calling: models that follow function schemas most reliably first
            "agent": [r"llama-3\.3-70b", r"gpt-oss-120b", r"llama-4-maverick", r"qwen", r"kimi", r"gpt-oss-20b", r"llama-4-scout", r"llama-3\.1-8b"]}

    def key(self):
        return clean_secret(Config.get("GroqAPIKey"))

    def configured_model(self):
        return clean_secret(Config.get("ModelName", ""))

    def rank(self, m, role):
        for i, rx in enumerate(self.PREF.get(role, self.PREF["chat"])):
            if re.search(rx, m):
                return i
        return 50

    def _list_models(self):
        r = requests.get(self.base + "/models", headers={"Authorization": f"Bearer {self.key()}"}, timeout=8)
        if r.status_code != 200:
            _raise_http("groq", r)
        return [m["id"] for m in r.json().get("data", []) if m.get("active", True)]

    def chat(self, messages, temperature, max_tokens, timeout, role):
        cands = self.candidates(role)
        if not cands:
            raise LLMError("Groq returned no usable models for this key. Enable models at console.groq.com > Settings > Limits.", "access", "groq", 404)
        last = None
        for model in cands:
            try:
                body = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
                if "gpt-oss" in model:      # reasoning models spend tokens thinking: keep it short so the answer isn't cut off
                    body["reasoning_effort"] = "low"
                    body["max_tokens"] = max(max_tokens, 600)
                hdr = {"Authorization": f"Bearer {self.key()}"}
                r = requests.post(self.base + "/chat/completions", headers=hdr, json=body, timeout=timeout)
                if r.status_code == 400 and "reasoning_effort" in body:     # model rejected the extra field: retry plain
                    body.pop("reasoning_effort")
                    r = requests.post(self.base + "/chat/completions", headers=hdr, json=body, timeout=timeout)
            except requests.RequestException as e:
                raise _net_error("groq", e)
            if r.status_code == 200:
                text = _strip_think(r.json()["choices"][0]["message"].get("content"))
                if text:
                    _tls.model = model
                    return text
                last = LLMError("Groq returned an empty answer.", "error", "groq")
                continue
            try:
                _raise_http("groq", r, model)
            except LLMError as e:
                last = e
                if e.kind == "model":
                    self.mark_bad(model)
                    log.warning("Groq model %s unavailable (404); trying the next one", model)
                    continue
                raise
        if last and last.kind == "model":
            raise LLMError("Groq: none of the models are accessible with this key (404 on " + ", ".join(cands) +
                           "). The key's project has no model access - open console.groq.com > Settings > Limits and enable "
                           "models, or create a new key in a project that has them.", "access", "groq", 404)
        raise last

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        cands = self.candidates(role)
        if not cands:
            raise LLMError("Groq returned no usable models for this key. Enable models at console.groq.com > Settings > Limits.", "access", "groq", 404)
        hdr = {"Authorization": f"Bearer {self.key()}"}
        last = None
        for model in cands:
            extra = {"reasoning_effort": "low"} if "gpt-oss" in model else {}
            try:
                msg = _openai_tools_request("groq", self.base, hdr, model, messages, tools, temperature, max(max_tokens, 700) if extra else max_tokens, timeout, extra, force)
                _tls.model = model
                return msg
            except LLMError as e:
                last = e
                if e.kind == "model":
                    self.mark_bad(model, 600 if e.status == 400 else 1800)
                    log.warning("Groq model %s can't be used for tools (%s); trying the next one", model, e.user_message)
                    continue
                raise
        raise last or LLMError("Groq did not answer.", "error", "groq")


class Ollama(Provider):
    name = "ollama"
    PREF = [r"qwen2\.5", r"llama3\.[123]", r"gemma", r"mistral", r"phi", r"qwen", r"llama"]

    def url(self):
        return Config.get("OllamaURL", "http://localhost:11434").rstrip("/")

    def configured(self):
        return Config.flag("UseOllama", True) and self.running()

    def configured_model(self):
        return Config.get("OllamaModel", "").strip()

    _up, _up_ts = False, 0.0

    def running(self, force=False):
        if not force and time.time() - self._up_ts < 15:
            return self._up
        try:
            self._up = requests.get(self.url() + "/api/tags", timeout=0.6).status_code == 200
        except Exception:
            self._up = False
        self._up_ts = time.time()
        return self._up

    def rank(self, m, role):
        for i, rx in enumerate(self.PREF):
            if re.search(rx, m):
                return i
        return 50

    def _list_models(self):
        r = requests.get(self.url() + "/api/tags", timeout=4)
        return [m["name"] for m in r.json().get("models", [])]

    # --- used as the Windows-trusted engine when Smart App Control blocks Jarvis' own (Ollama's programs are signed)
    def exe(self):
        import os, shutil
        p = shutil.which("ollama")
        if p:
            return p
        cand = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
        return cand if os.path.isfile(cand) else ""

    _start_ts = 0.0

    def start(self, wait=8.0) -> bool:
        """Start `ollama serve` hidden if Ollama is installed but not running (at most every 2 minutes)."""
        if self.running(True):
            return True
        exe = self.exe()
        if not exe or time.time() - self._start_ts < 120:
            return False
        self._start_ts = time.time()
        import subprocess, sys
        try:
            subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                             creationflags=(0x08000000 | 0x00000008) if sys.platform == "win32" else 0)
        except OSError as e:
            log.info("could not start Ollama: %s", e)
            return False
        end = time.time() + wait
        while time.time() < end:
            if self.running(True):
                return True
            time.sleep(0.3)
        return False

    def small_model(self) -> str:
        """The quickest installed model for reading commands (the setting, else the smallest-looking one)."""
        found = self.discover(True) if self.running() else []
        want = Config.get("OllamaFastModel", "qwen2.5:0.5b").strip()
        if want in found:
            return want
        def size(m):
            r = re.search(r"(\d+(?:\.\d+)?)\s*([bm])\b", m.lower())
            return (float(r.group(1)) / (1000 if r.group(2) == "m" else 1)) if r else 99.0
        return sorted(found, key=size)[0] if found else ""

    def chat_json(self, messages, schema, timeout=30, model="") -> str:
        """An answer forced into the JSON shape `schema` (Ollama's structured outputs)."""
        model = model or self.small_model()
        if not model:
            raise LLMError("Ollama has no models installed.", "model", "ollama")
        try:
            r = requests.post(self.url() + "/api/chat", json={"model": model, "messages": messages, "format": schema, "stream": False, "keep_alive": "15m",
                                                             "options": {"temperature": 0, "num_predict": 200}}, timeout=max(timeout, 60))
        except requests.RequestException:
            raise LLMError("Local Ollama stopped responding.", "network", "ollama")
        if r.status_code != 200:
            _raise_http("ollama", r, model)
        _tls.model = model
        return r.json().get("message", {}).get("content", "")

    def pull(self, model, progress=lambda pct, text: None) -> tuple:
        """Download a model into Ollama (streams progress). Returns (ok, message)."""
        try:
            with requests.post(self.url() + "/api/pull", json={"model": model, "stream": True}, stream=True, timeout=30) as r:
                if r.status_code != 200:
                    return False, _err_message(r)
                for line in r.iter_lines():
                    if not line:
                        continue
                    j = json.loads(line)
                    if j.get("error"):
                        return False, j["error"]
                    progress(int(100 * j.get("completed", 0) / j["total"]) if j.get("total") else 0, j.get("status", ""))
            self.reset()
            return True, f"{model} is ready."
        except Exception as e:
            return False, f"Download failed: {e}"

    def chat(self, messages, temperature, max_tokens, timeout, role):
        if not self.running(True):
            raise LLMError("Ollama isn't running.", "network", "ollama")
        installed = self.discover(True)
        if not installed:
            raise LLMError("Ollama has no models installed.", "model", "ollama")
        cfg = self.configured_model()
        model = cfg if cfg in installed else sorted(installed, key=lambda m: self.rank(m, role))[0]
        try:
            r = requests.post(self.url() + "/api/chat", json={
                "model": model, "messages": messages, "stream": False, "keep_alive": "30m",
                "options": {"temperature": temperature, "num_predict": max_tokens}}, timeout=max(timeout, 120))
        except requests.RequestException:
            raise LLMError("Local Ollama stopped responding.", "network", "ollama")
        if r.status_code != 200:
            _raise_http("ollama", r, model)
        _tls.model = model
        return _strip_think(r.json()["message"]["content"])

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        if not self.running(True):
            raise LLMError("Ollama isn't running.", "network", "ollama")
        installed = self.discover(True)
        if not installed:
            raise LLMError("Ollama has no models installed.", "model", "ollama")
        cfg = self.configured_model()
        model = cfg if cfg in installed else sorted(installed, key=lambda m: self.rank(m, role))[0]
        try:
            r = requests.post(self.url() + "/api/chat", json={
                "model": model, "messages": _to_ollama(messages), "tools": tools, "stream": False, "keep_alive": "30m",
                "options": {"temperature": temperature, "num_predict": max_tokens}}, timeout=max(timeout, 120))
        except requests.RequestException:
            raise LLMError("Local Ollama stopped responding.", "network", "ollama")
        if r.status_code != 200:
            if "tool" in _err_message(r).lower():
                raise LLMError(f"The local model {model} can't use tools. Pull a tool-capable one (qwen2.5, llama3.1 or llama3.2).", "model", "ollama", r.status_code)
            _raise_http("ollama", r, model)
        msg = r.json().get("message", {})
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            if fn.get("name"):
                calls.append(ToolCall(fn["name"], _parse_args(fn.get("arguments"))))
        text = _strip_think(msg.get("content"))
        if not (calls or text):
            raise LLMError("The local model returned an empty answer.", "error", "ollama")
        _tls.model = model
        return AIMessage(text, calls)


class OpenAI(Provider):
    name = "openai"

    def key(self):
        return clean_secret(Config.get("OpenAIAPIKey"))

    def configured_model(self):
        return Config.get("OpenAIModel", "gpt-4o-mini").strip()

    def chat(self, messages, temperature, max_tokens, timeout, role):
        base = Config.get("OpenAIBaseURL", "https://api.openai.com/v1").rstrip("/")
        model = self.configured_model()
        try:
            r = requests.post(base + "/chat/completions", headers={"Authorization": f"Bearer {self.key()}"},
                              json={"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}, timeout=timeout)
        except requests.RequestException as e:
            raise _net_error("openai", e)
        if r.status_code != 200:
            _raise_http("openai", r, model)
        _tls.model = model
        return _strip_think(r.json()["choices"][0]["message"]["content"])

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        base = Config.get("OpenAIBaseURL", "https://api.openai.com/v1").rstrip("/")
        model = self.configured_model()
        msg = _openai_tools_request("openai", base, {"Authorization": f"Bearer {self.key()}"}, model, messages, tools, temperature, max_tokens, timeout, None, force)
        _tls.model = model
        return msg


class Builtin(Provider):
    """Jarvis' own local AI (Backend/ai/LocalLLM.py): a llama.cpp engine + GGUF models that Jarvis downloads and runs itself.
    No account, no network, nothing leaves the PC. Which model answers (tiny 'fast' one or the bigger 'smart' one) is decided there."""
    name = "builtin"
    _KIND = {"setup": "model", "memory": "model", "model": "model", "engine": "network", "error": "error", "blocked": "setup"}

    def configured(self):
        from Backend.ai import LocalLLM
        try:
            return LocalLLM.engine.configured()
        except Exception:
            return False

    def _ask(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        from Backend.ai import LocalLLM
        try:
            m, j = LocalLLM.engine.complete(role, messages, tools, temperature, max_tokens, timeout, force)
        except LocalLLM.LocalError as e:
            raise LLMError(e.user_message, self._KIND.get(e.kind, "error"), "builtin")
        _tls.model = m.name
        msg = ((j.get("choices") or [{}])[0]).get("message") or {}
        return _calls_from_openai(msg), _strip_think(msg.get("content"))

    def chat(self, messages, temperature, max_tokens, timeout, role):
        calls, text = self._ask(messages, None, temperature, max_tokens, timeout, role)
        if not text:
            raise LLMError("The built-in model returned an empty answer.", "error", "builtin")
        return text

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        calls, text = self._ask(messages, tools, temperature, max_tokens, timeout, role, force)
        if not (calls or text):
            raise LLMError("The built-in model returned an empty answer.", "error", "builtin")
        return AIMessage(text, calls)


class OpenAICompat(Provider):
    """A cloud with an OpenAI-compatible Chat Completions API and its own key slot (Gemini, OpenRouter, Mistral, DeepSeek, Cerebras, Together).
    Models: the one set in Settings, else the best one the service lists (GET /models), else the preset default."""
    name, base, key_name, model_name, default_model, pref = "", "", "", "", "", ()

    def key(self):
        return clean_secret(Config.get(self.key_name))

    def configured_model(self):
        return clean_secret(Config.get(self.model_name, "")) or ""

    def rank(self, m, role):
        for i, rx in enumerate(self.pref):
            if re.search(rx, m, re.I):
                return i
        return 50

    def _hdr(self):
        h = {"Authorization": f"Bearer {self.key()}"}
        if self.name == "openrouter":
            h.update({"HTTP-Referer": "https://github.com/jarvis-assistant", "X-Title": "JARVIS"})
        return h

    def _list_models(self):
        r = requests.get(self.base + "/models", headers=self._hdr(), timeout=8)
        if r.status_code != 200:
            _raise_http(self.name, r)
        out = []
        for m in r.json().get("data", []):
            mid = str(m.get("id", ""))
            out.append(mid[len("models/"):] if mid.startswith("models/") else mid)
        return [m for m in out if m and not re.search(r"embed|image|tts|audio|live|transcri|aqa|imagen|veo|learnlm|robotics", m, re.I)]

    def candidates(self, role):
        out = super().candidates(role)
        if self.default_model and self.default_model not in out and self._bad.get(self.default_model, 0) < time.time():
            out.append(self.default_model)
        return out[:4]

    def chat(self, messages, temperature, max_tokens, timeout, role):
        last = None
        for model in self.candidates(role) or [self.default_model]:
            try:
                r = requests.post(self.base + "/chat/completions", headers=self._hdr(), timeout=timeout,
                                  json={"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens})
            except requests.RequestException as e:
                raise _net_error(self.name, e)
            if r.status_code == 200:
                text = _strip_think(((r.json().get("choices") or [{}])[0].get("message") or {}).get("content"))
                if text:
                    _tls.model = model
                    return text
                last = LLMError(f"{NAMES[self.name]} returned an empty answer.", "error", self.name)
                continue
            try:
                _raise_http(self.name, r, model)
            except LLMError as e:
                last = e
                if e.kind == "model" or (r.status_code == 400 and "model" in _err_message(r).lower()):
                    self.mark_bad(model)
                    continue
                raise
        raise last or LLMError(f"{NAMES[self.name]} did not answer.", "error", self.name)

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        last = None
        for model in self.candidates(role) or [self.default_model]:
            try:
                msg = _openai_tools_request(self.name, self.base, self._hdr(), model, messages, tools, temperature, max_tokens, timeout, None, force)
                _tls.model = model
                return msg
            except LLMError as e:
                last = e
                if e.kind == "model":
                    self.mark_bad(model, 900)
                    continue
                raise
        raise last or LLMError(f"{NAMES[self.name]} did not answer.", "error", self.name)


class Gemini(OpenAICompat):
    name, base, key_name, model_name = "gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "GeminiAPIKey", "GeminiModel"
    default_model = "gemini-2.5-flash"
    pref = (r"flash(?!.*lite)(?!.*preview)", r"flash", r"pro(?!.*preview)", r"pro", r"gemma")

    def rank(self, m, role):
        base = super().rank(m, role)
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", m)
        newer = -float(v.group(1)) if v else 0.0            # newest version first inside the same rank
        return base * 100 + newer


class OpenRouter(OpenAICompat):
    name, base, key_name, model_name = "openrouter", "https://openrouter.ai/api/v1", "OpenRouterAPIKey", "OpenRouterModel"
    default_model = "openrouter/auto"

    def _list_models(self):                   # hundreds of models: rely on the configured one or the auto router
        return []


class Mistral(OpenAICompat):
    name, base, key_name, model_name = "mistral", "https://api.mistral.ai/v1", "MistralAPIKey", "MistralModel"
    default_model = "mistral-small-latest"
    pref = (r"mistral-small-latest", r"mistral-medium-latest", r"mistral-large-latest", r"ministral")


class DeepSeek(OpenAICompat):
    name, base, key_name, model_name = "deepseek", "https://api.deepseek.com/v1", "DeepSeekAPIKey", "DeepSeekModel"
    default_model = "deepseek-chat"
    pref = (r"deepseek-chat", r"deepseek")


class Cerebras(OpenAICompat):
    name, base, key_name, model_name = "cerebras", "https://api.cerebras.ai/v1", "CerebrasAPIKey", "CerebrasModel"
    default_model = ""
    pref = (r"gpt-oss-120b", r"llama-3\.3-70b", r"qwen", r"llama")


class Together(OpenAICompat):
    name, base, key_name, model_name = "together", "https://api.together.xyz/v1", "TogetherAPIKey", "TogetherModel"
    default_model = "meta-llama/Llama-3.3-70B-Instruct-Turbo"

    def _list_models(self):
        return []


class Cohere(Provider):
    """Cohere's Chat API v2 (Command models), with tool calling. Same behaviour as JARVIS Android's CohereProvider."""
    name = "cohere"
    base = "https://api.cohere.com"
    PREF = (r"command-a-plus", r"command-a-\d", r"command-r-plus", r"command-r-\d", r"command-r7b", r"command")
    TOOL_MODELS = ("command-a-plus-05-2026", "command-a-03-2025", "command-r-plus-08-2024", "command-r7b-12-2024")
    NO_TOOLS = re.compile(r"aya|c4ai|vision|translate|reasoning|embed|rerank|classify|summarize|transcribe|north", re.I)

    def key(self):
        return clean_secret(Config.get("CohereAPIKey"))

    def configured_model(self):
        return clean_secret(Config.get("CohereModel", ""))

    def rank(self, m, role):
        for i, rx in enumerate(self.PREF):
            if re.search(rx, m):
                return i
        return 50

    def _hdr(self):
        return {"Authorization": f"Bearer {self.key()}", "X-Client-Name": "jarvis-desktop"}

    def _list_models(self):
        r = requests.get(self.base + "/v1/models?endpoint=chat&page_size=100", headers=self._hdr(), timeout=8)
        if r.status_code != 200:
            _raise_http("cohere", r)
        return [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]

    def _cands(self, role, tools):
        c = self.candidates(role) or list(self.TOOL_MODELS)
        if tools:
            cfg = self.configured_model()
            c = [m for m in ([cfg] if cfg else []) + c + list(self.TOOL_MODELS) if m and not self.NO_TOOLS.search(m)]
        out = []
        for m in c:
            if m not in out and self._bad.get(m, 0) < time.time():
                out.append(m)
        return out[:4] or list(self.TOOL_MODELS[:1])

    @staticmethod
    def _text(msg):
        return _strip_think("".join(part.get("text", "") for part in (msg.get("content") or []) if isinstance(part, dict)))

    @staticmethod
    def _wire(messages):
        out = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                out.append({"role": "assistant", "tool_plan": (m.get("content") or "").strip() or "Calling the tools I need.", "tool_calls": m["tool_calls"]})
            elif m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": m.get("content", "")})
            else:
                out.append({"role": m["role"], "content": m.get("content") or ""})
        return out

    def _post(self, body, timeout):
        try:
            return requests.post(self.base + "/v2/chat", headers=self._hdr(), json=body, timeout=timeout)
        except requests.RequestException as e:
            raise _net_error("cohere", e)

    def chat(self, messages, temperature, max_tokens, timeout, role):
        last = None
        for model in self._cands(role, False):
            r = self._post({"model": model, "messages": self._wire(messages), "temperature": temperature, "max_tokens": max_tokens}, timeout)
            if r.status_code == 200:
                text = self._text(r.json().get("message") or {})
                if text:
                    _tls.model = model
                    return text
                last = LLMError("Cohere returned an empty answer.", "error", "cohere")
                continue
            try:
                _raise_http("cohere", r, model)
            except LLMError as e:
                last = e
                if e.kind == "model":
                    self.mark_bad(model)
                    continue
                raise
        raise last or LLMError("Cohere did not answer.", "error", "cohere")

    def chat_tools(self, messages, tools, temperature, max_tokens, timeout, role, force=False):
        last = None
        for model in self._cands(role, True):
            body = {"model": model, "messages": self._wire(messages), "tools": tools, "temperature": temperature, "max_tokens": max_tokens}
            if force:
                body["tool_choice"] = "REQUIRED"
            r = self._post(body, timeout)
            if r.status_code == 200:
                msg = r.json().get("message") or {}
                calls, text = _calls_from_openai(msg), self._text(msg)
                if calls or text:
                    _tls.model = model
                    return AIMessage(text, calls, msg.get("tool_plan", "") or "")
                last = LLMError("Cohere returned an empty answer.", "error", "cohere")
                continue
            if r.status_code == 400 and "tool" in _err_message(r).lower():
                self.mark_bad(model, 3600)
                last = LLMError(f"Cohere model {model} can't use tools.", "model", "cohere", 400)
                continue
            try:
                _raise_http("cohere", r, model)
            except LLMError as e:
                last = e
                if e.kind == "model":
                    self.mark_bad(model)
                    continue
                raise
        raise last or LLMError("Cohere did not answer.", "error", "cohere")


PROVIDERS = {p.name: p for p in (Builtin(), Groq(), Gemini(), Cohere(), OpenRouter(), Mistral(), DeepSeek(), Cerebras(), Together(), OpenAI(), Ollama())}
_COOLDOWN = {"auth": 600, "access": 600, "quota": 1800, "rate": 45, "network": 20, "model": 120}
_LOCAL = ("builtin", "ollama")


def mode() -> str:
    m = Config.get("AIMode", "").lower()
    return m if m in ("auto", "cloud", "local") else "auto"


_net = {"ok": True, "ts": 0.0}


def online(force=False) -> bool:
    """Is there an internet connection? (a 0.6 s TCP check, remembered for 20 s) - offline, cloud AIs are skipped at once instead of timing out."""
    if not force and time.time() - _net["ts"] < 20:
        return _net["ok"]
    import socket
    ok = False
    for host in (("1.1.1.1", 53), ("8.8.8.8", 53), ("api.groq.com", 443)):
        try:
            with socket.create_connection(host, timeout=0.6):
                ok = True
                break
        except OSError:
            continue
    _net.update(ok=ok, ts=time.time())
    return ok


CLOUD = ("groq", "gemini", "cohere", "openrouter", "mistral", "deepseek", "cerebras", "together", "openai")


def cloud_order():
    """Cloud providers best first; the PreferredCloud setting (Settings > AI) moves one to the front."""
    pref = Config.get("PreferredCloud", "auto").strip().lower()
    return ([pref] if pref in CLOUD else []) + [c for c in CLOUD if c != pref]


def cloud_ready() -> bool:
    """A cloud AI is set up, reachable and not cooling down after errors."""
    return any(PROVIDERS[n].configured() and not Health.cooling(n) for n in CLOUD) and online()


def local_ready() -> bool:
    return any(PROVIDERS[n].configured() for n in _LOCAL)


def order(role="chat", simple=False):
    """Providers to try, best first.
    local  -> only this PC.   cloud -> only the cloud.
    auto   -> commands, background work and short requests on this PC (quick, private); conversation in the cloud when online, this PC otherwise.
    `simple` = a short command ('open chrome'): the small built-in model is quicker than any round trip to the cloud."""
    local = list(_LOCAL)
    cloud = cloud_order()
    m = mode()
    if m == "local":
        return local
    if m == "cloud":
        return cloud
    if role in ("background", "interpret", "fast") or simple:
        return local + cloud
    if not online():
        return local + cloud           # the cloud ones are still listed: online() is re-checked after 20 s
    return cloud + local


def configured() -> bool:
    return any(PROVIDERS[n].configured() for n in order("chat"))


def last() -> dict:
    return getattr(_tls, "meta", {}) or {}


def chat(messages, temperature=0.7, max_tokens=1024, timeout=25, role="chat") -> str:
    return _dispatch(role, lambda p: p.chat(messages, temperature, max_tokens, timeout, role), _is_simple(messages))


def _is_simple(messages) -> bool:
    try:
        from Backend.ai import LocalLLM
        return LocalLLM.looks_simple(messages)
    except Exception:
        return False


def chat_tools(messages, tools, temperature=0.3, max_tokens=900, timeout=30, role="agent", force=False) -> AIMessage:
    """One step of the agent loop: the AI answers with text, tool calls, or both. Provider fallback / cooldowns work exactly like chat().
    force=True asks the provider to REQUIRE a tool call (used when a request obviously needs one and the AI only talked)."""
    return _dispatch(role, lambda p: p.chat_tools(messages, tools, temperature, max_tokens, timeout, role, force), _is_simple(messages))


def _dispatch(role, call, simple=False):
    t_all = time.time()
    tried, failures = [], []
    for ignore_cooldown in (False, True):
        for name in order(role, simple):
            p = PROVIDERS[name]
            if not p.configured():
                continue
            if Health.cooling(name) and not ignore_cooldown:
                failures.append((name, f"cooling down ({Health.cooldown_left(name)}s)"))
                continue
            if name in tried:
                continue
            tried.append(name)
            _tls.model = ""
            t0 = time.time()
            try:
                text = call(p)
                ms = (time.time() - t0) * 1000
                Health.ok(name, ms)
                fallback = bool(failures) and name != order(role, simple)[0]
                if fallback:
                    Health.fell_back(name)
                    _emit({"type": "fallback", "to": name, "failed": [f[0] for f in failures if "cooling" not in f[1]],
                           "why": next((f[1] for f in failures if "cooling" not in f[1]), "")})
                _tls.meta = {"provider": name, "model": getattr(_tls, "model", ""), "fallback": fallback, "ms": int(ms),
                             "failed": list(failures)}
                return text
            except LLMError as e:
                e.provider = e.provider or name
                n = Health.get(name)["consecutive"] + 1
                Health.fail(name, e.user_message, e.kind, _COOLDOWN.get(e.kind, 0) if (e.kind in ("auth", "access", "quota", "rate") or n >= 2) else 0)
                failures.append((name, e.user_message))
                log.warning("AI %s failed (%s): %s", name, e.kind, e.user_message)
                _emit({"type": "failure", "provider": name, "kind": e.kind, "message": e.user_message})
            except Exception as e:      # never leak raw exceptions
                Health.fail(name, repr(e), "error")
                failures.append((name, f"unexpected error: {e.__class__.__name__}"))
                log.exception("AI %s crashed", name)
        if tried:
            break
    _tls.meta = {"failed": failures}
    if failures:
        real = [f for f in failures if "cooling" not in f[1]] or failures
        kinds = {Health.get(n)["last_kind"] for n, _ in real}
        kind = "network" if kinds == {"network"} else ("auth" if "auth" in kinds else "error")
        raise LLMError(" ".join(f"{m}" for _, m in real[:3]) + (" No other AI is available." if len(real) < 2 else ""), kind,
                       real[0][0])
    only_local = mode() == "local"
    busy = _setup_busy()
    if busy:
        raise LLMError(f"My offline AI is still downloading ({busy}). It will be ready in a few minutes - everything else already works.", "setup")
    raise LLMError("Local AI mode is on, but my offline AI isn't installed. Open the Local AI page - one click sets it up." if only_local else
                   "No AI is available. Open the Local AI page to set up my offline AI (free, about 430 MB), or add a free Groq key in Settings > AI.", "no_key")


def _setup_busy() -> str:
    try:
        from Backend.addons import Components as C
        t = [t for t in C.manager.tasks.values() if t.state in ("running", "queued") and (t.cid.startswith("engine:llama") or t.cid.startswith("model:"))]
        return f"{int(t[0].progress * 100)}%" if t else ""
    except Exception:
        return ""


def diagnose(only=None):
    """Test every configured provider (or just `only`). Returns [{provider, ok, detail, models, ms}]."""
    out = []
    for name, p in PROVIDERS.items():
        if only and name != only:
            continue
        row = {"provider": name, "label": NAMES[name], "configured": p.configured(), "ok": False, "detail": "", "models": [], "ms": 0}
        if not p.configured():
            row["detail"] = ("Ollama isn't running (optional)." if name == "ollama" else
                             "Not installed yet - open the Local AI page." if name == "builtin" else "No API key set.")
            out.append(row)
            continue
        p.reset()
        t0 = time.time()
        try:
            row["models"] = p.discover(True)
        except LLMError as e:
            row["detail"] = e.user_message
            Health.fail(name, e.user_message, e.kind, _COOLDOWN.get(e.kind, 0))
            out.append(row)
            continue
        try:
            p.chat([{"role": "user", "content": "Reply with the single word: ready"}], 0, 8, 20, "chat")
            row["ok"], row["detail"] = True, f"OK - answered with {getattr(_tls, 'model', '') or 'default model'}"
            Health.ok(name, (time.time() - t0) * 1000)
            Health.reset_cooldown(name)
        except LLMError as e:
            row["detail"] = e.user_message
            Health.fail(name, e.user_message, e.kind, _COOLDOWN.get(e.kind, 0))
        row["ms"] = int((time.time() - t0) * 1000)
        out.append(row)
    return out


# ------------------------------------------------------------------------------------- Ollama helpers (UI)
def ollama_models():
    p = PROVIDERS["ollama"]
    return p.discover(True) if p.running(True) else []
