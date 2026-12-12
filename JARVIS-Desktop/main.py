# -*- coding: utf-8 -*-
"""JARVIS / NULL - voice & text desktop assistant.

Run:  python main.py          (add --hidden to start in the tray; --startup is what the "start with Windows" entry uses)

Crash protection: every error is logged (Data/Logs/jarvis.log), native crashes are captured (Data/Logs/crash.log),
slots/threads can't take the app down, only one copy runs at a time, and a small watchdog parent (Backend/core/Watchdog.py) restarts Jarvis
after a crash or a freeze and files a report (Backend/core/Crash.py; sent to your JARVIS Server when one is set).
"""
import sys

if sys.platform == "win32":
    # Must run before ANY import that touches COM (pywin32 / comtypes / pycaw / wmi). Qt needs the main thread in a
    # single-threaded apartment; pywin32 defaults to the multithreaded one, which makes Windows raise 0x8001010e
    # (RPC_E_WRONG_THREAD) the moment a native dialog or shell COM object is used on the main thread.
    sys.coinit_flags = 2          # COINIT_APARTMENTTHREADED

import faulthandler
import os
import threading
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

if sys.platform == "win32":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    try:
        sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from Backend.core import Config
from Backend.core.Config import LOG_DIR, log

if sys.platform == "win32":
    # No "Bad Image" / "missing DLL" message boxes from Windows for us or the helper programs we start (llama-server, whisper-server): when
    # Smart App Control or a broken download blocks one, Jarvis notices the exit code and explains it in the app instead (Backend/ai/Runner.py).
    try:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)      # SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
    except Exception:
        pass

from Backend.core import Watchdog
Watchdog.supervise()                              # becomes the small auto-restart parent and never returns there; returns at once in the real app
from Backend.addons import Components as _Components
_Components.activate_paths()                      # add-ons Jarvis installed itself (Components\py) can be imported

if sys.platform == "win32":
    # Load ONNX Runtime before Qt initializes native libraries; importing it later can
    # crash the process when the wake-word worker loads OpenWakeWord.
    try:
        import onnxruntime
        log.debug("Preloaded ONNX Runtime %s before Qt", onnxruntime.__version__)
    except ImportError as e:
        log.info("ONNX Runtime unavailable; wake-word detection will use its fallback (%s)", e)
    except Exception:
        log.exception("Could not preload ONNX Runtime; wake-word detection will use its fallback")

if sys.platform == "win32":
    # One safe home for COM: a single long-lived COM thread in the multithreaded apartment, and a finaliser for comtypes interface pointers
    # that never releases one from a foreign thread. This is what ends the "Windows fatal exception: access violation ... comtypes Release"
    # crashes in Data/Logs/crash.log (see Backend/core/ComSafe.py). Done on the main thread, before Qt, so comtypes initialises COM here only.
    try:
        from Backend.core import ComSafe
        ComSafe.install()
    except Exception:
        log.exception("Could not install the COM safety layer")

STARTUP = "--startup" in sys.argv                # started by Windows at login: quiet, in the tray, easy on the machine
HIDDEN = STARTUP or "--hidden" in sys.argv


def _start_hidden() -> bool:
    return HIDDEN or Config.flag("StartMinimized", False)


if STARTUP:
    from Backend.core import Startup
    Startup.wait_for_desktop()                   # the Run entry fires before the desktop exists: wait for the taskbar (windowless, nobody sees it)

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt5.QtNetwork import QLocalServer, QLocalSocket
from PyQt5.QtWidgets import QAction, QApplication, QMenu, QMessageBox, QSystemTrayIcon


def _start_crash_log():
    """Native crashes (access violations ...) leave a trace in Data/Logs/crash.log.

    Windows' faulthandler also reports *handled* first-chance exceptions (a COM call that Qt or a driver catches
    internally), which is why old logs were full of "fatal exception" entries from a perfectly healthy app. So the file
    is started fresh when it grows, only the calling thread is dumped, and each session is marked so a real crash is easy to find.
    """
    try:
        path = LOG_DIR / "crash.log"
        if path.exists() and path.stat().st_size > 200_000:
            path.write_text("", encoding="utf-8")
        f = open(path, "a", buffering=1, encoding="utf-8")
        f.write(f"\n===== session started {__import__('datetime').datetime.now():%Y-%m-%d %H:%M:%S} =====\n")
        faulthandler.enable(f, all_threads=True)          # every thread's Python stack: shows what the OTHER threads were doing at the crash
        try:
            from Backend.core import NativeCrash          # ... and which DLL crashed, plus a minidump (Data/Logs/crashes/*.dmp)
            NativeCrash.install(path, LOG_DIR / "crashes")
        except Exception:
            pass
        return f
    except Exception:
        return None


