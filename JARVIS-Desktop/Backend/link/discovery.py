# -*- coding: utf-8 -*-
"""UDP discovery on port 47801 (docs/LINK_PROTOCOL.md §2): the PC announces itself every 3 s and answers probes from phones.

It also notices a JARVIS Server running in LAN mode on the network (`npm run lan`) so Settings can offer its address.
Plain JSON, no secrets: the beacon says only "a JARVIS PC called X listens on port 47800".
"""
import json
import socket
import threading
import time

DISC_PORT = 47801
PHONE_PORT = 47802          # v5.9.2: phones listen here while JARVIS is open / linked, so the PC can find them and invite them to pair


def broadcast_addresses() -> list:
    """Broadcast addresses of this machine's IPv4 networks (best effort, no extra packages) + the limited broadcast."""
    out = {"255.255.255.255"}
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and a.address and not a.address.startswith("127.") and a.netmask:
                    ip = [int(x) for x in a.address.split(".")]
                    mask = [int(x) for x in a.netmask.split(".")]
                    out.add(".".join(str((ip[i] & mask[i]) | (~mask[i] & 255)) for i in range(4)))
    except Exception:
        pass
    return sorted(out)


def lan_ips() -> list:
    ips = []
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            for a in addrs:
                if a.family == socket.AF_INET and a.address and not a.address.startswith(("127.", "169.254.")):
                    ips.append(a.address)
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            ips.append(s.getsockname()[0])
            s.close()
        except Exception:
            pass
    return ips


class Discovery:
    def __init__(self, identity: callable, port: int, pairing_open: callable, log=None):
        self.identity, self.port, self.pairing_open = identity, port, pairing_open
        self.log = log
        self._stop = threading.Event()
        self._sock = None
        self.relays = {}                     # url -> (name, last_seen)
        self.phones = {}                     # device id -> (addr, last_seen)
        self.found_phones = {}               # v5.9.2: device id -> {"name","model","addr","paired","seen"} (answers to find_phones)
        self._thread = None

    def beacon(self) -> bytes:
        me = self.identity()
        return json.dumps({"jl": 1, "t": "beacon", "id": me["id"], "name": me["name"], "kind": me["kind"], "port": self.port,
                           "pairing": bool(self.pairing_open())}).encode()

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.bind(("", DISC_PORT))
            s.settimeout(0.5)
            self._sock = s
        except OSError as e:
            if self.log:
                self.log.warning("Link discovery could not open UDP %d (%s) - phones can still connect by address", DISC_PORT, e)
            return
        self._thread = threading.Thread(target=self._run, daemon=True, name="link-discovery")
        self._thread.start()

    def stop(self):
        self._stop.set()
        try:
            if self._sock:
                self._sock.close()
        except Exception:
            pass

    def announce(self):
        if not self._sock:
            return
        data = self.beacon()
        for addr in broadcast_addresses():
            try:
                self._sock.sendto(data, (addr, DISC_PORT))
            except OSError:
                pass

    def _run(self):
        next_beacon = 0.0
        while not self._stop.is_set():
            now = time.time()
            if now >= next_beacon:
                self.announce()
                next_beacon = now + 3.0
            try:
                data, addr = self._sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                if self._stop.is_set():
                    break
                time.sleep(0.5)
                continue
            try:
                msg = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(msg, dict) or msg.get("jl") != 1:
                continue
            t = msg.get("t")
            if t == "probe":
                if isinstance(msg.get("id"), str):
                    self.phones[msg["id"]] = (addr[0], now)
                try:
                    self._sock.sendto(self.beacon(), addr)
                except OSError:
                    pass
            elif t == "phone_here" and isinstance(msg.get("id"), str) and len(msg["id"]) <= 64:
                self.found_phones[msg["id"]] = {"name": str(msg.get("name", "Phone"))[:60], "model": str(msg.get("model", ""))[:60], "addr": addr[0],
                                                "paired": bool(msg.get("paired")), "seen": now}
            elif t == "relay" and isinstance(msg.get("url"), str) and msg["url"].startswith(("ws://", "wss://")):
                self.relays[msg["url"][:200]] = (str(msg.get("name", ""))[:60], now)

    # ------------------------------------------------------------------ v5.9.2: the PC looks for phones
    def find_phones(self):
        """Ask every JARVIS phone on this network to say hello (they answer with "phone_here" to our discovery port)."""
        if not self._sock:
            return
        me = self.identity()
        data = json.dumps({"jl": 1, "t": "find_phone", "id": me["id"], "name": me["name"], "port": self.port}).encode()
        for addr in broadcast_addresses():
            try:
                self._sock.sendto(data, (addr, PHONE_PORT))
            except OSError:
                pass

    def phones_seen(self, within: float = 15.0) -> list:
        now = time.time()
        return sorted([dict(v, id=k) for k, v in self.found_phones.items() if now - v["seen"] < within], key=lambda d: d["name"].lower())

    def invite(self, phone_id: str, pin: str) -> bool:
        """Send that one phone (unicast, not broadcast) an invitation to pair with this PC's current PIN; the phone asks its user first."""
        ph = self.found_phones.get(phone_id)
        if not ph or not self._sock:
            return False
        me = self.identity()
        data = json.dumps({"jl": 1, "t": "pair_invite", "id": me["id"], "name": me["name"], "port": self.port, "pin": pin}).encode()
        try:
            for _ in range(3):
                self._sock.sendto(data, (ph["addr"], PHONE_PORT))
            return True
        except OSError:
            return False

    def found_relays(self) -> list:
        now = time.time()
        return [u for u, (_, seen) in self.relays.items() if now - seen < 30]
