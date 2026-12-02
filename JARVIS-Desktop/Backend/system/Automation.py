# -*- coding: utf-8 -*-
"""Actions that touch the outside world: apps, web, content, images, messaging.

No function here deletes anything. Generated files never overwrite existing ones.
"""
import datetime
import os
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

from Backend.system import Apps, WindowControl as WC
from Backend.integrations import Browsers, Media
from Backend.core import Config, Safety
from Backend.ai import LLM
from Backend.core.Config import CONTENT_DIR, log
from Backend.core.Result import Result

IS_WIN = sys.platform == "win32"

SITES = {
    "youtube": "https://www.youtube.com", "gmail": "https://mail.google.com", "google": "https://www.google.com",
    "facebook": "https://www.facebook.com", "instagram": "https://www.instagram.com", "twitter": "https://x.com",
    "x": "https://x.com", "linkedin": "https://www.linkedin.com", "github": "https://github.com",
    "reddit": "https://www.reddit.com", "netflix": "https://www.netflix.com", "amazon": "https://www.amazon.in",
    "maps": "https://maps.google.com", "google maps": "https://maps.google.com", "chatgpt": "https://chatgpt.com",
    "whatsapp web": "https://web.whatsapp.com", "drive": "https://drive.google.com", "google drive": "https://drive.google.com",
    "stackoverflow": "https://stackoverflow.com", "wikipedia": "https://www.wikipedia.org",
    "whatsapp": "https://web.whatsapp.com", "spotify": "https://open.spotify.com", "youtube music": "https://music.youtube.com",
    "outlook": "https://outlook.live.com", "bing": "https://www.bing.com", "duckduckgo": "https://duckduckgo.com",
    "flipkart": "https://www.flipkart.com", "hotstar": "https://www.hotstar.com", "prime video": "https://www.primevideo.com",
    "telegram": "https://web.telegram.org", "pinterest": "https://www.pinterest.com", "quora": "https://www.quora.com",
    "translate": "https://translate.google.com", "google translate": "https://translate.google.com", "calendar": "https://calendar.google.com",
    "google calendar": "https://calendar.google.com", "docs": "https://docs.google.com", "google docs": "https://docs.google.com",
    "sheets": "https://sheets.google.com", "google sheets": "https://sheets.google.com", "photos": "https://photos.google.com",
}
_TLD = r"(?:com|in|org|net|io|dev|ai|co|app|edu|gov|me|tv|xyz|info)"


def _clean_app(name: str) -> str:
    name = re.sub(r"\b(the|app|application|program|please|for me)\b", " ", name.lower())
    return " ".join(name.split()).strip(" .,!?")


# -------------------------------------------------------------------- browser tasks
def browse(title, url, text, icon="globe", subtitle="", links=None) -> Result:
    """Browser-related task. Depending on BrowserMode the link opens right away ('direct') or is shown in the
    Dynamic Island / chat with a countdown and a browser picker ('countdown' | 'ask')."""
    mode = Config.get("BrowserMode", "countdown").lower()
    if mode == "direct":
        ok, msg = Browsers.open_url(url, Config.get("PreferredBrowser") or None)
        return Result(text, ok=ok, icon=icon, card={"type": "info", "title": title, "subtitle": msg, "icon": icon})
    return Result(text, icon=icon, card={"type": "browse", "title": title, "url": url, "subtitle": subtitle, "icon": icon,
                                         "links": links or [], "auto_secs": 3 if mode == "countdown" else 0})


_SYSTEM_APPS = {
    "explorer": "explorer.exe", "file explorer": "explorer.exe", "files": "explorer.exe", "notepad": "notepad.exe",
    "calculator": "calc.exe", "calc": "calc.exe", "paint": "mspaint.exe", "cmd": "cmd.exe", "command prompt": "cmd.exe",
    "powershell": "powershell.exe", "task manager": "taskmgr.exe", "control panel": "control.exe", "settings": "ms-settings:",
    "windows settings": "ms-settings:", "snipping tool": "snippingtool.exe", "terminal": "wt.exe",
    "camera": "microsoft.windows.camera:", "clock": "ms-clock:", "store": "ms-windows-store:", "this pc": "explorer.exe",
}


