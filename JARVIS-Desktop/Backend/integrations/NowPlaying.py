# -*- coding: utf-8 -*-
"""What is playing right now - and control over it.

Two sources, best first:
1. Windows' own media session (GlobalSystemMediaTransportControls, "SMTC"): the same data as the volume flyout.
   Gives title, artist, album, which app, playing/paused, position and length for Spotify, Apple Music, Media Player,
   VLC and every browser tab that plays media (YouTube, Spotify Web ...). Needs `pip install winrt-runtime
   winrt-Windows.Media.Control winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams`
   (or the older `winsdk`).
2. Fallback without those packages: the window titles of apps that are producing sound right now ("Artist - Song" in
   Spotify, "Video - YouTube - Chrome" in a browser ...).

`LevelMeter` reads the real output loudness (what you hear) so the Dynamic Island can dance to the music.
"""
import asyncio
import re
import sys
import threading
import time
from dataclasses import dataclass, field

from Backend.core.Config import log

IS_WIN = sys.platform == "win32"


def _safe_mode() -> int:
    try:
        from Backend.core import Crash
        return Crash.safe_mode()
    except Exception:
        return 0


@dataclass
class Track:
    title: str = ""
    artist: str = ""
    album: str = ""
    app: str = ""                      # friendly app name ("Spotify", "YouTube in Chrome")
    app_id: str = ""
    status: str = "stopped"            # playing | paused | stopped
    position: float = 0.0              # seconds
    duration: float = 0.0
    source: str = ""                   # smtc | window
    thumb: bytes = b""                 # cover art (PNG/JPEG bytes) when Windows provides it
    can_prev: bool = True
    can_next: bool = True
    video: object = None               # VideoState when this is a VIDEO playing on some display (see video_state), else None
    stamp: float = field(default_factory=time.time)

    @property
    def playing(self) -> bool:
        return self.status == "playing"

    @property
    def has_track(self) -> bool:
        return bool(self.title)

    def live_position(self) -> float:
        """Position now (SMTC reports a snapshot; advance it while playing)."""
        if self.playing and self.duration:
            return max(0.0, min(self.duration, self.position + (time.time() - self.stamp)))
        return self.position

    def describe(self) -> str:
        if not self.has_track:
            return "Nothing is playing."
        by = f" by {self.artist}" if self.artist else ""
        st = {"playing": "playing", "paused": "paused", "stopped": "stopped"}.get(self.status, self.status)
        return f"“{self.title}”{by} is {st} on {self.app or 'your PC'}."


_FRIENDLY = [("spotify", "Spotify"), ("applemusic", "Apple Music"), ("apple", "Apple Music"), ("zune", "Media Player"), ("zunemusic", "Media Player"),
             ("wmplayer", "Windows Media Player"), ("vlc", "VLC"), ("chrome", "Chrome"), ("msedge", "Edge"), ("edge", "Edge"), ("firefox", "Firefox"),
             ("brave", "Brave"), ("opera", "Opera"), ("vivaldi", "Vivaldi"), ("musicbee", "MusicBee"), ("foobar", "foobar2000"), ("tidal", "TIDAL"),
             ("308046b0af4a39cb", "Firefox"), ("amazonmusic", "Amazon Music"), ("deezer", "Deezer"), ("itunes", "iTunes"), ("youtube", "YouTube Music"), ("potplayer", "PotPlayer"),
             ("mpc", "Media Player Classic"), ("groove", "Groove Music"), ("netflix", "Netflix"), ("primevideo", "Prime Video")]
_BROWSERS = {"chrome", "msedge", "edge", "firefox", "brave", "opera", "vivaldi"}


def friendly_app(app_id: str) -> str:
    low = (app_id or "").lower().replace(".exe", "")
    for k, v in _FRIENDLY:
        if k in low:
            return v
    base = re.split(r"[!_.]", app_id or "")[0]
    return base.title() if base else ""


# --------------------------------------------------------------------------------------- SMTC (winrt)
_loop = None
_loop_lock = threading.Lock()


def _get_loop():
    global _loop
    with _loop_lock:
        if _loop is None or not _loop.is_running():
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="smtc-loop").start()
        return _loop


def _run(coro, timeout=4.0):
    return asyncio.run_coroutine_threadsafe(coro, _get_loop()).result(timeout)


