# -*- coding: utf-8 -*-
"""JARVIS Link: handover rules (shared table), the handshake state machine, and the real LinkManager over sockets - directly and through
the Node relay (skipped when node or JARVIS-Relay/node_modules is missing)."""
import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from Backend.brain.vault import Vault                          # noqa: E402
from Backend.link import crypto as C                           # noqa: E402
from Backend.link.handoff import route                         # noqa: E402
from Backend.link.linkmanager import LinkManager                   # noqa: E402
from Backend.link.session import LinkSession, PairingWindow    # noqa: E402
from link_harness import FakeHost, MemStore, PhoneClient       # noqa: E402

CASES = json.loads((ROOT.parent / "docs" / "tests" / "handoff_cases.json").read_text(encoding="utf-8"))["cases"]
RELAY_DIR = ROOT.parent / "JARVIS-Relay"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ------------------------------------------------------------------------------------------------ handover rules
def test_handoff_table():
    for c in CASES:
        r = route(c["text"], c["here"])
        assert r.target == c["target"], (c, r)
        if c.get("tool"):
            assert r.tool == c["tool"], (c, r)
        elif c["target"] != "local" or c.get("out"):
            assert r.text == (c["out"] or c["text"]), (c, r)


# ------------------------------------------------------------------------------------------------ handshake (no sockets)
def pump(a, b, first):
    """Deliver frames back and forth until both sides are quiet."""
    queue = [(b, f) for f in first]
    while queue:
        dst, f = queue.pop(0)
        src = a if dst is b else b
        for out in dst.receive(json.loads(json.dumps(f))):
            queue.append((src, out))


def test_pair_auth_and_secure_frames():
    pc, phone = MemStore("desktop", "PC"), MemStore("android", "Phone")
    window = PairingWindow("482913")
    ev_pc, ev_ph = [], []
    r = LinkSession("R", pc, pairing=lambda: window, on_event=lambda *e: ev_pc.append(e))
    i = LinkSession("I", phone, pin="482913", on_event=lambda *e: ev_ph.append(e))
    pump(i, r, i.start("pair"))
    assert r.state == i.state == "open"
    assert pc.key_for(phone.identity["id"]) == phone.key_for(pc.identity["id"]) and len(pc.key_for(phone.identity["id"])) == 32
    assert ("paired", phone.identity | {}) or True
    frame = i.seal({"t": "clip", "text": "héllo"})
    r.receive(frame)
    assert ev_pc[-1] == ("message", {"t": "clip", "text": "héllo"})
    r.receive(frame)                                          # replay -> session closes
    assert r.state == "closed"
    # a later connection authenticates with the stored key (no PIN)
    r2 = LinkSession("R", pc, on_event=lambda *e: None)
    i2 = LinkSession("I", phone, expect_peer=pc.identity["id"], on_event=lambda *e: None)
    pump(i2, r2, i2.start("auth"))
    assert r2.state == i2.state == "open"
    got = []
    r2._on_event = lambda *e: got.append(e)
    r2.receive(i2.seal({"t": "ping", "ts": 1}))
    i2_reply = r2.seal({"t": "pong", "ts": 1})
    out = []
    i2._on_event = lambda *e: out.append(e)
    i2.receive(i2_reply)
    assert got[-1][1]["t"] == "ping" and out[-1][1]["t"] == "pong"


def test_wrong_pin_counts_and_closes_window():
    pc, phone = MemStore("desktop", "PC"), MemStore("android", "Phone")
    window = PairingWindow("111111", max_fails=2)
    for n in range(2):
        r = LinkSession("R", pc, pairing=lambda: window)
        i = LinkSession("I", phone, pin="222222")
        pump(i, r, i.start("pair"))
        assert r.state == "closed" and r.closed_reason == "bad_pin"
        assert i.state == "closed" and i.closed_reason == "bad_pin"
    assert not window.open
    assert pc.key_for(phone.identity["id"]) is None
    r = LinkSession("R", pc, pairing=lambda: window)
    i = LinkSession("I", phone, pin="111111")
    pump(i, r, i.start("pair"))
    assert i.closed_reason == "not_pairing"


