# -*- coding: utf-8 -*-
"""Installed-application index (Start Menu shortcuts, Store/UWP apps, registered exe paths, and GAMES from
Steam, the Epic Games launcher and .url shortcuts - so "play GTA V" can really start the game).

`resolve("photoshop")` returns the real app or None - so the assistant never claims to open something that
isn't installed.
"""
import difflib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from Backend.core.Config import log

IS_WIN = sys.platform == "win32"
_idx, _ts, _lock, _building = [], 0.0, threading.Lock(), False
_SKIP = re.compile(r"uninstall|readme|release notes|license|documentation|user guide|\bhelp\b|website|web site|manual|changelog|"
                   r"visit |support|troubleshoot|repair", re.I)


def _norm(s):
    s = re.sub(r"\(.*?\)", " ", s.lower())
    s = re.sub(r"\b(microsoft|google|adobe|the|app|application|desktop|2\d{3})\b", " ", s)
    return " ".join(re.findall(r"[a-z0-9\+\#]+", s))


def _start_menu():
    out = []
    roots = [os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dp, _, files in os.walk(root):
            for f in files:
                if f.lower().endswith(".lnk"):
                    name = f[:-4]
                    if not _SKIP.search(name):
                        out.append({"name": name, "kind": "file", "target": os.path.join(dp, f)})
    return out


def _uwp():
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
                           capture_output=True, text=True, timeout=20, creationflags=0x08000000)
        import json
        data = json.loads(r.stdout) if r.stdout.strip() else []
        data = data if isinstance(data, list) else [data]
        return [{"name": d["Name"], "kind": "appsfolder", "target": d["AppID"]} for d in data if d.get("Name") and d.get("AppID")
                and not _SKIP.search(d["Name"])]
    except Exception as e:
        log.info("Get-StartApps failed: %s", e)
        return []


def _app_paths():
    out = []
    try:
        import winreg
        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                k = winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths")
            except OSError:
                continue
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    n = winreg.EnumKey(k, i)
                    path = winreg.QueryValue(k, n).strip('"')
                    if n.lower().endswith(".exe") and os.path.exists(path):
                        out.append({"name": n[:-4], "kind": "file", "target": path})
                except OSError:
                    continue
    except Exception:
        pass
    return out


_SKIP_GAMES = re.compile(r"redistributable|proton|steam linux runtime|steamworks|sdk|dedicated server|benchmark|soundtrack|\btool\b|driver", re.I)