def _winrt():
    """(MediaManager, StatusEnum, streams module or None) from whichever binding is installed, else None."""
    if _safe_mode() >= 1:                      # restarted after a crash: window titles only
        return None
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MM
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as PS
        try:
            from winrt.windows.storage import streams as ST
        except Exception:
            ST = None
        return MM, PS, ST
    except Exception:
        pass
    try:
        from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as MM
        from winsdk.windows.media.control import GlobalSystemMediaTransportControlsSessionPlaybackStatus as PS
        try:
            from winsdk.windows.storage import streams as ST
        except Exception:
            ST = None
        return MM, PS, ST
    except Exception:
        return None


_mgr = None


async def _manager(MM):
    global _mgr
    if _mgr is None:
        _mgr = await MM.request_async()
    return _mgr


def _status_name(PS, st) -> str:
    try:
        if st == PS.PLAYING:
            return "playing"
        if st == PS.PAUSED:
            return "paused"
    except Exception:
        pass
    return "stopped"


def _secs(v) -> float:
    try:
        return float(v.total_seconds())
    except Exception:
        try:
            return float(v) / 1e7
        except Exception:
            return 0.0


async def _read_thumb(props, ST) -> bytes:
    if ST is None or props is None or getattr(props, "thumbnail", None) is None:
        return b""
    try:
        stream = await props.thumbnail.open_read_async()
        size = int(stream.size)
        if not size or size > 3_000_000:
            return b""
        reader = ST.DataReader(stream)
        await reader.load_async(size)
        buf = bytearray(size)
        reader.read_bytes(buf)
        return bytes(buf)
    except Exception:
        return b""


async def _smtc_track(want_thumb=True):
    api = _winrt()
    if api is None:
        return None
    MM, PS, ST = api
    mgr = await _manager(MM)
    sessions = list(mgr.get_sessions())
    cur = mgr.get_current_session()
    chosen = None
    for s in sessions:                                      # prefer something that is actually playing
        try:
            if _status_name(PS, s.get_playback_info().playback_status) == "playing":
                chosen = s
                break
        except Exception:
            continue
    chosen = chosen or cur or (sessions[0] if sessions else None)
    if chosen is None:
        return Track(source="smtc")
    props = await chosen.try_get_media_properties_async()
    info = chosen.get_playback_info()
    tl = chosen.get_timeline_properties()
    app_id = chosen.source_app_user_model_id or ""
    t = Track(title=(props.title or "").strip(), artist=(props.artist or "").strip(), album=(props.album_title or "").strip(),
              app=friendly_app(app_id), app_id=app_id, status=_status_name(PS, info.playback_status), source="smtc")
    try:
        t.duration = max(0.0, _secs(tl.end_time) - _secs(tl.start_time))
        t.position = max(0.0, _secs(tl.position))
        lu = tl.last_updated_time
        if t.playing and lu is not None:                    # the snapshot was taken at last_updated_time
            import datetime
            age = (datetime.datetime.now(datetime.timezone.utc) - lu).total_seconds()
            if 0 <= age < 3600:
                t.position += age
        t.stamp = time.time()
        if t.duration:
            t.position = min(t.position, t.duration)
    except Exception:
        pass
    try:
        c = info.controls
        t.can_prev, t.can_next = bool(c.is_previous_enabled), bool(c.is_next_enabled)
    except Exception:
        pass
    if want_thumb and t.title:
        t.thumb = await _read_thumb(props, ST)
    return t


async def _smtc_control(action: str, value: float = 0.0):
    api = _winrt()
    if api is None:
        return False
    MM, PS, ST = api
    mgr = await _manager(MM)
    sessions = list(mgr.get_sessions())
    s = None
    for x in sessions:
        try:
            if _status_name(PS, x.get_playback_info().playback_status) == "playing":
                s = x
                break
        except Exception:
            pass
    s = s or mgr.get_current_session() or (sessions[0] if sessions else None)
    if s is None:
        return False
    if action == "toggle":
        return bool(await s.try_toggle_play_pause_async())
    if action == "play":
        return bool(await s.try_play_async())
    if action == "pause":
        return bool(await s.try_pause_async())
    if action == "next":
        return bool(await s.try_skip_next_async())
    if action == "previous":
        return bool(await s.try_skip_previous_async())
    if action == "stop":
        return bool(await s.try_stop_async())
    if action == "seek":
        return bool(await s.try_change_playback_position_async(int(value * 1e7)))
    return False