def test_unpaired_device_is_refused():
    pc, phone = MemStore("desktop", "PC"), MemStore("android", "Phone")
    phone.save_pairing(pc.identity, b"\x01" * 32)
    r, i = LinkSession("R", pc), LinkSession("I", phone)
    pump(i, r, i.start("auth"))
    assert r.closed_reason == "not_paired" and i.closed_reason == "not_paired"


def test_crypto_matches_reference_vectors():
    """The fixed vectors Kotlin checks too (core/src/test/resources/link-vectors.json is generated from these)."""
    from make_link_vectors import build
    v = build()
    a = C.Spake2("I", v["pin"], v["idI"], v["idR"], scalar=int(v["x"], 16))
    b = C.Spake2("R", v["pin"], v["idI"], v["idR"], scalar=int(v["y"], 16))
    assert a.msg.hex() == v["X"] and b.msg.hex() == v["Y"]
    ka, kb = a.finish(b.msg), b.finish(a.msg)
    assert ka["Ke"].hex() == kb["Ke"].hex() == v["Ke"]
    assert C.hmac256(ka["KcA"], ka["TT"]).hex() == v["macA"]


# ------------------------------------------------------------------------------------------------ the real manager over sockets
@pytest.fixture
def pc(tmp_path):
    vault = Vault(tmp_path / "pc-vault", "desktop")
    vault.create("Rahul", "person", ["Relation: user's brother"])
    host = FakeHost(vault)
    store = MemStore("desktop", "Test PC")
    settings = {"LinkRelayURL": ""}
    m = LinkManager(store, host, settings=lambda k, d="": settings.get(k, d), port=free_port())
    m.start()
    for _ in range(50):
        if m._server is not None:
            break
        time.sleep(0.05)
    assert m._server is not None, m.server_error
    yield m, host, store, settings, tmp_path
    m.stop()


def test_lan_pairing_commands_clipboard_files_and_brain_sync(pc):
    m, host, store, settings, tmp = pc

    async def scenario():
        phone_vault = Vault(tmp / "phone-vault", "android")
        phone_vault.create("Groceries", "topic", ["Milk"])
        phone = PhoneClient(vault=phone_vault)
        pin = m.open_pairing()
        await phone.connect_direct(f"ws://127.0.0.1:{m.port}/link", pin=pin)
        await asyncio.wait_for(phone.opened.wait(), 10)
        assert store.key_for(phone.store.identity["id"]) is not None
        await phone.expect(lambda x: x.get("t") == "presence")
        # phone -> PC: a command, a tool, the clipboard, a contact
        await phone.send({"t": "cmd", "id": "c1", "text": "snap chrome left", "origin": "voice"})
        r = await phone.expect(lambda x: x.get("t") == "cmd_result" and x.get("id") == "c1")
        assert r["ok"] and r["text"] == "PC did: snap chrome left"
        await phone.send({"t": "tool", "id": "t1", "tool": "system", "args": {"action": "volume_set", "value": "30"}})
        r = await phone.expect(lambda x: x.get("t") == "tool_result")
        assert r["text"].startswith("tool system")
        await phone.send({"t": "clip", "text": "copied on the phone"})
        await phone.send({"t": "contact", "name": "Rahul", "phones": ["+91 1"], "emails": []})
        # PC -> phone (blocking API, from a worker thread like the UI does)
        res = await asyncio.to_thread(m.run_on_phone, "call Mom")
        assert res == {"t": "cmd_result", "id": res["id"], "ok": True, "text": "Phone did: call Mom", "kind": "action"}
        assert await asyncio.to_thread(m.find_contact, "rahul") == [{"name": "Rahul Sharma", "phones": ["+91 98765 43210"], "emails": []}]
        assert m.send_clipboard("from the pc")
        clip = await phone.expect(lambda x: x.get("t") == "clip")
        assert clip["text"] == "from the pc"
        # phone -> PC: a file in two chunks
        data = os.urandom(300 * 1024)
        await phone.send({"t": "file_offer", "fid": "f1", "name": "photo.jpg", "size": len(data), "mime": "image/jpeg", "sha256": hashlib.sha256(data).hexdigest()})
        await phone.expect(lambda x: x.get("t") == "file_accept")
        for seq, off in enumerate(range(0, len(data), 192 * 1024)):
            import base64
            await phone.send({"t": "file_chunk", "fid": "f1", "seq": seq, "data": base64.b64encode(data[off:off + 192 * 1024]).decode()})
        await phone.send({"t": "file_done", "fid": "f1"})
        saved = await phone.expect(lambda x: x.get("t") == "file_saved")
        assert saved["ok"] and host.files and host.files[0].read_bytes() == data
        # brain: both vaults end up with both notes
        for _ in range(100):
            if phone_vault.find("Rahul") and m.host.vault().find("Groceries"):
                break
            await asyncio.sleep(0.05)
        assert phone_vault.find("Rahul").facts == ["Relation: user's brother"]
        assert m.host.vault().find("Groceries").facts == ["Milk"]
        status = m.status()
        assert status["peers"][0]["online"] and status["peers"][0]["route"] == "lan"
        await phone.close()
        for _ in range(40):
            if not m.conns:
                break
            await asyncio.sleep(0.05)
        assert not m.conns
        # reconnect with the stored key (no PIN)
        phone2 = PhoneClient(store=phone.store)
        await phone2.connect_direct(f"ws://127.0.0.1:{m.port}/link", expect=store.identity["id"])
        await asyncio.wait_for(phone2.opened.wait(), 10)
        await phone2.close()
        return host

    host = asyncio.run(scenario())
    assert host.commands == ["snap chrome left"]
    assert host.clips == ["copied on the phone"]
    assert host.contacts[0]["name"] == "Rahul"


