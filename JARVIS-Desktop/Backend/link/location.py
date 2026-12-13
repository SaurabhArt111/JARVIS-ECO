# -*- coding: utf-8 -*-
"""Location: where this PC is, where the phone is, and live location groups with other people (docs/LINK_PROTOCOL.md §10).

    here()                     -> {"lat", "lon", "acc", "src": "windows" | "ip", "at"}      this PC (Windows location service, else by IP address)
    best()                     -> the phone's GPS position when the phone is connected (much more precise), else here()
    Group.create(name) / Group.join(code, name) -> live location group (WhatsApp-style), end-to-end encrypted through your JARVIS Server
    group.share(position, minutes)  /  group.members() -> [{"name", "lat", "lon", "acc", "at", "me"}]
    reverse(lat, lon)          -> "MG Road, Bengaluru"      maps_link(lat, lon) -> Google Maps URL

The invite code is the secret: the group id and the AES-256-GCM key are both derived from it (PBKDF2-SHA256), so the server only stores a random
id and ciphertext, in memory, until each position expires. Nothing is shared until the user starts sharing, and sharing always has an end time.
"""
import base64
import hashlib
import json
import math
import os
import secrets
import time

from Backend.core import Config
from Backend.core.Config import log

ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"          # no 0/O/1/I: easy to read out and type
CODE_LEN = 12
PBKDF2_ROUNDS = 120_000
SALT = b"JARVIS-LOC1"
UA = {"User-Agent": "JARVIS-Desktop/5.5 (personal assistant; location lookup)"}


# ================================================================================================ positions
def here(timeout: float = 6.0, ask: bool = True) -> dict:
    """This PC's position, best source first (v5.9.2):
       1. the Windows location service (Settings > Privacy > Location; needs the winrt geolocation package - setup_desktop.bat installs it)
       2. your phone's GPS while it is on the SAME Wi-Fi as the PC (so it is in the same building) - metres, not a city away
       3. the city you set as "Default weather city" (Settings > General), looked up once
       4. an estimate from the internet address - often the provider's hub in another city (why Gujarat showed up as Delhi)."""
    pos = _windows_location(timeout)
    if pos:
        return pos
    near = _phone_nearby()
    if near:
        return near
    if ask:
        _ask_location_on()
    city = _home_city(timeout)
    if city:
        city["hint"] = (f"This is the city set in Settings (\"{city.get('city', '')}\"), not an exact position: Windows location is off." +
                        (" I opened Settings > Privacy > Location on the PC." if ask else ""))
        return city
    pos = _ip_location(timeout) or {}
    if pos:
        pos["hint"] = ("Windows location is off, so this is a rough estimate from the internet address (it can be another city)." +
                       (" I opened Settings > Privacy > Location on the PC." if ask else "") +
                       " Set your city in Settings > General > Default weather city for a better guess.")
    return pos


def _phone_nearby():
    """The phone's own recent fix while it is connected over the local network: the PC is within Wi-Fi range of it."""
    try:
        from Backend import link
        m = link.manager()
        for conn in (getattr(m, "conns", None) or {}).values() if m is not None else []:
            if getattr(conn, "route", "") != "lan":
                continue
            loc = (getattr(conn, "presence", {}) or {}).get("loc") or {}
            if loc.get("lat") is not None and time.time() * 1000 - float(loc.get("at") or 0) < 30 * 60 * 1000:
                return {"lat": float(loc["lat"]), "lon": float(loc["lon"]), "acc": max(60.0, float(loc.get("acc") or 0)), "src": "phone-nearby",
                        "at": int(loc.get("at") or 0), "hint": "From your phone's GPS (it's on the same Wi-Fi, so the PC is nearby)."}
    except Exception:
        pass
    return None


_city_cache = {}


