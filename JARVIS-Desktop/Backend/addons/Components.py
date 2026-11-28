# -*- coding: utf-8 -*-
r"""Downloadable components: everything optional that Jarvis fetches, installs, updates and removes by itself.

    %LOCALAPPDATA%\Jarvis\Components\
        manifest.json          what is installed (id -> version, size, date, files)
        <component-id>\        one folder per component (an AI model, the local AI engine, the Whisper engine ...)
        py\                    Python add-ons installed from source runs (pip --target); put on sys.path by `activate_paths()`

A *component* is a small object (see `Component`): it knows whether it is installed, how to install itself (with progress and cancel) and how to
remove itself. The `manager` runs installs on background threads and tells listeners about progress, so a settings page, a toast and a voice
command can all show the same download.

Safety rules of this module (it is the only code, next to Backend/core/TempClean.py, that removes files):
  * it only ever removes a folder that lies INSIDE the components folder - checked on every removal;
  * archives are extracted with a path check (no "../" tricks), downloads are verified (SHA-256 from the server when it gives one) and written to a
    .part file that replaces the real file only when complete, so an interrupted download never leaves a broken model behind and resumes next time;
  * nothing is installed without the user switching the feature on (or confirming the first-run offer).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import requests

from Backend.core import Config
from Backend.core.Config import log

CHUNK = 1 << 20
UA = {"User-Agent": "Jarvis-Assistant/4.4 (+components)"}


class ComponentError(Exception):
    """A readable problem (shown to the user as it is)."""


class Cancelled(ComponentError):
    pass


# ------------------------------------------------------------------------------------------------ places
def root() -> Path:
    p = Path(os.environ.get("JARVIS_COMPONENTS") or (Config.APP_HOME / "Components"))
    p.mkdir(parents=True, exist_ok=True)
    return p


def py_dir() -> Path:
    return root() / "py"


def path_of(cid: str) -> Path:
    return root() / re.sub(r"[^A-Za-z0-9._-]+", "_", cid)


def _inside(p: Path, base: Path) -> bool:
    try:
        p.resolve().relative_to(base.resolve())
        return True
    except (ValueError, OSError):
        return False


def activate_paths() -> None:
    """Make add-ons installed by Jarvis importable (appended, so a package that is already installed or bundled always wins)."""
    d = str(py_dir())
    if py_dir().is_dir() and d not in sys.path:
        sys.path.append(d)


# ------------------------------------------------------------------------------------------------ manifest
_mlock = threading.RLock()


def _manifest_path() -> Path:
    return root() / "manifest.json"


def manifest() -> dict:
    with _mlock:
        try:
            data = json.loads(_manifest_path().read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}


def _save_manifest(data: dict) -> None:
    with _mlock:
        tmp = str(_manifest_path()) + ".tmp"
        Path(tmp).write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, _manifest_path())


def record(cid: str, version: str = "", size: int = 0, **meta) -> None:
    with _mlock:
        m = manifest()
        m[cid] = {"version": version, "size": int(size), "installed": time.strftime("%Y-%m-%dT%H:%M:%S"), **meta}
        _save_manifest(m)


def forget(cid: str) -> None:
    with _mlock:
        m = manifest()
        if m.pop(cid, None) is not None:
            _save_manifest(m)


def dir_size(p: Path) -> int:
    total = 0
    try:
        if p.is_file():
            return p.stat().st_size
        for f in p.rglob("*"):
            try:
                if f.is_file():
                    total += f.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return total


def human(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}" if n < 100 or unit == "GB" else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


# ------------------------------------------------------------------------------------------------ downloading
def free_space(path: Path) -> int:
    try:
        return shutil.disk_usage(path if path.exists() else path.parent).free
    except OSError:
        return 1 << 62


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("Cancelled.")


def download(url: str, dest: Path, progress=None, cancel=None, sha256: str = "", headers=None, expected_size: int = 0, label: str = "") -> Path:
    """Download `url` to `dest` (resumable, verified, atomic). progress(fraction 0..1, text) is called about 4 times a second.
    The server's own SHA-256 (Hugging Face sends it as x-linked-etag for large files) is checked when `sha256` is not given."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    progress = progress or (lambda f, t: None)
    label = label or dest.name
    last_err = None
    for attempt in range(4):
        try:
            return _download_once(url, dest, part, progress, cancel, sha256, headers or {}, expected_size, label)
        except Cancelled:
            raise
        except ComponentError as e:
            if "disk" in str(e).lower() or "checksum" in str(e).lower() or "not found" in str(e).lower():
                raise
            last_err = e
        except (requests.RequestException, OSError) as e:
            last_err = ComponentError(f"Download interrupted ({e.__class__.__name__}).")
        for _ in range(attempt * 4 + 2):                  # back off 2, 6, 10 s - but react to Cancel at once
            _check_cancel(cancel)
            time.sleep(0.5)
        log.info("download of %s failed (%s) - retrying", label, last_err)
    raise last_err or ComponentError("Download failed.")