# ------------------------------------------------------------------------ window-title fallback
_TITLE_TAILS = [r"\s[-–—]\s(?:Google Chrome|Microsoft.{0,3}Edge|Mozilla Firefox|Brave|Opera|Vivaldi)$", r"\sand \d+ more pages?.*$",
                r"\s[-–—]\s(?:Personal|Work|Profile \d+).*$", r"\s[-–—]\sVLC media player$", r"\s[-–—]\sWindows Media Player$"]
_SITE_TAIL = re.compile(r"\s[-–—]\s(YouTube Music|YouTube|Spotify|SoundCloud|Netflix|Prime Video|Twitch|Vimeo|JioSaavn|Gaana|Apple Music|Deezer|TIDAL)\s*$", re.I)
_IDLE_TITLES = {"spotify", "spotify free", "spotify premium", "apple music", "youtube", "youtube music", "netflix", "new tab", ""}


def parse_window_title(process: str, title: str):
    """(title, artist, app) from a window title, or None when it does not look like media."""
    base = (process or "").lower().replace(".exe", "")
    t = (title or "").strip()
    if not t or t.lower() in _IDLE_TITLES:
        return None
    if base == "spotify":
        if " - " not in t:
            return None
        artist, _, song = t.partition(" - ")
        return song.strip(), artist.strip(), "Spotify"
    for tail in _TITLE_TAILS:
        t = re.sub(tail, "", t, flags=re.I).strip()
    site = ""
    m = _SITE_TAIL.search(t)
    if m:
        site = m.group(1)
        t = t[:m.start()].strip()
    t = re.sub(r"^\(\d+\)\s*", "", t)                      # YouTube's "(3) Video title" notification count
    if not t or t.lower() in _IDLE_TITLES:
        return None
    app = friendly_app(base)
    if site and base in _BROWSERS:
        app = f"{site} in {app}"
    return t, "", app


def _window_track():
    from Backend.integrations import Media
    from Backend.system import WindowControl as WC
    procs = Media.playing_processes(max_age=2.5)         # the audio engine need not be asked every second
    if not procs:
        return Track(source="window")
    wins = WC.list_windows()
    for pr in procs:
        for w in sorted([x for x in wins if x.process.lower() == pr], key=lambda x: (not x.active, x.minimized)):
            got = parse_window_title(pr, w.title)
            if got:
                return Track(title=got[0], artist=got[1], app=got[2], app_id=pr, status="playing", source="window")
    return Track(app=friendly_app(procs[0]), app_id=procs[0], status="playing", source="window")     # sound with no readable title


# ------------------------------------------------------------------------------------------ public
_cache = (0.0, None)
_cache_lock = threading.Lock()


def smtc_available() -> bool:
    return IS_WIN and _winrt() is not None


def get_track(max_age: float = 0.7, thumb: bool = False) -> Track:
    """The current track (cached for `max_age` seconds so several callers do not hammer Windows)."""
    global _cache
    with _cache_lock:
        ts, tr = _cache
        if tr is not None and time.time() - ts < max_age and (tr.thumb or not thumb):
            return tr
    tr = None
    if IS_WIN:
        try:
            tr = _run(_smtc_track(want_thumb=thumb))
        except Exception as e:
            log.info("SMTC read failed (%s); falling back to window titles", e)
            tr = None
        if tr is None or (not tr.has_track and tr.status != "playing"):
            try:
                alt = _window_track()
                if alt.has_track or alt.playing or tr is None:
                    tr = alt
            except Exception as e:
                log.info("window-title now-playing failed: %s", e)
    tr = tr or Track()
    with _cache_lock:
        _cache = (time.time(), tr)
    return tr


def control(action: str, value: float = 0.0) -> bool:
    """toggle | play | pause | next | previous | stop | seek. True when a media session accepted it."""
    global _cache
    with _cache_lock:
        _cache = (0.0, None)
    if IS_WIN and _winrt() is not None:
        try:
            return bool(_run(_smtc_control(action, value)))
        except Exception as e:
            log.info("SMTC control failed: %s", e)
    return False


