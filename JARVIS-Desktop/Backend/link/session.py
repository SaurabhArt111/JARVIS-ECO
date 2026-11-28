# -*- coding: utf-8 -*-
"""One JARVIS Link conversation, without any networking (docs/LINK_PROTOCOL.md §4-6). Mirrors core/link/LinkSession.kt.

    s = LinkSession("R", store, pairing=lambda: window, on_event=cb)     # the PC answering a phone
    out = s.receive(frame_dict)       # -> frames to send back
    s.seal({"t": "clip", "text": "hi"})   # -> {"t":"sec","n":..,"c":..} once s.state == "open"

The same object works on a direct socket and through the relay: the transport only moves the dicts.
Events: on_event("paired", peer) / ("open", peer) / ("message", obj) / ("error", code, text).
"""
import json
import os
import time

from Backend.link import crypto as C

PAIR_TTL_S = 300
PAIR_MAX_FAILS = 5


class PairingWindow:
    """The "Pair a device" window on the responder: a PIN, valid for 5 minutes, closed after 5 wrong tries."""

    def __init__(self, pin: str = None, ttl: float = PAIR_TTL_S, max_fails: int = PAIR_MAX_FAILS, clock=time.monotonic):
        self.pin = pin or C.new_pin()
        self._clock = clock
        self.until = clock() + ttl
        self.fails, self.max_fails = 0, max_fails
        self.paired = None                      # peer dict once a device paired

    @property
    def open(self) -> bool:
        return self.paired is None and self.fails < self.max_fails and self._clock() < self.until

    def fail(self) -> int:
        self.fails += 1
        return max(0, self.max_fails - self.fails)

    def seconds_left(self) -> int:
        return max(0, int(self.until - self._clock()))