def _steam_roots():
    """Folders that hold Steam libraries (the main install plus any extra library drives)."""
    roots = []
    try:
        import winreg
        for hive, sub, val in ((winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
                               (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath")):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    roots.append(winreg.QueryValueEx(k, val)[0])
            except OSError:
                continue
    except Exception:
        pass
    roots += [os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Steam"), os.path.join(os.environ.get("ProgramFiles", ""), "Steam")]
    libs, seen = [], set()
    for r in roots:
        r = os.path.normpath(r) if r else ""
        if not r or r.lower() in seen or not os.path.isdir(r):
            continue
        seen.add(r.lower()); libs.append(r)
        vdf = os.path.join(r, "steamapps", "libraryfolders.vdf")
        try:
            with open(vdf, "r", encoding="utf-8", errors="replace") as f:
                for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                    p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                    if p.lower() not in seen and os.path.isdir(p):
                        seen.add(p.lower()); libs.append(p)
        except OSError:
            continue
    return libs


def _steam(libs=None):
    """Installed Steam games -> launched through steam://rungameid/<id>."""
    out = []
    for lib in (libs if libs is not None else _steam_roots()):
        steamapps = os.path.join(lib, "steamapps")
        try:
            names = os.listdir(steamapps)
        except OSError:
            continue
        for fn in names:
            if not (fn.startswith("appmanifest_") and fn.endswith(".acf")):
                continue
            try:
                with open(os.path.join(steamapps, fn), "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
                appid = re.search(r'"appid"\s+"(\d+)"', txt)
                name = re.search(r'"name"\s+"([^"]+)"', txt)
                if appid and name and not _SKIP_GAMES.search(name.group(1)):
                    out.append({"name": name.group(1), "kind": "url", "target": f"steam://rungameid/{appid.group(1)}", "game": "Steam"})
            except OSError:
                continue
    return out


def _epic(manifest_dir=None):
    """Installed Epic Games -> launched through the Epic launcher protocol."""
    out = []
    d = manifest_dir or os.path.join(os.environ.get("ProgramData", ""), r"Epic\EpicGamesLauncher\Data\Manifests")
    try:
        names = os.listdir(d)
    except OSError:
        return out
    for fn in names:
        if not fn.endswith(".item"):
            continue
        try:
            with open(os.path.join(d, fn), "r", encoding="utf-8", errors="replace") as f:
                j = json.load(f)
            name, app = j.get("DisplayName"), j.get("AppName")
            if name and app and not j.get("bIsIncompleteInstall") and not _SKIP_GAMES.search(name):
                ns, item = j.get("CatalogNamespace", ""), j.get("CatalogItemId", "")
                out.append({"name": name, "kind": "url", "game": "Epic Games",
                            "target": f"com.epicgames.launcher://apps/{ns}%3A{item}%3A{app}?action=launch&silent=true"})
        except (OSError, ValueError):
            continue
    return out


def _url_shortcuts(roots=None):
    """Desktop / Start Menu .url shortcuts that point at a launcher (steam://, uplay://, battlenet:// ...) - not at a website."""
    out = []
    roots = roots if roots is not None else [
        os.path.join(os.path.expanduser("~"), "Desktop"), os.path.join(os.environ.get("PUBLIC", ""), "Desktop"),
        os.path.join(os.environ.get("ProgramData", ""), r"Microsoft\Windows\Start Menu\Programs"),
        os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for dp, _, files in os.walk(root):
            for f in files:
                if not f.lower().endswith(".url") or _SKIP.search(f):
                    continue
                try:
                    with open(os.path.join(dp, f), "r", encoding="utf-8", errors="replace") as fh:
                        m = re.search(r"^URL=(.+)$", fh.read(), re.M)
                    if m and not re.match(r"https?://", m.group(1).strip(), re.I):
                        out.append({"name": f[:-4], "kind": "url", "target": m.group(1).strip(), "game": "shortcut"})
                except OSError:
                    continue
    return out


def _build():
    global _idx, _ts, _building
    try:
        items = []
        if IS_WIN:
            items = _start_menu() + _uwp() + _app_paths() + _steam() + _epic() + _url_shortcuts()
        elif sys.platform == "darwin":
            for d in ("/Applications", "/System/Applications"):
                if os.path.isdir(d):
                    items += [{"name": f[:-4], "kind": "mac", "target": os.path.join(d, f)} for f in os.listdir(d) if f.endswith(".app")]
        seen, out = set(), []
        for it in items:
            key = _norm(it["name"])
            if key and key not in seen:
                seen.add(key)
                it["key"] = key
                out.append(it)
        _idx, _ts = out, time.time()
        log.info("app index built: %d apps", len(out))
    finally:
        _building = False


def warm(force=False):
    """Build the index in the background (called at startup)."""
    global _building
    if _building or (not force and _idx and time.time() - _ts < 600):
        return
    _building = True
    threading.Thread(target=_build, daemon=True, name="app-index").start()


def index():
    if not _idx or time.time() - _ts > 900:
        warm()
    end = time.time() + 12
    while not _idx and _building and time.time() < end:    # first use: wait for the index
        time.sleep(0.1)
    return _idx


def _score(q, key):
    if q == key:
        return 1.0
    qt, kt = q.split(), key.split()
    if key.startswith(q) or q.startswith(key):
        return 0.93
    if qt and all(any(t == k or k.startswith(t) for k in kt) for t in qt):
        return 0.9
    if q in key:
        return 0.86
    return difflib.SequenceMatcher(None, q, key).ratio() * 0.95


_ALIAS = {"gta": "grand theft auto", "gta v": "grand theft auto v", "gta 5": "grand theft auto v", "gta5": "grand theft auto v",
          "gta iv": "grand theft auto iv", "gta 4": "grand theft auto iv", "gta vi": "grand theft auto vi", "gta 6": "grand theft auto vi",
          "gta san andreas": "grand theft auto san andreas", "gta sa": "grand theft auto san andreas", "rdr2": "red dead redemption 2",
          "rdr 2": "red dead redemption 2", "csgo": "counter strike global offensive", "cs go": "counter strike global offensive",
          "cs2": "counter strike 2", "cs 2": "counter strike 2", "cod": "call of duty", "mw2": "call of duty modern warfare 2",
          "mc": "minecraft", "lol": "league of legends", "valo": "valorant", "pubg": "pubg battlegrounds", "bgmi": "battlegrounds mobile india",
          "fifa": "ea sports fc", "apex": "apex legends", "ow": "overwatch", "ow2": "overwatch 2", "wow": "world of warcraft",
          "dota": "dota 2", "nfs": "need for speed", "hogwarts": "hogwarts legacy", "witcher": "the witcher 3 wild hunt", "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code", "ms word": "word",
          "ms excel": "excel", "ms powerpoint": "powerpoint", "ppt": "powerpoint", "ps": "photoshop", "cmd": "command prompt",
          "browser": "chrome", "files": "file explorer", "teams": "microsoft teams", "obs": "obs studio"}


_ROMAN = {"ii": "2", "iii": "3", "iv": "4", "v": "5", "vi": "6", "vii": "7", "viii": "8", "ix": "9", "x": "10"}
_ARABIC = {v: k for k, v in _ROMAN.items()}
_SPOKEN = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}


def _variants(q: str):
    """The query plus its spelling with the trailing number swapped between roman and arabic ("gta v" <-> "gta 5")."""
    out = [q]
    parts = q.split()
    if len(parts) > 1:
        last = parts[-1]
        if last in _SPOKEN:                                   # "far cry five" -> "far cry 5"
            out.append(" ".join(parts[:-1] + [_SPOKEN[last]]))
            last = _SPOKEN[last]
        if last in _ROMAN:
            out.append(" ".join(parts[:-1] + [_ROMAN[last]]))
        elif last in _ARABIC:
            out.append(" ".join(parts[:-1] + [_ARABIC[last]]))
    return out


def resolve(query: str, threshold=0.74):
    """Return (entry, score) for the best installed app or game, or (None, best_score)."""
    q = _norm(query)
    if not q:
        return None, 0.0
    qs = []
    for v in _variants(q):
        a = _ALIAS.get(v, v)
        qs += [a] + [x for x in _variants(a) if x != a]
    best, bs = None, 0.0
    for it in index():
        s = max(_score(x, it["key"]) for x in qs)
        if s > bs:
            best, bs = it, s
    return (best, bs) if bs >= threshold else (None, bs)


def suggest(query: str, n=3):
    q = _norm(query)
    scored = sorted(((_score(q, it["key"]), it["name"]) for it in index()), reverse=True)[:n]
    return [name for s, name in scored if s >= 0.62]


def launch(entry) -> tuple:
    """Start the app. Returns (ok, message)."""
    try:
        if entry["kind"] == "appsfolder":
            os.startfile("shell:AppsFolder\\" + entry["target"])
        elif entry["kind"] == "mac":
            subprocess.Popen(["open", entry["target"]])
        else:
            os.startfile(entry["target"])
        return True, f"Launched {entry['name']}"
    except Exception as e:
        return False, f"Windows refused to start {entry['name']}: {e}"
