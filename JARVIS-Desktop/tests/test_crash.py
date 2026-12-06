# -*- coding: utf-8 -*-
import json
import subprocess
import sys
import textwrap

from Backend.core import Crash, Watchdog


def test_scrub_removes_keys_and_home():
    from pathlib import Path
    t = Crash.scrub(f"GROQ_API_KEY=gsk_abcdefghijklmnopqrstuv in {Path.home()}/x token: abc sk-1234567890abcdefXYZ")
    assert "gsk_abc" not in t and "sk-1234567890" not in t and str(Path.home()) not in t and "abc " not in t.split("token")[1][:8]


def test_server_url_from_link_address(monkeypatch):
    vals = {"LinkRelayURL": "wss://jarvis.example.com/ws"}
    monkeypatch.setattr(Crash.Config, "get", lambda k, d="": vals.get(k, d))
    assert Crash.server_url() == "https://jarvis.example.com/api/report"
    vals["LinkRelayURL"] = "ws://192.168.1.5:8787/ws"
    assert Crash.server_url() == "http://192.168.1.5:8787/api/report"
    vals["CrashReports"] = "Off"
    assert Crash.server_url() == ""


def test_report_written_and_uploaded_once(monkeypatch, tmp_path):
    monkeypatch.setattr(Crash, "LOG_DIR", tmp_path)
    monkeypatch.setattr(Crash, "install_id", lambda: "abc")
    sent = []

    class R:
        status_code = 200

    import requests
    import gzip
    monkeypatch.setattr(requests, "post", lambda url, data, headers, timeout: (sent.append((url, json.loads(gzip.decompress(data)))), R())[1])
    vals = {"LinkRelayURL": "ws://h:8787/ws"}
    monkeypatch.setattr(Crash.Config, "get", lambda k, d="": vals.get(k, d))
    p = Crash.report("crash", "boom", "msg", "Traceback\n  File \"x.py\", line 1\nValueError", send=False)
    assert json.loads(p.read_text())["title"] == "boom"
    assert Crash.upload_pending() == 1
    assert sent[0][0] == "http://h:8787/api/report" and sent[0][1]["reports"][0]["kind"] == "crash"
    assert Crash.upload_pending() == 0                       # nothing left queued


def test_big_queue_is_sent_in_batches_and_413_is_split_then_shrunk(monkeypatch, tmp_path):
    """v5.7 sent 20 reports with logs in one 700 KB request and JARVIS Server 2 cut the connection: nothing was ever delivered."""
    import gzip
    import requests
    monkeypatch.setattr(Crash, "LOG_DIR", tmp_path)
    monkeypatch.setattr(Crash, "install_id", lambda: "abc")
    monkeypatch.setattr(Crash, "tail", lambda *a, **k: "L" * 20000)
    vals = {"LinkRelayURL": "ws://h:8787/ws"}
    monkeypatch.setattr(Crash.Config, "get", lambda k, d="": vals.get(k, d))
    for i in range(25):
        Crash.report("crash", f"boom {i}", "m", "Traceback\n" + "S" * 15000, send=False)
    sizes = []

    class R:
        def __init__(self, c): self.status_code = c

    def post(url, data, headers, timeout):
        body = gzip.decompress(data)
        sizes.append(len(body))
        return R(413 if len(body) > 96 * 1024 else 200)       # behaves like a JARVIS Server 2.x
    monkeypatch.setattr(requests, "post", post)
    assert Crash.upload_pending() == 25
    assert max(s for s in sizes if s <= 96 * 1024) <= 96 * 1024
    assert Crash.pending() == []
    assert Crash.last_upload["ok"] is True


def test_watchdog_restarts_after_crash_and_stops_on_clean_exit(tmp_path):
    """A child that crashes on its first run and exits cleanly on the second: the parent must restart it once, then exit 0."""
    marker = tmp_path / "runs"
    script = tmp_path / "app.py"
    script.write_text(textwrap.dedent(f"""
        import os, sys
        sys.path.insert(0, {str(Watchdog.__file__).rsplit('Backend', 1)[0]!r})
        os.environ["JARVIS_DATA"] = {str(tmp_path)!r}
        from Backend.core import Watchdog
        Watchdog.RESTART_CODE = 3
        Watchdog.supervise()
        n = int(open({str(marker)!r}).read()) if os.path.exists({str(marker)!r}) else 0
        open({str(marker)!r}, "w").write(str(n + 1))
        sys.exit(1 if n == 0 else 0)
    """))
    env = {k: v for k, v in __import__("os").environ.items() if k not in ("JARVIS_WATCHED", "JARVIS_NO_WATCHDOG")}
    env["JARVIS_DATA"] = str(tmp_path)
    r = subprocess.run([sys.executable, str(script)], env=env, timeout=60)
    assert r.returncode == 0
    assert marker.read_text() == "2"
    assert list((tmp_path / "Logs" / "crashes").glob("*-crash-*.json"))


def test_native_crash_helpers_pick_the_latest_session_and_module():
    from Backend.core import NativeCrash
    log = ("\n===== session started 2026-12-01 10:00:00 =====\nWindows fatal exception: access violation\n"
           "\n===== session started 2026-12-03 00:42:01 =====\nWindows fatal exception: access violation\n\nStack (most recent call first):\n  <invalid frame>\n"
           "native crash: 0xC0000005 (access violation) in _ctypes.pyd+0x1a2b (thread 77)\n")
    last = NativeCrash.last_session(log)
    assert last.startswith("===== session started 2026-12-03") and "2026-12-01" not in last
    assert NativeCrash.culprit(last) == "_ctypes.pyd+0x1a2b"
    assert NativeCrash.culprit("no native line") == ""
    assert NativeCrash.describe_code(0xC0000005) == "access violation"
    assert NativeCrash.install("x", "y") is False or __import__("sys").platform == "win32"     # no-op off Windows


def test_safe_mode_levels(monkeypatch):
    monkeypatch.setenv("JARVIS_SAFE_MODE", "1")
    assert Crash.safe_mode() == 1
    monkeypatch.setenv("JARVIS_SAFE_MODE", "9")
    assert Crash.safe_mode() == 2
    monkeypatch.setenv("JARVIS_SAFE_MODE", "x")
    assert Crash.safe_mode() == 0


def test_ducking_is_off_in_safe_mode(monkeypatch):
    from Backend.voice import Ducking
    monkeypatch.setenv("JARVIS_SAFE_MODE", "1")
    d = Ducking.Ducker()
    monkeypatch.setattr(Ducking, "IS_WIN", True)
    d.begin()
    assert d._thread is None                      # no COM thread was started