def _download_once(url, dest, part, progress, cancel, sha256, headers, expected_size, label):
    have = part.stat().st_size if part.exists() else 0
    h = {**UA, **headers}
    if have:
        h["Range"] = f"bytes={have}-"
    with requests.get(url, headers=h, stream=True, timeout=(15, 45), allow_redirects=True) as r:
        if r.status_code == 404:
            raise ComponentError(f"{label} was not found on the server (404).")
        if r.status_code in (401, 403):
            raise ComponentError(f"The server refused the download of {label} ({r.status_code}).")
        if r.status_code == 416:                            # the .part is already complete (or stale): start over
            part.unlink(missing_ok=True)
            raise requests.ConnectionError("restart")
        if r.status_code not in (200, 206):
            raise requests.ConnectionError(f"HTTP {r.status_code}")
        resumed = r.status_code == 206
        if have and not resumed:
            have = 0                                        # the server ignored Range: begin again
        total = have + int(r.headers.get("content-length") or 0) if (resumed or not have) else 0
        total = total or expected_size
        want = (sha256 or "").lower()
        if not want:
            etag = (r.headers.get("x-linked-etag") or "").strip('"').lower()
            want = etag if re.fullmatch(r"[0-9a-f]{64}", etag) else ""
        if total and free_space(dest.parent) < (total - have) + (64 << 20):
            raise ComponentError(f"Not enough disk space for {label}: it needs {human(total - have)} more, {human(free_space(dest.parent))} free.")
        hasher = hashlib.sha256() if want else None
        if hasher is not None and have:
            with open(part, "rb") as f:                     # hash what an earlier attempt already stored
                for blk in iter(lambda: f.read(CHUNK), b""):
                    hasher.update(blk)
        done, t_last, t0, b0 = have, 0.0, time.time(), have
        with open(part, "ab" if have else "wb") as f:
            for blk in r.iter_content(CHUNK):
                _check_cancel(cancel)
                if not blk:
                    continue
                f.write(blk)
                if hasher is not None:
                    hasher.update(blk)
                done += len(blk)
                now = time.time()
                if now - t_last >= 0.25:
                    t_last = now
                    speed = (done - b0) / max(0.5, now - t0)
                    eta = f", {int((total - done) / speed)} s left" if total and speed > 1 else ""
                    progress(min(0.99, done / total) if total else 0.0, f"{label}: {human(done)}" + (f" of {human(total)}" if total else "") + f" ({human(speed)}/s{eta})")
        if total and done < total:
            raise requests.ConnectionError("short read")
    if hasher is not None and hasher.hexdigest() != want:
        part.unlink(missing_ok=True)
        raise ComponentError(f"Checksum mismatch for {label} - the download was damaged. Try again.")
    os.replace(part, dest)
    progress(1.0, f"{label}: done")
    return dest


