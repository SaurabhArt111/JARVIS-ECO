# -*- coding: utf-8 -*-
"""Live cross-language check: the real Kotlin phone code (JARVIS-Android core/link + core/brain, run on the JVM) against this real Python
PC code over real sockets - first on the LAN path, then through the Node relay.

Needs: java, the Kotlin 2.0.21 compiler from a Gradle install (/opt/gradle-8.14.3/lib, see JARVIS-Android/tools/offline-verify/kc.sh), the
compiled :core classes (run JARVIS-Android/tools/offline-verify/build_core.sh once) and node + JARVIS-Relay/node_modules. Skipped otherwise.
"""
import os
import queue
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).parent))

from Backend.brain.vault import Vault                      # noqa: E402
from Backend.link.linkmanager import LinkManager            # noqa: E402
from Backend.link.session import PairingWindow              # noqa: E402
from link_harness import FakeHost, MemStore                 # noqa: E402

ANDROID = ROOT.parent / "JARVIS-Android"
GL = Path(os.environ.get("GRADLE_LIB", "/opt/gradle-8.14.3/lib"))
CORE_OUT = Path(os.environ.get("OUT", "/tmp/jarvis-verify")) / "core-out" / "main"
E2E_OUT = Path("/tmp/jarvis-verify/e2e")


def _free():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def _compile():
    libs = f"{GL}/kotlin-stdlib-2.0.21.jar:{GL}/kotlinx-coroutines-core-jvm-1.6.4.jar"
    if not (shutil.which("java") and (GL / "kotlin-compiler-embeddable-2.0.21.jar").exists() and CORE_OUT.exists()):
        pytest.skip("Kotlin toolchain or compiled :core classes missing")
    src = ANDROID / "tools" / "link-e2e" / "E2E.kt"
    stamp = E2E_OUT / ".stamp"
    core_newest = max((f.stat().st_mtime for f in CORE_OUT.rglob("*.class")), default=0)
    if not stamp.exists() or stamp.stat().st_mtime < max(src.stat().st_mtime, core_newest):      # rebuild when E2E.kt OR :core changed
        E2E_OUT.mkdir(parents=True, exist_ok=True)
        r = subprocess.run(["bash", str(ANDROID / "tools/offline-verify/kc.sh"), "-d", str(E2E_OUT), "-cp", f"{libs}:{CORE_OUT}", "-jvm-target", "17", str(src)],
                           capture_output=True, text=True, env={**os.environ, "JAVA_TOOL_OPTIONS": ""})
        if r.returncode != 0:
            pytest.fail("E2E.kt did not compile:\n" + r.stdout[-3000:] + r.stderr[-3000:])
        stamp.touch()
    return f"{E2E_OUT}:{libs}:{CORE_OUT}"


def test_kotlin_phone_against_python_pc(tmp_path, monkeypatch):
    cp = _compile()
    from Backend.core import Bandoor
    monkeypatch.setattr(Bandoor, "STATE_PATH", tmp_path / "bandoor.json")
    monkeypatch.setattr(Bandoor, "has_pin", lambda: True)
    Bandoor._state.update(locked=False)
    node = shutil.which("node")
    if not node or not (ROOT.parent / "JARVIS-Server/node_modules/ws").exists():
        pytest.skip("node / relay missing")
    rport = _free()
    relay = subprocess.Popen([node, "src/app.js"], cwd=ROOT.parent / "JARVIS-Server", env={**os.environ, "PORT": str(rport), "HOST": "127.0.0.1"},
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pc_vault = Vault(tmp_path / "pc-vault", "desktop")
    pc_vault.create("Rahul", "person", ["Relation: user's brother"])
    host = FakeHost(pc_vault)
    store = MemStore("desktop", "Python PC")
    relay_url = f"ws://127.0.0.1:{rport}/ws"
    settings = {"LinkRelayURL": relay_url}
    m = LinkManager(store, host, settings=lambda k, d="": settings.get(k, d), port=_free())
    m.start()
    for _ in range(60):
        if m._server is not None:
            break
        time.sleep(0.05)
    m.window = PairingWindow("482913")
    proc = subprocess.Popen(["java", "-cp", cp, "E2EKt", str(m.port), "482913", relay_url, str(tmp_path / "phone")],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env={**os.environ, "JAVA_TOOL_OPTIONS": ""})
    lines = queue.Queue()
    threading.Thread(target=lambda: [lines.put(l.rstrip("\n")) for l in proc.stdout], daemon=True).start()
    seen = []

    def wait_for(prefix, timeout=40):
        end = time.time() + timeout
        while time.time() < end:
            try:
                l = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            seen.append(l)
            if l.startswith(prefix):
                return l
        pytest.fail(f"timed out waiting for {prefix}; output so far:\n" + "\n".join(seen))

    try:
        assert wait_for("PAIR").startswith("PAIR true")
        assert wait_for("CMD") == "CMD PC did: snap chrome left"
        assert wait_for("TOOL").startswith("TOOL tool system")
        assert wait_for("FILE") == "FILE true"
        assert "Relation: user's brother" in wait_for("BRAIN")
        assert wait_for("BANDLOCK") == "BANDLOCK true locked=true"       # Bhandoor protocol, Kotlin phone -> Python PC
        assert wait_for("BANDUNLOCK") == "BANDUNLOCK true locked=false"
        assert f"CFG {relay_url}" in seen                                 # the PC handed its server address to the phone
        wait_for("READY")
        res = m.run_on_phone("call Mom")
        assert res["ok"] and res["text"] == "Phone did: call Mom"
        assert m.find_contact("rahul")[0]["name"] == "Rahul Sharma"
        assert m.send_clipboard("from python")
        assert wait_for("CLIP") == "CLIP from python"
        blob = tmp_path / "to-phone.bin"
        blob.write_bytes(os.urandom(400_000))
        r = m.send_file(blob)
        assert r["ok"], r
        assert wait_for("FILEIN") == "FILEIN to-phone.bin 400000"
        # phone -> PC data arrived
        assert host.commands[0] == "snap chrome left" and host.clips == ["from kotlin"] and host.contacts[0]["name"] == "Priya"
        assert host.files[0].read_bytes() == bytes((i * 31 % 251) for i in range(450_000))
        for _ in range(60):
            if pc_vault.find("Groceries"):
                break
            time.sleep(0.05)
        assert pc_vault.find("Groceries").facts == ["Milk"]
        # relay phase
        rl = wait_for("RELAY ")
        assert "connected=true" in rl and "route=relay" in rl, rl
        assert wait_for("RELAYCMD") == "RELAYCMD PC did: lock my pc"
        wait_for("RELAYREADY")
        assert next(iter(m.conns.values())).route == "relay"
        res = m.run_on_phone("turn on the flashlight")
        assert res["ok"] and res["text"] == "Phone did: turn on the flashlight"
        wait_for("DONE")
    finally:
        proc.kill()
        m.stop()
        relay.terminate()
