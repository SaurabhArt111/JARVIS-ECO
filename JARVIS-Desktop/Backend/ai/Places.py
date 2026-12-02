# -*- coding: utf-8 -*-
"""Places near you: "find the best game zone within 10 km with a good price for PS games".

    search("game zone", radius_km=10, sort="best", price="cheap", near="") -> {"ok", "where", "items": [...], "source"}

Where: the phone's GPS when it is connected (precise), else this PC's location, or a named place ("near Koramangala").
Sources: Google Maps through SerpAPI when a SerpAPI key is set (ratings, reviews, price level, opening hours), otherwise OpenStreetMap (free, no key;
it knows names, addresses and opening hours but has no ratings or prices - Jarvis says so). Results are kept, so "open the 2nd one" works next.
"""
import math
import re

from Backend.core import Config
from Backend.core.Config import log
from Backend.link import location as L

# words -> OpenStreetMap tags (the free fallback)
CATEGORIES = [
    (r"game ?zone|gaming|arcade|playstation|\bps ?[345]?\b|xbox|video ?games?|esports|lan ?(?:cafe|center)", ['leisure"="amusement_arcade', 'shop"="video_games', 'amenity"="internet_cafe', 'leisure"="adult_gaming_centre']),
    (r"cafe|coffee", ['amenity"="cafe']),
    (r"restaurant|food|dinner|lunch|biryani|pizza|burger|dhaba|eat", ['amenity"="restaurant', 'amenity"="fast_food']),
    (r"park|garden", ['leisure"="park', 'leisure"="garden']),
    (r"gym|fitness", ['leisure"="fitness_centre']),
    (r"hospital|clinic|doctor", ['amenity"="hospital', 'amenity"="clinic', 'amenity"="doctors']),
    (r"pharmacy|chemist|medical store|medicine", ['amenity"="pharmacy']),
    (r"\batm\b", ['amenity"="atm']),
    (r"bank", ['amenity"="bank']),
    (r"petrol|fuel|gas station|diesel", ['amenity"="fuel']),
    (r"ev charg|charging station", ['amenity"="charging_station']),
    (r"hotel|stay|lodge", ['tourism"="hotel', 'tourism"="guest_house']),
    (r"mall", ['shop"="mall']),
    (r"supermarket|grocery|kirana", ['shop"="supermarket', 'shop"="convenience']),
    (r"salon|barber|hair", ['shop"="hairdresser', 'shop"="beauty']),
    (r"cinema|movie|theatre|theater", ['amenity"="cinema']),
    (r"bar|pub|brewery", ['amenity"="bar', 'amenity"="pub']),
    (r"bakery|cake", ['shop"="bakery']),
    (r"school|college", ['amenity"="school', 'amenity"="college']),
    (r"temple|church|mosque|gurudwara", ['amenity"="place_of_worship']),
    (r"bowling", ['leisure"="bowling_alley']),
    (r"turf|football|cricket ground|sports", ['leisure"="pitch', 'leisure"="sports_centre']),
]
_CHEAP = re.compile(r"\b(cheap|cheapest|affordable|budget|low price|good price|reasonable|inexpensive|value)\b", re.I)


def _price_level(p) -> int:
    """'₹₹' / '$$' / 'Inexpensive' / '₹200–400' -> 1..4 (0 unknown)."""
    if not p:
        return 0
    s = str(p)
    n = sum(s.count(c) for c in "₹$€£")
    if n:
        return min(4, n)
    m = re.search(r"(\d+)", s.replace(",", ""))
    if m:
        v = int(m.group(1))
        return 1 if v < 300 else 2 if v < 800 else 3 if v < 2000 else 4
    return {"inexpensive": 1, "moderate": 2, "expensive": 3, "very expensive": 4}.get(s.lower(), 0)


def score(it: dict, sort: str, cheap: bool, radius: float) -> float:
    if sort == "near":
        return -it.get("km", 99)
    r, n = it.get("rating") or 0.0, it.get("reviews") or 0
    s = (r * math.log10(n + 10)) if r else 0.5                       # many good reviews beat a few perfect ones
    if cheap and it.get("price_level"):
        s -= (it["price_level"] - 1) * 0.6
    if sort == "cheap" and it.get("price_level"):
        s -= it["price_level"] * 1.5
    s -= 0.15 * (it.get("km", 0) / max(1.0, radius)) * 5             # a little preference for closer places
    return s


def _serpapi(query, lat, lon, radius_km, key):
    from serpapi import GoogleSearch
    zoom = 15 if radius_km <= 2 else 13 if radius_km <= 8 else 12 if radius_km <= 20 else 11
    res = GoogleSearch({"engine": "google_maps", "q": query, "ll": f"@{lat},{lon},{zoom}z", "type": "search", "api_key": key}).get_dict()
    out = []
    for r in res.get("local_results", []) or []:
        g = r.get("gps_coordinates") or {}
        if g.get("latitude") is None:
            continue
        out.append({"title": r.get("title", ""), "rating": float(r.get("rating") or 0) or None, "reviews": int(r.get("reviews") or 0),
                    "price": r.get("price") or "", "price_level": _price_level(r.get("price")), "address": r.get("address", ""), "type": r.get("type", ""),
                    "open": (r.get("operating_hours") or {}).get("today", "") or r.get("hours", ""), "phone": r.get("phone", ""),
                    "website": r.get("website", ""), "lat": g["latitude"], "lon": g["longitude"]})
    return out


