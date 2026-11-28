# -*- coding: utf-8 -*-
r"""Temp-file cleaner: "clear the temp files on my PC".

This is the ONE place where Jarvis removes files, and it is deliberately narrow:

  * it only ever works inside the user's own temp folder (%TEMP% / %TMP% / %LOCALAPPDATA%\Temp), and only when that folder is really called
    "Temp" or "tmp" - never a drive root, the user profile, the Windows folder or anything the caller passes in that is not a temp folder;
  * a file that is open somewhere (Windows refuses to delete it) is simply left alone - nothing is forced, no process is closed;
  * things Jarvis itself needs are never touched: the PyInstaller folder it runs from (_MEIxxxx, also those of other one-file apps, which may be
    running right now), its own data / settings folder, and anything modified in the last minute (an installer that is unpacking right now);
  * links and junctions are never followed, and a time limit stops it running for ever on a huge folder.

Everything else in the Safety layer still refuses delete requests.
"""
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass, field

IS_WIN = sys.platform == "win32"
MIN_AGE_S = 60                  # files younger than this are left alone (something may be unpacking / writing them right now)
TIME_LIMIT_S = 90               # give up after this long; what was not reached stays for the next time
MAX_DEPTH = 64
_REPARSE = 0x400                # FILE_ATTRIBUTE_REPARSE_POINT: a junction / symlink / OneDrive placeholder
_NAMES = ("temp", "tmp")


# ----------------------------------------------------------------------------------------- which folders
def _norm(p) -> str:
    return os.path.normcase(os.path.abspath(str(p)))


def is_temp_root(path) -> bool:
    """A folder this module is willing to empty: it exists, is not a drive root, and is named Temp / tmp."""
    try:
        p = os.path.abspath(str(path))
        if not p or not os.path.isdir(p) or os.path.dirname(p) == p:
            return False
        return os.path.basename(p.rstrip("\\/")).lower() in _NAMES
    except Exception:
        return False


def temp_roots() -> list:
    """The user's temp folders on Windows (nothing on other systems: this is a Windows assistant, and /tmp is not ours to empty)."""
    if not IS_WIN:
        return []
    cands = [os.environ.get("TEMP"), os.environ.get("TMP"), tempfile.gettempdir()]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(os.path.join(local, "Temp"))
    out, seen = [], set()
    for c in cands:
        if c and _norm(c) not in seen and is_temp_root(c):
            seen.add(_norm(c)); out.append(os.path.abspath(c))
    return out


def _keep_paths() -> list:
    """Folders that must survive: where this program runs from (PyInstaller's extraction folder) and where Jarvis keeps its own data."""
    keep = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        keep.append(_norm(meipass))
    try:
        from Backend.core import Config
        keep += [_norm(Config.DATA_DIR), _norm(Config.APP_HOME)]
    except Exception:
        pass
    return keep


def _protected(path, keep) -> bool:
    """`path` is, contains, or lies inside one of the folders in `keep`."""
    n = _norm(path)
    for k in keep:
        if n == k or n.startswith(k + os.sep) or k.startswith(n + os.sep):
            return True
    return False


def _is_other_onefile(name: str) -> bool:
    return name.lower().startswith("_mei")


def _is_link(entry) -> bool:
    try:
        if entry.is_symlink():
            return True
        st = entry.stat(follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & _REPARSE)
    except OSError:
        return True


