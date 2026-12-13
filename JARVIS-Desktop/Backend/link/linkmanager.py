# -*- coding: utf-8 -*-
"""JARVIS Link on the PC: the LAN server, the relay fallback and everything that travels between PC and phone (docs/LINK_PROTOCOL.md).

    m = LinkManager(store, host, settings)      # host = Backend.link.host.DesktopHost (engine, clipboard, files ...)
    m.start()
    m.open_pairing()            -> "482913"   (shown on the Devices page; the phone types it)
    m.run_on_phone("call Mom")  -> {"ok": True, "text": "Calling Mom."}
    m.send_clipboard("hello") / m.send_file(path) / m.find_contact("rahul")

Everything network-related runs on one asyncio loop in a background thread; the public methods are thread-safe and never block the UI for
long (they time out). The phone usually connects to us directly on the LAN (ws://<pc>:47800/link); when it can't, both sides meet in a
room on the relay. A direct connection always wins: when the phone shows up on the LAN, the relay session is closed.
"""
import asyncio
import base64
import hashlib
import json
import os
import tempfile
import threading
import time
import uuid
from pathlib import Path

from Backend.link import crypto as C
from Backend.link.discovery import Discovery, lan_ips
from Backend.link.session import LinkSession, PairingWindow

PORT = 47800
CHUNK = 192 * 1024
MAX_FILE = 512 * 1024 * 1024
MAX_FRAME = 1024 * 1024
RESULT_KEYS = {"cmd_result": "cmd", "tool_result": "tool", "contact_result": "contact", "file_accept": "accept", "file_reject": "accept",
               "file_saved": "saved"}


class Conn:
    def __init__(self, ws, session, route):
        self.ws, self.session, self.route = ws, session, route
        self.peer = None
        self.presence = {}
        self.last_rx = time.time()
        self.since = time.time()
        self.send_lock = asyncio.Lock()


def anywhere_addresses() -> list:
    """v5.9.7 "Anywhere": this PC's addresses on a private mesh network that also works away from home - Tailscale (100.64.0.0/10) - plus
    any the user listed in Settings key LinkExtraAddresses. Sent to the paired phone inside the end-to-end encrypted link only."""
    import ipaddress
    import socket
    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ipaddress.ip_address(ip) in ipaddress.ip_network("100.64.0.0/10") and ip not in out:
                out.append(ip)
    except Exception:
        pass
    try:
        import psutil                                       # finds addresses getaddrinfo can miss (VPN adapters)
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and ipaddress.ip_address(a.address) in ipaddress.ip_network("100.64.0.0/10") and a.address not in out:
                    out.append(a.address)
    except Exception:
        pass
    try:
        from Backend.core import Config
        for x in (Config.get("LinkExtraAddresses", "") or "").replace(";", ",").split(","):
            if x.strip() and x.strip() not in out:
                out.append(x.strip().split(":")[0])
    except Exception:
        pass
    return out[:4]


