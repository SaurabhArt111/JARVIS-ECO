# -*- coding: utf-8 -*-
"""Dynamic Island - an always-on-top island at the top-centre of the active display.

Idle      a tiny floating pill ("Pill") or a bowl attached to the top edge ("Notch"), with a lit dot - or, while music plays,
          a live beat wave that follows the real output loudness (as in the design). Hover it while music plays: the player opens.
Tap       the pill folds out into a chat. Chat again and again within the session (5 minutes by default) and the conversation is
          still there when you tap again - a scrolling chat that stays open until you have been idle for the whole session. After
          a longer break you get a fresh, small input bar only (and the bar folds back after a few seconds). The conversation can also
          be minimised to the input bar at any time. Never folds while you type, hover or Jarvis is working / speaking.
Voice     listening / thinking / speaking show an island bar with your orb + ribbon - or, in "Orb" mode, just the orb you chose on the
          Home page with no background at all.
Answers   rich results (weather, system, reminders, music ...) appear as the designed widgets; pictures show the dot-matrix animation
          and dissolve into the finished image.
Modules   hover the island: a deck of pages - music, today, focus timer, to-do, file shelf, clipboard, water, system (Frontend/GUI/island/modules.py).
          Drag files onto the island to park them on the shelf.
Moments   live activities come and go by themselves: charger, headphones, copied, screenshot saved, focus finished, Wi-Fi / Bluetooth switched.
Beyond a notification pill: it is sized by its content (no clipping), follows the display you choose, stays above full-screen apps
and queues nothing behind your back - a new request simply replaces the old card, while the chat keeps its history.
"""
import math
import sys
import time

from PyQt5.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRectF, Qt, QTimer, pyqtProperty, pyqtSignal
from PyQt5.QtCore import QPointF
from PyQt5.QtGui import QColor, QCursor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QRegion
from PyQt5.QtWidgets import (QApplication, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QPushButton, QVBoxLayout, QWidget)

from Backend.core import Config
from Backend.ai import LLM
from Frontend.GUI.visuals import cards
from Frontend.GUI import icons, theme
from Frontend.GUI.island import islandshapes, islandwidgets, modules, taskbarstyle
from Frontend.GUI.visuals.glass import GlassOrb
from Frontend.GUI.island.islandchat import ChatPanel
from Frontend.GUI.theme import col
from Frontend.GUI.widgets import IconButton

WIN_W, WIN_H = 700, 760
TOP_PILL = 10                 # gap above the floating pill (the notch shape sits flush at 0)
GLOW = 12                     # glow / hit margin around the island
IDLE_W, IDLE_H = 76, 22       # design: a very small pill
WAVE_W, WAVE_H = 104, 24
CHAT_W = 580
MAX_SCALE, MIN_SCALE = 1.40, 0.70
ORB_MIN, ORB_MAX = 56, 150    # the fixed limits for the orb-only look
CHAT_SESSION_DEFAULT = 5      # minutes: chat again within this time and the conversation (a scrolling chat) is still there; later it starts fresh
GEN_STALE_S = 15 * 60         # a picture that has not reported back after this long is not "being created" any more
TASKBAR_OVERLAP = 2           # px the Taskbar island sinks into the taskbar so no hairline of desktop shows between them
WIDGET_CARDS = ("music", "calendar", "system", "weather")
HIST_SKIP = ("browse", "notify", "level")


def _lerp(a, b, t):
    return a + (b - a) * t


def pick_monitor(monitors, pref, cursor):
    """Which physical display the island belongs on. `monitors` are Windows monitor records (left to right), `pref` the IslandDisplay setting
    ("cursor" | "primary" | "1" | "2" ...), `cursor` the pointer position in physical pixels."""
    if not monitors:
        return None
    pref = (pref or "cursor").strip().lower()
    if pref.isdigit() and 1 <= int(pref) <= len(monitors):
        return monitors[int(pref) - 1]
    if pref != "primary" and cursor is not None:
        for m in monitors:
            if m.x <= cursor[0] < m.x + m.w and m.y <= cursor[1] < m.y + m.h:
                return m
    return next((m for m in monitors if m.primary), monitors[0])


def window_origin(bottom, mon, win_w, win_h, overlap=TASKBAR_OVERLAP, fullscreen=False):
    """Top-left of the island window in PHYSICAL pixels (the unit Windows places windows in, whatever Qt's scaling thinks).
    Top-anchored (Pill / Notch): centred on the display, flush with its top edge. Bottom-anchored (Taskbar): the window's bottom edge sits on the top
    of the taskbar - the bottom of the work area - sunk `overlap` px into it so the two touch. `mon` has x, y, w, h and the work area wx, wy, ww, wh.
    `fullscreen`: a video / game fills this display, so the taskbar is hidden behind it (its place in the work area is still reserved): the Taskbar island
    then goes to the very bottom of the display instead of floating a taskbar's height above it."""
    if bottom and fullscreen:
        return mon.x + (mon.w - win_w) // 2, mon.y + mon.h - win_h
    if bottom:
        work_bottom = mon.wy + mon.wh
        sink = overlap if work_bottom < mon.y + mon.h else 0              # a taskbar really is there (not hidden / on another edge)
        return mon.wx + (mon.ww - win_w) // 2, work_bottom - win_h + sink
    return mon.x + (mon.w - win_w) // 2, mon.y