# ------------------------------------------------------------------ "open <thing> in <app>"
_WITH = re.compile(r"^(?P<target>.+?)\s+(?:on|in|with|using|via|inside|through|into)\s+(?:the\s+|my\s+|a\s+)?(?P<app>.+)$", re.I)
_FILE_EXT = re.compile(r"\.[A-Za-z0-9]{1,5}$")


def _site_url(target: str):
    """A website the user named -> URL, else None. Handles 'youtube', 'github.com', 'https://...'."""
    t = _clean_app(target)
    if re.match(r"^https?://", target.strip(), re.I):
        return target.strip()
    if t in SITES:
        return SITES[t]
    if re.match(rf"^[\w-]+(\.[\w-]+)*\.{_TLD}(/\S*)?$", t):
        return "https://" + t
    return None


def _looks_like_file(target: str) -> bool:
    t = target.strip().strip('"')
    if re.match(r"^[A-Za-z]:[\\/]", t) or t.startswith(("\\\\", "~", "/")):
        return True
    return bool(_FILE_EXT.search(t)) and not re.search(rf"\.{_TLD}(/|$)", t, re.I)


def find_file(name: str):
    """Locate a file the user named: a full path, or a file name in Desktop / Documents / Downloads / Pictures / Music / Videos
    (two folders deep). Read-only."""
    raw = name.strip().strip('"').strip("'")
    p = Path(os.path.expandvars(os.path.expanduser(raw)))
    if Safety.is_protected_path(str(p)):                     # C:\Windows, System32 ... are never opened or searched
        return None
    try:
        if p.is_absolute() and p.exists():
            return p
    except OSError:
        pass
    want = p.name.lower()
    if not want:
        return None
    has_ext = bool(p.suffix)
    roots = [Path.home() / d for d in ("Desktop", "Documents", "Downloads", "Pictures", "Music", "Videos")] + [Path.cwd()]
    seen = 0
    for pass_no in (1, 2):                                   # 1) exact name   2) name contained in a file name
        for root in roots:
            if not root.exists():
                continue
            base_depth = len(root.parts)
            for dirpath, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                if len(Path(dirpath).parts) - base_depth >= 2:
                    dirs[:] = []
                for f in files:
                    seen += 1
                    fl = f.lower()
                    if pass_no == 1 and (fl == want or (not has_ext and Path(f).stem.lower() == want)):
                        return Path(dirpath) / f
                    if pass_no == 2 and has_ext is False and len(want) >= 4 and want in fl:
                        return Path(dirpath) / f
                if seen > 40000:
                    return None
        if has_ext:
            break
    return None


def _exe_of(entry) -> str:
    """The .exe behind an installed-app entry (Start-Menu shortcuts are resolved)."""
    t = entry.get("target", "")
    if entry.get("kind") != "file":
        return ""
    if t.lower().endswith(".exe"):
        return t
    if t.lower().endswith(".lnk") and IS_WIN:
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", "(New-Object -ComObject WScript.Shell).CreateShortcut($args[0]).TargetPath", t],
                               capture_output=True, text=True, timeout=10, creationflags=0x08000000)
            exe = r.stdout.strip()
            return exe if exe.lower().endswith(".exe") and os.path.exists(exe) else ""
        except Exception as e:
            log.info("could not resolve shortcut %s: %s", t, e)
    return ""


def resolve_app_name(name: str):
    """What did the user mean by this application? -> ("browser", dict) | ("app", entry) | ("system", exe) | (None, None)"""
    b = Browsers.resolve(name)
    if b:
        return "browser", b
    key = _clean_app(name)
    if IS_WIN and key in _SYSTEM_APPS and _SYSTEM_APPS[key].endswith(".exe"):
        return "system", _SYSTEM_APPS[key]
    entry, score = Apps.resolve(key)
    if entry and score >= 0.8:
        return "app", entry
    return None, None