def get_json(url: str, timeout=15, headers=None):
    r = requests.get(url, headers={**UA, "Accept": "application/json", **(headers or {})}, timeout=timeout)
    if r.status_code != 200:
        raise ComponentError(f"{url} answered {r.status_code}.")
    return r.json()


# ------------------------------------------------------------------------------------------------ archives
def extract(archive: Path, dest: Path, progress=None, cancel=None) -> list:
    """Unpack a .zip / .tar.gz into `dest` (never outside it). Returns the relative file names."""
    archive, dest = Path(archive), Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    names = []
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            members = z.infolist()
            for i, m in enumerate(members):
                _check_cancel(cancel)
                target = (dest / m.filename)
                if not _inside(target, dest):
                    raise ComponentError("The archive contains an unsafe path - not unpacking it.")
                if m.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(m) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, CHUNK)
                names.append(m.filename)
                if progress and i % 8 == 0:
                    progress(i / max(1, len(members)), f"Unpacking {Path(m.filename).name}")
        return names
    if tarfile.is_tarfile(archive):
        with tarfile.open(archive) as t:
            for m in t.getmembers():
                _check_cancel(cancel)
                if m.issym() or m.islnk():
                    continue                                 # links are skipped, never followed
                target = dest / m.name
                if not _inside(target, dest):
                    raise ComponentError("The archive contains an unsafe path - not unpacking it.")
                if m.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif m.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with t.extractfile(m) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out, CHUNK)
                    os.chmod(target, m.mode & 0o777 | 0o200)
                    names.append(m.name)
        return names
    raise ComponentError("That download is not a zip / tar archive.")


def find_file(base: Path, *names: str):
    """First file below `base` whose name matches one of `names` (case-insensitive, in the order given)."""
    found = {}
    for f in Path(base).rglob("*"):
        if f.is_file():
            found.setdefault(f.name.lower(), f)
    for n in names:
        if n.lower() in found:
            return found[n.lower()]
    return None


# ------------------------------------------------------------------------------------------------ GitHub releases
_rel_cache = {}


def github_release(repo: str, ttl: float = 3600.0):
    """Latest release of `repo` ("owner/name") as (tag, [(asset name, download url), ...]). Uses the GitHub API and, when that is refused or
    rate limited, the release page itself. JARVIS_GITHUB_API / JARVIS_GITHUB_WEB point both at another host (tests, mirrors)."""
    hit = _rel_cache.get(repo)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    api = os.environ.get("JARVIS_GITHUB_API", "https://api.github.com")
    web = os.environ.get("JARVIS_GITHUB_WEB", "https://github.com")
    result = None
    try:
        j = get_json(f"{api}/repos/{repo}/releases/latest", headers={"Accept": "application/vnd.github+json"})
        result = (j.get("tag_name", ""), [(a["name"], a["browser_download_url"]) for a in j.get("assets", []) if a.get("name") and a.get("browser_download_url")])
    except (ComponentError, requests.RequestException, ValueError, KeyError):
        pass
    if not result or not result[1]:
        try:
            r = requests.get(f"{web}/{repo}/releases/latest", headers=UA, timeout=15, allow_redirects=True)
            m = re.search(r"/releases/tag/([^/?#]+)", r.url)
            if not m:
                raise ComponentError("no release tag")
            tag = m.group(1)
            html = requests.get(f"{web}/{repo}/releases/expanded_assets/{tag}", headers=UA, timeout=15).text
            seen, assets = set(), []
            for href, name in re.findall(r'href="(/[^"]+/releases/download/[^"]+/([^"/]+))"', html):
                if name not in seen:
                    seen.add(name); assets.append((name, web + href))
            result = (tag, assets)
        except (ComponentError, requests.RequestException):
            raise ComponentError(f"I couldn't look up the latest {repo.split('/')[-1]} release (no internet, or GitHub is unreachable).")
    if not result[1]:
        raise ComponentError(f"The latest {repo.split('/')[-1]} release has no downloads.")
    _rel_cache[repo] = (time.time(), result)
    return result