class LinkSession:
    def __init__(self, role, store, pin=None, pairing=None, expect_peer=None, on_event=None, rng=os.urandom):
        """role 'I' or 'R'. store: .identity -> {id,name,kind}; .key_for(peer_id) -> bytes|None; .save_pairing(peer, key).
        pin: the PIN typed on this side (initiator pairing). pairing: callable -> PairingWindow|None (responder).
        expect_peer: initiator auth - only accept this responder id."""
        self.role, self.store, self.pin, self.pairing = role, store, pin, pairing
        self.expect_peer, self._on_event, self._rng = expect_peer, on_event or (lambda *a: None), rng
        self.state = "new"                      # new | pairing | authing | open | closed
        self.peer = None
        self._sp = None
        self._keys = None
        self._nonce_me = self._nonce_peer = None
        self._send_key = self._recv_key = None
        self._send_n = 0
        self._recv_n = 0
        self.closed_reason = ""

    @property
    def me(self) -> dict:
        return self.store.identity

    # ------------------------------------------------------------------ helpers
    def _hello(self, mode, **extra):
        return {"t": "hello", "v": 1, "mode": mode, "id": self.me["id"], "name": self.me["name"], "kind": self.me["kind"], **extra}

    def _fail(self, code, text=""):
        self.state = "closed"
        self.closed_reason = code
        self._on_event("error", code, text)
        return [{"t": "error", "code": code, **({"text": text} if text else {})}]

    def _ids(self):
        """(initiator id, responder id)."""
        return (self.me["id"], self.peer["id"]) if self.role == "I" else (self.peer["id"], self.me["id"])

    # ------------------------------------------------------------------ start (initiator)
    def start(self, mode: str):
        assert self.role == "I"
        if mode == "pair":
            if not self.pin:
                raise ValueError("pairing needs the PIN")
            self.state = "pairing"
            return [self._hello("pair")]
        return self._start_auth()

    def _start_auth(self):
        self.state = "authing"
        self._nonce_me = self._rng(16)
        return [self._hello("auth", nonce=self._nonce_me.hex())]

    # ------------------------------------------------------------------ receive
    def receive(self, msg: dict):
        if self.state == "closed" or not isinstance(msg, dict):
            return []
        t = msg.get("t")
        try:
            if t == "error":
                self.state = "closed"
                self.closed_reason = str(msg.get("code", "error"))
                self._on_event("error", self.closed_reason, str(msg.get("text", "")) or str(msg.get("left", "")))
                return []
            if t == "bye":
                self.state = "closed"
                self.closed_reason = "bye"
                self._on_event("error", "bye", str(msg.get("why", "")))
                return []
            if self.state == "open":
                if t == "sec":
                    obj = self._open(msg)
                    self._on_event("message", obj)
                return []
            if t == "hello":
                return self._on_hello(msg)
            if t == "pake1" and self.role == "R":
                return self._on_pake1(msg)
            if t == "pake2" and self.role == "I":
                return self._on_pake2(msg)
            if t == "pake3" and self.role == "R":
                return self._on_pake3(msg)
            if t == "pake4" and self.role == "I":
                return self._on_pake4(msg)
            if t == "auth" and self.role == "R":
                return self._on_auth(msg)
            if t == "auth_ok" and self.role == "I":
                return self._on_auth_ok(msg)
            return []
        except (C.LinkCryptoError, ValueError, KeyError, TypeError) as e:
            return self._fail("protocol", str(e)[:120])

    def _peer_from(self, msg):
        pid = str(msg.get("id", "")).lower()
        if len(pid) != 32 or any(c not in "0123456789abcdef" for c in pid):
            raise ValueError("bad device id")
        return {"id": pid, "name": str(msg.get("name", ""))[:60] or "Device", "kind": str(msg.get("kind", ""))[:16] or "device"}

    def _on_hello(self, msg):
        if int(msg.get("v", 0)) != 1:
            return self._fail("version", "This JARVIS uses a different link version. Update both apps.")
        mode = msg.get("mode")
        peer = self._peer_from(msg)
        if self.role == "R":
            if mode == "pair":
                w = self.pairing() if self.pairing else None
                if w is None or not w.open:
                    return self._fail("not_pairing", "Open 'Pair a device' on the PC first.")
                self.peer, self.state = peer, "pairing"
                return [self._hello("pair")]
            if mode == "auth":
                if self.store.key_for(peer["id"]) is None:
                    return self._fail("not_paired", "This device isn't paired. Pair it again with a PIN.")
                self.peer, self.state = peer, "authing"
                self._nonce_peer = bytes.fromhex(msg["nonce"])
                if len(self._nonce_peer) != 16:
                    raise ValueError("bad nonce")
                self._nonce_me = self._rng(16)
                return [self._hello("auth", nonce=self._nonce_me.hex())]
            return self._fail("protocol", "unknown mode")
        # initiator
        if self.expect_peer and peer["id"] != self.expect_peer:
            return self._fail("wrong_peer", "A different device answered.")
        if mode == "pair" and self.state == "pairing":
            self.peer = peer
            id_i, id_r = self._ids()
            self._sp = C.Spake2("I", self.pin, id_i, id_r)
            return [{"t": "pake1", "X": self._sp.msg.hex()}]
        if mode == "auth" and self.state == "authing":
            self.peer = peer
            key = self.store.key_for(peer["id"])
            if key is None:
                return self._fail("not_paired", "That PC doesn't know this phone any more. Pair again.")
            self._nonce_peer = bytes.fromhex(msg["nonce"])
            if len(self._nonce_peer) != 16:
                raise ValueError("bad nonce")
            mac_i, _ = C.auth_macs(key, self.me["id"], peer["id"], self._nonce_me, self._nonce_peer)
            return [{"t": "auth", "mac": mac_i.hex()}]
        return []

    # ------------------------------------------------------------------ pairing
    def _on_pake1(self, msg):
        if self.state != "pairing":
            return []
        id_i, id_r = self._ids()
        w = self.pairing() if self.pairing else None
        if w is None or not w.open:
            return self._fail("not_pairing", "The pairing window closed.")
        self._sp = C.Spake2("R", w.pin, id_i, id_r)
        self._keys = self._sp.finish(bytes.fromhex(msg["X"]))
        return [{"t": "pake2", "Y": self._sp.msg.hex()}]

    def _on_pake2(self, msg):
        if self.state != "pairing" or self._sp is None:
            return []
        self._keys = self._sp.finish(bytes.fromhex(msg["Y"]))
        return [{"t": "pake3", "mac": C.hmac256(self._keys["KcA"], self._keys["TT"]).hex()}]

    def _on_pake3(self, msg):
        if self.state != "pairing" or self._keys is None:
            return []
        w = self.pairing() if self.pairing else None
        ok = C.ct_equal(bytes.fromhex(msg["mac"]), C.hmac256(self._keys["KcA"], self._keys["TT"]))
        if not ok:
            left = w.fail() if w else 0
            self.state = "closed"
            self.closed_reason = "bad_pin"
            self._on_event("error", "bad_pin", str(left))
            return [{"t": "error", "code": "bad_pin", "left": left}]
        link_key = self._rng(32)
        box = C.seal(self._keys["Ke"], json.dumps({"linkKey": link_key.hex(), **self.me}).encode(), b"JL1-PAIR")
        self.store.save_pairing(self.peer, link_key)
        if w is not None:
            w.paired = dict(self.peer)
        self._on_event("paired", dict(self.peer))
        self.state = "new"                        # the initiator continues with an auth hello on this socket
        return [{"t": "pake4", "mac": C.hmac256(self._keys["KcB"], self._keys["TT"]).hex(), "box": C.b64e(box)}]

    def _on_pake4(self, msg):
        if self.state != "pairing" or self._keys is None:
            return []
        if not C.ct_equal(bytes.fromhex(msg["mac"]), C.hmac256(self._keys["KcB"], self._keys["TT"])):
            return self._fail("bad_peer", "The PC couldn't prove it knows the PIN.")
        inner = json.loads(C.open_sealed(self._keys["Ke"], C.b64d(msg["box"]), b"JL1-PAIR"))
        if str(inner.get("id")) != self.peer["id"]:
            return self._fail("bad_peer", "Pairing data didn't match.")
        key = bytes.fromhex(inner["linkKey"])
        if len(key) != 32:
            raise ValueError("bad link key")
        self.store.save_pairing(self.peer, key)
        self._on_event("paired", dict(self.peer))
        self.expect_peer = self.peer["id"]
        return self._start_auth()

    # ------------------------------------------------------------------ auth
    def _on_auth(self, msg):
        if self.state != "authing":
            return []
        key = self.store.key_for(self.peer["id"])
        mac_i, mac_r = C.auth_macs(key, self.peer["id"], self.me["id"], self._nonce_peer, self._nonce_me)
        if not C.ct_equal(bytes.fromhex(msg["mac"]), mac_i):
            return self._fail("auth_failed", "The keys don't match. Pair the devices again.")
        self._open_keys(key, self._nonce_peer, self._nonce_me)
        out = [{"t": "auth_ok", "mac": mac_r.hex()}]
        self.state = "open"
        self._on_event("open", dict(self.peer))
        return out

    def _on_auth_ok(self, msg):
        if self.state != "authing":
            return []
        key = self.store.key_for(self.peer["id"])
        _, mac_r = C.auth_macs(key, self.me["id"], self.peer["id"], self._nonce_me, self._nonce_peer)
        if not C.ct_equal(bytes.fromhex(msg["mac"]), mac_r):
            return self._fail("auth_failed", "The PC's answer didn't check out. Pair the devices again.")
        self._open_keys(key, self._nonce_me, self._nonce_peer)
        self.state = "open"
        self._on_event("open", dict(self.peer))
        return []

    def _open_keys(self, key, n_i, n_r):
        k_ir, k_ri = C.session_keys(key, n_i, n_r)
        self._send_key, self._recv_key = (k_ir, k_ri) if self.role == "I" else (k_ri, k_ir)
        self._send_n = self._recv_n = 0

    # ------------------------------------------------------------------ secure frames
    def seal(self, obj: dict) -> dict:
        if self.state != "open":
            raise RuntimeError("session not open")
        self._send_n += 1
        blob = C.seal(self._send_key, json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), b"JL1",
                      nonce=C.counter_nonce(self._send_n))
        return {"t": "sec", "n": self._send_n, "c": C.b64e(blob[12:])}

    def _open(self, msg) -> dict:
        n = int(msg["n"])
        if n <= self._recv_n:
            raise C.LinkCryptoError("replayed frame")
        plain = C.open_sealed(self._recv_key, C.counter_nonce(n) + C.b64d(msg["c"]), b"JL1")
        self._recv_n = n
        obj = json.loads(plain.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("frame is not an object")
        return obj