class Watcher:
    """Polls the current track in a background thread and calls `callback(track)` when anything visible changes."""

    def __init__(self, callback, interval: float = 1.0):
        self.callback, self.interval = callback, interval
        self._stop = threading.Event()
        self._thread = None
        self._last = None
        self.track = Track()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="now-playing")
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        n = 0
        while not self._stop.is_set():
            try:
                tr = get_track(max_age=0.0, thumb=(n % 10 == 0))
                if self.track.thumb and tr.title == self.track.title and not tr.thumb:
                    tr.thumb = self.track.thumb            # keep the cover between thumbnail refreshes
                tr.video = video_state(tr) or game_state()
                sig = (tr.title, tr.artist, tr.status, tr.app, bool(tr.thumb), int(tr.duration),
                       (tr.video.display, tr.video.fullscreen, tr.video.kind, tr.video.hwnd) if tr.video else None)
                self.track = tr
                if sig != self._last:
                    self._last = sig
                    self.callback(tr)
            except Exception:
                log.debug("now-playing poll failed", exc_info=True)
            n += 1
            self._stop.wait(self.interval)


# ------------------------------------------------------------------------------------------ video detection
VIDEO_SITES = ("youtube", "netflix", "prime video", "primevideo", "hotstar", "jiocinema", "disney", "hulu", "twitch", "vimeo", "crunchyroll", "zee5",
               "sonyliv", "mx player", "apple tv", "peacock", "dailymotion", "bilibili", "plex", "stremio", "movies & tv")
VIDEO_PLAYERS = ("vlc", "mpv", "mpc-hc", "mpc-be", "potplayer", "wmplayer", "video.ui", "movies", "kodi", "plex", "netflix", "disneyplus", "primevideo", "stremio")
NOT_VIDEO = ("music", "spotify", "soundcloud", "audio", "podcast", "radio", "saavn", "gaana", "deezer", "tidal", "lyrics")


@dataclass
class VideoState:
    title: str
    app: str
    display: int            # 1-based, left to right (the same numbering Windows window control uses)
    fullscreen: bool
    hwnd: int
    kind: str = "video"     # "video" (something with a picture and sound) | "game" (a full-screen game, reported by Windows even while it is quiet)


def classify_video(process: str, window_title: str, app: str, fullscreen: bool) -> bool:
    """Is what is playing in this window a VIDEO (as opposed to music)? A known video site / player, or ANY non-music window that fills the
    whole display while it makes sound."""
    hay = f"{process} {window_title} {app}".lower()
    if any(w in hay for w in NOT_VIDEO):
        return False
    if any(w in hay for w in VIDEO_SITES) or any(w in (process or "").lower() for w in VIDEO_PLAYERS):
        return True
    return bool(fullscreen)


def _is_fullscreen(rect, mon) -> bool:
    l, t, r, b = rect
    return l <= mon.x + 2 and t <= mon.y + 2 and r >= mon.x + mon.w - 2 and b >= mon.y + mon.h - 2


_SHELL_PROCS = {"explorer", "searchhost", "shellexperiencehost", "startmenuexperiencehost", "textinputhost", "applicationframehost",
                "systemsettings", "taskmgr", "lockapp", "widgets", "python", "pythonw", "jarvis"}


def _same_app(w, track, base) -> bool:
    proc = w.process.lower().replace(".exe", "")
    if not proc:
        return False
    if base and (base in proc or proc in base):
        return True
    fr = friendly_app(w.process).lower()
    return bool(fr) and fr in (track.app or "").lower()


def video_state(track):
    """The video that is playing now and on which display, or None. Finds the player's window (a browser tab by its title, or the player's own
    window), then asks which monitor it is on. Windows only.

    Several windows of one browser are normal, so the candidates are ranked: the window whose title holds the video's title, a window that
    FILLS a display, a window of a known video site, the focused one. Without a track Windows can describe (a player that does not talk to
    the media session), a full-screen window of a process that is making sound counts as the video."""
    if not IS_WIN or track is None or not track.playing:
        return None
    try:
        from Backend.system import WindowControl as WC
        wins = WC.list_windows(include_minimized=False)
        mons = WC.list_monitors()
        by_index = {m.index: m for m in mons}
        base = (track.app_id or "").lower().replace(".exe", "")
        want = (track.title or "")[:18].lower()
        cands = []
        for w in wins:
            titled = bool(want) and want in w.title.lower()
            if not (titled or _same_app(w, track, base)):
                continue
            mon = by_index.get(w.monitor)
            full = bool(mon and _is_fullscreen(w.rect, mon))
            score = (4 if titled else 0) + (3 if full else 0) + (2 if any(k in w.title.lower() for k in VIDEO_SITES) else 0) + (1 if w.active else 0)
            cands.append((score, w, full))
        if not cands:
            cands = _fullscreen_sound_windows(wins, by_index)
        if not cands:
            return None
        cands.sort(key=lambda x: x[0], reverse=True)
        for _score, w, full in cands:                                   # the best candidate that really is a video
            if classify_video(w.process, w.title, track.app, full):
                return VideoState(track.title or w.title, track.app or friendly_app(w.process), w.monitor, full, w.hwnd)
        return None
    except Exception:
        log.debug("video detection failed", exc_info=True)
        return None