def _assets_of(j) -> list:
    return [(a["name"], a["browser_download_url"]) for a in j.get("assets", []) if a.get("name") and a.get("browser_download_url")]


def _web_assets(repo: str, tag: str) -> list:
    web = os.environ.get("JARVIS_GITHUB_WEB", "https://github.com")
    page = requests.get(f"{web}/{repo}/releases/expanded_assets/{tag}", headers=UA, timeout=15).text
    seen, assets = set(), []
    for href, name in re.findall(r'href="(/[^"]+/releases/download/[^"]+/([^"/]+))"', page):
        if name not in seen:
            seen.add(name); assets.append((name, web + href))
    return assets


def _release_by_tag(repo: str, tag: str):
    api = os.environ.get("JARVIS_GITHUB_API", "https://api.github.com")
    try:
        return tag, _assets_of(get_json(f"{api}/repos/{repo}/releases/tags/{tag}", headers={"Accept": "application/vnd.github+json"}))
    except (ComponentError, requests.RequestException, ValueError, KeyError, TypeError):
        pass
    try:
        return tag, _web_assets(repo, tag)
    except requests.RequestException:
        return tag, []


def _recent_releases(repo: str, n: int = 15) -> list:
    """The newest releases - pre-releases included (llama.cpp's nightly builds, where its program files live, are pre-releases) -
    as [(tag, [(asset name, url), ...])], newest first (API, then the web page)."""
    api = os.environ.get("JARVIS_GITHUB_API", "https://api.github.com")
    web = os.environ.get("JARVIS_GITHUB_WEB", "https://github.com")
    try:
        j = get_json(f"{api}/repos/{repo}/releases?per_page={n}", headers={"Accept": "application/vnd.github+json"})
        out = [(r.get("tag_name", ""), _assets_of(r)) for r in j if isinstance(r, dict) and not r.get("draft")]
        if out:
            return out
    except (ComponentError, requests.RequestException, ValueError, KeyError, TypeError):
        pass
    out = []
    try:
        html = requests.get(f"{web}/{repo}/releases", headers=UA, timeout=15).text
        for tag in list(dict.fromkeys(re.findall(r"/releases/tag/([^\"/?#]+)", html)))[:min(n, 8)]:
            out.append((tag, _web_assets(repo, tag)))
    except requests.RequestException:
        pass
    return out


def _nightly_pointer(assets) -> str:
    """llama.cpp's versioned releases (v0.8.0 ...) carry no programs, only `nightly-tag.txt` naming the nightly build that has them (b11960)."""
    url = next((u for n, u in assets if n.lower() == "nightly-tag.txt"), None)
    if not url:
        return ""
    try:
        t = requests.get(url, headers=UA, timeout=15).text.strip()
    except requests.RequestException:
        return ""
    return t if re.fullmatch(r"[\w.\-]{1,40}", t or "") else ""


def find_release(repo: str, pick):
    """(tag, [(url, name), ...]) of the newest release that has the files `pick(names) -> [names]` wants, else (tag, []).

    The newest release is not always the one with the programs: llama.cpp's "Latest" release (v0.8.0) is source code only and points to a
    nightly pre-release (b11960) that has the Windows builds, and a release is published before all of its files are uploaded. So: the latest
    release -> the nightly it points to -> the recent releases, pre-releases included."""
    def take(tag, assets):
        want = pick([a[0] for a in assets])
        if want:
            by = dict(assets)
            return tag, [(by[w], w) for w in want]
        return None

    tag, assets = "", []
    try:
        tag, assets = github_release(repo)
        hit = take(tag, assets)
        if hit:
            return hit
    except ComponentError as e:
        log.info("%s: %s - looking further", repo, e)
    pointer = _nightly_pointer(assets)
    if pointer:
        hit = take(*_release_by_tag(repo, pointer))
        if hit:
            log.info("%s: using nightly build %s (named by release %s)", repo, pointer, tag)
            return hit
    log.info("%s %s has no matching download - looking at recent releases", repo, tag or "(latest)")
    for t, a in _recent_releases(repo):
        hit = take(t, a)
        if hit:
            return hit
    if not tag and not assets:
        raise ComponentError(f"I couldn't look up the {repo.split('/')[-1]} downloads (no internet, or GitHub is unreachable).")
    return tag, []


