# -*- coding: utf-8 -*-
import pytest


@pytest.fixture(autouse=True)
def _no_development_server_url(monkeypatch):
    """The developer's .env / .env.development (JARVIS_SERVER_URL=http://localhost:8787) must not leak into the tests."""
    from Backend.core import Server
    monkeypatch.setattr(Server, "_DEV", {"loaded": True, "values": {}})
    for k in Server.KEYS:
        monkeypatch.delenv(k, raising=False)