class LinkManager:
    def __init__(self, store, host, settings=None, log=None, port: int = PORT):
        self.store, self.host = store, host
        self.settings = settings or (lambda key, default="": default)
        self.log = log
        self.port = port
        self.loop = None
        self._thread = None
        self._server = None
        self._running = False
        self.window = None                      # PairingWindow while "Pair a device" is open
        self.conns = {}                         # peer id -> Conn (the open, authenticated one)
        self._pending = {}                      # request id -> Future
        self._incoming = {}                     # fid -> dict(file state)
        self._relay_tasks = {}                  # peer id -> Task
        self._brain_timer = None
        self.listeners = []                     # callbacks(event, data)
        self.discovery = Discovery(lambda: self.store.identity, port, lambda: self.window is not None and self.window.open, log)
        self.server_error = ""
        from Backend.link.ear import Ear
        self.ear = Ear(self, self.settings, ui=self._emit, hub=lambda: getattr(getattr(self.host, "engine", None), "hub", None), log=log)
        try:
            from Backend.core import Bandoor
            Bandoor.listeners.append(lambda st: self.push_bandoor(st) if self.loop is not None else None)
        except Exception:
            pass

    # ================================================================== lifecycle
    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._running = True
        ready = threading.Event()

        def run():
            self.loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.loop)
            self.loop.create_task(self._main())
            ready.set()
            try:
                self.loop.run_forever()
            finally:
                try:
                    pending = [t for t in asyncio.all_tasks(self.loop) if not t.done()]
                    for t in pending:
                        t.cancel()
                    if pending:
                        self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    self.loop.close()
                except Exception:
                    pass

        self._thread = threading.Thread(target=run, daemon=True, name="jarvis-link")
        self._thread.start()
        ready.wait(5)

    def stop(self):
        self._running = False
        self.discovery.stop()
        if self.loop and self.loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self._shutdown(), self.loop)
            try:
                fut.result(3)
            except Exception:
                pass
            self.loop.call_soon_threadsafe(self.loop.stop)

    async def _shutdown(self):
        for c in list(self.conns.values()):
            try:
                await self._send(c, {"t": "bye", "why": "shutdown"})
                await c.ws.close()
            except Exception:
                pass
        for t in self._relay_tasks.values():
            t.cancel()
        if self._server is not None:
            self._server.close()

    async def _main(self):
        await self._start_server()
        self.discovery.start()
        self.loop.create_task(self._keepalive())
        self.refresh_relays()

    async def _start_server(self):
        try:
            from websockets.asyncio.server import serve
        except ImportError:
            self.server_error = "The 'websockets' package is missing (pip install websockets)."
            self._warn(self.server_error)
            return
        try:
            self._server = await serve(self._on_lan_client, "0.0.0.0", self.port, max_size=MAX_FRAME, ping_interval=20, ping_timeout=30)
            self.server_error = ""
            self._info("JARVIS Link listening on port %d (%s)", self.port, ", ".join(lan_ips()) or "no LAN address")
        except OSError as e:
            self.server_error = f"Port {self.port} is busy or blocked ({e.strerror or e})."
            self._warn("JARVIS Link server could not start: %s", self.server_error)
        self._emit("status", self.status())

    # ================================================================== helpers
    def _info(self, *a):
        if self.log:
            self.log.info(*a)

    def _warn(self, *a):
        if self.log:
            self.log.warning(*a)

    _xfer_tick = {}

    def _xfer(self, fid, name, size, done, out, state="running", text=""):
        """v5.9.1: progress of a file in either direction -> listeners get ("transfer", {...}); at most ~8 updates a second per file."""
        now = time.time()
        if state == "running" and done < size and now - self._xfer_tick.get(fid, 0) < 0.12:
            return
        self._xfer_tick[fid] = now
        if state != "running":
            self._xfer_tick.pop(fid, None)
        self._emit("transfer", {"id": fid, "name": name, "size": size, "done": done, "out": out, "state": state, "text": text})

    def _emit(self, event, data=None):
        for cb in list(self.listeners):
            try:
                cb(event, data or {})
            except Exception:
                if self.log:
                    self.log.debug("link listener failed", exc_info=True)

    def _call(self, coro, timeout=30):
        """Run a coroutine on the link loop from any other thread and wait for it."""
        if not self.loop or not self.loop.is_running():
            raise RuntimeError("JARVIS Link isn't running.")
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def _fire(self, coro):
        if self.loop and self.loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, self.loop)

    async def _send_raw(self, ws, obj):
        await ws.send(json.dumps(obj, separators=(",", ":")))

    async def _send(self, conn, obj):
        async with conn.send_lock:                    # counters must go out in order
            await conn.ws.send(json.dumps(conn.session.seal(obj), separators=(",", ":")))

    # ================================================================== status for the UI
    def status(self) -> dict:
        peers = []
        for p in self.store.peers():
            c = self.conns.get(p["id"])
            peers.append({**p, "online": c is not None, "route": c.route if c else "", "presence": dict(c.presence) if c else {},
                          "since": c.since if c else 0})
        return {"running": self._server is not None, "error": self.server_error, "port": self.port, "ips": lan_ips(),
                "me": self.store.identity, "peers": peers,
                "pairing": ({"pin": self.window.pin, "left": self.window.seconds_left()} if self.window and self.window.open else None),
                "relay": self._server_ws(), "found_relays": self.discovery.found_relays()}

    def phone(self):
        """The connected phone (the most recently connected Android device), else None."""
        phones = [c for c in self.conns.values() if c.peer and c.peer.get("kind") == "android"]
        return max(phones, key=lambda c: c.since) if phones else None

    def phone_connected(self) -> bool:
        return self.phone() is not None

    # ================================================================== pairing
    def open_pairing(self) -> str:
        self.window = PairingWindow()
        self.discovery.announce()
        self._emit("pairing", {"pin": self.window.pin, "left": self.window.seconds_left()})
        return self.window.pin

    def close_pairing(self):
        self.window = None
        self._emit("pairing", {"closed": True})

    def unpair(self, peer_id: str):
        c = self.conns.get(peer_id)
        if c is not None:
            self._fire(self._close_conn(c, "unpaired"))
        t = self._relay_tasks.pop(peer_id, None)
        if t is not None and self.loop:
            self.loop.call_soon_threadsafe(t.cancel)
        self.store.remove(peer_id)
        self._emit("status", self.status())

    async def _close_conn(self, c, why):
        try:
            await self._send(c, {"t": "bye", "why": why})
        except Exception:
            pass
        try:
            await c.ws.close()
        except Exception:
            pass

    # ================================================================== LAN server
    async def _on_lan_client(self, ws):
        path = getattr(getattr(ws, "request", None), "path", "/link") or "/link"
        if path.split("?")[0] != "/link":
            await ws.close(1008, "not found")
            return
        addr = ""
        try:
            addr = ws.remote_address[0]
        except Exception:
            pass
        await self._run_session(ws, LinkSession("R", self.store, pairing=lambda: self.window, on_event=None), "lan", addr)

    async def _run_session(self, ws, session, route, addr="", expect_peer=None, first_out=None):
        conn = Conn(ws, session, route)
        events = []
        session._on_event = lambda *ev: events.append(ev)
        try:
            for out in first_out or []:
                await self._send_raw(ws, out)
            async for raw in ws:
                conn.last_rx = time.time()
                if isinstance(raw, bytes) or len(raw) > MAX_FRAME:
                    continue
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                if "r" in msg and "t" not in msg:            # relay control frames are handled by the relay loop
                    return msg
                outs = session.receive(msg)
                for out in outs:
                    await self._send_raw(ws, out)
                while events:
                    ev = events.pop(0)
                    await self._on_session_event(conn, ev, addr, expect_peer)
                if session.state == "closed":
                    break
        except Exception as e:
            if self.log:
                self.log.debug("link session ended: %s", e.__class__.__name__)
        finally:
            await self._unregister(conn)
        return None

    async def _on_session_event(self, conn, ev, addr, expect_peer):
        kind = ev[0]
        if kind == "paired":
            peer = ev[1]
            self._info("Paired with %s (%s)", peer.get("name"), peer.get("kind"))
            if addr:
                self.store.update_peer(peer["id"], last_address=addr)
            self.window = None
            self._emit("pairing", {"paired": peer})
            self._write_device_note(peer)
            self.refresh_relays()
        elif kind == "open":
            peer = ev[1]
            if expect_peer and peer["id"] != expect_peer:
                await self._close_conn(conn, "wrong peer")
                return
            await self._register(conn, peer, addr)
        elif kind == "message":
            try:
                await self._dispatch(conn, ev[1])
            except Exception:
                if self.log:
                    self.log.exception("link message %s failed", ev[1].get("t"))
        elif kind == "error":
            code = ev[1]
            if code == "bad_pin":
                left = ev[2] if len(ev) > 2 else ""
                self._emit("pairing", {"failed": True, "left": left})
            elif code not in ("bye",):
                self._info("link session closed: %s %s", code, ev[2] if len(ev) > 2 else "")

    async def _register(self, conn, peer, addr):
        conn.peer = peer
        old = self.conns.get(peer["id"])
        if old is not None and old is not conn:
            if old.route == "lan" and conn.route == "relay":
                await self._close_conn(conn, "direct connection is active")
                return
            await self._close_conn(old, "replaced")
        self.conns[peer["id"]] = conn
        if addr and conn.route == "lan":
            self.store.update_peer(peer["id"], last_address=addr)
        self._info("%s connected (%s)", peer.get("name"), conn.route)
        self._emit("status", self.status())
        try:
            await self._send(conn, {"t": "presence", **self._presence()})
            cfg = self._cfg()
            if cfg:
                await self._send(conn, cfg)
            from Backend.core import Bandoor
            await self._send(conn, {"t": "bandoor_state", "ok": True, "text": "", **Bandoor.state()})
            await self._send_manifest(conn)
        except Exception:
            pass

    # ---- THE server URL (Backend/core/Server.py): JARVIS_SERVER_URL in .env > ServerURL > the old LinkRelayURL
    def _server_raw(self) -> str:
        from Backend.core import Server
        return Server.env("JARVIS_SERVER_URL") or (self.settings("ServerURL", "") or "").strip() or (self.settings("LinkRelayURL", "") or "").strip()

    def _server_ws(self) -> str:
        from Backend.core import Server
        return Server.ws_url(self._server_raw())

    def _relay_token(self) -> str:
        from Backend.core import Server
        return Server.env("JARVIS_RELAY_TOKEN") or self.settings("LinkRelayToken", "") or ""

    def _cfg(self):
        """The server settings the phone should use too (sent over the encrypted link, so the token never travels in the clear).
        The phone ignores a localhost address (on the phone that would mean the phone itself)."""
        from Backend.core import Server
        raw = self._server_raw()
        url = Server.ws_url(raw)
        if not url:
            return None
        return {"t": "cfg", "server": url, "api": Server.http_base(raw), "token": self._relay_token(),
                "report_token": Server.env("JARVIS_REPORT_TOKEN") or self.settings("CrashReportToken", "") or ""}

    def push_cfg(self):
        cfg = self._cfg()
        if cfg:
            for c in list(self.conns.values()):
                self._fire(self._send(c, cfg))

    async def _unregister(self, conn):
        if conn.peer and self.conns.get(conn.peer["id"]) is conn:
            del self.conns[conn.peer["id"]]
            self._info("%s disconnected", conn.peer.get("name"))
            for fid in [f for f, st in self._incoming.items() if st.get("conn") is conn]:
                self._drop_incoming(fid)
            self._emit("status", self.status())

    async def _keepalive(self):
        while self._running:
            await asyncio.sleep(20)
            now = time.time()
            for c in list(self.conns.values()):
                if now - c.last_rx > 60:
                    await self._close_conn(c, "timeout")
                    continue
                try:
                    await self._send(c, {"t": "ping", "ts": int(now * 1000)})
                except Exception:
                    pass
            if self.window is not None and not self.window.open and self.window.paired is None:
                self.window = None
                self._emit("pairing", {"closed": True, "expired": True})

    # ================================================================== relay
    def refresh_relays(self):
        """(Re)start one relay connection per paired device when a relay URL is set; stop them when it is cleared."""
        if not self.loop:
            return

        def go():
            url = self._server_ws()
            wanted = {p["id"] for p in self.store.peers()} if url else set()
            for pid, t in list(self._relay_tasks.items()):
                if pid not in wanted or t.done():
                    t.cancel()
                    self._relay_tasks.pop(pid, None)
            for pid in wanted:
                if pid not in self._relay_tasks:
                    self._relay_tasks[pid] = self.loop.create_task(self._relay_loop(pid))
        self.loop.call_soon_threadsafe(go)

    async def _relay_loop(self, peer_id):
        try:
            from websockets.asyncio.client import connect
        except ImportError:
            return
        backoff = 2
        while self._running:
            url = self._server_ws()
            key = self.store.key_for(peer_id)
            if not url or key is None:
                return
            c = self.conns.get(peer_id)
            if c is not None and c.route == "lan":
                await asyncio.sleep(5)
                continue
            try:
                async with connect(url, open_timeout=10, max_size=MAX_FRAME, ping_interval=20, ping_timeout=30) as ws:
                    me = self.store.identity
                    await self._send_raw(ws, {"r": "join", "room": C.room_id(key), "dev": C.dev_hash(me["id"]), "kind": me["kind"],
                                              "token": self._relay_token()})
                    backoff = 2
                    await self._relay_room(ws, peer_id)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if self.log:
                    self.log.debug("relay connection failed: %s", e.__class__.__name__)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)

    async def _relay_room(self, ws, peer_id):
        """Inside a relay room: wait for the peer, then run the auth + secure session. Returns when the socket closes."""
        me = self.store.identity
        initiator = me["id"] < peer_id
        while True:
            # wait for a relay control frame saying the peer is online (or a hello from it)
            msg = None
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except Exception:
                    continue
                if msg.get("r") == "error":
                    self._warn("relay refused: %s", msg.get("code"))
                    await asyncio.sleep(30 if msg.get("code") in ("token", "room_full") else 5)
                    return
                if msg.get("r") == "peer" and msg.get("state") == "online":
                    break
                if msg.get("t") == "hello" and not initiator:
                    break
            else:
                return
            c = self.conns.get(peer_id)
            if c is not None and c.route == "lan":
                await asyncio.sleep(5)
                continue
            if initiator:
                s = LinkSession("I", self.store, expect_peer=peer_id)
                first = s.start("auth")
                res = await self._run_session(ws, s, "relay", expect_peer=peer_id, first_out=first)
            else:
                s = LinkSession("R", self.store, pairing=None)
                first = s.receive(msg) if msg.get("t") == "hello" else []
                res = await self._run_session(ws, s, "relay", expect_peer=peer_id, first_out=first)
            if res is None:                     # the socket ended
                return
            # a relay control frame ended the session (peer went offline): wait again in the same room

    # ================================================================== presence
    def _presence(self) -> dict:
        try:
            out = dict(self.host.presence())
        except Exception:
            out = {}
        out["addrs"] = [f"{a}:{self.port}" for a in anywhere_addresses()]      # v5.9.7: how to reach this PC away from home
        return out

    def push_presence(self):
        for c in list(self.conns.values()):
            self._fire(self._send(c, {"t": "presence", **self._presence()}))

    # ================================================================== incoming messages
    async def _dispatch(self, conn, m):
        t = m.get("t")
        peer = conn.peer or {}
        if t == "ping":
            await self._send(conn, {"t": "pong", "ts": m.get("ts", 0)})
        elif t == "pong":
            pass
        elif t == "presence":
            conn.presence = {k: v for k, v in m.items() if k != "t"}
            self._emit("presence", {"peer": peer, "presence": conn.presence})
        elif t in RESULT_KEYS:
            key = f"{RESULT_KEYS[t]}:{m.get('id') or m.get('fid')}"
            fut = self._pending.pop(key, None)
            if fut is not None and not fut.done():
                fut.set_result(m)
        elif t == "cmd":
            self.loop.create_task(self._run_cmd(conn, m))
        elif t == "tool":
            self.loop.create_task(self._run_tool(conn, m))
        elif t == "clip":
            text = str(m.get("text", ""))[:100_000]
            if text:
                await self.loop.run_in_executor(None, self.host.set_clipboard, text, peer)
                self._emit("clip", {"peer": peer, "text": text})
        elif t == "contact":
            await self.loop.run_in_executor(None, self.host.on_contact, m, peer)
            self._emit("contact", {"peer": peer, "contact": m})
        elif t == "contact_query":
            await self._send(conn, {"t": "contact_result", "id": m.get("id"), "contacts": []})     # the PC has no address book
        elif t == "notif":
            if self.settings("LinkMirrorNotifications", "On").lower() in ("on", "true", "1", "yes"):
                await self.loop.run_in_executor(None, self.host.on_notification, m, peer)
        elif t == "file_offer":
            await self._on_file_offer(conn, m)
        elif t == "file_chunk":
            await self._on_file_chunk(conn, m)
        elif t == "file_done":
            await self._on_file_done(conn, m)
        elif t == "brain_manifest":
            await self._on_manifest(conn, m)
        elif t == "brain_notes":
            await self._on_brain_notes(conn, m)
        elif t in ("ear_start", "ear_stop", "ear_ping", "ear_state", "ear_audio"):
            await self.ear.on_message(conn, m)
        elif t == "loc":                                   # the phone shares its live position (Settings > Location on the phone)
            conn.presence["loc"] = {k: m.get(k) for k in ("lat", "lon", "acc", "at", "until")}
            self._emit("location", {"peer": peer, "loc": conn.presence["loc"]})
        elif t == "bandoor":
            await self._on_bandoor(conn, m)
        elif t == "bye":
            await self._close_conn(conn, "bye")

    async def _on_bandoor(self, conn, m):
        """Barndoor protocol from the phone: lock / unlock / status. The phone is authenticated by the link key and confirms on its side."""
        from Backend.core import Bandoor
        peer = conn.peer or {}
        name = peer.get("name") or "your phone"
        act = str(m.get("action", "status")).lower()
        allowed = (self.store.peer(peer.get("id", "")) or {}).get("allow_control", True)
        if act in ("lock", "unlock") and not allowed:
            ok, text = False, f"Control from {name} is switched off on this PC."
        elif act == "lock":
            ok, text = await self.loop.run_in_executor(None, lambda: Bandoor.lock(by=name))
        elif act == "unlock":
            ok, text = await self.loop.run_in_executor(None, lambda: Bandoor.unlock_remote(name))
        else:
            ok, text = True, "Barndoor protocol is active." if Bandoor.locked() else "The PC is not locked."
        await self._send(conn, {"t": "bandoor_state", "id": m.get("id"), "ok": ok, "text": text, **Bandoor.state()})

    def push_bandoor(self, st: dict):
        for c in list(self.conns.values()):
            self._fire(self._send(c, {"t": "bandoor_state", "ok": True, "text": "", **st}))

    async def _run_cmd(self, conn, m):
        rid = m.get("id") or uuid.uuid4().hex
        text = str(m.get("text", "")).strip()[:2000]
        peer = conn.peer or {}
        allowed = (self.store.peer(peer.get("id", "")) or {}).get("allow_control", True)
        if not allowed:
            res = {"ok": False, "text": f"Control from {peer.get('name', 'that device')} is switched off on this PC.", "kind": "blocked"}
        elif not text:
            res = {"ok": False, "text": "The request was empty.", "kind": "error"}
        else:
            try:
                res = await self.loop.run_in_executor(None, self.host.run_command, text, peer, bool(m.get("speak")))
            except Exception as e:
                res = {"ok": False, "text": f"That failed on the PC ({e.__class__.__name__}).", "kind": "error"}
        await self._send(conn, {"t": "cmd_result", "id": rid, **res})

    async def _run_tool(self, conn, m):
        rid = m.get("id") or uuid.uuid4().hex
        peer = conn.peer or {}
        allowed = (self.store.peer(peer.get("id", "")) or {}).get("allow_control", True)
        if not allowed:
            res = {"ok": False, "text": "Control from this device is switched off on the PC."}
        else:
            try:
                res = await self.loop.run_in_executor(None, self.host.run_tool, str(m.get("tool", "")), m.get("args") or {}, peer)
            except Exception as e:
                res = {"ok": False, "text": f"That failed on the PC ({e.__class__.__name__})."}
        await self._send(conn, {"t": "tool_result", "id": rid, **res})

    # ================================================================== outgoing requests (thread-safe)
    async def _request(self, conn, obj, key, timeout):
        fut = self.loop.create_future()
        self._pending[key] = fut
        try:
            await self._send(conn, obj)
            return await asyncio.wait_for(fut, timeout)
        finally:
            self._pending.pop(key, None)

    def run_on_phone(self, text: str, origin: str = "voice", timeout: float = 30) -> dict:
        """Hand a request to the phone and wait for its honest answer."""
        c = self.phone()
        if c is None:
            return {"ok": False, "text": "Your phone isn't connected right now. Open JARVIS on it, or check Settings › Devices.", "kind": "error", "offline": True}
        rid = uuid.uuid4().hex
        try:
            return self._call(self._request(c, {"t": "cmd", "id": rid, "text": text, "origin": origin, "speak": False}, f"cmd:{rid}", timeout), timeout + 2)
        except Exception:
            return {"ok": False, "text": "Your phone didn't answer in time.", "kind": "error"}

    def tool_on_phone(self, tool: str, args: dict = None, timeout: float = 20) -> dict:
        c = self.phone()
        if c is None:
            return {"ok": False, "text": "Your phone isn't connected right now.", "offline": True}
        rid = uuid.uuid4().hex
        try:
            return self._call(self._request(c, {"t": "tool", "id": rid, "tool": tool, "args": args or {}}, f"tool:{rid}", timeout), timeout + 2)
        except Exception:
            return {"ok": False, "text": "Your phone didn't answer in time."}

    def find_contact(self, query: str, timeout: float = 15) -> list:
        c = self.phone()
        if c is None:
            return []
        rid = uuid.uuid4().hex
        try:
            r = self._call(self._request(c, {"t": "contact_query", "id": rid, "q": query}, f"contact:{rid}", timeout), timeout + 2)
            return list(r.get("contacts") or [])[:5]
        except Exception:
            return []

    def send_clipboard(self, text: str) -> bool:
        c = self.phone()
        if c is None or not text:
            return False
        self._fire(self._send(c, {"t": "clip", "text": text[:100_000]}))
        return True

    def send_contact(self, contact: dict) -> bool:
        c = self.phone()
        if c is None:
            return False
        self._fire(self._send(c, {"t": "contact", **contact}))
        return True

    # ================================================================== files
    def send_file(self, path, on_progress=None) -> dict:
        """Send a file to the phone (blocking; call from a worker thread). -> {"ok", "text"}"""
        c = self.phone()
        if c is None:
            return {"ok": False, "text": "Your phone isn't connected right now."}
        p = Path(path)
        try:
            size = p.stat().st_size
        except OSError:
            return {"ok": False, "text": "I can't read that file."}
        if size > MAX_FILE:
            return {"ok": False, "text": "That file is bigger than 512 MB."}
        try:
            return self._call(self._send_file(c, p, size, on_progress), timeout=max(120, size / 200_000))
        except Exception as e:
            return {"ok": False, "text": f"Sending failed ({e.__class__.__name__})."}

    async def _send_file(self, c, p, size, on_progress):
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(1024 * 1024), b""):
                h.update(block)
        import mimetypes
        fid = uuid.uuid4().hex
        offer = {"t": "file_offer", "fid": fid, "name": p.name[:120], "size": size, "mime": mimetypes.guess_type(p.name)[0] or "application/octet-stream",
                 "sha256": h.hexdigest()}
        self._xfer(fid, p.name, size, 0, True, text="Waiting for the phone…")
        ans = await self._request(c, offer, f"accept:{fid}", 90)
        if ans.get("t") != "file_accept":
            txt = f"The phone declined the file{': ' + ans['why'] if ans.get('why') else ''}."
            self._xfer(fid, p.name, size, 0, True, "failed", txt)
            return {"ok": False, "text": txt}
        saved = self.loop.create_future()
        self._pending[f"saved:{fid}"] = saved
        sent, seq = 0, 0
        with open(p, "rb") as f:
            for block in iter(lambda: f.read(CHUNK), b""):
                await self._send(c, {"t": "file_chunk", "fid": fid, "seq": seq, "data": base64.b64encode(block).decode("ascii")})
                seq += 1
                sent += len(block)
                if on_progress:
                    try:
                        on_progress(sent, size)
                    except Exception:
                        pass
                self._xfer(fid, p.name, size, sent, True, text="Same Wi-Fi · direct" if c.route == "lan" else "Through the server · encrypted")
                await asyncio.sleep(0.02 if c.route == "relay" else 0)
        await self._send(c, {"t": "file_done", "fid": fid})
        res = await asyncio.wait_for(saved, 120)
        txt = f"Sent {p.name} to your phone." if res.get("ok") else "The phone couldn't save it."
        self._xfer(fid, p.name, size, sent, True, "done" if res.get("ok") else "failed", txt)
        return {"ok": bool(res.get("ok")), "text": txt}

    def _incoming_dir(self) -> Path:
        d = Path(self.settings("LinkIncomingDir", "") or tempfile.gettempdir()) / "jarvis-link-incoming"
        d.mkdir(parents=True, exist_ok=True)
        return d

    async def _on_file_offer(self, conn, m):
        fid, size = str(m.get("fid", ""))[:40], int(m.get("size", 0) or 0)
        name = os.path.basename(str(m.get("name", "file")))[:120] or "file"
        auto = self.settings("LinkAutoAcceptFiles", "On").lower() in ("on", "true", "1", "yes")
        if not fid or size < 0 or size > MAX_FILE or not auto:
            await self._send(conn, {"t": "file_reject", "fid": fid, "why": "too big" if size > MAX_FILE else "receiving files is off on the PC"})
            return
        tmp = self._incoming_dir() / f"{fid}.part"
        self._incoming[fid] = {"conn": conn, "name": name, "size": size, "mime": m.get("mime", ""), "sha": str(m.get("sha256", "")).lower(),
                               "tmp": tmp, "fh": open(tmp, "wb"), "seq": 0, "got": 0, "hash": hashlib.sha256()}
        self._emit("file", {"state": "receiving", "name": name, "size": size, "peer": conn.peer})
        self._xfer(fid, name, size, 0, False, text=f"From {conn.peer.get('name', 'your phone')}")
        await self._send(conn, {"t": "file_accept", "fid": fid})

    def _drop_incoming(self, fid):
        st = self._incoming.pop(fid, None)
        if st:
            try:
                st["fh"].close()
                st["tmp"].unlink()
            except Exception:
                pass

    async def _on_file_chunk(self, conn, m):
        st = self._incoming.get(str(m.get("fid", "")))
        if not st or st["conn"] is not conn:
            return
        if int(m.get("seq", -1)) != st["seq"]:
            self._drop_incoming(m.get("fid"))
            await self._send(conn, {"t": "file_saved", "fid": m.get("fid"), "ok": False, "where": "chunks out of order"})
            return
        data = base64.b64decode(str(m.get("data", "")))
        st["got"] += len(data)
        if st["got"] > st["size"]:
            self._drop_incoming(m.get("fid"))
            return
        st["fh"].write(data)
        st["hash"].update(data)
        st["seq"] += 1
        self._xfer(str(m.get("fid", "")), st["name"], st["size"], st["got"], False, text=f"From {conn.peer.get('name', 'your phone')}")

    async def _on_file_done(self, conn, m):
        fid = str(m.get("fid", ""))
        st = self._incoming.pop(fid, None)
        if not st:
            return
        st["fh"].close()
        ok = st["got"] == st["size"] and (not st["sha"] or st["hash"].hexdigest() == st["sha"])
        where = ""
        if ok:
            try:
                where = await self.loop.run_in_executor(None, self.host.save_file, st["name"], st["tmp"], st["mime"], conn.peer)
            except Exception:
                ok = False
        if not ok:
            try:
                st["tmp"].unlink()
            except OSError:
                pass
        self._emit("file", {"state": "saved" if ok else "failed", "name": st["name"], "where": str(where), "peer": conn.peer})
        self._xfer(fid, st["name"], st["size"], st["got"], False, "done" if ok else "failed", f"Saved in {where}" if ok else "Couldn't save it")
        await self._send(conn, {"t": "file_saved", "fid": fid, "ok": ok, "where": "PC" if ok else "checksum mismatch"})

    # ================================================================== brain sync (docs/BRAIN.md §5)
    def _vault(self):
        try:
            return self.host.vault()
        except Exception:
            return None

    async def _send_manifest(self, conn):
        v = self._vault()
        if v is not None:
            await self._send(conn, {"t": "brain_manifest", "notes": await self.loop.run_in_executor(None, v.manifest)})

    async def _on_manifest(self, conn, m):
        v = self._vault()
        if v is None or not isinstance(m.get("notes"), dict):
            return
        ids = await self.loop.run_in_executor(None, v.wanted_by, m["notes"])
        batch, size = [], 0
        for nid in ids:
            item = v.export(nid)
            n = len(item.get("content", "")) + 200
            if batch and size + n > 600_000:
                await self._send(conn, {"t": "brain_notes", "notes": batch})
                batch, size = [], 0
            batch.append(item)
            size += n
        if batch:
            await self._send(conn, {"t": "brain_notes", "notes": batch})

    async def _on_brain_notes(self, conn, m):
        v = self._vault()
        if v is None:
            return
        changed = 0
        for item in (m.get("notes") or [])[:500]:
            if isinstance(item, dict):
                r = await self.loop.run_in_executor(None, v.apply_remote, item)
                changed += r in ("stored", "deleted", "merged")
        if changed:
            self._emit("brain", {"changed": changed, "peer": conn.peer})

    def brain_changed(self):
        """A note changed here: offer it to the connected devices (debounced 2 s)."""
        if not self.loop:
            return

        def schedule():
            if self._brain_timer is not None:
                self._brain_timer.cancel()
            self._brain_timer = self.loop.call_later(2.0, lambda: [self.loop.create_task(self._send_manifest(c)) for c in list(self.conns.values())])
        self.loop.call_soon_threadsafe(schedule)

    def _write_device_note(self, peer):
        v = self._vault()
        if v is None:
            return
        try:
            v.add_fact(peer.get("name", "Phone"), f"Paired JARVIS {peer.get('kind', 'device')} (link id {peer['id'][:8]})", "device", tags=["device"])
        except Exception:
            pass
