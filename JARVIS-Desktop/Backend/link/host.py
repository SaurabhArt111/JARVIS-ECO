# -*- coding: utf-8 -*-
"""What JARVIS Link may do on this PC when the phone asks: run a request through the Engine, run one tool, put text on the clipboard,
save a received file, show a contact or a phone notification, report the PC's status, and hand out the Brain vault for syncing.

Called from the link's worker threads. Anything that touches Qt is handed to the GUI thread through signals.
"""
import shutil
import time
from pathlib import Path

from PyQt5.QtCore import QObject, pyqtSignal, pyqtSlot

from Backend.core import Config
from Backend.core.Config import log
from Backend.core.Result import Result


class DesktopHost(QObject):
    _setClip = pyqtSignal(str)

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.manager = None
        self._last_remote_clip = ""
        self._last_sent_clip = ""
        self._setClip.connect(self._apply_clip)
        self._watch_clipboard()

    # ------------------------------------------------------------------ requests from the phone
    def run_command(self, text, peer, speak=False) -> dict:
        r = self.engine.run_remote(text, peer.get("name", "phone"), speak)
        return {"ok": bool(r.ok), "text": r.text, "kind": r.kind}

    def run_tool(self, tool, args, peer) -> dict:
        from Backend.ai import Tools
        if tool == "location":                           # the phone asks where this PC is (Windows location, else by IP address)
            from Backend.link import location as L
            pos = L.here()
            if pos.get("lat") is None:
                return {"ok": False, "text": "The PC couldn't find its location (Windows location is off and the internet lookup failed)."}
            text = L.describe(pos, "The PC") + ((" " + pos["hint"]) if pos.get("hint") else "")
            return {"ok": True, "text": text, **pos}
        if tool == "pc_windows":                         # v5.9: the phone's "Windows on your PC" page
            return self._pc_windows(dict(args or {}), peer)
        if tool not in Tools.HANDLERS:
            return {"ok": False, "text": f"The PC has no tool called {tool}."}
        o = Tools.execute(tool, dict(args or {}), self.engine)
        text = o.result.text if (o.result and o.result.text) else o.text
        self.engine.activity.emit("smartphone" if o.ok else "alert-triangle", f"From {peer.get('name', 'phone')}: {text}"[:90], o.ok)
        return {"ok": bool(o.ok), "text": text}

    # ------------------------------------------------------------------ windows, from the phone
    def _pc_windows(self, a, peer) -> dict:
        """list | focus | minimize | maximize | restore | snap (where) | float (on) | move (display) | close.
        close posts WM_CLOSE (exactly like the window's X button), so an app with unsaved work asks to save on the PC - never a forced kill.
        Protected windows (terminals, Jarvis, Windows system) are refused. The phone asks for the fingerprint before it sends "close"."""
        from Backend.system import WindowControl as WC
        act = str(a.get("action") or "list").lower()
        if act == "list":
            import base64
            from Backend.system import AppIcons
            mons = WC.list_monitors()
            wins = WC.list_windows()
            want_icons = bool(a.get("icons", True))
            icons = {}                                      # v5.9.1: one icon per program (the phone caches them by "icon" key)
            rows = []
            for w in wins[:60]:
                key = (w.exe or w.process).lower()
                if want_icons and key not in icons:
                    png = AppIcons.icon_png(w.exe, 48) if w.exe else b""
                    icons[key] = base64.b64encode(png).decode("ascii") if png else ""
                rows.append({"id": int(w.hwnd), "title": w.title[:120], "app": w.process.replace(".exe", "")[:40],
                             "name": AppIcons.friendly_name(w.exe) or w.process.replace(".exe", "")[:40], "icon": key, "display": w.monitor,
                             "minimized": w.minimized, "maximized": w.maximized, "active": w.active,
                             "protected": bool(WC.close_block_reason(w.hwnd))})
            return {"ok": True, "text": f"{len(wins)} window(s) on {len(mons)} display(s).",
                    "displays": [{"index": m.index, "label": m.label(), "w": m.w, "h": m.h, "primary": m.primary} for m in mons],
                    "windows": rows, "icons": {k: v for k, v in icons.items() if v}}
        try:
            hwnd = int(a.get("id") or 0)
        except (TypeError, ValueError):
            hwnd = 0
        if not hwnd or not any(int(w.hwnd) == hwnd for w in WC.list_windows()):
            return {"ok": False, "text": "That window isn't open any more."}
        title = next((w.title for w in WC.list_windows() if int(w.hwnd) == hwnd), "the window")[:60]
        who = peer.get("name", "your phone")
        ok, text = True, ""
        if act == "focus":
            WC.focus(hwnd); text = f"Brought {title} to the front."
        elif act == "minimize":
            WC.minimize(hwnd); text = f"Minimised {title}."
        elif act == "maximize":
            WC.maximize(hwnd); text = f"Maximised {title}."
        elif act == "restore":
            WC.restore(hwnd); text = f"Restored {title}."
        elif act == "snap":
            where = str(a.get("where") or "left")
            r = WC.snap(hwnd, where)
            ok = r[0] if isinstance(r, tuple) else bool(r)
            text = f"Snapped {title} {where}." if ok else f"Couldn't snap {title}."
        elif act == "float":                            # v5.9.4: the phone's window sheet - small always-on-top window, or back to normal
            on = str(a.get("on", True)).lower() not in ("false", "0", "off")
            r = WC.float_window(hwnd, on)
            ok = r[0] if isinstance(r, tuple) else bool(r)
            text = (f"{title} is floating on top." if on else f"{title} is back to normal.") if ok else f"Couldn't float {title}."
        elif act == "move":
            r = WC.move_to_monitor(hwnd, int(a.get("display") or 1))
            ok = r[0] if isinstance(r, tuple) else bool(r)
            text = f"Moved {title} to display {a.get('display')}." if ok else f"Couldn't move {title}."
        elif act == "close":
            if WC.close_block_reason(hwnd):
                return {"ok": False, "text": f"{title} is protected and is never closed remotely."}
            WC.close_window(hwnd)
            import time as _t
            _t.sleep(1.5)
            from Backend.core.Win32 import user32
            if user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd):
                text = f"{title} is asking to save first - it's waiting on the PC. Nothing was forced closed."
            else:
                text = f"Closed {title}."
        else:
            return {"ok": False, "text": f"Unknown window action {act}."}
        self.engine.activity.emit("monitor", f"From {who}: {text}"[:90], ok)
        return {"ok": ok, "text": text}

    # ------------------------------------------------------------------ clipboard
    def set_clipboard(self, text, peer):
        self._last_remote_clip = text
        self._setClip.emit(text)
        self.engine.activity.emit("clipboard", f"Copied from {peer.get('name', 'your phone')}", True)

    def _apply_clip(self, text):
        try:
            from PyQt5.QtWidgets import QApplication
            QApplication.clipboard().setText(text)
        except Exception:
            log.debug("setting the clipboard failed", exc_info=True)

    def _watch_clipboard(self):
        """v5.8.2 - THE desktop crash (0xC0000005 in python313.dll+0x89b14, every dump since 5.5):
        this used to connect QClipboard.dataChanged to a nested closure. On Python 3.13 + PyQt5 that closure was freed while Qt still
        called it, so the next time anything was copied the interpreter ran a dead function (COPY_FREE_VARS on a NULL closure) and the
        process died - "after a while", in safe mode too. Decoding the bytecode in the three minidumps pointed at exactly this function.
        Now the slot is a decorated method of this QObject (Qt calls it directly, no Python proxy) and the clipboard wrapper is kept."""
        try:
            from PyQt5.QtWidgets import QApplication
            cb = QApplication.clipboard()
        except Exception:
            return
        if cb is None:
            return
        self._cb = cb
        cb.dataChanged.connect(self._on_clipboard_changed)

    @pyqtSlot()
    def _on_clipboard_changed(self):
        try:
            if not Config.flag("LinkClipboardSync", True) or self.manager is None:
                return
            text = self._cb.text()
            if text and text != self._last_remote_clip and text != self._last_sent_clip and len(text) <= 100_000:
                self._last_sent_clip = text
                self.manager.send_clipboard(text)
        except Exception:
            log.debug("clipboard sync failed", exc_info=True)

    # ------------------------------------------------------------------ contacts, notifications, files
    def on_contact(self, c, peer):
        name = str(c.get("name", "Contact"))[:80]
        phones = ", ".join(str(p) for p in (c.get("phones") or [])[:3])
        emails = ", ".join(str(e) for e in (c.get("emails") or [])[:2])
        detail = " · ".join(x for x in (phones, emails) if x)
        text = f"{peer.get('name', 'Your phone')} shared a contact: {name}" + (f" ({detail})" if detail else "")
        first = (c.get("phones") or [None])[0]
        if first:
            self.set_clipboard(str(first), peer)
            text += ". The number is on your clipboard."
        self.engine.announce(text, ok=True, speak=False, icon="user")

    def on_notification(self, n, peer):
        app, title, body = str(n.get("app", ""))[:30], str(n.get("title", ""))[:60], str(n.get("text", ""))[:120]
        line = f"{app}: {title}" + (f" - {body}" if body else "")
        self.engine.activity.emit("bell", line[:90], True)

    def save_file(self, name, tmp_path, mime, peer) -> str:
        dest_dir = Path(Config.get("LinkFilesDir", "") or (Path.home() / "Downloads" / "JARVIS"))
        dest_dir.mkdir(parents=True, exist_ok=True)
        stem, suffix = Path(name).stem or "file", Path(name).suffix
        dest, i = dest_dir / f"{stem}{suffix}", 2
        while dest.exists():
            dest, i = dest_dir / f"{stem} ({i}){suffix}", i + 1
        shutil.move(str(tmp_path), str(dest))
        r = Result(f"Received {dest.name} from {peer.get('name', 'your phone')} (Downloads › JARVIS).", icon="download", kind="action", speak=False)
        r.extra["links"] = [{"label": "Open folder", "url": dest_dir.as_uri()}]
        self.engine.assistantSaid.emit(r)
        self.engine.activity.emit("download", f"Received {dest.name}", True)
        return str(dest)

    # ------------------------------------------------------------------ status / memory
    def presence(self) -> dict:
        out = {"kind": "desktop", "ts": int(time.time() * 1000)}
        try:
            import psutil
            b = psutil.sensors_battery()
            if b is not None:
                out["battery"], out["charging"] = int(b.percent), bool(b.power_plugged)
            out["cpu"] = int(psutil.cpu_percent(interval=None))
            out["ram"] = int(psutil.virtual_memory().percent)
        except Exception:
            pass
        try:
            tr = getattr(self.engine, "track", None)
            if tr is not None and getattr(tr, "has_track", False):
                out["playing"] = tr.describe()[:120]
        except Exception:
            pass
        out["caps"] = ["windows", "keyboard", "apps", "media", "volume", "screenshot", "files", "clipboard", "ear", "location"]
        return out

    def vault(self):
        from Backend import brain
        return brain.get().vault if brain.enabled() else None
