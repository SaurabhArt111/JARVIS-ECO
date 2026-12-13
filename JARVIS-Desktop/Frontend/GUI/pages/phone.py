# -*- coding: utf-8 -*-
"""PHONE page: pair JARVIS on your phone with a PIN and use it from the PC (JARVIS Link, docs/LINK_PROTOCOL.md).

Pairing happens on the same Wi-Fi: the PC shows a 6-digit PIN, the phone types it. Afterwards they connect by themselves - directly on the
same network, through your relay elsewhere - and requests flow both ways ("call Mom" said to the PC rings from the phone, "snap chrome
left" said to the phone happens here). Clipboard, files, contacts and the Brain are shared too.
"""
import threading
import time

from PyQt5.QtCore import Qt, QTimer, pyqtSignal
from PyQt5.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout,
                             QWidget)

from Backend.core import Config
from Frontend.GUI import icons, theme
from Frontend.GUI.widgets import Card, IconButton, Pill, Switch


def _ago(ts):
    if not ts:
        return ""
    s = int(time.time() - ts)
    return "just now" if s < 60 else f"{s // 60} min ago" if s < 3600 else f"{s // 3600} h ago"


class PhonePage(QWidget):
    toast = pyqtSignal(str, str, str)
    linkEvent = pyqtSignal(str, object)
    _after = pyqtSignal(str, object)
    _mapData = pyqtSignal(object, str)
    goSettings = pyqtSignal()
    _done = pyqtSignal(str, str, str)
    _fwStatus = pyqtSignal(bool)

    def __init__(self, engine, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.log_lines = []
        root = QVBoxLayout(self); root.setContentsMargins(26, 22, 26, 22); root.setSpacing(14)
        head = QHBoxLayout()
        col = QVBoxLayout(); col.setSpacing(2)
        t = QLabel("Phone"); t.setProperty("role", "h1")
        self.sub = QLabel("JARVIS Link"); self.sub.setProperty("role", "muted"); self.sub.setWordWrap(True)
        col.addWidget(t); col.addWidget(self.sub); head.addLayout(col, 1)
        st = IconButton("settings", "Link settings\nRelay address, clipboard, files and notifications.", 19, box=40)
        st.clicked.connect(self.goSettings.emit); head.addWidget(st)
        self.pair_btn = QPushButton("  Pair a phone"); self.pair_btn.setIcon(icons.icon("smartphone", "#FFFFFF", 16))
        self.pair_btn.setProperty("kind", "primary"); self.pair_btn.setCursor(Qt.PointingHandCursor)
        self.pair_btn.setToolTip("Pair a phone\nShows a PIN. On the phone: JARVIS › Settings › PC link › Pair, then type the PIN.")
        self.pair_btn.clicked.connect(self._pair)
        # v5.9.2: or let the PC find the phone on this Wi-Fi and send it the invitation
        self.find_btn = QPushButton("  Find my phone"); self.find_btn.setIcon(icons.icon("search", theme.C["text"], 16))
        self.find_btn.setProperty("kind", "ghost"); self.find_btn.setCursor(Qt.PointingHandCursor)
        self.find_btn.setToolTip("Find my phone\nLooks for phones with JARVIS open on this Wi-Fi. Pick one and it gets a pairing request - no PIN to type.")
        self.find_btn.clicked.connect(self._find_phones)
        head.addWidget(self.find_btn)
        head.addWidget(self.pair_btn)
        root.addLayout(head)

        self.scroll = QScrollArea(); self.scroll.setWidgetResizable(True); self.scroll.setFrameShape(QFrame.NoFrame)
        host = QWidget(); host.setObjectName("scrollhost"); host.setStyleSheet("QWidget#scrollhost{background:transparent;}")
        self.body = QVBoxLayout(host); self.body.setSpacing(14); self.body.setContentsMargins(0, 0, 8, 0)
        self.scroll.setWidget(host)
        root.addWidget(self.scroll, 1)

        # pairing card (hidden until "Pair a phone")
        self.pair_card = Card("Pair a phone", "smartphone")
        self.pin = QLabel("------"); self.pin.setAlignment(Qt.AlignCenter); self.pin.setFont(theme.font(40, True, mono=True))
        self.pin.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.pin_hint = QLabel(""); self.pin_hint.setProperty("role", "muted"); self.pin_hint.setWordWrap(True); self.pin_hint.setAlignment(Qt.AlignCenter)
        cancel = QPushButton("Cancel"); cancel.setProperty("kind", "ghost"); cancel.setCursor(Qt.PointingHandCursor); cancel.clicked.connect(self._cancel_pair)
        self.pair_card.body.addWidget(self.pin); self.pair_card.body.addWidget(self.pin_hint)
        row = QHBoxLayout(); row.addStretch(); row.addWidget(cancel); row.addStretch(); self.pair_card.body.addLayout(row)
        self.pair_card.hide()
        self.body.addWidget(self.pair_card)

        # Windows Firewall: the usual reason a paired phone stays "not connected"
        self.fw_card = Card("Windows Firewall is blocking your phone", "shield")
        fw_lbl = QLabel("The phone can't reach this PC until Windows allows JARVIS on port 47800 (and 47801 for finding it). "
                        "Press the button and say Yes to the Windows prompt. Nothing can connect without a paired phone's key.")
        fw_lbl.setWordWrap(True); fw_lbl.setProperty("role", "muted")
        fw_btn = QPushButton("  Allow through firewall"); fw_btn.setProperty("kind", "primary"); fw_btn.setCursor(Qt.PointingHandCursor)
        fw_btn.setIcon(icons.icon("shield", "#FFFFFF", 16)); fw_btn.clicked.connect(self._allow_firewall)
        self.fw_card.body.addWidget(fw_lbl); self.fw_card.body.addWidget(fw_btn)
        self.fw_card.hide()
        self.body.addWidget(self.fw_card)
        QTimer.singleShot(800, self._check_firewall)

        self.devices = QVBoxLayout(); self.devices.setSpacing(14)
        self.body.addLayout(self.devices)

        # run on phone + activity
        self.cmd_card = Card("Do something on the phone", "send")
        r = QHBoxLayout()
        self.cmd = QLineEdit(); self.cmd.setPlaceholderText("e.g. call Mom · set an alarm for 6 am · turn on the flashlight · read my notifications")
        self.cmd.returnPressed.connect(self._run_cmd)
        go = QPushButton("Run on phone"); go.setProperty("kind", "primary"); go.setCursor(Qt.PointingHandCursor); go.clicked.connect(self._run_cmd)
        r.addWidget(self.cmd, 1); r.addWidget(go)
        self.cmd_card.body.addLayout(r)
        tip = QLabel("You can also just say it: \"call Mom\", \"text Priya I'm late\" or \"open YouTube on my phone\" - Jarvis hands it over by itself.")
        tip.setProperty("role", "muted"); tip.setWordWrap(True); self.cmd_card.body.addWidget(tip)
        self.body.addWidget(self.cmd_card)

        # live location (WhatsApp-style, 2+ people, end-to-end encrypted through the JARVIS Server)
        # v5.9.5 (the mockup): a big satellite map, and under it one row per live location - "PC's live location · Updated just now · Stop sharing"
        self.loc_card = Card("Live location", "navigation")
        self.loc_card.setToolTip("Share where you are with family or friends for a set time - like WhatsApp live location. Everyone with the group code sees "
                                 "everyone who shares; the server can't read positions. The PC uses your phone's GPS when connected, else Windows location.")
        self.loc_code = QLineEdit(); self.loc_code.setText(Config.get("LocationGroup", "")); self.loc_code.hide()   # kept for the share/join actions
        from Frontend.GUI.livemap import LiveMap
        self.live_map = LiveMap()
        self.live_map.setMinimumHeight(420)
        self.loc_card.body.addWidget(self.live_map)
        self.loc_rows = QVBoxLayout(); self.loc_rows.setSpacing(0); self.loc_rows.setContentsMargins(0, 4, 0, 0)
        rows_box = QFrame(); rows_box.setObjectName("LocRows"); rows_box.setLayout(self.loc_rows)
        rows_box.setStyleSheet("#LocRows{background:rgba(17,20,24,235);border-bottom-left-radius:16px;border-bottom-right-radius:16px}")
        self.loc_card.body.addWidget(rows_box)
        self.loc_people = QLabel("")
        self.loc_people.setProperty("role", "muted"); self.loc_people.setWordWrap(True)
        self.loc_card.body.addWidget(self.loc_people)
        self._mapData.connect(self._on_map_data)
        self._map_timer = QTimer(self); self._map_timer.timeout.connect(self._refresh_map); self._map_timer.start(20000)
        QTimer.singleShot(1500, self._refresh_map)
        self._pc_pos, self._pc_pos_at = None, 0.0
        self.body.addWidget(self.loc_card)

        self.log_card = Card("Recent", "activity")
        self.log_lbl = QLabel("Nothing yet."); self.log_lbl.setProperty("role", "muted"); self.log_lbl.setWordWrap(True)
        self.log_lbl.setTextFormat(Qt.PlainText)
        self.log_card.body.addWidget(self.log_lbl)
        self.body.addWidget(self.log_card)
        self.body.addStretch()

        self.linkEvent.connect(self._on_event)
        self._after.connect(self._on_after)
        self._fwStatus.connect(self.fw_card.setVisible)
        self._done.connect(lambda lvl, title, msg: (self.toast.emit(lvl, title, msg), self._log(f"{title}: {msg}")))
        m = self._m()
        if m is not None:
            m.listeners.append(lambda ev, d: self.linkEvent.emit(ev, d))
        self._timer = QTimer(self); self._timer.timeout.connect(self._tick); self._timer.start(1000)
        self.refresh()

    # ------------------------------------------------------------------ data
    @staticmethod
    def _m():
        try:
            from Backend import link
            return link.manager()
        except Exception:
            return None

    def _log(self, line):
        self.log_lines.insert(0, f"{time.strftime('%H:%M')}  {line}")
        del self.log_lines[12:]
        self.log_lbl.setText("\n".join(self.log_lines))

    def _on_event(self, ev, d):
        if ev == "pairing":
            if d.get("paired"):
                self.pair_card.hide()
                self.toast.emit("ok", "Phone paired", f"{d['paired'].get('name', 'Your phone')} is now linked with this PC.")
                self._log(f"Paired with {d['paired'].get('name')}")
            elif d.get("failed"):
                self.toast.emit("warn", "Wrong PIN", f"The phone typed a wrong PIN. {d.get('left', '')} tries left.")
            elif d.get("closed"):
                self.pair_card.hide()
                if d.get("expired"):
                    self.toast.emit("info", "Pairing closed", "The PIN expired. Press Pair a phone to get a new one.")
            self.refresh()
        elif ev in ("status", "presence"):
            self.refresh()
        elif ev == "clip":
            self._log(f"Clipboard from {d.get('peer', {}).get('name', 'phone')}: {d.get('text', '')[:60]}")
        elif ev == "file":
            if d.get("state") == "saved":
                self._log(f"Received {d.get('name')}")
            elif d.get("state") == "failed":
                self._log(f"Receiving {d.get('name')} failed")
        elif ev == "contact":
            c = d.get("contact", {})
            self._log(f"Contact: {c.get('name', '')} {', '.join((c.get('phones') or [])[:2])}")
        elif ev == "brain":
            self._log(f"Brain: {d.get('changed', 0)} notes synced")

    def _tick(self):
        m = self._m()
        if m is not None and m.window is not None and m.window.open:
            self.pin_hint.setText(f"On your phone open JARVIS › Settings › PC link › Pair and choose “{m.store.identity['name']}”, then type this PIN.\n"
                                  f"Valid for {m.window.seconds_left() // 60}:{m.window.seconds_left() % 60:02d} · same Wi-Fi needed for pairing")

    def refresh(self):
        m = self._m()
        while self.devices.count():
            it = self.devices.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        if m is None:
            self.sub.setText("JARVIS Link is off. Switch it on in Settings › Phone link and restart Jarvis.")
            self.pair_btn.setEnabled(False)
            self.cmd_card.hide()
            return
        s = m.status()
        ips = ", ".join(s["ips"]) or "no network"
        if s["error"]:
            self.sub.setText(f"Not listening: {s['error']}")
        else:
            relay = " · relay set" if s["relay"] else ""
            self.sub.setText(f"{s['me']['name']} · listening on {ips} : {s['port']}{relay} · {len(s['peers'])} paired")
        if not s["peers"]:
            empty = Card()
            lbl = QLabel("No phone paired yet.\n\n1. Install JARVIS on your Android phone and connect it to the same Wi-Fi as this PC.\n"
                         "2. Press “Pair a phone” here - a PIN appears.\n3. On the phone: Settings › PC link › Pair, pick this PC, type the PIN.\n\n"
                         "Windows may ask whether Jarvis may use private networks - allow it, or the phone can't find the PC.")
            lbl.setWordWrap(True); lbl.setProperty("role", "muted"); empty.body.addWidget(lbl)
            self.devices.addWidget(empty)
        for p in s["peers"]:
            self.devices.addWidget(self._device_card(m, p))
        self.cmd_card.setVisible(any(p["online"] and p["kind"] == "android" for p in s["peers"]))

    def _device_card(self, m, p):
        card = Card(p["name"], "smartphone" if p["kind"] == "android" else "monitor")
        top = QHBoxLayout()
        if p["online"]:
            pill = Pill("Connected · " + ("same Wi-Fi" if p["route"] == "lan" else "via relay"), "ok")
        else:
            pill = Pill("Not connected", "muted")
        top.addWidget(pill)
        pr = p.get("presence") or {}
        bits = []
        if "battery" in pr:
            bits.append(f"battery {pr['battery']}%" + (" (charging)" if pr.get("charging") else ""))
        if pr.get("net"):
            bits.append(str(pr["net"]))
        if pr.get("playing"):
            bits.append(f"playing {pr['playing']}")
        if pr.get("locked"):
            bits.append("locked")
        if p["online"] and p.get("since"):
            bits.append(f"connected {_ago(p['since']).replace(' ago', '')}")
        if Config.flag("BleNearby", False):
            try:
                from Backend.link import nearby
                bits.append("Bluetooth: " + nearby.status())
            except Exception:
                pass
        info = QLabel("  ·  ".join(bits) or ("Open JARVIS on the phone to connect." if not p["online"] else ""))
        info.setProperty("role", "muted"); info.setWordWrap(True)
        top.addWidget(info, 1)
        card.body.addLayout(top)

        actions = QHBoxLayout(); actions.setSpacing(8)

        def btn(key, label, icon, tip, fn, enabled=True):
            # v5.9.5: a button changes to what makes sense next - Ring → Stop ringing, Locate → Locate again, Send file → Sending… → Send another…
            st = self._act_state(key)
            if st:
                label, icon, fn, busy = st.get("label", label), st.get("icon", icon), st.get("fn", fn), st.get("busy", False)
                enabled = enabled and not busy
            b = QPushButton("  " + label); b.setIcon(icons.icon(icon, theme.C.get("accent" if st and not st.get("busy") else "text", "#888"), 15))
            b.setProperty("kind", "ghost")
            b.setCursor(Qt.PointingHandCursor); b.setToolTip(tip); b.clicked.connect(fn); b.setEnabled(enabled)
            actions.addWidget(b)
        on = p["online"] and p["kind"] == "android"
        btn("ring", "Ring", "bell", "Ring my phone\nPlays a loud sound on the phone so you can find it.", self._ring, on)
        btn("clip", "Send clipboard", "clipboard", "Send clipboard\nPut what is on the PC's clipboard on the phone.", self._send_clip, on)
        btn("file", "Send file…", "upload", "Send a file\nSaved in Downloads/JARVIS on the phone.", self._send_file, on)
        btn("contact", "Find contact", "user", "Find a contact\nLook a contact up in the phone's address book.", self._find_contact, on)
        btn("locate", "Locate", "map-pin", "Where is my phone?\nAsks the phone for its GPS position and shows it on the map below.", self._locate, on)
        listening = bool(m.ear.sink)
        btn("ear", "Stop listening" if listening else "Listen", "square" if listening else "radio", "Walls with Ear\nHear the phone's microphone live on this PC. The phone shows that its "
            "microphone is on and must allow it (Settings › PC link on the phone).", self._ear_toggle, on)
        actions.addStretch()
        card.body.addLayout(actions)

        ctl = QHBoxLayout()
        sw = Switch(bool(p.get("allow_control", True)))
        sw.setToolTip("Let this device control the PC\nOff = requests from it are refused.")
        sw.toggled.connect(lambda v, pid=p["id"]: (m.store.update_peer(pid, allow_control=bool(v)), self.toast.emit("info", "Saved", "Remote control " + ("allowed." if v else "blocked."))))
        lab = QLabel(f"Let {p['name']} control this PC"); lab.setProperty("role", "muted")
        ctl.addWidget(sw); ctl.addWidget(lab); ctl.addStretch()
        un = QPushButton("Unpair"); un.setProperty("kind", "ghost"); un.setCursor(Qt.PointingHandCursor)
        un.clicked.connect(lambda _=False, pid=p["id"], name=p["name"]: self._unpair(pid, name))
        ctl.addWidget(un)
        card.body.addLayout(ctl)
        return card

    # ------------------------------------------------------------------ button states
    def _act_state(self, key):
        st = getattr(self, "_acts", {}).get(key)
        if st and st.get("until") and time.time() > st["until"]:
            self._acts.pop(key, None)
            return None
        return st

    def _set_act(self, key, seconds=None, **st):
        """Show [key]'s button differently (label / icon / fn / busy) for [seconds] (None = until changed again), then rebuild the card."""
        if not hasattr(self, "_acts"):
            self._acts = {}
        if not st:
            self._acts.pop(key, None)
        else:
            st["until"] = time.time() + seconds if seconds else None
            self._acts[key] = st
            if seconds:
                QTimer.singleShot(int(seconds * 1000) + 50, self.refresh)
        self.refresh()

    def _ring(self):
        m = self._m()
        self._set_act("ring", 30, label="Stop ringing", icon="square", fn=self._stop_ring)
        self._bg("Ring", lambda: m.tool_on_phone("ring"))

    def _stop_ring(self):
        m = self._m()
        self._set_act("ring")
        self._bg("Ring", lambda: m.tool_on_phone("stop_ring"))

    # ------------------------------------------------------------------ actions
    def _bg(self, title, fn, ok_msg=None, after=None):
        def work():
            try:
                r = fn()
                if isinstance(r, dict):
                    self._done.emit("ok" if r.get("ok") else "warn", title, r.get("text", ""))
                elif ok_msg:
                    self._done.emit("ok", title, ok_msg)
            except Exception as e:
                r = None
                self._done.emit("error", title, str(e)[:120])
            if after is not None:
                self._after.emit(after, r if isinstance(r, dict) else {"ok": bool(r)})
        threading.Thread(target=work, daemon=True).start()

    def _locate(self):
        self._set_act("locate", 60, label="Locating…", icon="map-pin", busy=True)

        def work():
            from Backend.link import location as L
            pos = L.phone()
            if pos.get("lat") is None:
                return {"ok": False, "text": pos.get("error") or "The phone didn't answer."}
            self._phone_pos = pos
            return {"ok": True, "text": L.describe(pos, "Your phone")}
        self._bg("Locate phone", work, after="locate")

    def _refresh_map(self):
        if not self.isVisible() or getattr(self, "_map_busy", False):
            return
        self._map_busy = True
        code = self.loc_code.text().strip() or Config.get("LocationGroup", "")

        def work():
            from Backend.link import location as L
            marks, people, pc = [], [], {}
            try:
                if self._pc_pos is None or time.time() - self._pc_pos_at > 600:
                    self._pc_pos, self._pc_pos_at = L.here(ask=False), time.time()
                pc = self._pc_pos or {}
                acc_col = theme.C.get("accent", "#22D3EE")
                if pc.get("lat") is not None:
                    marks.append({"name": "This PC", "lat": pc["lat"], "lon": pc["lon"], "acc": pc.get("acc", 0), "color": acc_col, "icon": "monitor",
                                  "row": "pc", "at": self._pc_pos_at, "src": pc.get("src")})
                ph = getattr(self, "_phone_pos", None) or (L._phone_cached(900) if hasattr(L, "_phone_cached") else None)
                if ph and ph.get("lat") is not None:
                    marks.append({"name": "Your phone", "lat": ph["lat"], "lon": ph["lon"], "acc": ph.get("acc", 0), "color": acc_col, "icon": "smartphone",
                                  "row": "phone", "at": (ph.get("at") or 0) / 1000 or time.time()})
                if code:
                    colors = ["#F59E0B", "#A78BFA", "#34D399", "#F472B6", "#60A5FA"]
                    for i, mm in enumerate(L.Group(code).members()):
                        if mm.get("me") or mm.get("mine"):        # this PC, or its own paired phone (it has a row already)
                            continue
                        d = ""
                        if pc.get("lat") is not None:
                            from Frontend.GUI.livemap import distance_m
                            km = distance_m(pc["lat"], pc["lon"], mm["lat"], mm["lon"]) / 1000
                            d = f" · {km:.1f} km away" if km >= 1 else f" · {km * 1000:.0f} m away"
                        marks.append({"name": mm["name"], "lat": mm["lat"], "lon": mm["lon"], "acc": mm.get("acc", 0), "color": colors[i % len(colors)],
                                      "icon": "user", "row": "member", "at": (mm.get("at") or 0) / 1000, "dist": d})
            except Exception as e:
                msg = str(e)
                if any(k in msg for k in ("HTTPConnectionPool", "Max retries", "Connection refused", "timed out", "NewConnectionError", "ConnectTimeout")):
                    people.append("Group sharing needs your JARVIS Server, and it isn't reachable right now. Your phone and this PC still see each other directly over the link.")
                else:
                    people.append("Couldn't load the group: " + msg[:100])
            src = pc.get("src")
            if src == "ip":
                people.append("The PC's spot is a rough guess from the internet address. Turn on Windows location for an exact one.")
            self._mapData.emit(marks, "\n".join(people))
        threading.Thread(target=work, daemon=True).start()

    def _on_map_data(self, marks, text):
        self._map_busy = False
        self.live_map.set_markers(marks)
        self.loc_people.setText(text or "")
        self._fill_loc_rows(marks)

    def _loc_row(self, icon, title, sub, action=None, action_fn=None, danger=False, tip=""):
        row = QFrame(); row.setObjectName("LocRow"); row.setToolTip(tip)
        row.setStyleSheet("#LocRow{background:transparent;border-top:1px solid rgba(255,255,255,18)}")
        h = QHBoxLayout(row); h.setContentsMargins(16, 10, 12, 10); h.setSpacing(14)
        badge = QLabel(); badge.setFixedSize(42, 42); badge.setAlignment(Qt.AlignCenter)
        badge.setStyleSheet("background:white;border-radius:21px")
        badge.setPixmap(icons.pixmap(icon, theme.C.get("accent", "#22D3EE"), 20))
        h.addWidget(badge)
        col = QVBoxLayout(); col.setSpacing(1)
        t = QLabel(title); t.setFont(theme.font(11, True)); t.setStyleSheet("color:#F2F5F8")
        d = QLabel(sub); d.setStyleSheet("color:#9AA4AF"); d.setFont(theme.font(9.5))
        col.addWidget(t); col.addWidget(d)
        h.addLayout(col, 1)
        if action:
            b = QPushButton(action); b.setCursor(Qt.PointingHandCursor); b.setFlat(True)
            b.setStyleSheet("QPushButton{background:transparent;border:none;font-weight:600;padding:6px 8px;color:%s}QPushButton:hover{text-decoration:underline}"
                            % ("#F05A5A" if danger else theme.C.get("accent", "#22D3EE")))
            b.clicked.connect(action_fn); h.addWidget(b)
        self.loc_rows.addWidget(row)

    def _fill_loc_rows(self, marks):
        while self.loc_rows.count():
            w = self.loc_rows.takeAt(0).widget()
            if w is not None:
                w.hide(); w.setParent(None); w.deleteLater()
        until = float(Config.get("LocationSharingUntil", "0") or 0)
        sharing = until > time.time()

        def upd(ts):
            return f"Updated {_ago(ts)}" if ts else "Not seen yet"
        pc = next((m for m in marks if m.get("row") == "pc"), None)
        left = int((until - time.time()) // 60) + 1 if sharing else 0
        pc_sub = (upd(pc.get("at")) if pc else "Finding this PC…") + (f" · sharing, {left} min left" if sharing else " · not shared")
        if pc and pc.get("src") == "ip":
            pc_sub = "Rough spot (internet address)" + (f" · sharing, {left} min left" if sharing else "")
        self._loc_row("monitor", "PC's live location", pc_sub, "Stop sharing" if sharing else "Share", self._loc_stop if sharing else self._share_menu, danger=sharing)
        ph = next((m for m in marks if m.get("row") == "phone"), None)
        self._loc_row("smartphone", "Phone's live location", upd(ph.get("at")) if ph else "Press Locate to find your phone", "Locate again" if ph else "Locate", self._locate)
        for m in (m for m in marks if m.get("row") == "member"):
            def go(_=False, lat=m["lat"], lon=m["lon"]):
                import webbrowser
                webbrowser.open(f"https://www.google.com/maps/dir/?api=1&destination={lat},{lon}")
            self._loc_row("user", f"{m['name']}'s live location", upd(m.get("at")) + m.get("dist", ""), "Directions", go)
        code = Config.get("LocationGroup", "")
        self._loc_row("user", "Group", code or "No group yet - Share starts one", "Code…", self._group_menu,
                      tip="Give the group code to the people who should see you. They enter it in JARVIS (Live location).")

    def _share_menu(self):
        from PyQt5.QtWidgets import QMenu
        from PyQt5.QtGui import QCursor
        menu = QMenu(self)
        for label, mins in (("Share for 15 minutes", 15), ("Share for 1 hour", 60), ("Share for 8 hours", 480)):
            menu.addAction(label, lambda m=mins: self._loc_share(m))
        menu.exec_(QCursor.pos())

    def _group_menu(self):
        from PyQt5.QtWidgets import QApplication, QInputDialog, QMenu
        from PyQt5.QtGui import QCursor
        code = Config.get("LocationGroup", "")
        menu = QMenu(self)
        if code:
            menu.addAction(f"Copy code {code}", lambda: (QApplication.clipboard().setText(code), self.toast.emit("ok", "Copied", code)))

        def join():
            v, ok = QInputDialog.getText(self, "Join a group", "Group code:", text=code)
            if ok and v.strip():
                from Backend.link import location as L
                Config.save({"LocationGroup": L.Group(v.strip()).pretty_code if hasattr(L, "Group") else v.strip()})
                self.loc_code.setText(Config.get("LocationGroup", ""))
                self._refresh_map()
        menu.addAction("Join with a code…", join)
        menu.exec_(QCursor.pos())

    def _on_after(self, key, r):
        ok = bool(r.get("ok"))
        if key == "locate":
            self._set_act("locate", 120, label="Locate again", icon="refresh-cw")
            if ok:
                self._refresh_map()
        elif key == "file":
            self._set_act("file", 60, label="Sent ✓ · Send another…" if ok else "Try again…", icon="check" if ok else "upload")
        elif key == "contact":
            self._set_act("contact", 60, label="Find another", icon="search")

    def _ear_toggle(self):
        m = self._m()
        if m is None:
            return
        self._set_act("ear", 2, label="Stopping…" if m.ear.sink else "Starting…", icon="radio", busy=True)
        self._bg("Walls with Ear", m.ear.stop_listening if m.ear.sink else m.ear.listen)
        QTimer.singleShot(1500, self.refresh)

    def _loc_share(self, minutes=60):
        code = self.loc_code.text().strip() or Config.get("LocationGroup", "")

        def work():
            from Backend.ai import Tools
            o = Tools.execute("location", {"action": "start_sharing", "minutes": minutes, "code": code}, self.engine)
            return {"ok": o.ok, "text": o.result.text if o.result else o.text}
        self._bg("Live location", work)
        QTimer.singleShot(4000, lambda: (self.loc_code.setText(Config.get("LocationGroup", "")), self._refresh_map()))

    def _loc_stop(self):
        def work():
            from Backend.ai import Tools
            o = Tools.execute("location", {"action": "stop_sharing"}, self.engine)
            return {"ok": o.ok, "text": o.text}
        self._bg("Live location", work)
        QTimer.singleShot(1500, self._refresh_map)

    def _loc_members(self):
        code = self.loc_code.text().strip() or Config.get("LocationGroup", "")
        if not code:
            self.toast.emit("info", "Live location", "Enter a group code first, or press Share to start a group.")
            return

        def work():
            from Backend.link import location as L
            try:
                ms = L.Group(code).members()
            except Exception as e:
                return {"ok": False, "text": str(e)}
            if not ms:
                return {"ok": True, "text": "Nobody in this group is sharing right now."}
            import webbrowser
            for mm in ms[:5]:
                if not mm["me"]:
                    webbrowser.open(L.maps_link(mm["lat"], mm["lon"], mm["name"]))
            return {"ok": True, "text": "; ".join(f"{mm['name']}{' (you)' if mm['me'] else ''} - updated {_ago((mm.get('at') or 0) / 1000)}" for mm in ms)}
        self._bg("Live location", work)

    def _check_firewall(self):
        def work():
            from Backend.link import firewall
            st = firewall.status()
            self._fwStatus.emit(st is False)
        threading.Thread(target=work, daemon=True).start()

    def _allow_firewall(self):
        from Backend.link import firewall
        m = self._m()
        if firewall.allow(m.port if m else 47800):
            self.toast.emit("info", "Windows Firewall", "Say Yes to the Windows prompt. Then press Test on the phone (Settings › PC link).")
            QTimer.singleShot(6000, self._check_firewall)
        else:
            self.toast.emit("warn", "Windows Firewall", "Couldn't open the prompt. Run JARVIS once as administrator, or allow it in Windows Security › Firewall.")

    def _find_phones(self):
        m = self._m()
        if m is None:
            return
        from Frontend.GUI.find_phone import FindPhoneDialog
        dlg = FindPhoneDialog(self, m, on_pin=self._show_pin)
        dlg.exec_()

    def _show_pin(self, pin):
        self.pin.setText(f"{pin[:3]} {pin[3:]}")
        self.pair_card.show()
        self._tick()
        self._log("Pairing request sent to a phone")

    def _pair(self):
        m = self._m()
        if m is None:
            return
        pin = m.open_pairing()
        self.pin.setText(f"{pin[:3]} {pin[3:]}")
        self.pair_card.show()
        self._tick()
        self._log("Pairing window opened")

    def _cancel_pair(self):
        m = self._m()
        if m is not None:
            m.close_pairing()
        self.pair_card.hide()

    def _unpair(self, pid, name):
        if QMessageBox.question(self, "Unpair", f"Unpair {name}? It will need a new PIN to connect again.") == QMessageBox.Yes:
            m = self._m()
            if m is not None:
                m.unpair(pid)
            self._log(f"Unpaired {name}")

    def _send_clip(self):
        from PyQt5.QtWidgets import QApplication
        text = QApplication.clipboard().text()
        m = self._m()
        if not text:
            self.toast.emit("info", "Clipboard is empty", "Copy some text first.")
        elif m is not None and m.send_clipboard(text):
            self.toast.emit("ok", "Sent", "It's on your phone's clipboard.")
            self._log(f"Clipboard sent: {text[:60]}")
            self._set_act("clip", 20, label="Sent ✓ · Send again", icon="check")

    def _send_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Send a file to the phone")
        if path:
            m = self._m()
            self._log(f"Sending {path.split('/')[-1].split(chr(92))[-1]}…")
            self._set_act("file", 600, label="Sending…", icon="upload", busy=True)
            self._bg("Send file", lambda: m.send_file(path), after="file")

    def _find_contact(self):
        from PyQt5.QtWidgets import QInputDialog
        q, ok = QInputDialog.getText(self, "Find a contact", "Name:")
        if ok and q.strip():
            m = self._m()

            def work():
                res = m.find_contact(q.strip())
                if not res:
                    return {"ok": False, "text": f"No contact matching “{q.strip()}” on the phone."}
                lines = [f"{c.get('name')}: {', '.join(c.get('phones') or [])}" for c in res]
                return {"ok": True, "text": " | ".join(lines)}
            self._set_act("contact", 30, label="Searching…", icon="user", busy=True)
            self._bg("Contacts", work, after="contact")

    def _run_cmd(self):
        text = self.cmd.text().strip()
        m = self._m()
        if not text or m is None:
            return
        self.cmd.clear()
        self._log(f"→ phone: {text}")
        self._bg("Phone", lambda: m.run_on_phone(text, origin="text"))
