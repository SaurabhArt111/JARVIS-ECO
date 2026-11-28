# -*- coding: utf-8 -*-
"""This PC's link identity and its paired devices: %LOCALAPPDATA%\\Jarvis\\Data\\Link\\link.json.

Link keys are sealed with Windows DPAPI (Backend.core.Secrets), like the API keys: a copy of the file is useless on another account or PC.
"""
import json
import os
import socket
import threading
import time
from pathlib import Path

from Backend.link import crypto as C


class LinkStore:
    def __init__(self, path: Path, kind: str = "desktop", name: str = None, protect=None, unprotect=None):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._protect = protect or (lambda s: s)
        self._unprotect = unprotect or (lambda s: s)
        self._data = {"device": {}, "peers": {}}
        self._load()
        dev = self._data["device"]
        changed = False
        if not dev.get("id"):
            dev["id"] = C.new_device_id()
            changed = True
        if name and dev.get("name") != name and not dev.get("custom_name"):
            dev["name"] = name
            changed = True
        if not dev.get("name"):
            dev["name"] = (socket.gethostname() or "JARVIS PC")[:40]
            changed = True
        if dev.get("kind") != kind:
            dev["kind"] = kind
            changed = True
        if changed:
            self._save()

    def _load(self):
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                self._data = {"device": d.get("device", {}), "peers": d.get("peers", {})}
        except Exception:
            pass

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    # ------------------------------------------------------------------ identity
    @property
    def identity(self) -> dict:
        d = self._data["device"]
        return {"id": d["id"], "name": d["name"], "kind": d["kind"]}

    def rename(self, name: str):
        with self._lock:
            self._data["device"]["name"] = name.strip()[:40] or self._data["device"]["name"]
            self._data["device"]["custom_name"] = True
            self._save()

    # ------------------------------------------------------------------ pairings
    def key_for(self, peer_id: str):
        p = self._data["peers"].get(peer_id)
        if not p:
            return None
        try:
            k = bytes.fromhex(self._unprotect(p["key"]))
            return k if len(k) == 32 else None
        except Exception:
            return None

    def save_pairing(self, peer: dict, key: bytes):
        with self._lock:
            old = self._data["peers"].get(peer["id"], {})
            self._data["peers"][peer["id"]] = {
                "name": peer.get("name", "Device"), "kind": peer.get("kind", "device"), "key": self._protect(key.hex()),
                "paired_at": int(time.time()), "last_address": old.get("last_address", ""), "allow_control": old.get("allow_control", True),
            }
            self._save()

    def update_peer(self, peer_id: str, **fields):
        with self._lock:
            p = self._data["peers"].get(peer_id)
            if p is None:
                return
            p.update(fields)
            self._save()

    def remove(self, peer_id: str) -> bool:
        with self._lock:
            if self._data["peers"].pop(peer_id, None) is None:
                return False
            self._save()
            return True

    def peers(self) -> list:
        return [{"id": pid, "name": p.get("name", "Device"), "kind": p.get("kind", "device"), "paired_at": p.get("paired_at", 0),
                 "last_address": p.get("last_address", ""), "allow_control": p.get("allow_control", True)}
                for pid, p in self._data["peers"].items()]

    def peer(self, peer_id: str):
        return next((p for p in self.peers() if p["id"] == peer_id), None)
