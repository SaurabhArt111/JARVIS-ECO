# -*- coding: utf-8 -*-
"""Cryptography of JARVIS Link (docs/LINK_PROTOCOL.md §4-6), identical to JARVIS Android's core/link/LinkCrypto.kt.

* SPAKE2 over P-256 turns the 6-digit PIN into a strong shared key. Someone listening on the Wi-Fi learns nothing about the PIN.
  An attacker in the middle gets exactly one guess per pairing attempt, and the PIN window closes after 5 wrong tries.
* HKDF-SHA256 derives keys, HMAC-SHA256 proves possession, AES-256-GCM (package `cryptography`) seals every frame.

The P-256 arithmetic is plain Python (Jacobian coordinates). Pairing runs it a handful of times, so speed is no concern, and this
avoids needing a library that exposes raw point maths.
"""
import base64
import hashlib
import hmac
import os
import secrets
import struct

# ---------------------------------------------------------------------------------------------------------------- P-256
P = 0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A = P - 3
B = 0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
N = 0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G = (0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296, 0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)
M_HEX = "02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f"
N_HEX = "03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49"


class LinkCryptoError(Exception):
    pass


def on_curve(pt) -> bool:
    if pt is None:
        return False
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


def _to_jac(pt):
    return (pt[0], pt[1], 1) if pt is not None else (0, 1, 0)


def _from_jac(j):
    x, y, z = j
    if z == 0:
        return None
    zi = pow(z, -1, P)
    zi2 = zi * zi % P
    return (x * zi2 % P, y * zi2 * zi % P)


def _jdouble(j):
    x, y, z = j
    if z == 0 or y == 0:
        return (0, 1, 0)
    ysq = y * y % P
    s = 4 * x * ysq % P
    zz = z * z % P
    m = 3 * (x - zz) * (x + zz) % P                     # a = -3
    nx = (m * m - 2 * s) % P
    ny = (m * (s - nx) - 8 * ysq * ysq) % P
    nz = 2 * y * z % P
    return (nx, ny, nz)


def _jadd(p, q):
    if p[2] == 0:
        return q
    if q[2] == 0:
        return p
    x1, y1, z1 = p
    x2, y2, z2 = q
    z1z1, z2z2 = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2z2 % P, x2 * z1z1 % P
    s1, s2 = y1 * z2 * z2z2 % P, y2 * z1 * z1z1 % P
    if u1 == u2:
        return _jdouble(p) if s1 == s2 else (0, 1, 0)
    h, r = (u2 - u1) % P, (s2 - s1) % P
    hh = h * h % P
    hhh = h * hh % P
    v = u1 * hh % P
    nx = (r * r - hhh - 2 * v) % P
    ny = (r * (v - nx) - s1 * hhh) % P
    nz = h * z1 * z2 % P
    return (nx, ny, nz)


def mul(k: int, pt):
    k %= N
    acc, base = (0, 1, 0), _to_jac(pt)
    while k:
        if k & 1:
            acc = _jadd(acc, base)
        base = _jdouble(base)
        k >>= 1
    return _from_jac(acc)


def add(p1, p2):
    return _from_jac(_jadd(_to_jac(p1), _to_jac(p2)))


def neg(pt):
    return None if pt is None else (pt[0], (-pt[1]) % P)


def encode(pt) -> bytes:
    if pt is None:
        raise LinkCryptoError("point at infinity")
    return b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")


