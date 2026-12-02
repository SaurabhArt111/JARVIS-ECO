# -*- coding: utf-8 -*-
import json
from pathlib import Path

import pytest

from Backend.ai import Places
from Backend.link import location as L

V = json.loads((Path(__file__).resolve().parents[2] / "docs" / "tests" / "location-vectors.json").read_text(encoding="utf-8"))


def test_group_crypto_vectors():
    gid, key = L.derive(V["code"])
    assert L.normalize("7kq4 m2xp 9rta") == V["normalized"]
    assert gid == V["gid"] and key.hex() == V["key_hex"]
    assert L.member_id(V["device_id"], gid) == V["member"]
    assert L.seal(key, gid, V["payload"], bytes.fromhex(V["nonce_hex"])) == V["blob"]
    assert L.open_blob(key, gid, V["blob"]) == V["payload"]
    with pytest.raises(Exception):
        L.open_blob(key, "0" * 32, V["blob"])                     # bound to its group
    with pytest.raises(ValueError):
        L.derive("SHORT")


def test_codes_are_readable_and_unique():
    codes = {L.new_code() for _ in range(200)}
    assert len(codes) == 200
    for c in codes:
        assert len(L.normalize(c)) == 12 and not set(L.normalize(c)) & set("01OI")


def test_distance():
    assert abs(L.distance_km(12.9716, 77.5946, 13.0827, 80.2707) - 290) < 5     # Bengaluru - Chennai


def test_places_ranking_and_radius(monkeypatch):
    monkeypatch.setattr(L, "best", lambda: {"lat": 12.97, "lon": 77.59, "src": "phone"})
    monkeypatch.setattr(Places.Config, "get", lambda k, d="": "fake" if k == "SerpAPIKey" else d)
    fake = [
        {"title": "Far Arena", "rating": 4.9, "reviews": 900, "price": "₹₹", "price_level": 2, "address": "", "lat": 13.20, "lon": 77.59},      # ~25 km: outside
        {"title": "Pricey Lounge", "rating": 4.7, "reviews": 800, "price": "₹₹₹₹", "price_level": 4, "address": "", "lat": 12.98, "lon": 77.60},
        {"title": "Value Games", "rating": 4.5, "reviews": 700, "price": "₹", "price_level": 1, "address": "", "lat": 12.99, "lon": 77.60},
        {"title": "New Spot", "rating": 5.0, "reviews": 3, "price": "₹", "price_level": 1, "address": "", "lat": 12.975, "lon": 77.595},
    ]
    monkeypatch.setattr(Places, "_serpapi", lambda *a: [dict(x) for x in fake])
    res = Places.search("gamezone with good price for PS games", radius_km=10)
    titles = [i["title"] for i in res["items"]]
    assert "Far Arena" not in titles
    assert titles[0] == "Value Games"                     # good rating, many reviews, cheap - wins "good price"
    assert titles.index("Pricey Lounge") > titles.index("Value Games")
    assert res["cheap"] and res["source"] == "Google Maps"
    text = Places.summary(res, "game zones")
    assert "1. Value Games" in text and "km" in text
    from Backend.core import Followups
    assert Followups.resolve("open the 1st one").startswith("open https://www.google.com/maps/")


def test_price_levels():
    assert Places._price_level("₹₹") == 2 and Places._price_level("$") == 1 and Places._price_level("₹200–400") == 1 and Places._price_level("") == 0


def test_overpass_query_built_for_game_zone(monkeypatch):
    sent = {}

    class R:
        def json(self):
            return {"elements": [{"lat": 12.98, "lon": 77.6, "tags": {"name": "PlayZone", "leisure": "amusement_arcade", "opening_hours": "10:00-22:00"}},
                                 {"lat": 12.98, "lon": 77.6, "tags": {}}]}

    import requests
    monkeypatch.setattr(requests, "post", lambda url, data, timeout, headers: (sent.setdefault("q", data["data"]), R())[1])
    out = Places._overpass("best gamezone for ps games", 12.97, 77.59, 10)
    assert 'amusement_arcade' in sent["q"] and 'around:10000' in sent["q"]
    assert [o["title"] for o in out] == ["PlayZone"]