# ------------------------------------------------------------------------------------------------ components
@dataclass
class Component:
    id: str
    title: str
    group: str                       # shown as a heading: "AI models", "Local AI engine", "Voice", "Add-ons"
    description: str = ""
    size_mb: int = 0                 # rough download size, for the list
    kind: str = "file"               # file | engine | model | pip
    meta: dict = field(default_factory=dict)

    # --- to be provided by the kinds below
    def dir(self) -> Path:
        return path_of(self.id)

    def installed(self) -> bool:
        return self.id in manifest() and self.dir().exists()

    def version(self) -> str:
        return manifest().get(self.id, {}).get("version", "")

    def size(self) -> int:
        return dir_size(self.dir()) if self.installed() else 0

    def install(self, progress, cancel) -> None:
        raise NotImplementedError

    def latest_version(self) -> str:
        return ""

    def remove(self) -> None:
        d = self.dir()
        if d.exists():
            if not _inside(d, root()) or d.resolve() == root().resolve():
                raise ComponentError("Refusing to remove a folder outside the components folder.")
            shutil.rmtree(d, ignore_errors=False)
        forget(self.id)

    def update_available(self) -> bool:
        latest, cur = self.latest_version(), self.version()
        return bool(self.installed() and latest and cur and latest != cur)


@dataclass
class DownloadComponent(Component):
    """One file fetched from a URL (an AI model, a speech model)."""
    url: str = ""
    filename: str = ""
    sha256: str = ""
    alt_urls: list = field(default_factory=list)

    def path(self) -> Path:
        return self.dir() / self.filename

    def installed(self) -> bool:
        return super().installed() and self.path().is_file()

    def install(self, progress, cancel):
        err = None
        for url in [self.url] + list(self.alt_urls):
            try:
                download(url, self.path(), progress, cancel, self.sha256, expected_size=self.size_mb << 20, label=self.title)
                break
            except Cancelled:
                raise
            except ComponentError as e:
                err = e
        else:
            raise err or ComponentError("Download failed.")
        record(self.id, self.meta.get("version", "1"), self.path().stat().st_size, file=self.filename)


@dataclass
class FilesComponent(Component):
    """A few small files fetched together (e.g. the three wake word models). files = [(url, name), ...]"""
    files: list = field(default_factory=list)

    def installed(self) -> bool:
        return super().installed() and all((self.dir() / n).is_file() for _, n in self.files)

    def install(self, progress, cancel):
        total = len(self.files) or 1
        for i, (url, name) in enumerate(self.files):
            sub = lambda f, t, i=i: progress((i + f) / total, t)           # noqa: E731
            download(url, self.dir() / name, sub, cancel, label=f"{self.title} ({i + 1}/{total})")
        record(self.id, self.meta.get("version", "1"), dir_size(self.dir()))