# ----------------------------------------------------------------------------------------- the report
def human(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else (f"{n:.1f} {unit}" if n < 100 else f"{n:.0f} {unit}")
        n /= 1024
    return f"{n:.1f} TB"


@dataclass
class Report:
    roots: list = field(default_factory=list)
    files: int = 0              # files removed (or that would be, in a dry run)
    dirs: int = 0               # folders removed
    freed: int = 0              # bytes
    in_use: int = 0             # could not be removed - open somewhere / no permission
    young: int = 0              # left alone because they are brand new
    kept: int = 0               # left alone on purpose (Jarvis's own folders, other apps' unpacked folders, links)
    seconds: float = 0.0
    timed_out: bool = False
    dry_run: bool = False

    @property
    def left(self) -> int:
        return self.in_use + self.young + self.kept

    def summary(self) -> str:
        if not self.roots:
            return "I couldn't find a temporary folder to clean."
        verb = "could free" if self.dry_run else "cleared"
        if self.files == 0 and self.dirs == 0:
            msg = "Your temp folder is already clean." if not self.left else "There was nothing I could safely clear in your temp folder."
        else:
            msg = f"I {verb} {self.files:,} temp file{'s' if self.files != 1 else ''}"
            if self.dirs:
                msg += f" and {self.dirs:,} folder{'s' if self.dirs != 1 else ''}"
            msg += f", {human(self.freed)} in total."
        if self.left and not self.dry_run:
            msg += f" I left {self.left:,} item{'s' if self.left != 1 else ''} alone because they are in use or still needed."
        if self.timed_out:
            msg += " It was taking long, so I stopped - ask again to continue."
        return msg


# ----------------------------------------------------------------------------------------- the work
def _remove_file(path) -> bool:
    try:
        os.unlink(path)
        return True
    except PermissionError:
        try:
            os.chmod(path, 0o666)                           # a read-only file: allowed to go. An open one still fails below.
            os.unlink(path)
            return True
        except OSError:
            return False
    except OSError:
        return False


def _clean_dir(path, rep, ctx, depth) -> bool:
    """Empty `path` as far as possible. True when nothing was left in it (so the caller may remove the folder itself)."""
    if depth > MAX_DEPTH:
        rep.kept += 1
        return False
    try:
        entries = list(os.scandir(path))
    except OSError:
        rep.in_use += 1
        return False
    empty = True
    for e in entries:
        if time.monotonic() > ctx["deadline"]:
            rep.timed_out = True
            return False
        try:
            if _is_link(e):
                rep.kept += 1; empty = False
                continue
            if e.is_dir(follow_symlinks=False):
                if _is_other_onefile(e.name) or _protected(e.path, ctx["keep"]):
                    rep.kept += 1; empty = False
                    continue
                if not _clean_dir(e.path, rep, ctx, depth + 1):
                    empty = False
                    continue
                if ctx["dry"]:
                    rep.dirs += 1
                    continue
                try:
                    os.rmdir(e.path)
                    rep.dirs += 1
                except OSError:
                    rep.in_use += 1; empty = False
                continue
            st = e.stat(follow_symlinks=False)
            if ctx["now"] - st.st_mtime < ctx["min_age"]:
                rep.young += 1; empty = False
                continue
            if _protected(e.path, ctx["keep"]):
                rep.kept += 1; empty = False
                continue
            if ctx["dry"] or _remove_file(e.path):
                rep.files += 1; rep.freed += st.st_size
            else:
                rep.in_use += 1; empty = False
        except OSError:
            rep.in_use += 1; empty = False
    return empty


def clean(roots=None, min_age_s: float = MIN_AGE_S, dry_run: bool = False, time_limit_s: float = TIME_LIMIT_S) -> Report:
    """Empty the temp folders (or, for tests, the given `roots`, which must still be folders named Temp / tmp). Never raises."""
    rep = Report(dry_run=dry_run)
    t0 = time.monotonic()
    ctx = {"deadline": t0 + time_limit_s, "keep": _keep_paths(), "now": time.time(), "min_age": float(min_age_s), "dry": dry_run}
    for root in (temp_roots() if roots is None else list(roots)):
        if not is_temp_root(root):
            continue
        rep.roots.append(os.path.abspath(root))
        if _protected(root, [k for k in ctx["keep"] if k == _norm(root)]):          # never empty the folder Jarvis itself lives in
            rep.kept += 1
            continue
        try:
            _clean_dir(os.path.abspath(root), rep, ctx, 0)
        except Exception:
            rep.in_use += 1
        if rep.timed_out:
            break
    rep.seconds = time.monotonic() - t0
    return rep


# ----------------------------------------------------------------------------------------- what the user said
_VERBS = {"clean", "cleanup", "clear", "delete", "remove", "empty", "wipe", "purge", "flush", "erase", "free", "get", "rid", "clearing", "cleaning", "deleting"}
_TEMP = {"temp", "temporary", "tmp", "temps"}
_FILLER = {"the", "my", "all", "of", "in", "on", "from", "pc", "computer", "laptop", "machine", "please", "jarvis", "can", "you", "could", "would",
           "and", "now", "for", "me", "to", "up", "old", "unused", "junk", "useless", "unnecessary", "files", "file", "folder", "folders", "data", "directory",
           "dir", "items", "stuff", "local", "appdata", "a", "an", "this", "that", "i", "want", "need", "just", "also", "then", "it", "are", "is", "not",
           "being", "used", "usage", "which", "thats", "that's", "internet", "again", "off", "out", "space", "temp", "tmp",
           "temporary", "temps", "will", "do", "go", "ahead", "so", "that", "hey", "ok", "okay", "with", "your", "our", "everything", "by", "any", "every", "whatever"}


def is_temp_cleanup_request(text: str) -> bool:
    r"""True ONLY for a request that is nothing but "clean the temp files" (in any phrasing: "clear %temp%", "delete all temp files in my pc",
    "clean AppData\Local\Temp"). Strict on purpose: one word that names anything else ("... and my photos", "... and the downloads folder",
    "... C:\Windows") makes it False, and the normal delete guard then refuses the whole request."""
    if not text:
        return False
    t = re.sub(r"[%\\/_.:,;!?\-]+", " ", text.lower())
    t = re.sub(r"\bwindows\s+(pc|computer|laptop|machine)\b", r"\1", t)         # "my Windows PC" is fine; a path under "Windows" is not
    words = re.findall(r"[a-z0-9']+", t)
    if not words or not (set(words) & _TEMP) or not (set(words) & _VERBS):
        return False
    return all(w in _VERBS or w in _TEMP or w in _FILLER for w in words)


def run():
    """Clean the temp folders and answer as a Result (what the chat / island shows and Jarvis says)."""
    from Backend.core.Result import Result
    rep = clean()
    return Result(rep.summary(), ok=bool(rep.roots), icon="wind", kind="action", extra={"temp_clean": rep.__dict__})