class DynamicIsland(QWidget):
    openChatRequested = pyqtSignal()
    openMainRequested = pyqtSignal()
    openPageRequested = pyqtSignal(str)          # a module asks for a page of the main window (e.g. To-do -> Productivity)
    submitText = pyqtSignal(str)
    micRequested = pyqtSignal()
    stopRequested = pyqtSignal()
    snoozeRequested = pyqtSignal(str, int)

    def __init__(self, engine):
        super().__init__(None)
        self.engine = engine
        self.setWindowTitle("Jarvis Island")
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.NoDropShadowWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedSize(WIN_W, WIN_H)
        self.setMouseTracking(True)
        self.mode = "hidden"
        self.accent_key = "accent"
        self.enabled = True
        self._pill = QRectF((WIN_W - IDLE_W) / 2, TOP_PILL, IDLE_W, IDLE_H)
        self._hover = False
        self._content = None
        self._speaking = False
        self._wave = None
        self._glass = []                                  # live orbs in the current content (they receive the mic level)
        self._bare = False                                # Orb look: no island background at all
        self._chat = None
        self._hist = []                                   # conversation of this session: (role, text, ts, card)
        self._hist_t = 0.0
        self._compact_pref = False                        # the user minimised the conversation to the input bar (until the next message)
        self._last_activity = time.time()
        self._think_text = ""
        self._think_label = None
        self._gen_jobs = {}                               # job id -> when it started (pruned by _gen_active: a lost "done" event can never stick)
        self._gen_chk = 0.0
        self._phase = 0.0
        self._gen_blend = 0.0                             # 0 = the idle outline, 1 = a flat bar wide enough for "Creating image…" (Notch / Taskbar)
        self._morph_h = IDLE_H                            # the height the island is growing to (the outline needs it to finish its morph)
        self._off_ticks = 0                               # cursor-follow dwell counter
        self._placed = None                               # whether the window was last placed standing on the taskbar
        self._tb = None                                   # how the Windows taskbar looks right now (Taskbar shape: the island blends into it)
        self._tb_key = None
        self._fs = False                                  # a full-screen video / game fills the island's display: no taskbar to stand on or blend with
        self._tb_probe = None                             # (x, y) in physical pixels just inside the taskbar's top edge, where its colour is read
        self._track = None
        self._beat = islandwidgets.BeatModel(38)
        self._beat_t = time.perf_counter()
        self._edit = None
        self._gen_hold = False                            # a picture is still being made: keep its card up
        self._marq = 0.0
        self._stream_hidden = set()                       # videos the user chose to hide the StreamSync bar for
        self._stream_panel = None
        self._result_job = None
        self._base_secs = 4.0
        self._shape, self._idle_style, self._listen_style, self._scale = "Pill", "Auto", "Bar", 1.0      # shape: Pill | Notch | Taskbar

        self._thens = []                                  # callbacks waiting for the island to settle (see _morph_to)
        self._morph = QPropertyAnimation(self, b"pill", self)
        self._morph.setDuration(420)
        self._morph.finished.connect(self._run_thens)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(200)
        self._fade.finished.connect(self._after_fade)
        self._dismiss = QTimer(self); self._dismiss.setSingleShot(True); self._dismiss.timeout.connect(self.collapse)
        self._click_timer = QTimer(self); self._click_timer.setSingleShot(True); self._click_timer.timeout.connect(self._single_click)
        self._hover_timer = QTimer(self); self._hover_timer.setSingleShot(True); self._hover_timer.timeout.connect(self._hover_open)
        self._chat_poll = QTimer(self); self._chat_poll.setInterval(400); self._chat_poll.timeout.connect(self._chat_tick)
        self._beat_timer = QTimer(self); self._beat_timer.setInterval(33); self._beat_timer.timeout.connect(self._beat_tick)
        self._stream_grace = QTimer(self); self._stream_grace.setSingleShot(True); self._stream_grace.timeout.connect(self._stream_recheck)
        self._top_timer = QTimer(self); self._top_timer.setInterval(2000); self._top_timer.timeout.connect(self._keep_on_top)
        self._top_timer.start()
        self._gen_watch = QTimer(self); self._gen_watch.setInterval(1000); self._gen_watch.timeout.connect(self._gen_watch_tick)
        for sig in ("screenAdded", "screenRemoved"):
            try:
                getattr(QGuiApplication.instance(), sig).connect(lambda *_: QTimer.singleShot(400, self._replace))
            except Exception:
                pass
        self.reload_settings()

        e = engine
        e.stateChanged.connect(self._on_state)
        e.levelChanged.connect(self._on_level)
        e.assistantSaid.connect(self._on_result)
        e.userSaid.connect(self._on_user)
        e.thinkingText.connect(self._on_thinking_text)
        e.event.connect(self._on_event)
        e.nowPlaying.connect(self._on_track)
        e.mutedChanged.connect(lambda _m: self._sync_voice())
        e.imageEvent.connect(self._on_image_event)
        self._track = getattr(e, "track", None)
        self.setAcceptDrops(True)
        self._deck = None
        self._acts = modules.ActivityWatcher(self)
        self._acts.activity.connect(self.show_activity)

    # ------------------------------------------------------------------ the animated rectangle
    def _get_pill(self):
        return self._pill

    def _set_pill(self, r):
        self._pill = r
        if self._content is not None and self._bottom_anchored() and not self._bare:   # standing on the taskbar the top edge moves as the island grows
            self._content.move(self._content.x(), int(r.top()) + 4)
        m = r.adjusted(-GLOW - 20, -GLOW, GLOW + 20, GLOW).toAlignedRect()
        self.setMask(QRegion(m.intersected(self.rect())))
        self.update()

    pill = pyqtProperty(QRectF, _get_pill, _set_pill)

    # ------------------------------------------------------------------ settings
    def reload_settings(self):
        self.enabled = Config.flag("IslandEnabled", True)
        self.idle_pill = Config.flag("IslandMini", True)
        self._shape = {"notch": "Notch", "taskbar": "Taskbar"}.get(Config.get("IslandShape", "Pill").lower(), "Pill")
        self._idle_style = Config.get("IslandIdle", "Auto").capitalize()
        self._listen_style = "Orb" if Config.get("IslandListenStyle", "Bar").lower() == "orb" else "Bar"
        self._stream_fs_only = Config.flag("IslandStreamFullscreenOnly", False)
        self._sync_taskbar()
        try:
            self._scale = max(MIN_SCALE, min(MAX_SCALE, int(Config.get("IslandSize", "100")) / 100.0))
        except ValueError:
            self._scale = 1.0
        if not self.enabled:
            self._hide_now()
        elif self.mode == "idle":
            self.show_idle()
        elif self.idle_pill and self.mode == "hidden":
            self.show_idle()
        self.update()

    def _top(self):
        return 0 if self._shape in ("Notch", "Taskbar") else TOP_PILL

    def _bottom_anchored(self):
        """The Taskbar island stands on the taskbar and grows upward - except while it is the StreamSync bar (a bar that hangs from the top of
        the display, like on the Pill and the Notch) and its controls."""
        return self._shape == "Taskbar" and self.mode not in ("stream", "streamopts")

    def _eff_shape(self):
        """The outline family to draw: the Taskbar island borrows the Notch outline while it hangs from the top (listening, chat ... are fine on the
        taskbar, but the StreamSync controls hang from the top edge)."""
        return "Notch" if (self._shape == "Taskbar" and not self._bottom_anchored()) else self._shape

    def _screen(self):
        pref = Config.get("IslandDisplay", "cursor").lower()
        screens = sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))
        if pref == "primary":
            return QGuiApplication.primaryScreen()
        if pref.isdigit() and 1 <= int(pref) <= len(screens):
            return screens[int(pref) - 1]
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _native_monitor(self):
        """The target display as Windows describes it (physical pixels), or None off Windows."""
        if sys.platform != "win32":
            return None
        try:
            from Backend.system import WindowControl as WC
            mons = WC.list_monitors()
            cur = WC.cursor_monitor()
            cursor = (cur.x + cur.w // 2, cur.y + cur.h // 2) if cur else None
            return pick_monitor(mons, Config.get("IslandDisplay", "cursor"), cursor)
        except Exception:
            return None

    def _place(self):
        """Put the window where the island belongs. Qt is only asked for a first guess: on mixed-DPI setups its logical coordinates for the
        taskbar edge were off by hundreds of pixels (the island floated above the taskbar), so on Windows the exact spot is set in physical pixels
        and then checked (see _place_native / _verify_place)."""
        scr = self._screen()
        g = scr.geometry()
        self._placed = self._bottom_anchored()
        if self._bottom_anchored():
            a = scr.availableGeometry()
            self.move(g.center().x() - WIN_W // 2, a.bottom() + 1 - WIN_H + TASKBAR_OVERLAP)
        else:
            self.move(g.center().x() - WIN_W // 2, g.top())
        self._place_native()

    def _place_native(self, mon=None):
        if sys.platform != "win32":
            return False
        try:
            from Backend.system import WindowControl as WC
            hwnd = int(self.winId())
            mon = mon or self._native_monitor()
            if mon is None:
                return False
            for _ in range(2):                              # a move onto a display with another scale changes the window's size: place again
                rect = WC.window_rect(hwnd)
                if rect is None:
                    return False
                x, y = window_origin(self._bottom_anchored(), mon, rect[2] - rect[0], rect[3] - rect[1], fullscreen=self._fullscreen_on(mon))
                if (rect[0], rect[1]) == (x, y):
                    break
                WC.move_window(hwnd, x, y, topmost=Config.flag("IslandOverFullscreen", True))
            rect = WC.window_rect(hwnd)
            if self._bottom_anchored() and rect and not self._fs and mon.wy + mon.wh < mon.y + mon.h:     # a visible taskbar: read its colour just inside its top edge
                self._tb_probe = ((rect[0] + rect[2]) // 2, mon.wy + mon.wh + 7)
            else:
                self._tb_probe = None
            self._sync_taskbar()
            return True
        except Exception:
            return False

    def _replace(self):
        if self.isVisible():
            self._place()

    def _follow_now(self):
        """'cursor' display mode: when Jarvis is woken or opened, the island comes to the display the pointer is on (nothing else moves it quickly)."""
        if sys.platform == "win32" and Config.get("IslandDisplay", "cursor").lower() == "cursor" and self.isVisible():
            self._place_native()

    def _verify_place(self):
        """Every few seconds: is the window still where it should be (a display was plugged in, the taskbar moved or resized, Windows nudged it)?
        In 'cursor' mode a long stay of the pointer on another display brings the island along (never while it is being used)."""
        if sys.platform != "win32":
            return
        try:
            from Backend.system import WindowControl as WC
            mon = self._native_monitor()
            if mon is None:
                return
            pref = Config.get("IslandDisplay", "cursor").lower()
            here = WC.monitor_for_rect(*(WC.window_rect(int(self.winId())) or (0, 0, 0, 0)))
            if pref == "cursor" and here is not None and mon.index != here.index:
                idle = self.mode in ("idle", "stream") and not self._hover
                self._off_ticks = self._off_ticks + 1 if idle else 0
                if self._off_ticks < 3:                     # ~6 s on the other display
                    mon = here
                else:
                    self._off_ticks = 0
                    self._place_native(mon)
                    self._stream_sync()
                    return
            else:
                self._off_ticks = 0
            hwnd = int(self.winId())
            rect = WC.window_rect(hwnd)
            if rect is None:
                return
            was = self._fs
            x, y = window_origin(self._bottom_anchored(), mon, rect[2] - rect[0], rect[3] - rect[1], fullscreen=self._fullscreen_on(mon))
            if abs(rect[0] - x) > 1 or abs(rect[1] - y) > 1 or was != self._fs:
                self._place_native(mon)
                self.update()
        except Exception:
            pass

    def _fullscreen_on(self, mon):
        """Is a full-screen video / game in front on display `mon`? Remembered in self._fs. Only the Taskbar island cares (it then drops to the very
        bottom of the display), so the other shapes skip the lookup."""
        if self._shape != "Taskbar" or not Config.flag("IslandFullscreenBottom", True):
            self._fs = False
            return False
        try:
            from Backend.system import WindowControl as WC
            f = WC.foreground_fullscreen()
            self._fs = bool(f is not None and f.index == mon.index)
        except Exception:
            self._fs = False
        return self._fs

    def _tb_on(self):
        """The taskbar style to blend with (Taskbar shape, 'match the taskbar' on, and a taskbar actually visible), or None."""
        return self._tb if (self._shape == "Taskbar" and not self._fs and self._tb is not None and Config.flag("IslandTaskbarSync", True)) else None

    def _pal(self):
        pal = theme.island_pal()
        tb = self._tb_on()
        if tb is None:
            return pal
        pal = dict(pal)
        bg = QColor(*tb["rgb"])
        white, black = QColor(255, 255, 255), QColor(0, 0, 0)
        if tb["light"]:
            pal.update(text="#14161B", muted="#5F6778", panel=theme.mix(bg, white, 0.5).name(), panel2=theme.mix(bg, black, 0.05).name(),
                       border=theme.mix(bg, black, 0.14).name(), bubble=theme.mix(bg, black, 0.08).name())
        else:
            pal.update(text="#F5F5F7", muted="#A0A0A8", panel=theme.mix(bg, black, 0.2).name(), panel2=theme.mix(bg, white, 0.07).name(),
                       border=theme.mix(bg, white, 0.12).name(), bubble=theme.mix(bg, white, 0.14).name())
        pal["bg"] = bg.name()
        return pal

    def _sync_taskbar(self):
        """Read the taskbar's colour (real pixels next to the island, else Windows' settings) so the island can look like part of it."""
        if self._shape != "Taskbar" or not Config.flag("IslandTaskbarSync", True):
            if self._tb is not None:
                self._tb, self._tb_key = None, None
                self.update()
            return
        if sys.platform != "win32":
            return
        try:
            pts = taskbarstyle.probe_points(*self._tb_probe) if self._tb_probe else None
            st = taskbarstyle.current(pts)
        except Exception:
            return
        key = (tuple(c // 4 for c in st["rgb"]), st["alpha"], st["light"])
        if key != self._tb_key:
            self._tb, self._tb_key = st, key
            self.update()

    def _accent(self):
        c = Config.get("IslandAccent", "").strip()
        if c:
            q = QColor(c if c.startswith("#") else "#" + c)
            if q.isValid():
                return q
        return col(self.accent_key, pal=self._pal())

    def _keep_on_top(self):
        """Stay above full-screen apps and the taskbar: re-assert 'topmost' without taking focus, and keep the island exactly on its spot."""
        if sys.platform != "win32" or not self.isVisible():
            return
        self._verify_place()
        self._sync_taskbar()
        if not Config.flag("IslandOverFullscreen", True):
            return
        try:
            from Backend.core.Win32 import user32
            # HWND_TOPMOST without moving, sizing, activating, showing or sending WM_WINDOWPOSCHANGING (0x0400): nothing for Qt to react to,
            # and through the GIL-holding handle (see Backend/core/Win32.py - the cause of the 0xC0000005 crashes)
            user32.SetWindowPos(int(self.winId()), -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010 | 0x0200 | 0x0400)
        except Exception:
            pass

    # ------------------------------------------------------------------ shapes
    def _now_bar(self):
        """v5.9: music playing while the island rests -> the same slim bar as "Creating image…" (tiny equaliser + title) instead of the wave
        hanging out of the notch. Notch / Taskbar shapes, idle style not "Dot", setting IslandNowPlayingBar (on)."""
        return (self.mode == "idle" and self._shape in ("Notch", "Taskbar") and self._idle_style != "Dot" and self._playing()
                and Config.flag("IslandNowPlayingBar", True) and bool(getattr(self._track, "title", "")))

    def _idle_size(self):
        kind = self._shape.lower()
        if self._gen_active() or self._now_bar():
            return islandshapes.gen_size(kind, self._scale)
        return islandshapes.idle_size(kind, self._wave_on(), self._scale)

    # ------------------------------------------------------------------ pictures being made ("Creating image…")
    def _gen_active(self):
        """Is a picture really being made right now? Asks the jobs themselves (at most twice a second) instead of trusting that every 'done' event
        arrived: a finished, failed or long-forgotten job is dropped, so the label can never stay behind after the picture was delivered."""
        if not self._gen_jobs:
            return False
        now = time.time()
        if now - self._gen_chk < 0.5:
            return True
        self._gen_chk = now
        try:
            from Backend.integrations import ImageGeneration as IG
        except Exception:
            IG = None
        for job, t0 in list(self._gen_jobs.items()):
            j = None
            try:
                j = IG.job(job) if IG else None
            except Exception:
                pass
            if now - t0 > GEN_STALE_S or (j is not None and j.status in ("done", "error")):
                self._gen_jobs.pop(job, None)
        return bool(self._gen_jobs)

    def _gen_watch_tick(self):
        """Once a second while pictures are in the works: when the last one is gone, the idle island returns to normal by itself."""
        if self._gen_active():
            return
        self._gen_watch.stop()
        if self.mode == "idle":
            self.show_idle()
        else:
            self._sync_beat()
            self.update()

    def _playing(self):
        return bool(self._track and getattr(self._track, "playing", False))

    def _wave_on(self):
        """Dot: never. Wave: always (flat when silent). Auto: only while music plays."""
        st = self._idle_style
        if st == "Dot":
            return False
        if st == "Wave":
            return True
        return self._playing()

    def _shape_path(self, r: QRectF) -> QPainterPath:
        full = self._morph_h if self.mode != "idle" else 0.0
        return island_shape_path(r, self._eff_shape(), self._idle_size()[1], full, self._gen_blend if self.mode == "idle" else 0.0)

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _):
        if self._bare:                                     # Orb look: the orb draws itself, nothing else
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self._pill
        pal = self._pal()
        c = self._accent()
        if self.mode == "stream":                          # StreamSync: the trapezoid bar from the design
            self._paint_stream(p, r, c)
            return
        light = QColor(pal["bg"]).lightness() > 128
        path = self._shape_path(r)
        rad = min(r.height() / 2, 30)
        tb = self._tb_on()
        if self._shape == "Pill":                          # soft outer glow (the notch / taskbar shapes are attached to an edge: no glow)
            for i in range(GLOW, 0, -2):
                a = int(6 * (1 - i / GLOW) ** 1.8) + 1
                p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), a), 2)); p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(r.adjusted(-i, -i, i, i), rad + i, rad + i)
            if light:
                for i in range(5, 0, -1):
                    p.setPen(Qt.NoPen); p.setBrush(QColor(20, 30, 60, 5 * (6 - i)))
                    p.drawRoundedRect(r.adjusted(-i, -i + 2, i, i + 3), rad + i, rad + i)
        fill = QColor(pal["bg"])
        if tb is not None:
            fill.setAlpha(tb["alpha"])                     # a little see-through, like the taskbar itself
        p.setPen(Qt.NoPen); p.setBrush(fill)
        p.drawPath(path)
        if tb is not None:                                 # the taskbar's own hairline edge - and none along the seam where the island meets it
            p.save()
            if self._bottom_anchored():
                p.setClipRect(QRectF(0, 0, WIN_W, r.bottom() - 1.5))
            p.setPen(QPen(QColor(0, 0, 0, 46) if tb["light"] else QColor(255, 255, 255, 30), 1.0)); p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.restore()
        elif self._shape == "Pill" or self.mode != "idle":
            p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), (80 if light else 56) if self.mode != "idle" else 44), 1.0)); p.setBrush(Qt.NoBrush)
            p.drawPath(path)
        if self.mode == "idle":
            self._paint_idle(p, r, path, c)

    # -------------------------------------------------------------------------- idle contents
    def _paint_idle(self, p, r, path, c):
        shape = self._shape
        k = self._scale
        if self._gen_active():
            self._paint_gen(p, r, path, c)
        elif self._now_bar():
            t = self._track
            self._paint_bar(p, r, path, c, " · ".join(x for x in (t.title, t.artist) if x), live=True)
        elif self._wave_on():
            self._paint_wave(p, r, path, c, shape)
        else:
            frac = {"Pill": 0.5, "Notch": 0.40, "Taskbar": 0.56}[shape]
            cx, cy = r.center().x(), r.top() + r.height() * frac
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(c.red(), c.green(), c.blue(), 46))
            p.drawEllipse(QRectF(cx - 5.6 * k, cy - 5.6 * k, 11.2 * k, 11.2 * k))
            p.setBrush(c)
            p.drawEllipse(QRectF(cx - 3.4 * k, cy - 3.4 * k, 6.8 * k, 6.8 * k))

    def _paint_gen(self, p, r, path, c):
        """"Creating image…": a little dot matrix and the label, painted straight onto the island - nothing to clean up afterwards."""
        k = self._scale
        shape = self._shape
        cy = r.top() + r.height() * 0.5
        step = 4.4 * k
        x0 = r.left() + r.width() * 0.07 + 9 * k
        p.save()
        p.setClipPath(path)
        p.setPen(Qt.NoPen)
        for i in range(3):
            for j in range(3):
                v = max(0.0, math.sin(self._phase * 5.0 - (i + j) * 0.95))
                p.setBrush(QColor(c.red(), c.green(), c.blue(), int(60 + 195 * v)))
                rad = (1.15 + 0.55 * v) * k
                p.drawEllipse(QPointF(x0 + i * step, cy + (j - 1) * step), rad, rad)
        f = theme.font(8.5)
        p.setFont(f)
        tx = x0 + 2 * step + 12 * k
        box = QRectF(tx, cy - r.height() * 0.4, max(10.0, r.right() - tx - r.width() * 0.06), r.height() * 0.8)
        p.setPen(QColor(self._pal()["muted"]))
        p.drawText(box, Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText("Creating image…", Qt.ElideRight, int(box.width())))
        p.restore()

    def _paint_bar(self, p, r, path, c, text, live=True):
        """The slim bar look ("Creating image…" style) for music and video: a small 4-bar equaliser that follows the sound, then the title in
        the island's quiet text colour; a title longer than the bar slides past."""
        k = self._scale
        h = r.height()
        cy = r.top() + h * 0.5
        p.save()
        p.setClipPath(path)
        n, bw, gap = 4, 2.2 * k, 2.6 * k
        x = r.left() + r.width() * 0.07 + 8 * k
        for i in range(n):
            amp = max(0.22, self._beat.v[(i * 5 + 3) % self._beat.n] * 2.2) if live else 0.22
            hh = min(h * 0.46, h * 0.46 * amp)
            p.setPen(QPen(c, bw, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x + i * (bw + gap), cy + hh / 2), QPointF(x + i * (bw + gap), cy - hh / 2))
        tx0 = x + n * (bw + gap) + 9 * k
        tx1 = r.right() - r.width() * 0.07 - 6 * k
        p.setFont(theme.font(8.5))
        tw = p.fontMetrics().horizontalAdvance(text)
        p.setPen(QColor(self._pal()["muted"]))
        box = QRectF(tx0, r.top(), max(10.0, tx1 - tx0), h)
        if tw <= box.width():
            p.drawText(box, Qt.AlignVCenter | Qt.AlignLeft, text)
        else:
            p.setClipRect(box)
            off = (self._marq % (tw + 40))
            p.drawText(QRectF(box.left() - off, box.top(), tw + 4, h), Qt.AlignVCenter | Qt.AlignLeft, text)
            p.drawText(QRectF(box.left() - off + tw + 40, box.top(), tw + 4, h), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()

    def _paint_wave(self, p, r, path, c, shape):
        """Thin separated bars, tallest in the middle and tapering to the sides (the design's waveform) - not a solid block. In the Notch they
        hang from the top edge, in the Pill and on the Taskbar they stand on the bottom edge."""
        p.save()
        p.setClipPath(path)
        n = self._beat.n
        span = r.width() * {"Pill": 0.84, "Notch": 0.58, "Taskbar": 0.40}[shape]
        gap = span / n
        x0 = r.center().x() - span / 2
        bw = max(1.0, gap * 0.34)
        maxh = r.height() * {"Pill": 0.92, "Notch": 0.78, "Taskbar": 0.86}[shape]
        hang = shape == "Notch"
        edge = r.top() + 1 if hang else r.bottom() - 1
        sign = 1 if hang else -1
        mid = (n - 1) / 2.0
        for i, v in enumerate(self._beat.v):
            x = x0 + gap * (i + 0.5)
            hh = max(1.4, v * maxh)
            fade = 1.0 - 0.45 * abs(i - mid) / mid                              # the outer bars are dimmer: a soft envelope
            col = QColor(c.red(), c.green(), c.blue(), int(255 * (0.55 + 0.45 * fade)))
            p.setPen(QPen(col, bw, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x, edge), QPointF(x, edge + sign * hh))
        p.restore()

    # -------------------------------------------------------------------------- StreamSync bar
    def _paint_stream(self, p, r, c):
        if Config.get("IslandStreamStyle", "Bar") != "Classic":
            v = getattr(self._track, "video", None)
            path = island_shape_path(r, self._eff_shape(), r.height(), 0.0, 1.0 if self._shape in ("Notch", "Taskbar") else 0.0)
            pal = self._pal()
            fill = QColor(pal["bg"])
            tb = self._tb_on()
            if tb is not None:
                fill.setAlpha(tb["alpha"])
            if self._hover:                               # a touch lighter under the mouse: it opens the video controls
                fill = fill.lighter(135)
            p.setPen(Qt.NoPen); p.setBrush(fill)
            p.drawPath(path)
            p.setPen(QPen(QColor(c.red(), c.green(), c.blue(), 44), 1.0)); p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            if v is not None:
                self._paint_bar(p, r, path, c, v.title or v.app, live=self._video_live())
            return
        fill, rim = islandshapes.stream_paths(r)
        g = QLinearGradient(r.left(), 0, r.right(), 0)
        hot = 1.28 if self._hover else 1.0
        edge, mid = QColor("#1B181C"), QColor("#434345")
        g.setColorAt(0.0, edge); g.setColorAt(0.5, QColor(min(255, int(mid.red() * hot)), min(255, int(mid.green() * hot)), min(255, int(mid.blue() * hot)))); g.setColorAt(1.0, edge)
        p.setPen(Qt.NoPen)
        p.fillPath(fill, g)
        p.fillPath(rim, QColor(235, 236, 236, 92))          # a soft rim: the design's bright white line was too much against the video
        v = getattr(self._track, "video", None)
        if v is None:
            return
        p.save()
        p.setClipPath(fill)
        h = r.height()
        # equalizer (reacts to the sound) at the left, title (scrolls when long) in the middle
        n, bw, gap = 4, 2.4, 3.2
        x = r.left() + 0.075 * r.width() + 4
        base = r.bottom() - h * 0.22
        for i in range(n):
            amp = max(0.18, self._beat.v[(i * 5 + 3) % self._beat.n] * 2.2) if self._video_live() else 0.18
            p.setPen(QPen(c, bw, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(x + i * (bw + gap), base), QPointF(x + i * (bw + gap), base - min(h * 0.58, h * 0.58 * amp)))
        tx0 = x + n * (bw + gap) + 8
        tx1 = r.right() - 0.075 * r.width() - 10
        f = theme.font(8.5)
        p.setFont(f)
        text = v.title or v.app
        tw = p.fontMetrics().horizontalAdvance(text)
        p.setPen(QColor(236, 236, 240, 225))
        box = QRectF(tx0, r.top(), max(10.0, tx1 - tx0), h)
        if tw <= box.width():
            p.drawText(box, Qt.AlignVCenter | Qt.AlignLeft, text)
        else:                                              # a title longer than the bar slides past
            p.setClipRect(box)
            off = (self._marq % (tw + 40))
            p.drawText(QRectF(box.left() - off, box.top(), tw + 4, h), Qt.AlignVCenter | Qt.AlignLeft, text)
            p.drawText(QRectF(box.left() - off + tw + 40, box.top(), tw + 4, h), Qt.AlignVCenter | Qt.AlignLeft, text)
        p.restore()

    def _beat_tick(self):
        if not self._anim_wanted():
            self._sync_beat()
            return
        now = time.perf_counter()
        dt_ = min(0.08, now - self._beat_t)
        if self._meter_wanted():
            self._beat.step(dt_, self._playing() or self._video_live())
            self._marq += dt_ * 28.0                       # StreamSync title marquee speed (px / s)
        self._phase += dt_
        goal = self._gen_goal()
        if self._gen_blend != goal:
            self._gen_blend = max(0.0, min(1.0, self._gen_blend + (dt_ / 0.28 if goal > self._gen_blend else -dt_ / 0.28)))
            if abs(self._gen_blend - goal) < 0.02:
                self._gen_blend = goal
        self._beat_t = now
        self.update()

    def _meter_wanted(self):
        """The loudness meter runs while the idle wave dances (and until the bars have settled afterwards) and while the StreamSync bar is up."""
        if not self.isVisible():
            return False
        if self.mode == "stream":
            return True
        return (self.mode == "idle" and self._wave_on() and not self._gen_active()
                and (self._playing() or max(self._beat.v) > 0.02))

    def _gen_goal(self):
        return 1.0 if (self.mode == "idle" and self._shape in ("Notch", "Taskbar") and (self._gen_active() or self._now_bar())) else 0.0

    def _anim_wanted(self):
        """Everything that needs the 30 fps timer: the meter, the 'Creating image' dots and the aurora rim around the listening bar."""
        if not self.isVisible():
            return False
        if self._meter_wanted():
            return True
        if self.mode == "idle" and self._gen_active():
            return True
        if self._gen_blend != self._gen_goal():
            return True
        return False

    def _beat_wanted(self):                                # (kept for older callers)
        return self._meter_wanted()

    def _sync_beat(self):
        """Run the loudness meter and the 30 fps timer only while the island is actually moving."""
        from Backend.integrations import NowPlaying
        meter, anim = self._meter_wanted(), self._anim_wanted()
        if meter and not getattr(self, "_meter_on", False):
            NowPlaying.meter.acquire()
            self._meter_on = True
        elif not meter and getattr(self, "_meter_on", False):
            NowPlaying.meter.release()
            self._meter_on = False
        if anim and not self._beat_timer.isActive():
            self._beat_t = time.perf_counter()
            self._beat_timer.start()
        elif not anim and self._beat_timer.isActive():
            self._beat_timer.stop()
            self.update()
        if self._gen_jobs and not self._gen_watch.isActive():
            self._gen_watch.start()

    # ------------------------------------------------------------------ show / hide machinery
    def _target_rect(self, w, h):
        """Where an island of w x h sits: hanging from the top (Pill / Notch) or standing on the taskbar (Taskbar: it grows upward)."""
        if self._bottom_anchored():
            return QRectF((WIN_W - w) / 2, WIN_H - h, w, h)
        return QRectF((WIN_W - w) / 2, self._top(), w, h)

    def _content_y(self, w, h):
        return int(self._target_rect(w, h).top()) + 4

    def _morph_to(self, w, h, then=None, duration=420, overshoot=True):
        """Animate the island to w x h. `then` runs when the island has settled - even if this animation is replaced by another one first
        (a panel that asks for a new height while it is still opening must never lose its 'reveal' step: that left an empty black island)."""
        self._morph.stop()
        self._morph.setDuration(duration)
        curve = QEasingCurve(QEasingCurve.OutBack if overshoot else QEasingCurve.OutCubic)
        if overshoot:
            curve.setOvershoot(0.9)
        self._morph.setEasingCurve(curve)
        self._morph_h = h
        self._morph.setStartValue(self._pill)
        self._morph.setEndValue(self._target_rect(w, h))
        if then:
            self._thens.append(then)
        self._morph.start()

    def _run_thens(self):
        cbs, self._thens = self._thens, []
        for cb in cbs:
            try:
                cb()
            except RuntimeError:                                  # the widget it was for is already gone
                pass

    def _sync_anchor(self):
        """The Taskbar island stands on the taskbar - except as the StreamSync bar, which hangs from the top of the display. Switching between the
        two moves the window; the island is re-seated at once at its small idle size (it then grows from there)."""
        if self._placed is None or self._placed == self._bottom_anchored():
            return
        self._morph.stop()
        self._place()
        iw, ih = self._idle_size()
        self._pill = self._target_rect(iw, ih)
        self._set_pill(self._pill)

    def _ensure_visible(self):
        if not self.isVisible():
            self._place()
            iw, ih = self._idle_size()
            self._pill = self._target_rect(iw, ih)
            self._set_pill(self._pill)
            self.setWindowOpacity(0.0)
            self.show()
            self._place_native()                              # the window exists now: set its exact physical position
            QTimer.singleShot(0, self._place_native)
            self._fade.stop(); self._fade.setStartValue(0.0); self._fade.setEndValue(1.0); self._fade.start()
        else:
            self._sync_anchor()
            if self._fade.endValue() == 0.0 and self._fade.state() == QPropertyAnimation.Running:
                self._fade.stop(); self._fade.setStartValue(self.windowOpacity()); self._fade.setEndValue(1.0); self._fade.start()
        self.raise_()

    def _clear_content(self):
        if self._content is not None:
            self._content.hide(); self._content.deleteLater(); self._content = None
        self._wave = None
        self._glass = []
        self._chat = None
        self._edit = None
        self._think_label = None
        if self.mode != "idle":
            self._gen_blend = 0.0                             # (idle -> idle keeps it: the flat bar eases back into the bowl by itself)
        self._bare = False
        self._chat_poll.stop()

    def _stop_timers(self):
        self._dismiss.stop()
        self._hover_timer.stop()

    def _reveal(self, content):
        if self._content is content:
            fx = QGraphicsOpacityEffect(content); content.setGraphicsEffect(fx)
            content.show()
            a = QPropertyAnimation(fx, b"opacity", content); a.setDuration(180); a.setStartValue(0); a.setEndValue(1)
            a.finished.connect(lambda: content.setGraphicsEffect(None)); a.start(); content._a = a

    def _present(self, mode, accent, builder, w, h_fn, duration=420):
        """Common pipeline: fade old content -> morph the island -> fade in the new content."""
        if not self.enabled:
            return
        self.mode, self.accent_key = mode, accent
        self._stop_timers()
        self._thens.clear()
        self._ensure_visible()
        self._clear_content()
        content = QWidget(self)
        content.setAttribute(Qt.WA_TranslucentBackground)
        content.setStyleSheet("background: transparent;")
        content.setFixedWidth(w - 36)
        lay = builder(content)
        lay.activate()
        h = h_fn(content, lay)
        content.setFixedHeight(h - 8)
        content.move(int((WIN_W - w) / 2 + 18), self._content_y(w, h))
        content.hide()
        self._content = content
        self._sync_beat()
        self.update()
        self._morph_to(w, h, lambda: self._reveal(content), duration)

    def _present_widget(self, mode, accent, widget, w, h, duration=420, then=None):
        """Same, but the content is an already built widget (chat panel, widget panels)."""
        if not self.enabled:
            return
        self.mode, self.accent_key = mode, accent
        self._stop_timers()
        self._thens.clear()
        self._ensure_visible()
        self._clear_content()
        widget.setParent(self)
        widget.setFixedWidth(w - 36)
        widget.setFixedHeight(h - 8)
        widget.move(int((WIN_W - w) / 2 + 18), self._content_y(w, h))
        widget.hide()
        self._content = widget
        self._sync_beat()
        self.update()

        def done():
            self._reveal(widget)
            if then:
                then()
        self._morph_to(w, h, done, duration)

    # ------------------------------------------------------------------ StreamSync mode
    def _display_index(self):
        """Which display (1-based, left to right: the numbering window control uses) the island is on - or, when it is hidden, would appear on."""
        if sys.platform == "win32":
            try:
                from Backend.system import WindowControl as WC
                rect = WC.window_rect(int(self.winId())) if self.isVisible() else None
                if rect:                                     # the island itself, in physical pixels (no Qt scaling in the way)
                    x = (rect[0] + rect[2]) // 2
                    y = rect[3] - 4 if self._bottom_anchored() else rect[1] + 4
                    m = WC.monitor_for_rect(x, y, x, y)
                else:
                    m = self._native_monitor()
                if m is not None:
                    return m.index
            except Exception:
                pass
        screens = sorted(QGuiApplication.screens(), key=lambda s: (s.geometry().x(), s.geometry().y()))
        scr = QGuiApplication.screenAt(self.geometry().center()) if self.isVisible() else self._screen()
        scr = scr or self._screen()
        return (screens.index(scr) + 1) if scr in screens else 1

    def _video_live(self):
        """A video is playing - or a full-screen game is running (which Windows reports even while it is quiet)."""
        v = getattr(self._track, "video", None)
        return v is not None and (self._playing() or getattr(v, "kind", "video") == "game")

    def _stream_wanted(self):
        """A video is playing on THE SAME display as the island - for every shape (Pill, Notch and Taskbar). On another display the island stays in
        its normal idle state. With 'only full-screen' on, a video in a normal window does not count."""
        v = getattr(self._track, "video", None)
        if not (Config.flag("IslandStreamSync", True) and self.enabled and v and self._video_live()):
            return False
        if self._stream_fs_only and not getattr(v, "fullscreen", False):
            return False
        return v.display == self._display_index() and v.hwnd not in self._stream_hidden

    def _rest(self):
        """Where the island goes when nothing else is going on: the StreamSync bar, the idle pill, or away."""
        if self._stream_wanted():
            self.show_stream()
        elif self.idle_pill and self.enabled:
            self.show_idle()
        else:
            self.mode = "hidden"
            self._clear_content()
            iw, ih = self._idle_size()
            self._morph_to(iw, ih, duration=260)
            self._fade.stop(); self._fade.setStartValue(self.windowOpacity()); self._fade.setEndValue(0.0)
            QTimer.singleShot(120, self._fade.start)
            self._sync_beat()

    def show_stream(self):
        if not self.enabled:
            return
        self.mode, self.accent_key = "stream", "accent"
        self._stop_timers()
        self._thens.clear()
        self._clear_content()
        self._ensure_visible()
        self._follow_now()
        w, h = islandshapes.stream_size(self._scale)
        self._morph_to(w, h, duration=340, overshoot=False)
        QTimer.singleShot(0, self._sync_beat)

    def show_stream_options(self):
        """Click on the StreamSync bar: the video's controls and a few quick actions."""
        v = getattr(self._track, "video", None)
        tr = self._track
        if v is None or tr is None:
            return
        panel = islandwidgets.build({"type": "stream", "title": v.title, "app": v.app, "status": tr.status, "position": tr.live_position(),
                                     "duration": tr.duration}, self._pal(), bare=True)
        wrap = QWidget()
        wrap.setAttribute(Qt.WA_TranslucentBackground)
        lay = QVBoxLayout(wrap); lay.setContentsMargins(0, 4, 0, 4)
        lay.addWidget(panel, 0, Qt.AlignHCenter)
        x = IconButton("x", "Close\nBack to the StreamSync bar.", 13, color=self._pal()["muted"], box=24, parent=wrap)
        x.clicked.connect(self.collapse)
        w, h = panel.width() + 56, panel.height() + 32
        x.move(w - 36 - 28, 2)
        panel.chatRequested.connect(lambda: self.show_chat())
        panel.hideRequested.connect(self._hide_stream_for_video)
        panel.settingsRequested.connect(lambda: (self.openMainRequested.emit(), self.collapse()))
        panel.controlled.connect(lambda _a: self._dismiss.start(12000))
        self._stream_panel = panel
        self._present_widget("streamopts", "accent", wrap, w, h, duration=380)
        self._dismiss.start(12000)

    def _hide_stream_for_video(self):
        v = getattr(self._track, "video", None)
        if v is not None:
            self._stream_hidden.add(v.hwnd)
        self.collapse()

    def _stream_sync(self):
        """Called when the track / video changes: enter or leave StreamSync (leaving waits 3 s so a pause or a seek does not make it flicker)."""
        if not self._video_live():
            if self._stream_hidden and not self._playing():
                self._stream_hidden.clear()
        want = self._stream_wanted()
        if want:
            self._stream_grace.stop()
            if self.mode in ("idle", "hidden"):
                self.show_stream()
        elif self.mode in ("stream", "streamopts"):
            self._stream_grace.start(3000)

    def _stream_recheck(self):
        if not self._stream_wanted() and self.mode in ("stream", "streamopts"):
            self.mode = "x"
            self._rest()

    def show_idle(self):
        if not self.enabled:
            return
        if self._stream_wanted():
            self.show_stream()
            return
        self.mode, self.accent_key = "idle", "accent"
        self._stop_timers()
        self._thens.clear()
        self._clear_content()
        self._ensure_visible()
        iw, ih = self._idle_size()
        self._morph_to(iw, ih, duration=300, overshoot=False)
        QTimer.singleShot(0, self._sync_beat)

    def collapse(self):
        self._stop_timers()
        self._chat_poll.stop()
        if self.mode in ("hidden", "idle", "stream"):
            return
        self._rest()

    def _after_fade(self):
        if self.windowOpacity() <= 0.01 and self.mode == "hidden":
            self.hide()
            self._sync_beat()

    def _hide_now(self):
        self._stop_timers(); self.mode = "hidden"; self._clear_content(); self.hide(); self._sync_beat()

    # ------------------------------------------------------------------ small builders
    def _orb(self, state, size=46):
        o = GlassOrb(pal=self._pal(), interactive=False)
        o.setMinimumSize(0, 0); o.setFixedSize(size, size); o.set_state(state)
        self._glass.append(o)
        return o

    def _ribbon(self, state, w=110, h=34):
        r = GlassOrb(ribbon=True, pal=self._pal(), interactive=False)
        r.setFixedSize(w, h); r.set_state(state)
        self._glass.append(r)
        return r

    def _row(self, content, spacing=12):
        lay = QHBoxLayout(content); lay.setContentsMargins(8, 4, 8, 4); lay.setSpacing(spacing)
        return lay

    def _glyph(self, name, key, size=22, ring=True):
        l = QLabel(); l.setFixedSize(34, 34); l.setAlignment(Qt.AlignCenter)
        c = self._pal()[key]
        qc = QColor(c)
        l.setStyleSheet(f"background: rgba({qc.red()},{qc.green()},{qc.blue()},38); border-radius: 17px;" if ring else "background:transparent;")
        l.setPixmap(icons.pixmap(name, c, size))
        return l

    # ------------------------------------------------------------------ voice presence: Bar or Orb
    def _orb_dims(self):
        try:
            s = max(ORB_MIN, min(ORB_MAX, int(Config.get("IslandOrbSize", "96"))))
        except ValueError:
            s = 96
        glass = Config.get("OrbStyle", "Glass").lower() == "glass"
        return (int(s * 1.8), s) if glass else (s, s)

    def _present_orb(self, state, text=""):
        """Orb look: the Home orb you picked, floating on its own - no bar, no background."""
        from Frontend.GUI.visuals.orbs import make_orb
        if not self.enabled:
            return
        ow, oh = self._orb_dims()
        label_h = 26 if text else 0
        w, h = max(ow + 28, 300 if state == "thinking" else 0), oh + label_h + 12        # thinking: room for the live status text
        self.mode, self.accent_key = state, "accent2" if state == "thinking" else "accent"
        self._stop_timers()
        self._ensure_visible()
        self._clear_content()
        self._bare = True
        content = QWidget(self)
        content.setAttribute(Qt.WA_TranslucentBackground)
        content.setStyleSheet("background: transparent;")
        content.setFixedSize(w, h)
        v = QVBoxLayout(content); v.setContentsMargins(0, 6, 0, 6); v.setSpacing(2)
        orb = make_orb(transparent=True, interactive=False, pal=self._pal())
        orb.setMinimumSize(0, 0); orb.setFixedSize(ow, oh); orb.set_state(state)
        self._glass.append(orb)
        v.addWidget(orb, 0, Qt.AlignHCenter)
        if state == "thinking":
            lab = QLabel(text if len(text) < 40 else text[:38] + "…")
            lab.setFont(theme.font(9.5)); lab.setAlignment(Qt.AlignCenter)
            pal = self._pal()
            lab.setStyleSheet(f"color:{pal['text']}; background: rgba(0,0,0,150); border-radius: 11px; padding: 3px 12px;")
            v.addWidget(lab, 0, Qt.AlignHCenter)
            self._think_label = lab
        r = self._target_rect(w, h)
        r.translate(0, -2 if self._bottom_anchored() else 2)
        content.move(int(r.left()), int(r.top()))
        self._content = content
        self._pill = QRectF(r)
        self._set_pill(self._pill)
        content.show()
        self.update()

    def show_listening(self):
        self._follow_now()
        if self._listen_style == "Orb":
            self._present_orb("listening")
            return

        def build(c):
            lay = self._row(c)
            lay.addWidget(self._orb("listening"))
            t = QLabel("Listening…"); t.setFont(theme.font(11.5, True)); t.setStyleSheet(f"color:{self._pal()['text']};")
            lay.addWidget(t, 1)
            lay.addWidget(self._ribbon("listening"))
            return lay
        self._present("listening", "accent", build, 360, lambda c, l: 60)

    def show_thinking(self, text="Thinking…"):
        self._follow_now()
        if self._listen_style == "Orb":
            self._present_orb("thinking", text)
            return

        def build(c):
            lay = self._row(c)
            lay.addWidget(self._orb("thinking"))
            t = QLabel(text if len(text) < 38 else text[:36] + "…"); t.setFont(theme.font(11, False)); t.setStyleSheet(f"color:{self._pal()['muted']};")
            self._think_label = t
            lay.addWidget(t, 1)
            lay.addWidget(self._ribbon("thinking", 84, 30))
            return lay
        self._present("thinking", "accent2", build, 380, lambda c, l: 60, duration=360)

    # ------------------------------------------------------------------ the chat
    # A chat SESSION: keep chatting within IslandChatSession minutes (default 5) and the island reopens the whole conversation as a scrolling
    # chat. After a longer break the next tap gives a fresh, small input bar - the old conversation is dropped.
    def _session_secs(self):
        try:
            minutes = float(Config.get("IslandChatSession", str(CHAT_SESSION_DEFAULT)))
        except ValueError:
            minutes = float(CHAT_SESSION_DEFAULT)
        return max(0.0, min(120.0, minutes)) * 60.0

    def _session_live(self):
        secs = self._session_secs()
        return bool(self._hist) and secs > 0 and (time.time() - self._hist_t) < secs

    def _hist_add(self, role, text, card=None):
        import datetime as dt
        if card and card.get("type") in HIST_SKIP:
            card = None
        if self._hist and not self._session_live():
            self._hist = []                                   # the last conversation is too old: this message starts a new session
            self._compact_pref = False
        self._hist.append((role, text, dt.datetime.now().isoformat(timespec="seconds"), card))
        self._hist = self._hist[-60:]
        self._hist_t = time.time()

    def show_chat(self, focus=True):
        """Tap on the pill / hotkey. Within a live session: the conversation (scrolling). After a longer break: just a small input bar."""
        if not self.enabled:
            return
        self._follow_now()
        pal = self._pal()
        live = self._session_live()
        if not live:
            self._hist = []
            self._compact_pref = False
        hist = self._hist[-14:] if live else []
        panel = ChatPanel(pal, CHAT_W - 36, history=hist, compact=bool(hist) and self._compact_pref)
        panel.submitted.connect(self._chat_submit)
        panel.micClicked.connect(self.micRequested.emit)
        panel.openAppClicked.connect(lambda: (self.openChatRequested.emit(), self.collapse()))
        panel.closeClicked.connect(self.collapse)
        panel.voiceToggled.connect(self._voice_toggled)
        panel.activity.connect(self._chat_activity)
        panel.sizeChanged.connect(self._chat_resized)
        panel.compactChanged.connect(self._compact_changed)
        self._last_activity = time.time()
        h = panel.desired_height() + 8
        self._present_widget("chat", "accent", panel, CHAT_W, h, duration=360, then=lambda: (self._focus_input() if focus else None))
        self._chat = panel                                    # (set after presenting: presenting clears the previous content first)
        self._edit = panel.edit
        self._sync_voice()
        self._chat_poll.start()
        if self.engine.state in ("thinking",):
            panel.set_busy(True, self._think_text or "Thinking…")

    def _compact_changed(self, compact):
        self._compact_pref = bool(compact)
        self._chat_activity()

    def _chat_resized(self):
        if self.mode != "chat" or self._chat is None:
            return
        h = self._chat.desired_height() + 8
        self._chat.setFixedHeight(h - 8)
        self._morph_to(CHAT_W, h, duration=240, overshoot=False)

    def _chat_submit(self, text):
        self._hist_add("user", text)
        if self._chat:
            self._chat.add_message("user", text)
            self._chat.set_busy(True, "Thinking…")
        self._last_activity = time.time()
        self.submitText.emit(text)

    def _chat_activity(self):
        self._last_activity = time.time()

    def _chat_tick(self):
        """Fold back after N seconds of inactivity - but never while you type, hover, or Jarvis is busy / speaking."""
        if self.mode != "chat" or self._chat is None:
            self._chat_poll.stop()
            return
        try:
            secs = float(Config.get("IslandChatCollapse", "4"))
        except ValueError:
            secs = 4.0
        if self._chat.has_messages() and not self._chat.is_compact():
            session = self._session_secs()                    # a conversation is on screen: it stays for the whole session, not for a few seconds
            if session > 0:
                secs = session
        if secs <= 0:
            return
        busy = self.engine.state in ("thinking", "speaking", "listening") or self._chat._busy
        if (not self._chat.text_empty()) or self._chat.hovered() or busy or self.underMouse():
            self._last_activity = time.time()
            return
        if time.time() - self._last_activity >= secs:
            self.collapse()

    def _focus_input(self):
        if self.mode == "chat" and self._edit is not None:
            try:
                from Backend.system import WindowControl as WC
                if WC.IS_WIN:
                    WC.focus(int(self.winId()))
            except Exception:
                pass
            self.activateWindow()
            self._edit.setFocus()

    def _voice_toggled(self, allow):
        self.engine.set_island_voice(bool(allow))
        self._sync_voice()

    def _sync_voice(self):
        if self._chat is not None:
            try:
                self._chat.set_voice(Config.flag("IslandSpeak", False), self.engine.muted)
            except RuntimeError:
                pass

    # ------------------------------------------------------------------ results
    def show_result(self, result):
        card = result.card
        prov = result.extra.get("provider")
        ctype = (card or {}).get("type")
        compact_types = ("level", "timer", "window", "info", "notify", "shot")
        compact = bool(card) and ctype in compact_types and result.ok
        key = "err" if not result.ok else ("warn" if result.kind == "blocked" else "accent")
        gen_running = ctype in ("generating",) and not self._job_done(card)
        self._gen_hold = gen_running
        self._result_job = card.get("job") if ctype == "generating" else None

        def build(c):
            v = QVBoxLayout(c); v.setContentsMargins(8, 6, 8, 6); v.setSpacing(8)
            top = QHBoxLayout(); top.setSpacing(10)
            top.addWidget(self._glyph(result.icon if icons.exists(result.icon) else "cpu", key, 20))
            name = QLabel(Config.assistant_name() + (f"  ·  via {LLM.NAMES.get(prov, prov)}" if prov and result.kind == 'chat' else '')); name.setFont(theme.font(9, True)); name.setStyleSheet(f"color: {self._pal()[key]};")
            top.addWidget(name)
            self._wave = self._ribbon("speaking", 64, 22)
            self._wave.setVisible(self._speaking)
            top.addWidget(self._wave)
            top.addStretch(1)
            cp = IconButton("copy", "Copy\nCopy this answer.", 14, color=self._pal()["muted"], box=26)
            cp.clicked.connect(lambda: QGuiApplication.clipboard().setText(result.text))
            top.addWidget(cp)
            op = IconButton("message-square", "Open in app\nSee this in the chat window.", 14, color=self._pal()["muted"], box=26); op.clicked.connect(self.openChatRequested.emit)
            top.addWidget(op)
            self._stop_btn = IconButton("volume-x", "Stop speaking\nSilence this answer.", 14, color=self._pal()["muted"], box=26); self._stop_btn.clicked.connect(self.stopRequested.emit)
            self._stop_btn.setVisible(self._speaking)
            top.addWidget(self._stop_btn)
            x = IconButton("x", "Dismiss\nClose this card.", 14, color=self._pal()["muted"], box=26); x.clicked.connect(self.collapse)
            top.addWidget(x)
            v.addLayout(top)
            cw = cards.build(card, pal=self._pal(), auto=True, bare=True) if card else None
            show_text = not compact and ctype not in ("items", "generating") and not (ctype == 'browse' and result.kind == 'action')
            if show_text or (ctype == "generating"):
                body = QLabel(result.text); body.setWordWrap(True); body.setFont(theme.font(11)); body.setStyleSheet(f"color:{self._pal()['text']};")
                body.setTextInteractionFlags(Qt.TextSelectableByMouse)
                v.addWidget(body)
            if cw is not None and hasattr(cw, 'interacting'):
                cw.interacting.connect(lambda on: self._dismiss.stop() if on else self._dismiss.start(2600))
            if cw is not None and hasattr(cw, 'finished'):
                if ctype == "generating":
                    cw.finished.connect(lambda *_: (setattr(self, "_gen_hold", False), self._dismiss.start(9000)))   # ready: leave it up a while
                else:
                    cw.finished.connect(lambda _m: self._dismiss.start(1800))        # browser card opened -> tidy away
            if cw:
                if ctype in WIDGET_CARDS:
                    v.addWidget(cw, 0, Qt.AlignHCenter)
                else:
                    holder = QFrame(); holder.setObjectName("cardholder"); holder.setStyleSheet(f"QFrame#cardholder{{background:{self._pal()['panel2']}; border-radius:12px;}}")
                    hl = QVBoxLayout(holder); hl.setContentsMargins(12, 10, 12, 10); hl.addWidget(cw, 0, Qt.AlignHCenter if ctype in ("generating", "images") else Qt.AlignLeft); v.addWidget(holder)
            return v

        def height(c, lay):
            return min(WIN_H - 30, lay.heightForWidth(c.width()) + 22) if lay.hasHeightForWidth() else min(WIN_H - 30, lay.sizeHint().height() + 22)

        w = 470 if not compact else (500 if ctype == 'shot' else 400)
        if ctype == 'browse':
            w = 500
        if ctype in WIDGET_CARDS:
            w = 560
        if ctype in ("generating", "images"):
            w = 520
        long_text = len(result.text)
        w = 520 if long_text > 160 and not compact and ctype not in WIDGET_CARDS else w
        self._present("result", key, build, w, height)
        is_level = ctype == "level"
        base = 6.0 if is_level else 3.8 if compact else max(5.0, min(24.0, 2.5 + long_text * 0.05))
        if ctype == 'browse':
            base = 14.0 if card.get('auto_secs') else 30.0
        if ctype in WIDGET_CARDS:
            base = 10.0
        spoken = result.speak and not getattr(self.engine, "muted", False) and result.kind != "info" and self.engine.speak_replies or result.speak
        self._base_secs = base
        if gen_running:
            self._dismiss.stop()                              # keep the animation up until the picture arrives
        else:
            self._dismiss.start(int((base + (long_text * 0.075 if spoken and not compact and ctype not in WIDGET_CARDS else 0)) * 1000))

    @staticmethod
    def _job_done(card):
        try:
            from Backend.integrations import ImageGeneration as IG
            j = IG.job(card.get("job"))
            return bool(j and j.status in ("done", "error"))
        except Exception:
            return False

    def show_widget(self, card, secs=10.0, hover=False):
        """A designed widget (music / calendar / system / weather) directly in the island."""
        panel = islandwidgets.build(card, self._pal(), bare=True)
        if panel is None:
            return
        wrap = QWidget()
        wrap.setAttribute(Qt.WA_TranslucentBackground)
        lay = QVBoxLayout(wrap); lay.setContentsMargins(0, 4, 0, 4)
        lay.addWidget(panel, 0, Qt.AlignHCenter)
        x = IconButton("x", "Dismiss\nClose this widget.", 13, color=self._pal()["muted"], box=24, parent=wrap)
        x.clicked.connect(self.collapse)
        w, h = panel.width() + 56, panel.height() + 32
        x.move(w - 36 - 28, 2)
        x.raise_()
        self._widget_hover = hover
        if card.get("type") == "music":
            panel.set_track(self.engine.track)
            panel.controlled.connect(lambda _a: self._dismiss.start(int(secs * 1000)))
            self._music_panel = panel
        self._present_widget("widget", "accent", wrap, w, h, duration=380)
        self._dismiss.start(int(secs * 1000))

    # ------------------------------------------------------------------ modules deck + live activities
    def show_deck(self, page=None, hover=False):
        """The module deck (music, today, focus, to-do, shelf, clipboard, water, system)."""
        if not self.enabled or not Config.flag("IslandDeck", True):
            return
        pal = self._pal()
        deck = modules.ModuleDeck(pal, self.engine, self, start=page)
        deck.chatRequested.connect(self.show_chat)
        deck.closeRequested.connect(self.collapse)
        deck.openPage.connect(lambda k: (self.openPageRequested.emit(k), self.collapse()))
        self._deck = deck
        self._widget_hover = hover
        hint = deck.sizeHint()
        self._present_widget("deck", "accent", deck, hint.width() + 36, hint.height() + 8, duration=380)
        if hover:
            self._dismiss.stop()

    def show_activity(self, ev):
        """A live activity: a small pill that tells you something happened (only while the island has nothing else to show)."""
        if not self.enabled or self.mode not in ("idle", "hidden", "stream", "activity"):
            return
        if not Config.flag("IslandActivities", True):
            return
        pal = self._pal()
        w = QWidget(); w.setAttribute(Qt.WA_TranslucentBackground)
        row = QHBoxLayout(w); row.setContentsMargins(6, 0, 10, 0); row.setSpacing(12)
        color = QColor(ev.get("color") or pal["accent"])
        ic = QLabel(); ic.setFixedSize(34, 34); ic.setAlignment(Qt.AlignCenter)
        ic.setPixmap(icons.pixmap(ev.get("icon", "info"), color.name(), 18))
        ic.setStyleSheet(f"background:{QColor(color.red(), color.green(), color.blue(), 46).name(QColor.HexArgb)}; border-radius:17px;")
        row.addWidget(ic)
        col = QVBoxLayout(); col.setSpacing(0)
        t = QLabel(ev.get("title", "")); t.setFont(theme.font(11, True)); t.setStyleSheet(f"color:{pal['text']}; background:transparent;")
        s = QLabel(ev.get("sub", "")); s.setFont(theme.font(9)); s.setStyleSheet(f"color:{pal['muted']}; background:transparent;")
        col.addWidget(t); col.addWidget(s)
        row.addLayout(col, 1)
        if ev.get("value"):
            v = QLabel(ev["value"]); v.setFont(theme.font(15, True)); v.setStyleSheet(f"color:{pal['text']}; background:transparent;")
            row.addWidget(v)
        if ev.get("path"):
            pm = QLabel(); pm.setFixedSize(52, 34); pm.setStyleSheet("background:transparent; border-radius:6px;")
            from PyQt5.QtGui import QPixmap
            px = QPixmap(ev["path"])
            if not px.isNull():
                pm.setPixmap(px.scaled(52, 34, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation).copy(0, 0, 52, 34))
                row.addWidget(pm)
        self._activity = ev
        fm = t.fontMetrics()
        wdt = max(300, min(440, 120 + max(fm.horizontalAdvance(ev.get("title", "")), fm.horizontalAdvance(ev.get("sub", ""))) + (70 if ev.get("value") else 0)))
        self._present_widget("activity", "accent", w, wdt, 58, duration=320)
        self._dismiss.start(9000 if ev.get("sticky") else 3200)

    def _open_activity(self):
        ev = getattr(self, "_activity", None) or {}
        if ev.get("path"):
            try:
                import os
                os.startfile(ev["path"])                                  # noqa: S606 (Windows)
            except Exception:
                pass
        elif ev.get("icon") == "clock":
            self.show_deck("focus")
            return
        self.collapse()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and self.mode in ("idle", "hidden", "stream", "activity", "deck") and "shelf" in modules.enabled_modules():
            e.acceptProposedAction()
            if self.mode != "deck":
                self.show_deck("shelf")
            elif self._deck is not None:
                self._deck.go_key("shelf")

    def dropEvent(self, e):
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            from Backend.productivity import Focus
            Focus.shelf_add(paths)
            if self._deck is not None and self.mode == "deck":
                try:
                    self._deck.pages["shelf"].refresh()
                except (KeyError, RuntimeError):
                    pass
            e.acceptProposedAction()

    def show_notify(self, ev):
        is_timer = ev["type"] == "timer_done"
        title = f"{ev['label']} finished" if is_timer else "Reminder"
        sub = "Your countdown is complete." if is_timer else ev["text"]

        def build(c):
            v = QVBoxLayout(c); v.setContentsMargins(8, 6, 8, 6); v.setSpacing(10)
            card = {"type": "notify", "icon": "clock" if is_timer else "bell", "title": title, "subtitle": sub}
            v.addWidget(cards.build(card, pal=self._pal()))
            row = QHBoxLayout(); row.setSpacing(10)
            ok = QPushButton("Dismiss"); ok.setCursor(Qt.PointingHandCursor)
            ok.setStyleSheet(f"QPushButton{{background:{self._pal()['accent']}; color:white; border:none; border-radius:14px; padding:7px 18px; font-weight:600;}}")
            ok.clicked.connect(self.collapse)
            sn = QPushButton("Snooze 5 min"); sn.setCursor(Qt.PointingHandCursor)
            sn.setStyleSheet(f"QPushButton{{background:{self._pal()['panel2']}; color:{self._pal()['text']}; border:none; border-radius:14px; padding:7px 18px;}}"
                             f"QPushButton:hover{{background:{self._pal()['border']};}}")
            sn.clicked.connect(lambda: (self.snoozeRequested.emit(sub if not is_timer else title, 5), self.collapse()))
            row.addWidget(ok); row.addWidget(sn); row.addStretch()
            v.addLayout(row)
            return v
        self._present("notify", "warn", build, 440, lambda c, l: (l.heightForWidth(c.width()) if l.hasHeightForWidth() else l.sizeHint().height()) + 24)
        self._dismiss.start(60000)

    # ------------------------------------------------------------------ pictures being made
    def _on_image_event(self, ev):
        t, job = ev.get("type"), ev.get("job")
        if t == "image_start":
            self._gen_jobs[job] = time.time()
            self._gen_chk = 0.0
            self._gen_watch.start()
            if self.mode == "idle":
                self.show_idle()
            return
        if t in ("image_done", "image_error"):
            self._gen_jobs.pop(job, None)
            self._gen_chk = 0.0
            if self.mode == "idle":
                QTimer.singleShot(0, self._gen_watch_tick)       # hand the idle island back at once, whatever happens next
            if self.mode == "chat":
                return                                         # the chat bubble's own card shows the reveal
            if self.mode == "result" and self._result_job == job:
                return                                         # the open card follows its job by itself (dots dissolve into the picture)
            from Backend.core.Result import Result
            if t == "image_done":
                self.show_result(Result("Your picture is ready.", icon="image", speak=False,
                                        card={"type": "generating", "job": job, "prompt": ev.get("prompt", ""), "reveal": True}))
            else:
                self.show_result(Result.error(ev.get("error", "The image didn't work out.")))

    # ------------------------------------------------------------------ engine hooks
    def _on_track(self, tr):
        self._track = tr
        if self.mode in ("widget", "deck") and getattr(self, "_music_panel", None) is not None:
            try:
                self._music_panel.set_track(tr)
            except RuntimeError:
                self._music_panel = None
        if self.mode == "idle":
            iw, ih = self._idle_size()
            self._morph_to(iw, ih, duration=260, overshoot=False)
            self._sync_beat()
        if self.mode == "streamopts" and self._stream_panel is not None:
            try:
                self._stream_panel.set_track(tr)
            except RuntimeError:
                self._stream_panel = None
        self._stream_sync()

    def _on_state(self, state):
        self._speaking = state == "speaking"
        if self._wave is not None and self.mode == "result":
            self._wave.setVisible(self._speaking)
        if hasattr(self, "_stop_btn") and self.mode == "result":
            try:
                self._stop_btn.setVisible(self._speaking)
            except RuntimeError:
                pass
        if not self.enabled:
            return
        if self.mode == "chat" and self._chat is not None:       # the chat stays open: show progress inside it
            if state == "thinking":
                self._chat.set_busy(True, self._think_text or "Thinking…")
            elif state == "speaking":
                self._chat.set_status("Speaking…")
                self._chat_activity()
            elif state in ("idle", "error"):
                self._chat.set_busy(False)
                self._chat_activity()
            elif state == "listening":
                self.show_listening()
            return
        if state == "listening":
            self.show_listening()
        elif state == "thinking":
            if self.mode != "thinking":
                self.show_thinking(self._think_text or "Thinking…")
        elif state == "idle":
            if self.mode in ("listening", "thinking"):
                self.collapse()
            elif self.mode == "result" and not self._gen_hold:
                self._dismiss.start(int(max(2.5, self._base_secs) * 1000))
        elif state == "error" and self.mode in ("listening", "thinking"):
            self.collapse()

    def _on_thinking_text(self, text):
        self._think_text = text
        if self.mode == "chat" and self._chat is not None:
            self._chat.set_status(text)
        elif self.mode == "thinking":
            if self._think_label is not None:
                try:
                    self._think_label.setText(text if len(text) < 38 else text[:36] + "…")
                    return
                except RuntimeError:
                    pass
            self.show_thinking(text)

    def _on_level(self, v):
        if self.mode == "listening":
            for g in self._glass:
                g.set_level(v)

    def _on_user(self, text, source):
        if source == "island":
            return                                               # already echoed by the chat itself
        self._hist_add("user", text)
        if self.mode == "chat" and self._chat is not None:
            self._chat.add_message("user", text)
            self._chat.set_busy(True, "Thinking…")

    def _on_result(self, result):
        if not self.enabled or result.extra.get("quiet"):
            return
        ctype = (result.card or {}).get("type")
        if not result.extra.get("greeting"):
            self._hist_add("assistant", result.text, result.card)
        if self.mode == "chat" and self._chat is not None:
            self._chat.set_busy(False)
            self._chat.add_message("assistant", result.text, card=result.card)
            self._chat_activity()
            return
        if ctype in WIDGET_CARDS and Config.flag("IslandWidgetsOnAsk", True):
            self.show_widget(result.card, secs=10.0)
            return
        self.show_result(result)

    def _on_event(self, ev):
        if self.enabled:
            self.show_notify(ev)

    # ------------------------------------------------------------------ interaction
    def toggle_input(self):
        if self.mode == "chat":
            self.collapse()
        else:
            self._think_text = ""
            self.show_chat()

    def event(self, e):
        if e.type() == QEvent.WindowDeactivate and self.mode == "chat":
            self._chat_activity()
        return super().event(e)

    def _single_click(self):
        if self.mode == "idle":
            self.show_chat()
        elif self.mode == "activity":
            self._open_activity()
        elif self.mode == "stream":
            self.show_stream_options()

    def _hover_open(self):
        if self.mode == "idle" and self._hover and Config.flag("IslandDeck", True) and Config.flag("IslandDeckHover", True):
            playing = bool(self._track and self._track.playing)
            self.show_deck("music" if playing else None, hover=True)
            return
        if self.mode == "idle" and self._hover and self._track and self._track.playing and Config.flag("IslandMusicHover", True):
            self.show_widget({"type": "music", "title": self._track.title, "artist": self._track.artist, "app": self._track.app,
                              "status": self._track.status, "position": self._track.position, "duration": self._track.duration}, secs=3.0, hover=True)

    def enterEvent(self, e):
        self._hover = True
        if self.mode == "stream":
            self.update()
        if self.mode == "streamopts":
            self._dismiss.stop()
        if self.mode in ("result", "notify", "widget", "deck", "activity"):
            self._dismiss.stop()
        if self.mode == "idle" and ((Config.flag("IslandDeck", True) and Config.flag("IslandDeckHover", True))
                                    or (self._track and self._track.playing and Config.flag("IslandMusicHover", True))):
            self._hover_timer.start(500)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self._hover_timer.stop()
        if self.mode == "stream":
            self.update()
        elif self.mode == "streamopts":
            self._dismiss.start(4000)
        if self.mode == "result":
            self._dismiss.start(2500)
        elif self.mode == "widget":
            self._dismiss.start(1400 if getattr(self, "_widget_hover", False) else 2500)
        elif self.mode == "deck":
            self._dismiss.start(1600 if getattr(self, "_widget_hover", False) else 6000)
        elif self.mode == "activity":
            self._dismiss.start(1800)
        super().leaveEvent(e)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            if self.mode in ("idle", "stream", "activity"):
                self._click_timer.start(QApplication.doubleClickInterval() + 30)   # wait: could be a double-click
            elif self.mode in ("listening",):
                self.engine.cancel()
        elif e.button() == Qt.MiddleButton and self.mode == "idle":
            import threading
            from Backend.integrations import NowPlaying
            from Backend.system import SystemControl as SC
            threading.Thread(target=lambda: NowPlaying.control("toggle") or SC.media("playpause"), daemon=True).start()
        elif e.button() == Qt.RightButton:
            self._menu(e.globalPos())
        super().mousePressEvent(e)

    def _menu(self, pos):
        pal = self._pal()
        m = QMenu(self)
        m.setStyleSheet(f"QMenu{{background:{pal['panel']}; color:{pal['text']}; border:1px solid {pal['border']}; border-radius:10px; padding:6px;}}"
                        f"QMenu::item{{padding:7px 22px 7px 12px; border-radius:6px;}} QMenu::item:selected{{background:{pal['accent']}; color:white;}}"
                        f"QMenu::separator{{height:1px; background:{pal['border']}; margin:5px 4px;}}")
        m.addAction("Chat", self.show_chat)
        if Config.flag("IslandDeck", True):
            m.addAction("Modules", self.show_deck)
        w = m.addMenu("Widgets")
        w.setStyleSheet(m.styleSheet())
        w.addAction("Music", lambda: self.show_widget({"type": "music", "title": getattr(self._track, "title", ""), "artist": getattr(self._track, "artist", ""),
                                                       "app": getattr(self._track, "app", ""), "status": getattr(self._track, "status", "stopped"),
                                                       "position": getattr(self._track, "position", 0), "duration": getattr(self._track, "duration", 0)}, 12))
        w.addAction("Reminders", lambda: self._ask_widget("calendar"))
        w.addAction("System", lambda: self.show_widget({"type": "system"}, 12))
        w.addAction("Weather", lambda: self._ask_widget("weather"))
        from Frontend.GUI import phone_menu
        pm = m.addMenu("Phone")
        pm.setStyleSheet(m.styleSheet())
        phone_menu.fill(pm, self.engine, self.openMainRequested.emit, source="island")
        m.addSeparator()
        muted = self.engine.muted or not Config.flag("IslandSpeak", False)
        m.addAction("Allow Jarvis to speak here" if muted else "Keep replies silent", lambda: self._voice_toggled(muted))
        m.addAction("Open Jarvis", self.openMainRequested.emit)
        m.addAction("Hide the island", lambda: (Config.save({"IslandEnabled": "Off"}), self.reload_settings()))
        m.exec_(pos)

    def _ask_widget(self, kind):
        """Widgets that need data run the same request a person would type."""
        self.engine.submit({"calendar": "what are my reminders", "weather": "what's the weather"}[kind], "island", echo=False)

    def mouseDoubleClickEvent(self, e):
        """Double-click anywhere on the island opens the main window."""
        if e.button() == Qt.LeftButton:
            self._click_timer.stop()
            if self.mode in ("result", "notify", "widget"):
                self.openChatRequested.emit()
            elif self.mode not in ("chat", "stream"):
                self.openMainRequested.emit()
            if self.mode not in ("idle", "stream"):
                self.collapse()
        e.accept()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.engine.cancel() if self.mode in ("listening", "thinking") else None
            self.collapse()
        else:
            super().keyPressEvent(e)


def island_shape_path(r: QRectF, shape: str, idle_h: float, full_h: float = 0.0, t_min: float = 0.0) -> QPainterPath:
    """The island's outline (also used by the Customize preview). Pill: a rounded rectangle. Notch / Taskbar: the supplied SVG designs, morphing
    smoothly into a full panel as the island grows (see islandshapes.py)."""
    if shape in ("Notch", "Taskbar"):
        return islandshapes.outline(r, shape.lower(), idle_h, full_h, t_min)
    path = QPainterPath()
    path.addRoundedRect(r, min(r.height() / 2, 30), min(r.height() / 2, 30))
    return path