def split_with(text: str):
    """'youtube on brave browser' -> ('youtube', 'brave browser') ONLY when the part after on/in/with really is an app or browser."""
    m = _WITH.match(text.strip())
    if not m:
        return None
    kind, found = resolve_app_name(m.group("app"))
    if not kind:
        return None
    return m.group("target").strip(), m.group("app").strip(), kind, found


def open_with(target: str, app_name: str, kind: str, found) -> Result:
    """Open a website / file in the application the user NAMED (never silently in the default one)."""
    target_clean = target.strip().strip('"')
    if kind == "browser":
        if found.get("missing"):
            have = ", ".join(b["name"] for b in Browsers.list_browsers()) or "none found"
            return Result.error(f"{found['name']} doesn't seem to be installed on this PC. Browsers I can see: {have}.", icon="globe")
        bid = None if found.get("use_default") else found["id"]
        bname = "your default browser" if found.get("use_default") else found["name"]
        url, what = _site_url(target_clean), target_clean
        if url is None and _looks_like_file(target_clean):
            f = find_file(target_clean)
            if not f:
                return Result.error(f"I couldn't find a file called {target_clean} in Desktop, Documents or Downloads. Say the full path and I'll open it.", icon="file")
            url, what = f.resolve().as_uri(), f.name
        if url is None:                                       # not a known site: search it - IN THE BROWSER THE USER CHOSE
            url = "https://www.google.com/search?q=" + urllib.parse.quote(target_clean)
            ok, msg = Browsers.open_url(url, bid)
            return Result(f"I didn't recognise '{target_clean}' as a website, so I searched Google for it in {bname}." if ok else msg, ok=ok, icon="search",
                          card={"type": "info", "title": f"Google: {target_clean}", "subtitle": msg, "icon": "search"})
        ok, msg = Browsers.open_url(url, bid)
        shown = what if (_looks_like_file(what) or "." in what) else what.title()
        return Result(f"Opening {shown} in {bname}." if ok else msg, ok=ok, icon="globe",
                      card={"type": "info", "title": shown, "subtitle": msg, "icon": "globe"})
    # a normal application: it needs a file to open
    if _site_url(target_clean) and not _looks_like_file(target_clean):
        return Result.error(f"{app_name.title()} isn't a web browser, so it can't open {target_clean}. Say 'open {target_clean} in Chrome', for example.", icon="alert-triangle")
    f = find_file(target_clean)
    if not f:
        return Result.error(f"I couldn't find a file called {target_clean} in Desktop, Documents or Downloads. Say the full path and I'll open it in {app_name.title()}.", icon="file")
    exe = found if kind == "system" else _exe_of(found)
    shown = app_name.title() if kind == "system" else found["name"]
    if not exe:
        os.startfile(str(f)) if IS_WIN else None
        return Result(f"I can't hand a file to {shown} directly (it's a Store app), so I opened {f.name} with its default app instead.", icon="file",
                      card={"type": "info", "title": f.name, "subtitle": "Opened with the default app", "icon": "file"})
    try:
        subprocess.Popen([exe, str(f)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        return Result.error(f"{shown} wouldn't open {f.name}: {e}", icon="alert-triangle")
    return Result(f"Opening {f.name} in {shown}.", icon="external-link", card={"type": "info", "title": f.name, "subtitle": f"in {shown}", "icon": "external-link"})


def resolves(name: str) -> bool:
    """True when `name` clearly names something Jarvis can open: a website, a browser, a system app, an installed app or game."""
    n = (name or "").strip()
    if not n:
        return False
    if split_with(n) or _site_url(n):
        return True
    kind, _ = resolve_app_name(n)
    return bool(kind)


_CONNECT = re.compile(r"\s*(?:,|&|;|\band then\b|\bthen\b|\band also\b|\balso\b|\bplus\b|\band\b)\s+", re.I)


def split_targets(text: str, check=None):
    """'chrome and spotify' -> ['chrome', 'spotify'] - but ONLY when every piece is really something we can open (so
    'tom and jerry' stays one name). Returns [text] when it is not a list."""
    parts = [p.strip(" ,") for p in _CONNECT.split(text.strip()) if p.strip(" ,")]
    check = check or resolves
    if len(parts) > 1 and all(check(p) for p in parts):
        whole, sc = Apps.resolve(text) if not split_with(text) else (None, 0)
        if not (whole and sc >= 0.9):                    # the whole phrase is itself an app name -> not a list
            return parts
    return [text]


def combine(results) -> Result:
    """Several results -> one: every part reports, nothing is silently dropped."""
    if len(results) == 1:
        return results[0]
    last = results[-1]
    return Result(" ".join(r.text for r in results), ok=all(r.ok for r in results), icon=last.icon, card=last.card, extra=dict(last.extra))


def open_app(name: str) -> Result:
    targets = split_targets(name)                        # "chrome and spotify" -> opens BOTH
    if len(targets) > 1:
        out = []
        for t in targets:
            out.append(open_app(t))
            time.sleep(0.4)
        return combine(out)
    sw = split_with(name)                                # "youtube on brave browser" / "report.pdf in notepad"
    if sw:
        return open_with(*sw)
    app = _clean_app(name)
    if not app:
        return Result.error("Which app should I open?")
    if _looks_like_file(name):                           # "open resume.pdf" -> that file, in its default app
        f = find_file(name)
        if f:
            try:
                os.startfile(str(f)) if IS_WIN else subprocess.Popen(["xdg-open", str(f)])
                return Result(f"Opening {f.name}.", icon="file", card={"type": "info", "title": f.name, "subtitle": str(f.parent), "icon": "file"})
            except Exception as e:
                return Result.error(f"I couldn't open {f.name}: {e}", icon="file")
    # 1) already running? bring it to the front (works across displays)
    if IS_WIN:
        w = WC.find_window(app)
        if w:
            WC.focus(w.hwnd)
            return Result(f"{w.process.replace('.exe', '').title() or app.title()} is already open. "
                          f"I brought it forward on display {w.monitor}.", icon="external-link",
                          card={"type": "window", "title": w.title, "display": w.monitor, "verb": "Switched to"})
    # 2) known website / URL -> browser card (choose the browser right in the island)
    if app in SITES:
        installed, isc = Apps.resolve(app)               # Spotify / WhatsApp / Telegram installed? the app beats the website
        if not (installed and isc >= 0.95):
            return browse(app.title(), SITES[app], f"Opening {app.title()}.", "globe")
    elif re.match(r"^[\w-]+(\.[\w-]+)*\.(com|in|org|net|io|dev|ai|co|app|edu|gov)(/\S*)?$", app):
        return browse(app, "https://" + app, f"Opening {app}.", "globe")
    # 3) Windows built-ins launch instantly (AppOpener can take several seconds)
    if IS_WIN and app in _SYSTEM_APPS:
        try:
            os.startfile(_SYSTEM_APPS[app])
            return Result(f"Opening {app.title()}.", icon="external-link", card={"type": "info", "title": f"Opening {app.title()}", "icon": "external-link"})
        except Exception as e:
            log.info("startfile %s failed: %s", app, e)
    # 4) installed application - resolved against the real Start Menu / Store / registered apps index
    entry, score = Apps.resolve(app)
    if entry:
        ok, msg = Apps.launch(entry)
        if not ok:
            return Result.error(msg, icon="alert-triangle")
        if entry.get("game"):                            # games start through their launcher and take a while: say so, don't wait
            via = "" if entry["game"] == "shortcut" else f" through {entry['game']}"
            return Result(f"Launching {entry['name']}{via}. Games can take a minute to load.", icon="play-circle",
                          card={"type": "info", "title": f"Launching {entry['name']}", "subtitle": f"Starting{via}…", "icon": "loader"})
        w = WC.wait_for_window(entry["name"], 3.0) if IS_WIN else None
        if w:
            return Result(f"Opening {entry['name']}.", icon="external-link",
                          card={"type": "window", "title": w.title, "display": w.monitor, "verb": "Opened", "exe": w.exe})
        return Result(f"I started {entry['name']}. It may take a moment to appear.", icon="external-link",
                      card={"type": "info", "title": f"Starting {entry['name']}", "subtitle": "Waiting for its window…", "icon": "loader"})
    # 5) not installed: say so honestly and offer a web search (never claim success)
    hint = Apps.suggest(app)
    msg = f"I couldn't find an app called {app} on this PC."
    if hint:
        msg += " Did you mean " + " or ".join(hint[:2]) + "?"
    r = browse(f"Search the web for {app}", "https://www.google.com/search?q=" + urllib.parse.quote(app), msg + " I can search the web for it.", "search")
    r.ok = False
    r.card["auto_secs"] = 0          # never auto-open a search for a failed app launch
    return r


def close_app(name: str) -> Result:
    targets = split_targets(name, check=lambda p: resolves(p) or bool(IS_WIN and WC.find_window(_clean_app(p))))
    if len(targets) > 1:                                 # "close chrome and spotify"
        return combine([close_app(t) for t in targets])
    """Politely ask an app's window to close (WM_CLOSE). Unsaved work is protected by the app itself."""
    if not IS_WIN:
        return Result.error(WC.UNSUPPORTED)
    w = WC.find_window(_clean_app(name))
    if not w:
        return Result.error(f"I couldn't find an open window for {name}.")
    why = WC.close_block_reason(w.hwnd)
    if why:                                             # terminals, Jarvis itself and Windows system windows are never closed
        return Result(why, ok=False, icon="shield", kind="blocked")
    WC.close_window(w.hwnd)
    return Result(f"Asked {w.process.replace('.exe', '').title()} to close. If it has unsaved work it will ask you first.",
                  icon="x-circle", card={"type": "window", "title": w.title, "display": w.monitor, "verb": "Closing"})


# ---------------------------------------------------------------------- web
def google_search(topic: str) -> Result:
    return browse(f"Google: {topic}", "https://www.google.com/search?q=" + urllib.parse.quote(topic),
                  f"Searching Google for {topic}.", "search", "Google search")


def youtube_search(topic: str) -> Result:
    return browse(f"YouTube: {topic}", "https://www.youtube.com/results?search_query=" + urllib.parse.quote(topic),
                  f"Searching YouTube for {topic}.", "youtube", "YouTube search")


_PLAY_WHERE = re.compile(r"^(?P<q>.+)\s+(?:on|in|using|with|via|through)\s+(?:the\s+|my\s+)?(?P<where>[\w.+-]+(?: (?:gx|browser|music))?)\s*$", re.I)
_EXE_BASE = {"edge": "msedge", "operagx": "opera"}


def _first_video(query: str):
    """URL of the first YouTube result for `query` (no browser needed), or None."""
    try:
        import requests
        r = requests.get("https://www.youtube.com/results", params={"search_query": query}, timeout=6,
                         headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en"})
        m = re.search(r'"videoId":"([\w-]{11})"', r.text)
        if m:
            return "https://www.youtube.com/watch?v=" + m.group(1)
    except Exception as e:
        log.info("YouTube lookup failed: %s", e)
    try:
        import pywhatkit
        direct = pywhatkit.playonyt(query, open_video=False)
        if isinstance(direct, str) and direct.startswith("http"):
            return direct
    except Exception as e:
        log.info("pywhatkit lookup failed: %s", e)
    return None


def youtube_results(query: str, n: int = 10) -> list:
    """The first YouTube results for `query` as [{"title", "channel", "url", "query"}] (no browser, no API key). [] when offline."""
    try:
        import json as _json
        import requests
        r = requests.get("https://www.youtube.com/results", params={"search_query": query}, timeout=8,
                         headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept-Language": "en"})
        return parse_youtube(r.text, n)
    except Exception as e:
        log.info("YouTube results failed: %s", e)
        return []


def parse_youtube(html: str, n: int = 10) -> list:
    out, seen = [], set()
    for m in re.finditer(r'"videoRenderer":\{"videoId":"([\w-]{11})"', html or ""):
        vid = m.group(1)
        if vid in seen:
            continue
        chunk = html[m.end(): m.end() + 6000]
        t = re.search(r'"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', chunk)
        c = re.search(r'"(?:ownerText|longBylineText)":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"', chunk)
        if not t:
            continue
        try:
            title = _json_unescape(t.group(1))
            channel = _json_unescape(c.group(1)) if c else ""
        except Exception:
            continue
        seen.add(vid)
        out.append({"title": title, "channel": channel, "url": "https://www.youtube.com/watch?v=" + vid, "query": title})
        if len(out) >= n:
            break
    return out


def _json_unescape(s: str) -> str:
    import json as _json
    return _json.loads('"' + s + '"')


def play_url(title: str, url: str) -> Result:
    """Play a specific video (a numbered search result) - same tab reuse / pausing rules as play()."""
    note = ""
    if IS_WIN:
        win = Media.youtube_window("")
        if win and Media.navigate(win, url):
            return Result(f"Playing {title}.", icon="play-circle", card={"type": "info", "title": f"Play: {title}", "subtitle": "in your YouTube tab", "icon": "play-circle"})
        paused, names = Media.pause_playing()
        if paused:
            note = " I paused " + " and ".join(sorted({Media.pretty(n) for n in names})) + " first."
    if Config.get("BrowserMode", "countdown").lower() == "direct":
        ok, msg = Browsers.open_url(url, Config.get("PreferredBrowser") or None)
        return Result((f"Playing {title}." if ok else msg) + note, ok=ok, icon="play-circle")
    return browse(f"Play: {title}", url, f"Playing {title}.{note}", "play-circle", "YouTube")


def play(query: str) -> Result:
    """Play a song / video.  'play faded', 'play faded on youtube', 'play faded on brave', 'play faded on spotify'.
    Whatever is already playing is paused first (or its YouTube tab is reused), so two things never play at once."""
    query = (query or "").strip()
    browser, spotify, explicit = None, False, False
    for _ in range(2):                                            # "... on youtube on brave"
        m = _PLAY_WHERE.match(query)
        if not m:
            break
        w = m.group("where").strip().lower()
        if w in ("youtube", "you tube", "yt", "youtube music"):
            query, explicit = m.group("q").strip(), True
        elif w == "spotify":
            query, spotify, explicit = m.group("q").strip(), True, True
        else:
            kind, found = resolve_app_name(w)
            if kind != "browser":
                break
            if found.get("missing"):
                have = ", ".join(b["name"] for b in Browsers.list_browsers()) or "none found"
                return Result.error(f"{found['name']} doesn't seem to be installed on this PC. Browsers I can see: {have}.", icon="globe")
            browser, query, explicit = found, m.group("q").strip(), True
    query = re.sub(r"^(?:the\s+)?(?:song|music|video|track)\s+", "", query, flags=re.I).strip()
    if not query:
        return Result.error("What should I play?", icon="play-circle")
    if not explicit:                                              # "play GTA V" / "play minecraft" = start the game, not a YouTube search
        entry, sc = Apps.resolve(query)
        if entry and (sc >= 0.9 or (entry.get("game") and sc >= 0.86)):
            return open_app(query)

    note = ""
    if spotify:
        entry, _ = Apps.resolve("spotify")
        if entry:
            try:
                os.startfile("spotify:search:" + urllib.parse.quote(query)) if IS_WIN else None
                return Result(f"I opened Spotify's search for {query}. Spotify doesn't let me press play for you, so tap the first result.", icon="music",
                              card={"type": "info", "title": f"Spotify: {query}", "subtitle": "Search opened", "icon": "music"})
            except Exception as e:
                log.info("spotify search failed: %s", e)
        note = " Spotify isn't installed, so I used YouTube."

    url = _first_video(query) or "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    bid = (browser or {}).get("id") if browser and not browser.get("use_default") else None
    exe_base = _EXE_BASE.get(bid, bid) if bid and not str(bid).startswith("custom:") else ""

    if IS_WIN and url.startswith("https://www.youtube.com/watch"):
        win = Media.youtube_window(exe_base or "")          # a YouTube tab is already open and in front: play in THAT tab
        if win and Media.navigate(win, url):
            return Result(f"Playing {query} in the YouTube tab that was already open. I didn't open a new one.", icon="play-circle",
                          card={"type": "info", "title": f"Play: {query}", "subtitle": f"in {Media.pretty(win.process)}", "icon": "play-circle"})
    if IS_WIN:
        paused, names = Media.pause_playing()
        if paused:
            note += " I paused " + " and ".join(sorted({Media.pretty(n) for n in names})) + " first."
        elif names:
            note += " " + " and ".join(sorted({Media.pretty(n) for n in names})) + " is still making sound - I couldn't pause it, so you may want to."

    if bid or (browser and browser.get("use_default")) or Config.get("BrowserMode", "countdown").lower() == "direct":
        ok, msg = Browsers.open_url(url, bid or (Config.get("PreferredBrowser") or None))
        return Result((f"Playing {query}." if ok else msg) + note, ok=ok, icon="play-circle",
                      card={"type": "info", "title": f"Play: {query}", "subtitle": msg, "icon": "play-circle"})
    return browse(f"Play: {query}", url, f"Playing {query}.{note}", "play-circle", "YouTube")


# ------------------------------------------------------------------ content
def _unique_path(base: str):
    p = CONTENT_DIR / f"{base}.txt"
    if p.exists():  # never overwrite
        p = CONTENT_DIR / f"{base}_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt"
    return p


def write_content(topic: str) -> Result:
    topic = re.sub(r"^content\s+", "", topic).strip()
    text = LLM.chat([{"role": "system", "content": "You are a professional content writer. Write exactly what is asked, "
                      "well structured, without commentary."}, {"role": "user", "content": topic}],
                    temperature=0.7, max_tokens=1800, timeout=40)
    path = _unique_path(re.sub(r"[^\w\-]+", "_", topic.lower())[:60] or "content")
    path.write_text(text, encoding="utf-8")
    try:
        if IS_WIN:
            subprocess.Popen(["notepad.exe", str(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass
    return Result(f"I wrote it and opened it for you. It's saved as {path.name}.", icon="edit-3",
                  card={"type": "info", "title": "Content ready", "subtitle": path.name, "icon": "file-text"})


# ------------------------------------------------------------------- images
def generate_image(prompt: str) -> Result:
    """Legacy entry point (offline command parser). The AI brain uses the `image` tool, which ends up in the same place."""
    from Backend.integrations import ImageGeneration as IG
    prompt = re.sub(r"^generate image\s*(of)?\s*", "", prompt).strip()
    ok, why = IG.available()
    if not ok:
        return Result.error(why, icon="image")
    job = IG.start(prompt)
    return Result(f"Generating {prompt}. It will appear in the chat and on the island when it's ready.", icon="image",
                  card={"type": "generating", "prompt": prompt, "job": job.id}, extra={"job": job.id})


# ---------------------------------------------------------------- messaging
def send_message(kind: str, rest: str) -> Result:
    m = re.match(r"\s*(?:to\s+)?(\S+?)\s*[: ]\s*(.+)", rest)
    if not m:
        return Result.error("Tell me who to message and what to say.")
    contact, message = m.group(1).strip(":"), m.group(2).strip()
    if not IS_WIN:
        return Result.error("Messaging automation works on Windows only.")
    from Backend.integrations import Messenger
    return Result(f"Sending your {kind.title()} message to {contact}. Please don't touch the keyboard for a few seconds.",
                  icon="send", card={"type": "info", "title": f"{kind.title()} to {contact}", "subtitle": message, "icon": "send"},
                  extra={"background": lambda announce: _send_in_background(Messenger, kind, contact, message, announce)})


def _send_in_background(Messenger, kind, contact, message, announce):
    ok, text = Messenger.send(kind, contact, message)
    announce(text, ok)
