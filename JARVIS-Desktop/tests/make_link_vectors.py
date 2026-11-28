# -*- coding: utf-8 -*-
"""Writes fixed JARVIS Link crypto vectors that JARVIS Android's LinkCryptoTest must reproduce byte for byte.

    python tests/make_link_vectors.py  ->  ../JARVIS-Android/core/src/test/resources/link-vectors.json
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Backend.link import crypto as C        # noqa: E402


def build() -> dict:
    pin, id_i, id_r = "482913", "0123456789abcdef0123456789abcdef", "fedcba9876543210fedcba9876543210"
    x = 0x1d2c3b4a59687786950a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f6
    y = 0x6f5e4d3c2b1a09f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a392817
    a, b = C.Spake2("I", pin, id_i, id_r, scalar=x), C.Spake2("R", pin, id_i, id_r, scalar=y)
    k = a.finish(b.msg)
    link_key = bytes(range(32))
    n_i, n_r = bytes(range(16)), bytes(range(16, 32))
    mac_i, mac_r = C.auth_macs(link_key, id_i, id_r, n_i, n_r)
    k_ir, k_ri = C.session_keys(link_key, n_i, n_r)
    frame = C.seal(k_ir, b'{"t":"ping","ts":1}', b"JL1", nonce=C.counter_nonce(1))
    return {
        "pin": pin, "idI": id_i, "idR": id_r, "x": f"{x:x}", "y": f"{y:x}",
        "w": f"{C.pin_scalar(pin):064x}", "X": a.msg.hex(), "Y": b.msg.hex(), "TT": k["TT"].hex(),
        "Ke": k["Ke"].hex(), "KcA": k["KcA"].hex(), "KcB": k["KcB"].hex(), "macA": C.hmac256(k["KcA"], k["TT"]).hex(),
        "linkKey": link_key.hex(), "nI": n_i.hex(), "nR": n_r.hex(), "authI": mac_i.hex(), "authR": mac_r.hex(),
        "kIR": k_ir.hex(), "kRI": k_ri.hex(), "frame1": C.b64e(frame[12:]),
        "room": C.room_id(link_key), "dev": C.dev_hash(id_i),
        "hkdf": C.hkdf(b"ikm", b"salt", b"info", 42).hex(),
    }


if __name__ == "__main__":
    out = ROOT.parent / "JARVIS-Android" / "core" / "src" / "test" / "resources" / "link-vectors.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(build(), indent=1), encoding="utf-8")
    print("wrote", out)
