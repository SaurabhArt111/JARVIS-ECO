# -*- coding: utf-8 -*-
"""THE JARVIS Server address - one URL, used like an API base by everything that talks to the server (v5.9).

Where it comes from, first match wins:
  1. the environment / a development .env next to main.py (or .env.local):
         JARVIS_SERVER_URL=http://localhost:8787          your own PC while developing
         JARVIS_SERVER_URL=http://192.168.1.50:8787       the server running on another PC on the same network
         JARVIS_SERVER_URL=https://jarvis.example.com     a hosted server with a domain
     plus optional JARVIS_RELAY_TOKEN / JARVIS_REPORT_TOKEN. Set there, the value wins over Settings (Settings shows it as locked).
  2. Settings > Phone & server > Server URL (ServerURL)
  3. the old setting LinkRelayURL (ws://host:8787/ws), so existing installs keep working.

Any spelling works: "localhost:8787", "http://host:8787", "https://host", "ws://host:8787/ws", "wss://host/ws", even with a path prefix
("https://example.com/jarvis"). From it:
  http_base()  -> http(s)://host[:port][/prefix]      reports, check-in, /api/info, live location
  ws_url()     -> ws(s)://host[:port][/prefix]/ws     the phone-link relay

There is NO automatic discovery on the network any more: the apps use exactly this address.
"""
import os
import re
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
_DEV = {"loaded": False, "values": {}}
KEYS = ("JARVIS_SERVER_URL", "JARVIS_RELAY_TOKEN", "JARVIS_REPORT_TOKEN")


def _dev_env() -> dict:
    """JARVIS_* values from the development .env files next to main.py (read once). Real environment variables win."""
    if not _DEV["loaded"]:
        _DEV["loaded"] = True
        vals = {}
        for name in (".env", ".env.local", ".env.development"):
            p = ROOT / name
            if not p.is_file():
                continue
            try:
                for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$", line)
                    if m and m.group(1) in KEYS and not line.lstrip().startswith("#"):
                        vals[m.group(1)] = m.group(2).strip().strip("'\"")
            except OSError:
                pass
        _DEV["values"] = vals
    return _DEV["values"]


def env(key: str) -> str:
    return (os.environ.get(key) or _dev_env().get(key) or "").strip()


def locked() -> bool:
    """True when the address comes from the environment / development .env (Settings then shows it read-only)."""
    return bool(env("JARVIS_SERVER_URL"))


def raw() -> str:
    from Backend.core import Config
    return env("JARVIS_SERVER_URL") or Config.get("ServerURL", "").strip() or Config.get("LinkRelayURL", "").strip()


def normalize(url: str) -> tuple:
    """(scheme 'http'|'https', host, port or None, path prefix) or None for something that is not an address."""
    u = (url or "").strip()
    if not u:
        return None
    if "://" not in u:
        u = "http://" + u
    p = urlparse(u)
    if not p.hostname:
        return None
    scheme = {"ws": "http", "http": "http", "wss": "https", "https": "https"}.get(p.scheme.lower())
    if not scheme:
        return None
    path = re.sub(r"/(ws|api(/.*)?|health|admin(/.*)?)/?$", "", p.path or "").rstrip("/")
    try:
        port = p.port
    except ValueError:
        return None
    return scheme, p.hostname, port, path


def _join(scheme, host, port, path) -> str:
    h = f"[{host}]" if ":" in host else host
    default = 443 if scheme in ("https", "wss") else 80
    return f"{scheme}://{h}{'' if port in (None, default) else ':' + str(port)}{path}"


def http_base(url: str = None) -> str:
    n = normalize(raw() if url is None else url)
    return _join(*n) if n else ""


def ws_url(url: str = None) -> str:
    n = normalize(raw() if url is None else url)
    if not n:
        return ""
    scheme, host, port, path = n
    return _join("wss" if scheme == "https" else "ws", host, port, path + "/ws")


def relay_token() -> str:
    from Backend.core import Config
    return env("JARVIS_RELAY_TOKEN") or Config.get("LinkRelayToken", "")


def report_token() -> str:
    from Backend.core import Config
    return env("JARVIS_REPORT_TOKEN") or Config.get("CrashReportToken", "")


def problem(url: str = None) -> str:
    """Why this address can't be used, or ''."""
    u = raw() if url is None else url
    if not (u or "").strip():
        return "No server URL is set. Put JARVIS_SERVER_URL=http://localhost:8787 in the .env next to main.py, or enter it in Settings."
    if not normalize(u):
        return f"'{u}' is not a server address. Examples: http://localhost:8787, http://192.168.1.50:8787, https://jarvis.example.com"
    return ""