@dataclass
class PipComponent(Component):
    """A Python package for runs from source: installed into Components\\py with pip (not possible inside the packaged .exe)."""
    package: str = ""
    import_name: str = ""

    def installed(self) -> bool:
        if self.id in manifest():
            return True
        try:
            import importlib.util
            return importlib.util.find_spec(self.import_name or self.package) is not None
        except (ImportError, ValueError):
            return False

    def size(self) -> int:
        return dir_size(py_dir() / (self.import_name or self.package)) if self.id in manifest() else 0

    def install(self, progress, cancel):
        if getattr(sys, "frozen", False):
            raise ComponentError("This add-on can't be installed into the packaged app (it has no Python). Run Jarvis from source, or use a build that includes it.")
        py_dir().mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "-m", "pip", "install", "--target", str(py_dir()), "--upgrade", "--no-warn-script-location", "--disable-pip-version-check",
               "--progress-bar", "off", self.package]
        progress(0.05, f"Installing {self.title} with pip ...")
        flags = 0x08000000 if sys.platform == "win32" else 0
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=flags)
        tail = []
        try:
            for line in proc.stdout:
                _check_cancel_proc(cancel, proc)
                line = line.strip()
                if line:
                    tail = (tail + [line])[-6:]
                    progress(0.5, line[:90])
            proc.wait(timeout=1200)
        except Cancelled:
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
        if proc.returncode != 0:
            raise ComponentError(f"pip could not install {self.package}: {tail[-1] if tail else 'unknown error'}")
        activate_paths()
        import importlib
        importlib.invalidate_caches()
        record(self.id, self.meta.get("version", ""), 0, package=self.package)

    def remove(self):
        if self.id in manifest() and not getattr(sys, "frozen", False):
            try:
                subprocess.run([sys.executable, "-m", "pip", "uninstall", "-y", "--disable-pip-version-check", self.package],
                               capture_output=True, timeout=300, creationflags=0x08000000 if sys.platform == "win32" else 0,
                               env={**os.environ, "PYTHONPATH": str(py_dir())})
            except Exception:
                pass
            pkg = py_dir() / (self.import_name or self.package)
            if pkg.is_dir() and _inside(pkg, py_dir()):
                shutil.rmtree(pkg, ignore_errors=True)
        forget(self.id)


def _check_cancel_proc(cancel, proc):
    if cancel is not None and cancel.is_set():
        proc.kill()
        raise Cancelled("Cancelled.")


@dataclass
class ArchiveComponent(Component):
    """A program released as a zip / tar.gz (the local AI engine, the Whisper engine). `resolve()` returns [(url, filename), ...] to fetch."""
    resolve: object = None           # callable -> (version, [(url, name), ...])
    exe_names: tuple = ()

    def exe(self):
        if not self.installed():
            return None
        return find_file(self.dir(), *self.exe_names)

    def installed(self) -> bool:
        return super().installed() and (not self.exe_names or find_file(self.dir(), *self.exe_names) is not None)

    def latest_version(self) -> str:
        try:
            return self.resolve()[0]
        except Exception:
            return ""

    def install(self, progress, cancel):
        version, files = self.resolve()
        if not files:
            raise ComponentError(f"No download of {self.title} for this system was found in the recent releases. Try again later, or pick another engine on the Local AI page.")
        tmp = Path(tempfile.mkdtemp(prefix="jarvis_dl_", dir=str(root())))
        new = self.dir().with_name(self.dir().name + ".new")
        try:
            if new.exists():
                shutil.rmtree(new, ignore_errors=True)
            for i, (url, name) in enumerate(files):
                sub = lambda f, t, i=i: progress((i + f * 0.9) / len(files), t)           # noqa: E731
                arc = download(url, tmp / name, sub, cancel, label=name)
                extract(arc, new, lambda f, t: progress((i + 0.9 + f * 0.1) / len(files), t), cancel)
            if self.exe_names and not find_file(new, *self.exe_names):
                raise ComponentError(f"{self.title} was downloaded but the program inside was not found.")
            old = self.dir()
            if old.exists():
                shutil.rmtree(old, ignore_errors=True)
            os.replace(new, old)
            if sys.platform != "win32":
                for f in old.rglob("*"):
                    if f.is_file() and not f.suffix:
                        try:
                            f.chmod(f.stat().st_mode | 0o111)
                        except OSError:
                            pass
            record(self.id, version, dir_size(old), variant=self.meta.get("variant", ""))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
            if new.exists():
                shutil.rmtree(new, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ the manager
@dataclass
class Task:
    cid: str
    state: str = "queued"            # queued | running | done | error | cancelled
    progress: float = 0.0
    text: str = ""
    error: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)
    started: float = field(default_factory=time.time)


