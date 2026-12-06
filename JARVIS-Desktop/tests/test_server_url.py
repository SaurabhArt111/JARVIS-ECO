# -*- coding: utf-8 -*-
from Backend.core import Server


def test_any_spelling_becomes_an_api_base_and_a_relay_url():
    cases = {
        "localhost:8787": ("http://localhost:8787", "ws://localhost:8787/ws"),
        "http://192.168.1.50:8787/": ("http://192.168.1.50:8787", "ws://192.168.1.50:8787/ws"),
        "ws://10.0.0.5:8787/ws": ("http://10.0.0.5:8787", "ws://10.0.0.5:8787/ws"),
        "https://jarvis.example.com": ("https://jarvis.example.com", "wss://jarvis.example.com/ws"),
        "wss://jarvis.example.com/ws": ("https://jarvis.example.com", "wss://jarvis.example.com/ws"),
        "https://example.com/jarvis/api/report": ("https://example.com/jarvis", "wss://example.com/jarvis/ws"),
    }
    for raw, (http, ws) in cases.items():
        assert Server.http_base(raw) == http, raw
        assert Server.ws_url(raw) == ws, raw
    assert Server.http_base("ftp://x") == "" and Server.problem("ftp://x")


def test_development_env_wins(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("GroqAPIKey=x\nJARVIS_SERVER_URL=http://localhost:8787\nJARVIS_REPORT_TOKEN='abc'\n", encoding="utf-8")
    monkeypatch.setattr(Server, "ROOT", tmp_path)
    monkeypatch.setattr(Server, "_DEV", {"loaded": False, "values": {}})
    monkeypatch.delenv("JARVIS_SERVER_URL", raising=False)
    assert Server.raw() == "http://localhost:8787" and Server.locked()
    assert Server.report_token() == "abc"
    monkeypatch.setenv("JARVIS_SERVER_URL", "https://jarvis.example.com")
    assert Server.http_base() == "https://jarvis.example.com"