def _home_city(timeout):
    """Geocode Settings > General > Default weather city once (Open-Meteo's free geocoder); cached per name."""
    name = (Config.get("WeatherCity", "") or "").strip()
    if not name:
        return None
    if name in _city_cache:
        return dict(_city_cache[name], at=int(time.time() * 1000))
    try:
        import requests
        q = name.split(",")[0].strip()
        j = requests.get("https://geocoding-api.open-meteo.com/v1/search", params={"name": q, "count": 5, "language": "en"}, timeout=timeout, headers=UA).json()
        res = j.get("results") or []
        rest = name.lower()
        pick = next((r for r in res if (r.get("country") or "").lower() in rest or (r.get("admin1") or "").lower() in rest), res[0] if res else None)
        if pick:
            d = {"lat": float(pick["latitude"]), "lon": float(pick["longitude"]), "acc": 8000.0, "src": "city",
                 "city": ", ".join(x for x in (pick.get("name"), pick.get("admin1"), pick.get("country")) if x)}
            _city_cache[name] = d
            return dict(d, at=int(time.time() * 1000))
    except Exception as e:
        log.info("city lookup failed: %s", e)
    return None


_asked_at = 0.0


def _ask_location_on():
    """v5.9: Windows has no way for an app to switch Location on by itself (that is the user's privacy switch), so open the exact page with the
    switch on the PC - at most once every 10 minutes, so a phone that keeps asking does not keep throwing Settings in the user's face."""
    global _asked_at
    import sys
    if sys.platform != "win32" or time.time() - _asked_at < 600:
        return
    _asked_at = time.time()
    try:
        import os
        os.startfile("ms-settings:privacy-location")
    except Exception as e:
        log.info("could not open the location settings: %s", e)


def _windows_location(timeout):
    try:
        import asyncio
        try:
            from winrt.windows.devices.geolocation import Geolocator      # pip: winrt-Windows.Devices.Geolocation (setup_desktop.bat installs it)
        except Exception:
            from winsdk.windows.devices.geolocation import Geolocator     # the older all-in-one "winsdk" package
    except Exception:
        return None
    try:
        async def go():
            g = Geolocator()
            p = await g.get_geoposition_async()
            c = p.coordinate
            return {"lat": c.point.position.latitude, "lon": c.point.position.longitude, "acc": float(c.accuracy or 0), "src": "windows", "at": int(time.time() * 1000)}
        return asyncio.run(asyncio.wait_for(go(), timeout))
    except Exception as e:
        log.info("Windows location unavailable: %s", e)
        return None


def _ip_location(timeout):
    import requests
    for url, f in (("https://ipapi.co/json/", lambda j: (j.get("latitude"), j.get("longitude"), j.get("city"))),
                   ("http://ip-api.com/json/", lambda j: (j.get("lat"), j.get("lon"), j.get("city")))):
        try:
            j = requests.get(url, timeout=timeout, headers=UA).json()
            lat, lon, city = f(j)
            if lat is not None and lon is not None:
                return {"lat": float(lat), "lon": float(lon), "acc": 40000.0, "src": "ip", "city": city or "", "at": int(time.time() * 1000)}
        except Exception as e:
            log.info("IP location via %s failed: %s", url, e)
    return None


def _phone_cached(max_age_s: float):
    """The last position the phone pushed by itself ("loc" frames while it shares with the PC), when recent enough."""
    try:
        from Backend import link
        m = link.manager()
        for conn in (getattr(m, "conns", None) or {}).values() if m is not None else []:
            loc = (getattr(conn, "presence", {}) or {}).get("loc") or {}
            if loc.get("lat") is not None and time.time() * 1000 - float(loc.get("at") or 0) < max_age_s * 1000:
                return {"lat": float(loc["lat"]), "lon": float(loc["lon"]), "acc": float(loc.get("acc") or 0), "src": "phone", "at": int(loc.get("at") or 0)}
    except Exception:
        pass
    return None


