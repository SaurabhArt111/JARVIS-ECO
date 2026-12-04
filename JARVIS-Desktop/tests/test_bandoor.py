# -*- coding: utf-8 -*-
"""Bhandoor protocol: PIN rules, the pause after wrong PINs, persistence, and lock / unlock / pushed state over the real Link."""
import asyncio
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from Backend.core import Bandoor, Config                      # noqa: E402


@pytest.fixture
def band(tmp_path, monkeypatch):
    store = {}
    monkeypatch.setattr(Config, "get", lambda k, d="": store.get(k, d))
    monkeypatch.setattr(Config, "save", lambda u: store.update(u))
    monkeypatch.setattr(Bandoor, "STATE_PATH", tmp_path / "bandoor.json")
    Bandoor._state.update(locked=False, since=0.0, by="", fails=0, until=0.0, pause=30.0)
    Bandoor.listeners.clear()
    yield store
    Bandoor.listeners.clear()
    Bandoor._state.update(locked=False)


def test_refuses_to_lock_without_any_pin(band):
    ok, msg = Bandoor.lock("phone")
    assert not ok and "PIN" in msg and not Bandoor.locked()


def test_pin_unlock_wrong_tries_and_pause(band):
    assert Bandoor.set_pin("4821")[0]
    seen = []
    Bandoor.listeners.append(seen.append)
    assert Bandoor.lock("Pixel 8")[0] and Bandoor.locked()
    assert seen[-1]["locked"] and seen[-1]["by"] == "Pixel 8"
    assert not Bandoor.set_pin("1111", "4821")[0]                 # can't change the PIN while sealed
    for i in range(4):
        ok, msg = Bandoor.unlock_with_pin("0000")
        assert not ok and "tries left" in msg
    ok, msg = Bandoor.unlock_with_pin("0000")
    assert not ok and "Locked for" in msg and Bandoor.wait_s() > 0
    ok, msg = Bandoor.unlock_with_pin("4821")                     # even the right PIN waits out the pause
    assert not ok and Bandoor.locked()
    Bandoor._state["until"] = time.time() - 1
    assert Bandoor.unlock_with_pin("four eight two one")[0]       # spoken digits work too
    assert not Bandoor.locked() and seen[-1]["locked"] is False


def test_state_survives_a_restart(band):
    Bandoor.set_pin("4821")
    Bandoor.lock("Pixel 8")
    Bandoor._state.update(locked=False, by="")
    Bandoor._load()
    assert Bandoor.locked() and Bandoor.state()["by"] == "Pixel 8"
    assert Bandoor.unlock_remote("Pixel 8")[0]
    Bandoor._load()
    assert not Bandoor.locked()


def test_lock_and_unlock_from_the_phone_over_the_link(band, tmp_path):
    from Backend.brain.vault import Vault
    from Backend.link.linkmanager import LinkManager
    from link_harness import FakeHost, MemStore, PhoneClient
    from test_link import free_port
    Bandoor.set_pin("4821")
    host = FakeHost(Vault(tmp_path / "v", "desktop"))
    store = MemStore("desktop", "Test PC")
    m = LinkManager(store, host, settings=lambda k, d="": d, port=free_port())
    m.start()
    for _ in range(60):
        if m._server is not None:
            break
        time.sleep(0.05)

    async def scenario():
        phone = PhoneClient()
        await phone.connect_direct(f"ws://127.0.0.1:{m.port}/link", pin=m.open_pairing())
        await asyncio.wait_for(phone.opened.wait(), 10)
        await phone.send({"t": "bandoor", "id": "b1", "action": "lock"})
        r = await phone.expect(lambda x: x.get("t") == "bandoor_state" and x.get("id") == "b1")
        assert r["ok"] and r["locked"] and Bandoor.locked()
        Bandoor.unlock_with_pin("4821")                            # unlocked on the PC: the phone is told
        pushed = await phone.expect(lambda x: x.get("t") == "bandoor_state" and not x.get("id") and x.get("locked") is False)
        assert pushed["locked"] is False
        await phone.send({"t": "bandoor", "id": "b2", "action": "lock"})
        await phone.expect(lambda x: x.get("id") == "b2")
        await phone.send({"t": "bandoor", "id": "b3", "action": "unlock"})
        r = await phone.expect(lambda x: x.get("id") == "b3")
        assert r["ok"] and not r["locked"] and not Bandoor.locked()
        await phone.close()
    try:
        asyncio.run(scenario())
    finally:
        m.stop()
