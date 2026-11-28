# -*- coding: utf-8 -*-
"""Installed browsers / custom apps and 'open this URL in ...'."""
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from Backend.core import Config
from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
_KNOWN = {  # id -> (display name, relative exe paths under Program Files roots)
    "chrome": ("Google Chrome", [r"Google\Chrome\Application\chrome.exe"]),
    "edge": ("Microsoft Edge", [r"Microsoft\Edge\Application\msedge.exe"]),
    "firefox": ("Mozilla Firefox", [r"Mozilla Firefox\firefox.exe"]),
    "brave": ("Brave", [r"BraveSoftware\Brave-Browser\Application\brave.exe"]),
    "opera": ("Opera", [r"Opera\opera.exe", r"Programs\Opera\opera.exe"]),
    "operagx": ("Opera GX", [r"Opera GX\opera.exe", r"Programs\Opera GX\opera.exe"]),
    "vivaldi": ("Vivaldi", [r"Vivaldi\Application\vivaldi.exe"]),
}
_cache = None


def _roots():
    return [os.environ.get(k) for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if os.environ.get(k)]


def custom_apps():
    """User-added apps: 'Name|C:\\path\\app.exe;Name2|path2' in .env (CustomBrowsers)."""
    out = []
    for item in Config.get("CustomBrowsers", "").split(";"):
        if "|" in item:
            n, p = item.split("|", 1)
            if n.strip() and p.strip():
                out.append({"id": "custom:" + n.strip().lower(), "name": n.strip(), "path": p.strip(), "custom": True})
    return out


def add_custom(path: str):
    path = str(path).strip().strip('"')
    if not path:
        return None
    name = Path(path).stem.replace("_", " ").title()
    cur = [c for c in custom_apps() if c["path"].lower() != path.lower()]
    items = ";".join(f"{c['name']}|{c['path']}" for c in cur) + (";" if cur else "") + f"{name}|{path}"
    Config.save({"CustomBrowsers": items})
    refresh()
    return {"id": "custom:" + name.lower(), "name": name, "path": path, "custom": True}


def refresh():
    global _cache
    _cache = None


def list_browsers():
    """[{id, name, path, default?, custom?}] - installed browsers first, then user-added apps."""
    global _cache
    if _cache is None:
        found = {}
        if IS_WIN:
            for bid, (name, rels) in _KNOWN.items():
                for root in _roots():
                    for rel in rels:
                        p = os.path.join(root, rel)
                        if os.path.exists(p):
                            found.setdefault(bid, {"id": bid, "name": name, "path": p})
            try:                                         # also read the registry (catches unusual installs)
                import winreg
                for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
                    try:
                        base = winreg.OpenKey(hive, r"SOFTWARE\Clients\StartMenuInternet")
                    except OSError:
                        continue
                    for i in range(winreg.QueryInfoKey(base)[0]):
                        try:
                            kn = winreg.EnumKey(base, i)
                            name = winreg.QueryValue(base, kn) or kn
                            cmd = winreg.QueryValue(base, kn + r"\shell\open\command").strip('"')
                            exe = re.match(r'"?([^"]+?\.exe)', cmd, re.I)
                            if not exe or not os.path.exists(exe.group(1)):
                                continue
                            bid = next((k for k in _KNOWN if k in name.lower().replace(" ", "")), re.sub(r"\W+", "", name.lower()))
                            found.setdefault(bid, {"id": bid, "name": name, "path": exe.group(1)})
                        except OSError:
                            continue
            except Exception:
                pass
        else:
            for bid, exe in (("chrome", "google-chrome"), ("chromium", "chromium"), ("firefox", "firefox"), ("brave", "brave-browser"),
                             ("edge", "microsoft-edge"), ("opera", "opera"), ("vivaldi", "vivaldi")):
                p = shutil.which(exe)
                if p:
                    found[bid] = {"id": bid, "name": _KNOWN.get(bid, (bid.title(),))[0], "path": p}
        _cache = list(found.values())
    d = default_id()
    out = [dict(b, default=(b["id"] == d)) for b in _cache] + custom_apps()
    return sorted(out, key=lambda b: (not b.get("default"), b.get("custom", False), b["name"]))


def default_id():
    if not IS_WIN:
        return ""
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice")
        prog = winreg.QueryValueEx(k, "ProgId")[0].lower()
        for key, needle in (("edge", "msedge"), ("chrome", "chrome"), ("firefox", "firefox"), ("brave", "brave"),
                            ("operagx", "operagx"), ("opera", "opera"), ("vivaldi", "vivaldi")):
            if needle in prog:
                return key
    except Exception:
        pass
    return ""


def default_name():
    d = default_id()
    for b in list_browsers():
        if b["id"] == d:
            return b["name"]
    return "your default browser"


def open_url(url: str, browser_id: str = None):
    """Open `url` in the chosen browser/app (None = system default). Returns (ok, message)."""
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = "https://" + url
    try:
        if browser_id:
            b = next((x for x in list_browsers() if x["id"] == browser_id), None)
            if b:
                if IS_WIN or not sys.platform == "darwin":
                    subprocess.Popen([b["path"], url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    subprocess.Popen(["open", "-a", b["path"], url])
                return True, f"Opened in {b['name']}"
        webbrowser.open(url)
        return True, "Opened in your default browser"
    except Exception as e:
        log.warning("open_url failed: %s", e)
        try:
            webbrowser.open(url)
            return True, "Opened in your default browser"
        except Exception:
            return False, f"Couldn't open the link: {e}"


# ------------------------------------------------------------------------------ "in brave", "on the chrome browser"
_KNOWN_NAMES = {"chrome": "Google Chrome", "edge": "Microsoft Edge", "firefox": "Mozilla Firefox", "brave": "Brave", "opera": "Opera",
                "opera gx": "Opera GX", "vivaldi": "Vivaldi", "safari": "Safari", "chromium": "Chromium", "arc": "Arc"}


def _norm_name(name: str) -> str:
    n = re.sub(r"\b(?:the|my|web|browser|app|application|google|microsoft|mozilla|please|window|tab|new)\b", " ", (name or "").lower())
    return " ".join(n.split())


def resolve(name: str):
    """Turn a spoken browser/app name into something Browsers.open_url can use.

    -> installed browser dict        {"id", "name", "path"}
    -> {"use_default": True}         "in my browser" / "in the browser"
    -> {"missing": True, "name": X}  a real browser name that is NOT installed (say so - don't guess)
    -> None                          not a browser at all
    """
    n = _norm_name(name)
    raw = (name or "").lower()
    if not n:
        return {"use_default": True} if re.search(r"\bbrowser\b", raw) else None
    for b in list_browsers():
        bn = _norm_name(b["name"])
        if n in (b["id"], bn) or n.replace(" ", "") == b["id"] or n.replace(" ", "") == bn.replace(" ", ""):
            return b
    if n in _KNOWN_NAMES or n.replace(" ", "") in {k.replace(" ", "") for k in _KNOWN_NAMES}:
        return {"missing": True, "name": _KNOWN_NAMES.get(n, n.title())}
    return None