def _overpass(query, lat, lon, radius_km):
    import requests
    tags = []
    for pat, t in CATEGORIES:
        if re.search(pat, query, re.I):
            tags += t
    r = int(radius_km * 1000)
    parts = [f'nwr["{t}"](around:{r},{lat},{lon});' for t in dict.fromkeys(tags)]
    word = re.sub(r"[^\w ]", "", re.sub(r"\b(best|good|nice|near|nearby|me|my|the|a|an|place|places|shop|shops|store|area|with|for|in|of)\b", " ", query, flags=re.I)).strip()
    if word and not tags:
        parts.append(f'nwr["name"~"{re.escape(word.split()[0])}",i](around:{r},{lat},{lon});')
    if not parts:
        return []
    q = f"[out:json][timeout:20];({''.join(parts)});out center 60;"
    j = None
    for url in ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter"):
        try:
            j = requests.post(url, data={"data": q}, timeout=25, headers=L.UA).json()
            break
        except Exception as e:
            log.info("Overpass %s failed: %s", url, e)
    out = []
    for e in (j or {}).get("elements", []):
        t = e.get("tags") or {}
        if not t.get("name"):
            continue
        la, lo = e.get("lat") or (e.get("center") or {}).get("lat"), e.get("lon") or (e.get("center") or {}).get("lon")
        if la is None:
            continue
        addr = ", ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street"), t.get("addr:suburb") or t.get("addr:city")) if x)
        out.append({"title": t["name"], "rating": None, "reviews": 0, "price": "", "price_level": 0, "address": addr,
                    "type": next((v for k, v in t.items() if k in ("amenity", "leisure", "shop", "tourism")), ""), "open": t.get("opening_hours", ""),
                    "phone": t.get("phone") or t.get("contact:phone", ""), "website": t.get("website", ""), "lat": la, "lon": lo})
    return out


def search(what: str, radius_km: float = 5.0, sort: str = "best", price: str = "", near: str = "", limit: int = 6) -> dict:
    what = (what or "").strip()
    if not what:
        return {"ok": False, "text": "What kind of place should I look for?"}
    radius_km = max(0.3, min(50.0, float(radius_km or 5)))
    if near:
        pos = L.geocode(near)
        where = near
    else:
        pos = L.best()
        where = {"phone": "your phone's location", "windows": "this PC's location", "ip": "your approximate location"}.get(pos.get("src"), "you")
    if not pos or pos.get("lat") is None:
        return {"ok": False, "text": (pos or {}).get("error") or "I couldn't find out where you are. Turn on location on your phone (or in Windows), or tell me a place: 'near MG Road'."}
    lat, lon = pos["lat"], pos["lon"]
    key = Config.get("SerpAPIKey", "")
    source, items = "OpenStreetMap", []
    if key:
        try:
            items, source = _serpapi(what, lat, lon, radius_km, key), "Google Maps"
        except Exception as e:
            log.warning("SerpAPI maps failed (%s) - using OpenStreetMap", e)
    if not items:
        items, source = _overpass(what, lat, lon, radius_km), "OpenStreetMap"
    for it in items:
        it["km"] = round(L.distance_km(lat, lon, it["lat"], it["lon"]), 1)
        it["url"] = L.maps_link(it["lat"], it["lon"], it["title"])
    items = [it for it in items if it["km"] <= radius_km * 1.05]
    cheap = bool(_CHEAP.search(f"{what} {price}")) or (price or "").lower() in ("cheap", "low", "budget")
    sort = (sort or "best").lower()
    items.sort(key=lambda it: score(it, sort, cheap, radius_km), reverse=True)
    items = items[:limit]
    try:
        from Backend.core import Followups
        Followups.remember_list("places", [{"title": it["title"], "url": it["url"]} for it in items])
    except Exception:
        pass
    return {"ok": True, "where": where, "source": source, "items": items, "radius_km": radius_km, "pos": pos, "cheap": cheap}


def summary(res: dict, what: str) -> str:
    if not res.get("ok"):
        return res.get("text", "I couldn't search for places.")
    items = res["items"]
    if not items:
        return f"I found no {what} within {res['radius_km']:g} km of {res['where']} on {res['source']}. Try a bigger radius."
    lines = []
    for i, it in enumerate(items, 1):
        bits = [f"{it['km']} km"]
        if it.get("rating"):
            bits.append(f"{it['rating']}★ ({it['reviews']})")
        if it.get("price"):
            bits.append(it["price"])
        if it.get("open"):
            bits.append(str(it["open"])[:40])
        lines.append(f"{i}. {it['title']} - " + ", ".join(bits) + (f" - {it['address']}" if it.get("address") else ""))
    note = "" if res["source"] == "Google Maps" else " OpenStreetMap has no ratings or prices; add a SerpAPI key in Settings for Google Maps ratings."
    return (f"{what.title()} within {res['radius_km']:g} km of {res['where']} ({res['source']}):\n" + "\n".join(lines) +
            f"\nSay 'open the 2nd one' for directions.{note}")
