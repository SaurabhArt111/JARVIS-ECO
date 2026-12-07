# -*- coding: utf-8 -*-
"""SkillMaker - skills Jarvis writes for itself (v5.9.1) - "make a skill that converts currencies", then "convert 50 dollars to rupees".

When a request needs something Jarvis has no tool for, it can WRITE one: a small Python function, saved under Data/skills/<name>.py with a JSON
header (name, description, examples, arguments). Nothing it writes runs until YOU approve it:

  1. make(request)      -> the AI writes the code; a strict check (below) rejects anything dangerous; the skill is saved as "waiting for approval"
                           and you are told where to read it (Commands page > Skills, or Data/skills).
  2. approve(name)      -> only after you looked at it (Commands page button, or "approve the skill <name>").
  3. run(name, args)    -> runs in a SEPARATE Python process (isolated mode, no site packages from the project, 20 s limit, 1 MB of output),
                           gets the args as JSON on stdin and returns what the function returns.

The check (static, before approval and again before every run): imports only from a short allow-list (maths, dates, text, json, csv,
urllib.parse, requests for web APIs); no eval / exec / compile / __import__ / open-for-writing / os / subprocess / ctypes / sockets / registry;
no names that delete, kill or change the system. It is a guard rail, not a sandbox - which is why you approve each skill yourself.
"""
import ast
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from Backend.core import Config
from Backend.core.Config import log

SKILL_DIR = Path(getattr(Config, "DATA_DIR", Path("Data"))) / "skills"
ALLOWED_IMPORTS = {"math", "statistics", "datetime", "time", "re", "json", "csv", "random", "decimal", "fractions", "string", "textwrap",
                   "itertools", "functools", "collections", "calendar", "urllib.parse", "html", "unicodedata", "requests", "zoneinfo", "base64",
                   "hashlib", "uuid", "io"}
BANNED_NAMES = {"eval", "exec", "compile", "__import__", "globals", "locals", "vars", "getattr", "setattr", "delattr", "breakpoint", "input",
                "memoryview", "exit", "quit", "help"}
BANNED_ATTRS = {"system", "popen", "remove", "unlink", "rmdir", "rmtree", "kill", "terminate", "chmod", "chown", "rename", "replace", "write_text",
                "write_bytes", "mkdir", "makedirs", "spawn", "fork", "startfile", "__subclasses__", "__globals__", "__builtins__", "__code__",
                "__class__", "__bases__", "__mro__"}
NAME_RX = re.compile(r"^[a-z][a-z0-9_]{2,40}$")

WRITE_PROMPT = """You write ONE small, safe Python 3 skill for a desktop assistant called Jarvis.
Return ONLY a JSON object, no prose, no code fences:
{"name": "snake_case_name", "description": "what it does in one sentence", "examples": ["how a user would ask", "..."],
 "args": {"arg_name": "what it is"}, "code": "the python source"}
Rules for "code":
- Define exactly: def run(args: dict) -> str   (return a short answer for the user, in plain words)
- Only these imports: math, statistics, datetime, time, re, json, csv, random, decimal, fractions, string, textwrap, itertools, functools,
  collections, calendar, urllib.parse, html, unicodedata, requests, zoneinfo, base64, hashlib, uuid, io.
- requests may call public web APIs that need no key (timeout=10). No files, no os, no subprocess, no eval/exec, no system changes.
- Handle missing or bad args by returning a friendly sentence. Keep it under 80 lines.
The user wants: """


class SkillError(Exception):
    pass


def check(code: str) -> list:
    """Problems that block a skill (empty list = it passed)."""
    problems = []
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"it doesn't parse ({e.msg}, line {e.lineno})"]
    has_run = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name not in ALLOWED_IMPORTS:
                    problems.append(f"import {a.name} is not allowed")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            if mod not in ALLOWED_IMPORTS or node.level:
                problems.append(f"from {mod} import ... is not allowed")
        elif isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            problems.append(f"{node.id}() is not allowed")
        elif isinstance(node, ast.Attribute) and (node.attr in BANNED_ATTRS or node.attr.startswith("__")):
            problems.append(f".{node.attr} is not allowed")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
            problems.append("open() is not allowed (skills don't touch files)")
        elif isinstance(node, ast.FunctionDef) and node.name == "run" and node in tree.body:
            has_run = True
    if not has_run:
        problems.append("there is no top-level def run(args)")
    return sorted(set(problems))


def _path(name: str) -> Path:
    if not NAME_RX.match(name or ""):
        raise SkillError("That isn't a valid skill name.")
    return SKILL_DIR / f"{name}.py"


def _meta_path(name: str) -> Path:
    return SKILL_DIR / f"{name}.json"


def list_skills() -> list:
    out = []
    if SKILL_DIR.exists():
        for m in sorted(SKILL_DIR.glob("*.json")):
            try:
                d = json.loads(m.read_text(encoding="utf-8"))
                d["code"] = (SKILL_DIR / f"{d['name']}.py").read_text(encoding="utf-8")
                out.append(d)
            except Exception:
                continue
    return out