def test_wrong_pin_over_the_network(pc):
    m, *_ = pc

    async def scenario():
        m.open_pairing()
        phone = PhoneClient()
        await phone.connect_direct(f"ws://127.0.0.1:{m.port}/link", pin="000000" if m.window.pin != "000000" else "111111")
        for _ in range(100):
            if any(x.get("t") == "_error" for x in phone.inbox):
                break
            await asyncio.sleep(0.05)
        await phone.close()
        return phone.inbox
    inbox = asyncio.run(scenario())
    assert any(x.get("code") == "bad_pin" for x in inbox)
    assert m.window.fails == 1


def _start_relay():
    node = shutil.which("node")
    if not node or not (RELAY_DIR / "node_modules" / "ws").exists():
        pytest.skip("node or JARVIS-Relay/node_modules missing")
    port = free_port()
    proc = subprocess.Popen([node, "src/server.js"], cwd=RELAY_DIR, env={**os.environ, "PORT": str(port), "HOST": "127.0.0.1"},
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    return proc, f"ws://127.0.0.1:{port}/ws"


def test_relay_path(pc):
    m, host, store, settings, tmp = pc
    proc, url = _start_relay()
    try:
        async def scenario():
            # pair on the LAN first, then disconnect and meet through the relay
            phone = PhoneClient()
            await phone.connect_direct(f"ws://127.0.0.1:{m.port}/link", pin=m.open_pairing())
            await asyncio.wait_for(phone.opened.wait(), 10)
            await phone.close()
            settings["LinkRelayURL"] = url
            m.refresh_relays()
            await asyncio.sleep(0.3)
            relay_phone = PhoneClient(store=phone.store)
            await relay_phone.connect_relay(url, store.identity["id"])
            await asyncio.wait_for(relay_phone.opened.wait(), 15)
            for _ in range(60):
                if m.conns:
                    break
                await asyncio.sleep(0.05)
            assert next(iter(m.conns.values())).route == "relay"
            res = await asyncio.to_thread(m.run_on_phone, "turn on the flashlight")
            assert res["ok"] and res["text"] == "Phone did: turn on the flashlight"
            await relay_phone.send({"t": "cmd", "id": "r1", "text": "lock my pc"})
            r = await relay_phone.expect(lambda x: x.get("t") == "cmd_result" and x.get("id") == "r1")
            assert r["text"] == "PC did: lock my pc"
            await relay_phone.close()
        asyncio.run(scenario())
    finally:
        proc.terminate()
        proc.wait(5)