def phone(timeout: float = 26.0) -> dict:
    """The phone's current position over JARVIS Link ({} when not connected / location off / denied).

    v5.8: a position the phone pushed in the last 45 s is used at once (no round trip); otherwise the phone is asked, with a timeout LONGER than
    the phone's own GPS + network fallback (it used to be 20 s against the phone's 23 s, so slow fixes were lost); if that still fails, the last
    pushed position (up to 15 min old) is returned with its age rather than nothing."""
    cached = _phone_cached(45)
    if cached:
        return cached
    try:
        from Backend import link
        m = link.manager()
        if m is None or not m.phone_connected():
            return _phone_cached(900) or {}
        r = m.tool_on_phone("location", {"fresh": True}, timeout=timeout)
        if r.get("ok") and r.get("lat") is not None:
            return {"lat": float(r["lat"]), "lon": float(r["lon"]), "acc": float(r.get("acc") or 0), "src": "phone", "at": r.get("at") or int(time.time() * 1000)}
        old = _phone_cached(900)
        if old:
            return {**old, "stale": True}
        return {"error": r.get("text") or "The phone didn't share its location."}
    except Exception as e:
        log.info("phone location failed: %s", e)
        return _phone_cached(900) or {}


def best() -> dict:
    p = phone()
    if p.get("lat") is not None:
        return p
    return here()


def distance_km(a_lat, a_lon, b_lat, b_lon) -> float:
    r = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dp, dl = p2 - p1, math.radians(b_lon - a_lon)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def maps_link(lat, lon, label: str = "") -> str:
    from urllib.parse import quote
    if label:
        return f"https://www.google.com/maps/search/?api=1&query={quote(label)}%20{lat:.6f},{lon:.6f}"
    return f"https://www.google.com/maps/search/?api=1&query={lat:.6f},{lon:.6f}"


def reverse(lat, lon, timeout: float = 6.0) -> str:
    """A short address for a position (OpenStreetMap Nominatim), or ''."""
    try:
        import requests
        j = requests.get("https://nominatim.openstreetmap.org/reverse", params={"lat": lat, "lon": lon, "format": "jsonv2", "zoom": 17},
                         headers=UA, timeout=timeout).json()
        a = j.get("address") or {}
        parts = [a.get("road") or a.get("neighbourhood") or a.get("suburb"), a.get("suburb") if a.get("road") else None,
                 a.get("city") or a.get("town") or a.get("village") or a.get("county")]
        out = ", ".join(dict.fromkeys(p for p in parts if p))
        return out or (j.get("display_name") or "")[:120]
    except Exception as e:
        log.info("reverse geocoding failed: %s", e)
        return ""


def geocode(place: str, timeout: float = 6.0) -> dict:
    """'Koramangala, Bengaluru' -> {"lat", "lon", "name"} or {}."""
    try:
        import requests
        j = requests.get("https://nominatim.openstreetmap.org/search", params={"q": place, "format": "jsonv2", "limit": 1}, headers=UA, timeout=timeout).json()
        if j:
            return {"lat": float(j[0]["lat"]), "lon": float(j[0]["lon"]), "name": j[0].get("display_name", place)}
    except Exception as e:
        log.info("geocoding failed: %s", e)
    return {}


# ================================================================================================ live location groups (E2E)
def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))
    return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"


def normalize(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch in ALPHABET)


def derive(code: str):
    """(group id hex32, 32-byte key) for an invite code."""
    c = normalize(code)
    if len(c) != CODE_LEN:
        raise ValueError("A group code has 12 letters and digits, like 7KQ4-M2XP-9RTA.")
    out = hashlib.pbkdf2_hmac("sha256", c.encode("ascii"), SALT, PBKDF2_ROUNDS, 48)
    return out[:16].hex(), out[16:]


def member_id(device_id: str, gid: str) -> str:
    return hashlib.sha256(f"{device_id}|{gid}".encode("utf-8")).hexdigest()[:16]


def seal(key: bytes, gid: str, payload: dict, nonce: bytes = None) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    nonce = nonce or os.urandom(12)
    ct = AESGCM(key).encrypt(nonce, json.dumps(payload, separators=(",", ":")).encode("utf-8"), gid.encode("ascii"))
    return base64.b64encode(nonce + ct).decode("ascii")


def open_blob(key: bytes, gid: str, blob: str) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    raw = base64.b64decode(blob)
    return json.loads(AESGCM(key).decrypt(raw[:12], raw[12:], gid.encode("ascii")).decode("utf-8"))