def get(name: str) -> dict:
    for s in list_skills():
        if s["name"] == name:
            return s
    raise SkillError(f"There is no skill called {name}.")


def save(meta: dict, code: str, approved: bool = False) -> dict:
    name = str(meta.get("name", "")).strip().lower()
    p = _path(name)
    problems = check(code)
    if problems:
        raise SkillError("I wrote it, but it failed the safety check: " + "; ".join(problems[:4]) + ".")
    SKILL_DIR.mkdir(parents=True, exist_ok=True)
    d = {"name": name, "description": str(meta.get("description", ""))[:200], "examples": [str(x)[:120] for x in (meta.get("examples") or [])][:6],
         "args": {str(k)[:30]: str(v)[:120] for k, v in dict(meta.get("args") or {}).items()}, "approved": bool(approved),
         "created": int(time.time()), "runs": 0, "request": str(meta.get("request", ""))[:300]}
    p.write_text(code, encoding="utf-8")
    _meta_path(name).write_text(json.dumps(d, indent=1), encoding="utf-8")
    return d


def make(request: str) -> dict:
    """Ask the AI to write a skill for [request]; saved NOT approved. Raises SkillError with a plain reason."""
    from Backend.ai import LLM
    raw = LLM.chat([{"role": "system", "content": "You are a careful senior Python developer. Output strict JSON only."},
                    {"role": "user", "content": WRITE_PROMPT + request.strip()[:500]}], temperature=0.2, max_tokens=1800, timeout=60, role="chat")
    m = re.search(r"\{.*\}", raw or "", re.S)
    if not m:
        raise SkillError("The AI didn't return a skill I could read. Try describing it a bit differently.")
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        raise SkillError("The AI's answer wasn't valid. Try again in a moment.")
    name = re.sub(r"[^a-z0-9_]", "_", str(d.get("name", "")).lower()).strip("_")[:40] or "my_skill"
    if not name[0].isalpha():
        name = "s_" + name
    if _path(name).exists() and get(name).get("approved"):
        name = f"{name}_{int(time.time()) % 1000}"
    d["name"], d["request"] = name, request
    return save(d, str(d.get("code", "")), approved=False)


def approve(name: str, on: bool = True) -> dict:
    d = get(name)
    if on and check(d["code"]):
        raise SkillError("It no longer passes the safety check, so it can't be approved.")
    d["approved"] = bool(on)
    meta = {k: v for k, v in d.items() if k != "code"}
    _meta_path(name).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return d


def delete(name: str) -> None:
    for p in (_path(name), _meta_path(name)):
        try:
            p.unlink()
        except OSError:
            pass


_RUNNER = r"""
import json, sys, importlib.util
spec = importlib.util.spec_from_file_location("skill", sys.argv[1])
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
args = json.loads(sys.stdin.read() or "{}")
try:
    out = mod.run(args)
    sys.stdout.write(json.dumps({"ok": True, "text": str(out)[:4000]}))
except Exception as e:
    sys.stdout.write(json.dumps({"ok": False, "text": f"The skill stopped: {e.__class__.__name__}: {str(e)[:200]}"}))
"""


def run(name: str, args: dict, timeout: float = 20.0) -> dict:
    """Run an APPROVED skill in its own Python process. -> {"ok", "text"}"""
    d = get(name)
    if not d.get("approved"):
        return {"ok": False, "text": f"The skill {name} is waiting for your approval (Commands page > Skills). I don't run code you haven't looked at."}
    problems = check(d["code"])
    if problems:
        return {"ok": False, "text": "The skill failed the safety check: " + "; ".join(problems[:3])}
    exe = sys.executable
    if exe.lower().endswith("pythonw.exe"):
        exe = exe[:-11] + "python.exe"
    flags = 0x08000000 if sys.platform == "win32" else 0
    try:
        p = subprocess.run([exe, "-I", "-c", _RUNNER, str(_path(name))], input=json.dumps(args or {}), capture_output=True, text=True,
                           timeout=timeout, creationflags=flags)
        out = json.loads((p.stdout or "")[:1_000_000] or "{}")
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": f"The skill {name} took longer than {int(timeout)} s and was stopped."}
    except Exception as e:
        log.info("skill %s failed to run: %s", name, e)
        return {"ok": False, "text": f"The skill {name} couldn't run ({e.__class__.__name__})."}
    try:
        meta = {k: v for k, v in d.items() if k != "code"}
        meta["runs"] = int(meta.get("runs", 0)) + 1
        meta["last_run"] = int(time.time())
        _meta_path(name).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    except Exception:
        pass
    return {"ok": bool(out.get("ok")), "text": str(out.get("text") or "The skill gave no answer.")}


def catalogue() -> str:
    """One line per approved skill, for the AI's tool description."""
    rows = [f"{s['name']}: {s['description']} (args: {', '.join(s['args']) or 'none'})" for s in list_skills() if s.get("approved")]
    return "; ".join(rows)[:1500]
