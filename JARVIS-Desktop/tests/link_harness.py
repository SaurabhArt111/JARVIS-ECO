# -*- coding: utf-8 -*-
"""Test helpers for JARVIS Link: an in-memory pairing store, a fake PC host and a scripted "phone" client (Python), used by test_link.py."""
import asyncio
import json
import secrets
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Backend.link import crypto as C               # noqa: E402
from Backend.link.session import LinkSession       # noqa: E402


class MemStore:
    def __init__(self, kind, name, dev_id=None):
        self.identity = {"id": dev_id or secrets.token_hex(16), "name": name, "kind": kind}
        self.keys, self.meta = {}, {}

    def key_for(self, pid):
        return self.keys.get(pid)

    def save_pairing(self, peer, key):
        self.keys[peer["id"]] = key
        self.meta[peer["id"]] = dict(peer, allow_control=True)

    def peers(self):
        return [{"id": k, **{x: v for x, v in self.meta[k].items() if x != "id"}, "last_address": ""} for k in self.keys]

    def peer(self, pid):
        return next((p for p in self.peers() if p["id"] == pid), None)

    def update_peer(self, pid, **f):
        if pid in self.meta:
            self.meta[pid].update(f)

    def remove(self, pid):
        self.keys.pop(pid, None)
        return self.meta.pop(pid, None) is not None


class FakeHost:
    def __init__(self, vault=None):
        self.commands, self.clips, self.files, self.contacts, self.notifs = [], [], [], [], []
        self._vault = vault

    def run_command(self, text, peer, speak=False):
        self.commands.append(text)
        return {"ok": True, "text": f"PC did: {text}", "kind": "action"}

    def run_tool(self, tool, args, peer):
        return {"ok": True, "text": f"tool {tool} {json.dumps(args, sort_keys=True)}"}

    def set_clipboard(self, text, peer):
        self.clips.append(text)

    def on_contact(self, c, peer):
        self.contacts.append(c)

    def on_notification(self, n, peer):
        self.notifs.append(n)

    def save_file(self, name, tmp, mime, peer):
        dest = Path(tempfile.mkdtemp()) / name
        Path(tmp).replace(dest)
        self.files.append(dest)
        return str(dest)

    def presence(self):
        return {"kind": "desktop", "battery": 80}

    def vault(self):
        return self._vault


class PhoneClient:
    """A scripted phone: pairs with a PIN, authenticates, answers 'cmd' with a canned reply and records everything else."""

    def __init__(self, store=None, vault=None):
        self.store = store or MemStore("android", "Test Phone")
        self.vault = vault
        self.inbox = []
        self.session = None
        self.ws = None
        self.opened = asyncio.Event()
        self.waiters = []

    async def connect_direct(self, url, pin=None, expect=None):
        from websockets.asyncio.client import connect
        self.ws = await connect(url, max_size=1 << 20)
        self.session = LinkSession("I", self.store, pin=pin, expect_peer=expect, on_event=self._ev)
        for out in self.session.start("pair" if pin else "auth"):
            await self.ws.send(json.dumps(out))
        self._task = asyncio.create_task(self._pump())

    async def connect_relay(self, url, peer_id, token=""):
        from websockets.asyncio.client import connect
        self.ws = await connect(url, max_size=1 << 20)
        key = self.store.key_for(peer_id)
        await self.ws.send(json.dumps({"r": "join", "room": C.room_id(key), "dev": C.dev_hash(self.store.identity["id"]), "kind": "android", "token": token}))
        self._relay_peer = peer_id
        self._task = asyncio.create_task(self._pump(relay=True))

    def _ev(self, kind, *a):
        if kind == "open":
            self.opened.set()
        elif kind == "message":
            m = a[0]
            self.inbox.append(m)
            for w in list(self.waiters):
                if w[0](m):
                    self.waiters.remove(w)
                    w[1].set_result(m)
        elif kind == "error":
            self.inbox.append({"t": "_error", "code": a[0], "text": a[1] if len(a) > 1 else ""})

    async def _pump(self, relay=False):
        try:
            async for raw in self.ws:
                m = json.loads(raw)
                if relay and "r" in m:
                    if m["r"] == "peer" and m.get("state") == "online" and self.session is None:
                        initiator = self.store.identity["id"] < self._relay_peer
                        if initiator:
                            self.session = LinkSession("I", self.store, expect_peer=self._relay_peer, on_event=self._ev)
                            for out in self.session.start("auth"):
                                await self.ws.send(json.dumps(out))
                        else:
                            self.session = LinkSession("R", self.store, on_event=self._ev)
                    continue
                if self.session is None and relay:
                    self.session = LinkSession("R", self.store, on_event=self._ev)
                for out in self.session.receive(m):
                    await self.ws.send(json.dumps(out))
                if self.session.state == "open" and self.inbox:
                    await self._auto_answer()
        except Exception:
            pass

    async def _auto_answer(self):
        while True:
            m = next((x for x in self.inbox if x.get("t") in ("cmd", "ping", "brain_manifest", "brain_notes", "contact_query") and not x.get("_done")), None)
            if m is None:
                return
            m["_done"] = True
            t = m["t"]
            if t == "cmd":
                await self.send({"t": "cmd_result", "id": m["id"], "ok": True, "text": f"Phone did: {m['text']}", "kind": "action"})
            elif t == "ping":
                await self.send({"t": "pong", "ts": m.get("ts", 0)})
            elif t == "contact_query":
                await self.send({"t": "contact_result", "id": m["id"], "contacts": [{"name": "Rahul Sharma", "phones": ["+91 98765 43210"], "emails": []}]})
            elif t == "brain_manifest" and self.vault is not None:
                ids = self.vault.wanted_by(m["notes"])
                if ids:
                    await self.send({"t": "brain_notes", "notes": [self.vault.export(i) for i in ids]})
                await self.send({"t": "brain_manifest", "notes": self.vault.manifest()})
            elif t == "brain_notes" and self.vault is not None:
                for item in m["notes"]:
                    self.vault.apply_remote(item)

    async def send(self, obj):
        await self.ws.send(json.dumps(self.session.seal(obj)))

    async def expect(self, pred, timeout=10):
        for m in self.inbox:
            if pred(m) and not m.get("_seen"):
                m["_seen"] = True
                return m
        fut = asyncio.get_running_loop().create_future()
        self.waiters.append((pred, fut))
        return await asyncio.wait_for(fut, timeout)

    async def close(self):
        try:
            await self.ws.close()
        except Exception:
            pass