def decode(data: bytes):
    if len(data) == 65 and data[0] == 4:
        pt = (int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:], "big"))
    elif len(data) == 33 and data[0] in (2, 3):
        x = int.from_bytes(data[1:], "big")
        y = pow((x * x * x + A * x + B) % P, (P + 1) // 4, P)
        if (y & 1) != (data[0] & 1):
            y = P - y
        pt = (x, y)
    else:
        raise LinkCryptoError("bad point encoding")
    if not on_curve(pt):
        raise LinkCryptoError("point not on the curve")
    return pt


M = decode(bytes.fromhex(M_HEX))
NPT = decode(bytes.fromhex(N_HEX))

# ---------------------------------------------------------------------------------------------------------------- KDF / MAC


def sha256(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def hmac256(key: bytes, msg: bytes) -> bytes:
    return hmac.new(key, msg, hashlib.sha256).digest()


def hkdf(ikm: bytes, salt: bytes, info: bytes, length: int) -> bytes:
    prk = hmac256(salt or b"\x00" * 32, ikm)
    out, t, i = b"", b"", 1
    while len(out) < length:
        t = hmac256(prk, t + info + bytes([i]))
        out += t
        i += 1
    return out[:length]


def ct_equal(a: bytes, b: bytes) -> bool:
    return hmac.compare_digest(a, b)


def pin_scalar(pin: str) -> int:
    return int.from_bytes(sha256(b"JARVIS-LINK-PIN-v1" + pin.encode("ascii")), "big") % N


def _lp(b: bytes) -> bytes:
    return struct.pack("<Q", len(b)) + b


class Spake2:
    """One side of a SPAKE2 run. role 'I' (initiator, sends X with M) or 'R' (responder, sends Y with N)."""

    def __init__(self, role: str, pin: str, id_i: str, id_r: str, scalar: int = None):
        if role not in ("I", "R"):
            raise ValueError("role must be I or R")
        self.role, self.id_i, self.id_r = role, id_i, id_r
        self.w = pin_scalar(pin)
        self.s = scalar if scalar is not None else secrets.randbelow(N - 1) + 1
        mine = M if role == "I" else NPT
        self.msg = encode(add(mul(self.s, G), mul(self.w, mine)))

    def finish(self, peer_msg: bytes) -> dict:
        """-> {'Ke','KcA','KcB','TT'} (KcA = initiator's confirmation key)."""
        peer = decode(peer_msg)
        theirs = NPT if self.role == "I" else M
        k = mul(self.s, add(peer, neg(mul(self.w, theirs))))
        if k is None:
            raise LinkCryptoError("bad key share")
        x_msg, y_msg = (self.msg, peer_msg) if self.role == "I" else (peer_msg, self.msg)
        if len(x_msg) != 65:
            x_msg = encode(decode(x_msg))
        if len(y_msg) != 65:
            y_msg = encode(decode(y_msg))
        tt = (_lp(self.id_i.encode()) + _lp(self.id_r.encode()) + _lp(x_msg) + _lp(y_msg) + _lp(encode(k)) + _lp(self.w.to_bytes(32, "big")))
        okm = hkdf(sha256(tt), b"\x00" * 32, b"JARVIS-LINK-PAIR-v1", 96)
        return {"Ke": okm[:32], "KcA": okm[32:64], "KcB": okm[64:96], "TT": tt}


# ---------------------------------------------------------------------------------------------------------------- AEAD
def _aesgcm(key: bytes):
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as e:                       # pragma: no cover - listed in requirements.txt
        raise LinkCryptoError("The 'cryptography' package is missing (pip install cryptography).") from e
    return AESGCM(key)


def seal(key: bytes, plaintext: bytes, aad: bytes, nonce: bytes = None) -> bytes:
    """nonce ‖ ciphertext ‖ tag (random nonce unless given)."""
    nonce = nonce or os.urandom(12)
    return nonce + _aesgcm(key).encrypt(nonce, plaintext, aad)


def open_sealed(key: bytes, blob: bytes, aad: bytes) -> bytes:
    if len(blob) < 28:
        raise LinkCryptoError("sealed data too short")
    try:
        return _aesgcm(key).decrypt(blob[:12], blob[12:], aad)
    except Exception as e:
        raise LinkCryptoError("could not open sealed data") from e


def counter_nonce(n: int) -> bytes:
    return b"\x00\x00\x00\x00" + struct.pack(">Q", n)


def b64e(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def b64d(s: str) -> bytes:
    return base64.b64decode(s.encode("ascii"), validate=True)


# ---------------------------------------------------------------------------------------------------------------- auth / ids
def auth_macs(link_key: bytes, id_i: str, id_r: str, n_i: bytes, n_r: bytes):
    body = id_i.encode() + id_r.encode() + n_i + n_r
    return hmac256(link_key, b"JL1-I" + body), hmac256(link_key, b"JL1-R" + body)


def session_keys(link_key: bytes, n_i: bytes, n_r: bytes):
    okm = hkdf(link_key, n_i + n_r, b"JARVIS-LINK-SESSION-v1", 64)
    return okm[:32], okm[32:]


def room_id(link_key: bytes) -> str:
    return hmac256(link_key, b"JL1-ROOM")[:16].hex()


def dev_hash(device_id: str) -> str:
    return sha256(device_id.encode())[:8].hex()


def new_device_id() -> str:
    return secrets.token_hex(16)


def new_pin() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"