_crash = _start_crash_log()


def _excepthook(t, v, tb):
    log.error("Unhandled error:\n%s", "".join(traceback.format_exception(t, v, tb)))


def _thread_hook(args):
    log.error("Thread %s crashed:\n%s", getattr(args.thread, "name", "?"), "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))


sys.excepthook = _excepthook
threading.excepthook = _thread_hook
try:
    from Backend.core import Crash
    Crash.install_hooks()                         # ... and every unhandled error also becomes a report (Data/Logs/crashes, + your JARVIS Server)
except Exception:
    Crash = None
    log.exception("crash reports unavailable")
SERVER_NAME = "jarvis-hud-single-instance"


def theme_settings():
    return Config.get("ThemeMode", "System"), Config.get("Accent", "Blue"), Config.get("FontSize", "Medium")



def _open_snip():
    """Windows' own "drag to crop" screenshot overlay (what Print Screen opens when Jarvis isn't running)."""
    try:
        os.startfile("ms-screenclip:")
    except Exception:
        log.exception("could not open the screen snip overlay")

class Runtime(QObject):
    """Owns hotkeys, the tray icon and signal wiring."""

    def __init__(self, app):
        super().__init__()
        from Backend.system import Apps
        from Backend.core.Engine import Engine
        from Frontend.GUI import theme
        from Frontend.GUI.island.island import DynamicIsland
        from Frontend.GUI.main_window import MainWindow
        from Frontend.GUI.tips import TooltipManager

        self.app = app
        theme.apply(*theme_settings())
        app.setStyleSheet(theme.stylesheet())
        app.setFont(theme.font())
        self.tips = TooltipManager(app)
        Apps.warm()                                   # index installed apps in the background

        self.engine = Engine()
        try:
            from Backend import link
            link.start(self.engine)                   # JARVIS Link: the paired phone (LAN first, relay as fallback)
        except Exception:
            log.exception("JARVIS Link did not start")
        try:
            from Backend.core import ServerSync
            ServerSync.start(lambda level, title, msg: self.engine.notify.emit(level, title, msg),   # find the server, say hello, send reports
                             restart=lambda: self._exitWith.emit(3))                                   # remote "restart" / "safe mode" (watchdog code 3)
        except Exception:
            log.exception("server sync did not start")
        self.win = MainWindow(self.engine)
        self.island = DynamicIsland(self.engine)
        self._hk = []
        from Frontend.GUI.bandoor import BandoorLock
        self.bandoor = BandoorLock()                  # Barndoor protocol: full-screen seal, opened with the PIN (Ctrl+Shift+Alt+D) or from the phone
        self._bandoorPin.connect(self.bandoor.show_pin)
        self._exitWith.connect(lambda code: QApplication.instance().exit(code))

        e, w, i = self.engine, self.win, self.island
        w.micRequested.connect(e.activate)
        w.commandRequested.connect(lambda t: e.submit(t, "text"))
        w.quietCommand.connect(lambda t: e.submit(t, "text", echo=False))
        w.settingsApplied.connect(self.reload)
        w.iconChanged.connect(self._apply_icon)
        w.islandToggled.connect(lambda on: i.reload_settings())
        i.submitText.connect(lambda t: e.submit(t, "island"))
        i.micRequested.connect(e.activate)
        i.stopRequested.connect(e.stop_speaking)
        i.openChatRequested.connect(self.show_chat)
        i.openMainRequested.connect(self.show_main)
        i.openPageRequested.connect(lambda k: (self.show_main(), self.win.go_page(k)))
        i.snoozeRequested.connect(self.snooze)
        e.hotkeyTriggered.connect(lambda: e.activate())
        e.stateChanged.connect(self._tray_state)

        self._tray()
        self._apply_icon()
        self._register_hotkeys()
        self._ear_setup()
        e.start_audio()                               # the AudioHub owns the microphone from here on
        if not _start_hidden():
            self.win.show()
        QTimer.singleShot(1500, self._greet)
        QTimer.singleShot(4000, self._sync_startup)
        QTimer.singleShot(6000, self._eco_start)

    _bandoorPin = pyqtSignal()
    _exitWith = pyqtSignal(int)                       # any thread -> GUI thread: quit with this code (3 = the watchdog starts Jarvis again)

    # ----------------------------------------------------------- Walls with Ear (privacy prompt + "mic is live" indicator)
    _earAsk = pyqtSignal(str, object)
    _earEvent = pyqtSignal(dict)

    def _ear_setup(self):
        try:
            from Backend import link
            m = link.manager()
        except Exception:
            m = None
        if m is None:
            return
        self._earAsk.connect(self._ear_prompt)
        self._earEvent.connect(self._ear_indicator)
        m.listeners.append(lambda ev, data: self._earEvent.emit(data) if ev == "ear" else None)

        def ask(peer_name):                                  # called from a link worker thread; blocks until answered (max 20 s)
            done, box = threading.Event(), {"ok": False}
            self._earAsk.emit(peer_name, (done, box))
            done.wait(21)
            return box["ok"]
        m.ear.ask = ask

    def _ear_prompt(self, peer_name, handle):
        done, box = handle
        mb = QMessageBox(QMessageBox.Question, "Walls with Ear", f"{peer_name} wants to listen through this PC's microphone, live.\n\n"
                         "Allow it? (It stops when you say so, after 60 minutes, or when the phone disconnects.)", QMessageBox.Yes | QMessageBox.No)
        mb.setDefaultButton(QMessageBox.No)
        mb.setWindowFlags(mb.windowFlags() | Qt.WindowStaysOnTopHint)
        QTimer.singleShot(20000, mb.reject)                  # nobody there: refused
        box["ok"] = mb.exec_() == QMessageBox.Yes
        done.set()

    def _ear_indicator(self, d):
        live = d.get("state") == "live"
        if d.get("role") == "streaming":
            text = f"{d.get('peer', 'Your phone')} is listening to this PC's microphone" if live else "Microphone streaming stopped"
        else:
            text = f"Listening to {d.get('peer', 'your phone')}'s microphone" if live else "Stopped listening to the phone"
        self.engine.notify.emit("warn" if live and d.get("role") == "streaming" else "info", "Walls with Ear", text)
        self.engine.activity.emit("radio", text, True)
        if getattr(self, "tray", None) is not None:
            self.tray.setToolTip(f"{Config.assistant_name()} - {text}" if live else f"{Config.assistant_name()} - ready")

    # ----------------------------------------------------------- tray
    def _apply_icon(self):
        """Window, taskbar, tray and title bar all use the icon chosen in Customize (and it follows the accent colour)."""
        try:
            from Frontend.GUI import appicon
            appicon.apply_everywhere(self.app, getattr(self, "tray", None), self.win)
        except Exception:
            log.exception("could not apply the app icon")

    def _tray(self):
        from Frontend.GUI import appicon
        self.tray = QSystemTrayIcon(appicon.qicon(), self.app)
        m = QMenu()
        for text, fn in (("Open Jarvis", self.show_main), ("Talk now", lambda: self.engine.activate()),
                         ("Type to Jarvis", self.island.toggle_input), ("Toggle Dynamic Island", self._toggle_island),
                         ("Microphone on / off", lambda: self.engine.set_mic(not self.engine.hub.enabled))):
            a = QAction(text, m); a.triggered.connect(lambda _=False, f=fn: f()); m.addAction(a)
        # v5.9.2: the phone, one click away (refilled each time the menu opens, so it shows what is connected now)
        from Frontend.GUI import phone_menu
        pm = m.addMenu("Phone")
        pm.aboutToShow.connect(lambda: phone_menu.fill(pm, self.engine, lambda: (self.show_main(), self._go_phone())))
        m.addSeparator()
        q = QAction("Quit", m); q.triggered.connect(self.quit); m.addAction(q)
        self._menu = m
        self.tray.setContextMenu(m)
        self.tray.setToolTip(f"{Config.assistant_name()} - ready")
        self.tray.activated.connect(lambda r: self.show_main() if r in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
        self.tray.show()
        self.app.setQuitOnLastWindowClosed(False)

    def _go_phone(self):
        try:
            from Frontend.GUI.main_window import KEYS
            self.win.go(KEYS.index("phone"))
        except Exception:
            pass

    def _tray_state(self, s):
        self.tray.setToolTip(f"{Config.assistant_name()} - {s}")

    def show_main(self):
        self.win.showNormal(); self.win.raise_(); self.win.activateWindow()

    def show_chat(self):
        self.show_main(); self.win.go(1)

    def _toggle_island(self):
        on = not Config.flag("IslandEnabled", True)
        Config.save({"IslandEnabled": "On" if on else "Off"})
        self.win.title.island.setChecked(on)
        self.island.reload_settings()

    def snooze(self, text, minutes):
        import datetime as dt
        self.engine.scheduler.add_reminder(dt.datetime.now() + dt.timedelta(minutes=minutes), text)

    # ---------------------------------------------------------- hotkeys
    def reload(self):
        self.island.reload_settings()
        self.engine.reload_config()
        self.win.home.set_hint()
        self._apply_icon()                              # the accent colour may have changed
        self._register_hotkeys()
        self._sync_startup()

    def _eco_start(self):
        """Low power / low RAM when nothing is going on (Backend/core/Eco.py). Lowered priority for the first minute after login."""
        try:
            from Backend.core import Eco
            from Frontend.GUI.ecogov import EcoGovernor
            if STARTUP:
                Eco.gentle_start(60)
            e, w, i = self.engine, self.win, self.island
            self.eco = EcoGovernor(lambda: w.isVisible() and not w.isMinimized(),
                                   lambda: i.isVisible() and i.mode not in ("hidden", "idle"),
                                   lambda: e.state != "idle", parent=self)
            e.stateChanged.connect(self.eco.wake)
            e.userSaid.connect(self.eco.wake)
            e.notify.connect(self.eco.wake)
            self.eco.start()
        except Exception:
            log.exception("could not start the power saver")

    def _sync_startup(self):
        """Make the Windows login entry agree with the "Start with Windows" switch."""
        try:
            from Backend.core import Startup
            Startup.sync()
        except Exception:
            log.exception("could not update the start-with-Windows entry")

    def _register_hotkeys(self):
        try:
            import keyboard
        except Exception as ex:
            log.info("keyboard package unavailable (%s); global hotkeys disabled", ex)
            return
        for h in self._hk:
            try:
                keyboard.remove_hotkey(h)
            except Exception:
                pass
        self._hk = []
        for key, fn in ((Config.hotkey(), lambda: self.engine.hotkeyTriggered.emit()),
                        (Config.get("HotkeyType", "ctrl+alt+k"), lambda: QTimer.singleShot(0, self.island.toggle_input)),
                        (Config.BANDOOR_HOTKEY, lambda: self._bandoorPin.emit())):
            try:
                self._hk.append(keyboard.add_hotkey(key, fn))
            except Exception as ex:
                log.info("could not register hotkey %s: %s", key, ex)
                self.engine.notify.emit("warn", "Hotkey unavailable", f"“{key}” couldn't be registered. Pick another in Settings > General.")
        # v5.9.5: with Jarvis' keyboard hook running, Print Screen could fall back to the old "whole screen to the clipboard" instead of
        # Windows' crop-a-region overlay. Jarvis now answers the key itself and opens that same overlay (Settings key PrintScreenSnip).
        if sys.platform == "win32" and Config.flag("PrintScreenSnip", True):
            try:
                self._hk.append(keyboard.add_hotkey("print screen", _open_snip, suppress=True, trigger_on_release=False))
            except Exception as ex:
                log.info("could not take over Print Screen: %s", ex)

    def _greet(self):
        """Hello by the clock. Silent (but still shown) when Jarvis starts hidden in the tray, so it never talks at you at login."""
        if Config.flag("GreetOnStart", True):
            hidden = _start_hidden()
            speak = Config.flag("SpeakGreeting", True) and (not hidden or Config.flag("GreetAtLogin", True))
            if not speak:
                log.info("greeting shown silently (%s)", "Speak the greeting is off" if not Config.flag("SpeakGreeting", True) else "started hidden and 'at login' is off")
            self.engine.greet(speak=speak, wait_for_network=STARTUP or hidden)
        started = []
        try:
            from Backend.addons import Features
            started = Features.auto_setup()              # the very first start: Jarvis fetches its own AI by itself (engine + Quick model)
        except Exception:
            log.exception("automatic AI setup failed to start")
        try:
            from Backend.addons import Features
            if Features.voice_auto_setup():              # ... and its fast offline voice (wake word, recognition, Piper voice)
                QTimer.singleShot(9000, lambda: self.engine.notify.emit("info", "Setting up the fast voice", "Downloading Jarvis' offline voice in the background (about 190 MB, once)."))
        except Exception:
            log.exception("voice setup failed to start")
        if started:
            QTimer.singleShot(2500, lambda: self.engine.notify.emit("info", "Setting up offline AI", "Downloading Jarvis' own AI in the background (about 430 MB, once). Everything else works now."))
        elif not self.engine.ai_ready():
            QTimer.singleShot(2500, lambda: self.engine.notify.emit("warn", "AI not set up", "Open the Local AI page to set up the offline AI, or add a free Groq key in Settings > AI. Everything else works now."))
        else:
            try:
                import psutil
                from Backend.ai import Interpreter
                if psutil.virtual_memory().total >= 6 * 2**30:  # roomy PCs keep the Quick model ready from the start; small ones load it on the wake word
                    QTimer.singleShot(8000, Interpreter.prime)
            except Exception:
                pass

    def quit(self):
        try:
            self.engine.shutdown()
            self.tray.hide()
        finally:
            self.app.quit()


def _already_running() -> bool:
    """If another copy is running, ask it to show itself and tell the caller to exit."""
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if sock.waitForConnected(300):
        sock.write(b"show"); sock.flush(); sock.waitForBytesWritten(300); sock.disconnectFromServer()
        return True
    return False


def main():
    if sys.platform == "win32":
        try:       # own taskbar identity: Windows shows OUR icon instead of grouping us under python.exe
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Saurabh.Jarvis.Assistant")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("JARVIS")
    app.setApplicationDisplayName("JARVIS")
    app.setOrganizationName("Jarvis")
    threading.Thread(target=lambda: log.info("moved older files: %s", Config.move_old_files() or "none"), daemon=True, name="move-files").start()
    if _already_running():
        return 0
    server = QLocalServer()
    QLocalServer.removeServer(SERVER_NAME)           # clears a stale socket left by a crashed copy (not user data)
    server.listen(SERVER_NAME)
    try:
        from Frontend.GUI import appicon
        app.setWindowIcon(appicon.qicon())
    except Exception:
        log.exception("could not load the app icon")
    try:
        rt = Runtime(app)
    except Exception as e:
        log.exception("startup failed")
        QMessageBox.critical(None, "Jarvis could not start", f"{e}\n\nDetails are in the log:\n{Config.DATA_DIR / 'Logs' / 'jarvis.log'}")
        return 1

    def _on_connection():
        c = server.nextPendingConnection()
        if c:
            c.waitForReadyRead(200)
            rt.show_main()
    server.newConnection.connect(_on_connection)
    app.aboutToQuit.connect(rt.engine.shutdown)
    beat = QTimer(app)                               # the watchdog's heartbeat: comes from the UI thread, so a frozen window stops it
    beat.timeout.connect(Watchdog.beat)
    beat.start(int(Watchdog.HEARTBEAT_EVERY * 1000))
    Watchdog.beat()
    if os.environ.get("JARVIS_RESTARTS", "0") not in ("", "0"):
        log.warning("started again by the watchdog (restart #%s)", os.environ.get("JARVIS_RESTARTS"))
    if Crash is not None and Crash.safe_mode():
        lvl = Crash.safe_mode()
        log.warning("safe mode %d after a crash: off this run - %s", lvl, Crash.SAFE_MODE_OFF[lvl])
        QTimer.singleShot(6000, lambda: rt.engine.notify.emit("warn", "Safe mode after a crash", f"Turned off until the next normal start: {Crash.SAFE_MODE_OFF[lvl]}."))
    if Crash is not None:
        QTimer.singleShot(20000, lambda: threading.Thread(target=Crash.upload_pending, daemon=True, name="crash-upload").start())
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