def _notification_state() -> int:
    """Windows' own answer to 'is a full-screen game running?': SHQueryUserNotificationState (3 = a Direct3D full-screen application). -1 = unknown."""
    try:
        import ctypes
        st = ctypes.c_int(0)
        if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) == 0:
            return int(st.value)
    except Exception:
        pass
    return -1


def game_state():
    """A full-screen game (Windows says a Direct3D full-screen app is running and one window fills a display), also while it is quiet - the sound
    based detection above only sees it while it makes noise. Never anything that is just a window or a slide show."""
    if not IS_WIN or _notification_state() != 3:
        return None
    try:
        from Backend.system import WindowControl as WC
        mons = {m.index: m for m in WC.list_monitors()}
        for w in sorted(WC.list_windows(include_minimized=False), key=lambda x: not x.active):
            proc = w.process.lower().replace(".exe", "")
            mon = mons.get(w.monitor)
            if proc and proc not in _SHELL_PROCS and mon is not None and _is_fullscreen(w.rect, mon):
                title = (w.title or friendly_app(w.process) or proc).strip()
                return VideoState(title[:60], "Game", w.monitor, True, w.hwnd, "game")
    except Exception:
        log.debug("game detection failed", exc_info=True)
    return None


def _fullscreen_sound_windows(wins, by_index):
    """Windows that fill a whole display while their process is making sound (players that do not register with the media session)."""
    try:
        from Backend.integrations import Media
        sounding = {p.lower().replace(".exe", "") for p in Media.playing_processes(max_age=2.5)}
    except Exception:
        return []
    out = []
    for w in wins:
        proc = w.process.lower().replace(".exe", "")
        mon = by_index.get(w.monitor)
        if proc and proc not in _SHELL_PROCS and proc in sounding and mon and _is_fullscreen(w.rect, mon):
            out.append((3 + (1 if w.active else 0), w, True))
    return out


# ------------------------------------------------------------------------------------- loudness meter
class LevelMeter:
    """Real loudness of the sound card output (0..1), sampled ~40x per second on its own COM thread."""

    def __init__(self):
        self.value = 0.0
        self._stop = threading.Event()
        self._thread = None
        self.ok = False
        self._users = 0
        self._lock = threading.Lock()

    def acquire(self):
        if _safe_mode() >= 1:                  # restarted after a crash: the island uses its calm synthetic rhythm instead
            return
        with self._lock:
            self._users += 1
            if self._thread is None or not self._thread.is_alive():
                self._stop.clear()
                self._thread = threading.Thread(target=self._run, daemon=True, name="level-meter")
                self._thread.start()

    def release(self):
        with self._lock:
            self._users = max(0, self._users - 1)
            if self._users == 0:
                self._stop.set()

    @staticmethod
    def _open_meter():
        """The speakers' IAudioMeterInformation. We hold exactly ONE reference to it (QueryInterface); the temporary device / activation
        pointers are released as soon as this function returns, while the apartment is alive. (ctypes.cast() used to turn one reference
        into two owners - the second Release was an access violation every time the meter stopped.)"""
        from comtypes import CLSCTX_ALL
        from pycaw.api.endpointvolume import IAudioMeterInformation
        from pycaw.pycaw import AudioUtilities
        dev = AudioUtilities.GetSpeakers()
        raw = getattr(dev, "_dev", dev)
        iface = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
        return iface.QueryInterface(IAudioMeterInformation)

    def _run(self):
        if not IS_WIN:
            return
        meter = None
        try:
            from Backend.core import ComSafe
            with ComSafe.thread_scope():
                meter = self._open_meter()
                self.ok = True
                while not self._stop.is_set():
                    try:
                        self.value = float(meter.GetPeakValue())
                    except Exception:
                        self.value = 0.0
                    time.sleep(0.025)
                meter = None                                       # Release now, inside the apartment
        except Exception as e:
            log.info("level meter unavailable: %s", e)
        finally:
            meter = None
            self.ok = False
            self.value = 0.0


meter = LevelMeter()