class Manager:
    def __init__(self):
        self._reg = {}               # id -> Component (or a factory result)
        self._factories = []         # callables returning more components (so the list can depend on the system)
        self.tasks = {}              # id -> Task (the latest for each component)
        self.listeners = []          # callbacks(Task) - called from worker threads
        self._lock = threading.RLock()

    # --- registry
    def register(self, comp: Component):
        self._reg[comp.id] = comp
        return comp

    def add_factory(self, fn):
        self._factories.append(fn)

    def all(self) -> list:
        out = dict(self._reg)
        for fn in self._factories:
            try:
                for c in fn():
                    out.setdefault(c.id, c)
            except Exception:
                log.debug("component factory failed", exc_info=True)
        return list(out.values())

    def get(self, cid: str):
        c = self._reg.get(cid)
        if c is not None:
            return c
        return next((x for x in self.all() if x.id == cid), None)

    def installed_ids(self) -> list:
        return [c.id for c in self.all() if c.installed()]

    def disk_used(self) -> int:
        return dir_size(root())

    # --- running installs
    def _emit(self, task: Task):
        for cb in list(self.listeners):
            try:
                cb(task)
            except Exception:
                log.debug("component listener failed", exc_info=True)

    def busy(self, cid: str) -> bool:
        t = self.tasks.get(cid)
        return bool(t and t.state in ("queued", "running"))

    def install(self, cid: str, wait: bool = False) -> Task:
        comp = self.get(cid)
        if comp is None:
            raise ComponentError(f"Unknown component: {cid}")
        running = None
        with self._lock:
            if self.busy(cid):
                running = self.tasks[cid]
            else:
                task = Task(cid)
                self.tasks[cid] = task
        if running is not None:
            if wait:                                   # already downloading (e.g. the Quick model that follows the engine): wait for that one
                while running.state in ("queued", "running"):
                    time.sleep(0.05)
            return running
        t = threading.Thread(target=self._run, args=(comp, task), daemon=True, name=f"install-{cid}")
        t.start()
        if wait:
            t.join()
        return task

    def _run(self, comp, task):
        task.state, task.text = "running", f"Starting {comp.title} ..."
        self._emit(task)

        def progress(f, text=""):
            task.progress, task.text = max(0.0, min(1.0, f)), text or task.text
            self._emit(task)
        try:
            comp.install(progress, task.cancel)
            task.state, task.progress, task.text = "done", 1.0, f"{comp.title} is ready."
        except Cancelled:
            task.state, task.text = "cancelled", "Cancelled."
        except ComponentError as e:
            task.state, task.error, task.text = "error", str(e), str(e)
            log.info("installing %s failed: %s", comp.id, e)
        except Exception as e:
            task.state, task.error = "error", f"{e.__class__.__name__}: {e}"
            task.text = task.error
            log.exception("installing %s crashed", comp.id)
        self._emit(task)

    def cancel(self, cid: str) -> bool:
        t = self.tasks.get(cid)
        if t and t.state in ("queued", "running"):
            t.cancel.set()
            return True
        return False

    def remove(self, cid: str):
        comp = self.get(cid)
        if comp is None:
            raise ComponentError(f"Unknown component: {cid}")
        if self.busy(cid):
            raise ComponentError("It is being downloaded right now - cancel that first.")
        comp.remove()
        self.tasks.pop(cid, None)

    def ensure(self, ids, wait: bool = False) -> list:
        """Start installing every component in `ids` that is missing (they download side by side). Returns the tasks that were started."""
        started = []
        for cid in ids:
            c = self.get(cid)
            if c is not None and not c.installed() and not self.busy(cid):
                started.append(self.install(cid, wait=wait))
        return started


manager = Manager()