def server_base() -> str:
    from Backend.core import Server
    return Server.http_base()


class Group:
    """One live location group. Several can exist; the codes are kept in Settings (LocationGroups, sealed like the other secrets)."""

    def __init__(self, code: str, name: str = "", device_id: str = ""):
        self.code = normalize(code)
        self.gid, self.key = derive(code)
        self.name = name or Config.username() or "PC"
        self.me = member_id(device_id or _device_id(), self.gid)

    @classmethod
    def create(cls, name: str = ""):
        return cls(new_code(), name)

    @property
    def pretty_code(self) -> str:
        c = self.code
        return f"{c[:4]}-{c[4:8]}-{c[8:]}"

    def _req(self, method, path, body=None):
        import requests
        base = server_base()
        if not base:
            raise RuntimeError("Set your JARVIS Server URL first (JARVIS_SERVER_URL in .env, or Settings > Phone & server) - live location travels through it.")
        h = {"Content-Type": "application/json"}
        from Backend.core import Server
        tok = Server.relay_token()
        if tok:
            h["X-Jarvis-Token"] = tok
        r = requests.request(method, base + path, data=json.dumps(body) if body is not None else None, headers=h, timeout=10)
        if r.status_code != 200:
            raise RuntimeError(f"The server answered {r.status_code}.")
        return r.json()

    def share(self, pos: dict, minutes: int = 60) -> int:
        payload = {"n": self.name, "lat": round(pos["lat"], 6), "lon": round(pos["lon"], 6), "acc": round(float(pos.get("acc") or 0)),
                   "at": int(pos.get("at") or time.time() * 1000), "src": pos.get("src", ""), "until": int((time.time() + minutes * 60) * 1000)}
        return self._req("POST", f"/api/loc/{self.gid}", {"member": self.me, "blob": seal(self.key, self.gid, payload), "ttl": int(minutes * 60)}).get("members", 0)

    def stop(self):
        self._req("DELETE", f"/api/loc/{self.gid}/{self.me}")

    def _paired_members(self) -> set:
        """v5.9.7: the group ids of this PC's paired phones, so the phone isn't listed twice (it already has its own row)."""
        try:
            from Backend import link
            m = link.manager()
            return {member_id(p["id"], self.gid) for p in (m.store.peers() if m is not None else [])}
        except Exception:
            return set()

    def members(self) -> list:
        out = []
        for m in self._req("GET", f"/api/loc/{self.gid}").get("members", []):
            try:
                p = open_blob(self.key, self.gid, m["blob"])
            except Exception:
                continue                                  # not ours / tampered: ignored
            out.append({"name": p.get("n", "?"), "lat": p.get("lat"), "lon": p.get("lon"), "acc": p.get("acc", 0), "at": p.get("at"),
                        "until": p.get("until"), "me": m.get("member") == self.me, "mine": m.get("member") in self._paired_members()})
        return out


def _device_id() -> str:
    try:
        from Backend import link
        m = link.manager()
        if m is not None:
            return m.store.identity.get("id", "") if isinstance(m.store.identity, dict) else getattr(m.store.identity, "id", "")
    except Exception:
        pass
    v = Config.get("InstallId", "") or secrets.token_hex(8)
    return v


def describe(pos: dict, who: str = "") -> str:
    if not pos or pos.get("lat") is None:
        return pos.get("error") or "I couldn't get a location."
    addr = reverse(pos["lat"], pos["lon"])
    src = {"phone": "from the phone's GPS", "windows": "from Windows location", "ip": "roughly, from the internet connection - can be another city",
           "phone-nearby": "from your phone's GPS on the same Wi-Fi", "city": "the city set in Settings, not an exact position"}.get(pos.get("src"), "")
    acc = f", within about {int(pos['acc'])} m" if pos.get("acc") and pos.get("src") not in ("ip", "city") else ""
    place = addr or f"{pos['lat']:.5f}, {pos['lon']:.5f}"
    return f"{who + ' is' if who else 'You are'} near {place} ({src}{acc})."
