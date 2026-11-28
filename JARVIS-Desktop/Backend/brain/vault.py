# -*- coding: utf-8 -*-
"""The Brain vault: Jarvis' long-term memory as Obsidian-compatible Markdown notes (docs/BRAIN.md).

    People/Rahul.md        ---\\nid: ...\\ntype: person\\naliases: [my brother]\\n...\\n---\\n# Rahul\\n- Relation: user's brother\\n- Lives in [[Pune]]\\n

Plain files, so the user can open the folder in Obsidian, read and edit everything, and back it up. `.jarvis/index.json` keeps the content hash
and revision of every note (to notice edits made outside Jarvis and to sync with the phone) and tombstones of notes the user deleted.
Nothing here is ever deleted by voice: `delete()` is only called by the Brain page after the user confirms.

The serialisation is byte-for-byte the same as JARVIS Android's `core/brain/Vault.kt` (the hash is compared during sync).
"""
import datetime as dt
import hashlib
import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

FOLDERS = {"person": "People", "place": "Places", "project": "Projects", "fact": "Facts", "preference": "Facts", "command": "Commands",
           "device": "Devices", "topic": "Topics", "event": "Topics", "daily": "Daily"}
TYPES = tuple(FOLDERS)
CORE_KEYS = ("id", "type", "aliases", "tags", "created", "rev", "device")
LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
TOMBSTONE_DAYS = 30
_BAD = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_now() -> str:
    return dt.datetime.now().astimezone().replace(microsecond=0).isoformat()


def safe_name(title: str) -> str:
    t = _BAD.sub("-", (title or "").strip()).strip(" .")
    return (t or "Untitled")[:80]


def _quote(item: str) -> str:
    if item == "" or any(c in item for c in ',[]"') or item != item.strip():
        return '"' + item.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return item


def fmt_list(items) -> str:
    return "[" + ", ".join(_quote(str(i)) for i in items) + "]"


def parse_list(v: str) -> list:
    v = v.strip()
    if not (v.startswith("[") and v.endswith("]")):
        return [v] if v else []
    s, out, cur, q, i = v[1:-1], [], "", False, 0
    started = False
    while i < len(s):
        c = s[i]
        if q:
            if c == "\\" and i + 1 < len(s):
                cur += s[i + 1]
                i += 2
                continue
            if c == '"':
                q = False
            else:
                cur += c
        elif c == '"':
            q, started = True, True
        elif c == ",":
            out.append(cur if started else cur.strip())
            cur, started = "", False
        elif not (c == " " and not cur and not started):
            cur += c
        i += 1
    if cur.strip() or started:
        out.append(cur if started else cur.strip())
    return [x for x in out if x != ""]


def split_frontmatter(text: str):
    """(dict of raw values in order, body). Text without front matter -> ({}, text)."""
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---\n", 4)
    if end < 0:
        if text.endswith("\n---"):
            end = len(text) - 4
        else:
            return {}, text
    fm, body = text[4:end], text[end + 5:]
    data = {}
    for line in fm.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        k, sep, v = line.partition(":")
        if sep and k.strip():
            data[k.strip()] = v.strip()
    return data, body


@dataclass
class Note:
    id: str
    title: str
    type: str = "topic"
    aliases: list = field(default_factory=list)
    tags: list = field(default_factory=list)
    created: str = ""
    rev: int = 0
    device: str = ""
    body: str = ""
    extra: dict = field(default_factory=dict)
    path: str = ""                     # relative, forward slashes

    # ------------------------------------------------------------------ derived
    @property
    def links(self) -> list:
        seen, out = set(), []
        for m in LINK_RE.finditer(self.body):
            t = m.group(1).strip()
            if t and t.lower() not in seen:
                seen.add(t.lower())
                out.append(t)
        return out

    @property
    def facts(self) -> list:
        return [ln[2:].strip() for ln in self.body.split("\n") if ln.startswith("- ") and ln[2:].strip()]

    def names(self) -> list:
        return [self.title] + [a for a in self.aliases if a]

    # ------------------------------------------------------------------ text
    def serialize(self) -> str:
        lines = ["---", f"id: {self.id}", f"type: {self.type}"]
        if self.aliases:
            lines.append(f"aliases: {fmt_list(self.aliases)}")
        if self.tags:
            lines.append(f"tags: {fmt_list(self.tags)}")
        lines += [f"created: {self.created}", f"rev: {self.rev}", f"device: {self.device}"]
        for k, v in self.extra.items():
            lines.append(f"{k}: {v}")
        lines.append("---")
        body = self.body if self.body.endswith("\n") else self.body + "\n"
        return "\n".join(lines) + "\n" + body

    def content_hash(self) -> str:
        return content_hash(self.serialize())

    @staticmethod
    def parse(text: str, path: str = "", fallback_rev: int = 0) -> "Note":
        fm, body = split_frontmatter(text)
        title = ""
        for ln in body.split("\n"):
            if ln.startswith("# "):
                title = ln[2:].strip()
                break
            if ln.strip():
                break
        if not title:
            title = Path(path).stem if path else "Untitled"
            body = f"# {title}\n" + body.lstrip("\n")
        nid = fm.get("id", "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{32}", nid):
            nid = uuid.uuid5(uuid.NAMESPACE_URL, "jarvis-brain:" + (path or title)).hex
        typ = fm.get("type", "").strip().lower()
        if typ not in FOLDERS:
            typ = _type_from_path(path)
        try:
            rev = int(fm.get("rev", "0") or 0)
        except ValueError:
            rev = 0
        extra = {k: v for k, v in fm.items() if k not in CORE_KEYS}
        return Note(id=nid, title=title, type=typ, aliases=parse_list(fm.get("aliases", "")), tags=parse_list(fm.get("tags", "")),
                    created=fm.get("created", ""), rev=rev or fallback_rev, device=fm.get("device", ""), body=body if body.endswith("\n") else body + "\n",
                    extra=extra, path=path)


def content_hash(serialized: str) -> str:
    """Hash of a note's text without the `rev:` and `device:` lines (they change on every sync)."""
    kept = [ln for ln in serialized.split("\n") if not (ln.startswith("rev: ") or ln.startswith("device: "))]
    return hashlib.sha256("\n".join(kept).encode("utf-8")).hexdigest()[:16]


def _type_from_path(path: str) -> str:
    top = (path or "").split("/")[0]
    for t, f in FOLDERS.items():
        if f == top:
            return t
    return "topic"


class Vault:
    def __init__(self, root, device: str = "desktop"):
        self.root = Path(root)
        self.device = device
        self.notes = {}                 # id -> Note
        self._index = {"notes": {}, "deleted": {}}
        self._lock = threading.RLock()
        self.listeners = []             # callbacks(event: str, note_id: str)
        self.scan()

    # ------------------------------------------------------------------ files
    @property
    def _index_path(self) -> Path:
        return self.root / ".jarvis" / "index.json"

    def _load_index(self):
        try:
            d = json.loads(self._index_path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                self._index = {"notes": d.get("notes", {}), "deleted": d.get("deleted", {})}
        except Exception:
            self._index = {"notes": {}, "deleted": {}}

    def _save_index(self):
        try:
            self._index_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._index_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._index, indent=1, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self._index_path)
        except Exception:
            pass

    def scan(self):
        """(Re)load every note. A note whose text changed outside Jarvis (Obsidian) gets rev = its file time."""
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            self._load_index()
            notes = {}
            for p in sorted(self.root.rglob("*.md")):
                rel = p.relative_to(self.root).as_posix()
                if rel.startswith((".jarvis/", ".obsidian/", ".trash/")) or rel == "_Index.md":
                    continue
                try:
                    text = p.read_text(encoding="utf-8")
                    mtime = int(p.stat().st_mtime * 1000)
                except Exception:
                    continue
                n = Note.parse(text, rel, fallback_rev=mtime)
                known = self._index["notes"].get(n.id)
                h = content_hash(text.replace("\r\n", "\n"))
                if known and known.get("hash") != h and n.rev <= int(known.get("rev", 0)):
                    n.rev = max(mtime, int(known.get("rev", 0)) + 1)            # edited outside Jarvis
                if n.id in notes:                                              # a copied file: give the copy its own id
                    n.id = uuid.uuid4().hex
                notes[n.id] = n
                self._index["notes"][n.id] = {"hash": n.content_hash(), "rev": n.rev, "path": rel}
            for nid in list(self._index["notes"]):
                if nid not in notes:
                    self._index["notes"].pop(nid, None)
            cutoff = now_ms() - TOMBSTONE_DAYS * 86_400_000
            self._index["deleted"] = {k: v for k, v in self._index["deleted"].items() if int(v) > cutoff}
            self.notes = notes
            self._save_index()

    def _path_for(self, note: Note) -> str:
        folder = FOLDERS.get(note.type, "Topics")
        base = safe_name(note.title)
        rel, i = f"{folder}/{base}.md", 2
        while True:
            other = next((n for n in self.notes.values() if n.path.lower() == rel.lower() and n.id != note.id), None)
            if other is None:
                return rel
            rel, i = f"{folder}/{base} ({i}).md", i + 1

    def _write(self, note: Note, touch: bool = True):
        if touch:
            note.rev = max(now_ms(), note.rev + 1)
            note.device = self.device
        if not note.created:
            note.created = iso_now()
        old = self.notes.get(note.id)
        new_rel = note.path if (note.path and old and old.title == note.title and old.type == note.type) else self._path_for(note)
        if old and old.path and old.path != new_rel:
            try:
                (self.root / old.path).unlink()
            except OSError:
                pass
        note.path = new_rel
        p = self.root / new_rel
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".md.tmp")
        tmp.write_text(note.serialize(), encoding="utf-8")
        os.replace(tmp, p)
        self.notes[note.id] = note
        self._index["notes"][note.id] = {"hash": note.content_hash(), "rev": note.rev, "path": new_rel}
        self._index["deleted"].pop(note.id, None)
        self._save_index()

    def _emit(self, ev, nid):
        for cb in list(self.listeners):
            try:
                cb(ev, nid)
            except Exception:
                pass

    # ------------------------------------------------------------------ queries
    def all(self) -> list:
        with self._lock:
            return list(self.notes.values())

    def get(self, nid: str):
        return self.notes.get(nid)

    def find(self, name: str, types=None):
        """A note whose title or alias equals `name` (case-insensitive)."""
        k = _norm(name)
        if not k:
            return None
        with self._lock:
            for n in self.notes.values():
                if types and n.type not in types:
                    continue
                if any(_norm(x) == k for x in n.names()):
                    return n
        return None

    def backlinks(self, note: Note) -> list:
        names = {_norm(x) for x in note.names()}
        return [n for n in self.all() if n.id != note.id and any(_norm(l) in names for l in n.links)]

    def graph(self):
        """(nodes, edges): nodes = [{id,title,type,degree}], edges = [(id, id)] for links between existing notes."""
        with self._lock:
            by_name = {}
            for n in self.notes.values():
                for x in n.names():
                    by_name.setdefault(_norm(x), n.id)
            edges, deg = set(), {}
            for n in self.notes.values():
                for l in n.links:
                    t = by_name.get(_norm(l))
                    if t and t != n.id:
                        e = tuple(sorted((n.id, t)))
                        if e not in edges:
                            edges.add(e)
                            deg[e[0]] = deg.get(e[0], 0) + 1
                            deg[e[1]] = deg.get(e[1], 0) + 1
            nodes = [{"id": n.id, "title": n.title, "type": n.type, "degree": deg.get(n.id, 0)} for n in self.notes.values()]
            return nodes, sorted(edges)

    # ------------------------------------------------------------------ changes
    def create(self, title: str, type: str = "topic", facts=(), aliases=(), tags=()) -> Note:
        with self._lock:
            body = f"# {title.strip()}\n" + "".join(f"- {f.strip()}\n" for f in facts if f and f.strip())
            n = Note(id=uuid.uuid4().hex, title=title.strip(), type=type if type in FOLDERS else "topic", aliases=_uniq(aliases), tags=_uniq(tags), body=body)
            self._write(n)
        self._emit("changed", n.id)
        return n

    def save(self, note: Note) -> Note:
        """Store an edited note (title from its heading)."""
        with self._lock:
            fresh = Note.parse(note.serialize(), note.path)
            note.title = fresh.title
            self._write(note)
        self._emit("changed", note.id)
        return note

    def save_text(self, nid: str, text: str) -> Note:
        """The Brain page's editor: the whole file text as the user typed it (front matter optional)."""
        with self._lock:
            old = self.notes.get(nid)
            n = Note.parse(text, old.path if old else "")
            if old:
                n.id, n.created = old.id, n.created or old.created
                fm, _ = split_frontmatter(text)
                if "type" not in fm:
                    n.type = old.type
                if "aliases" not in fm and not fm:
                    n.aliases, n.tags = old.aliases, old.tags
            self._write(n)
        self._emit("changed", n.id)
        return n

    def add_fact(self, title: str, fact: str, type: str = "topic", aliases=(), tags=()) -> tuple:
        """Append '- fact' to the note called `title` (created when missing). Returns (note, added: bool) - a fact already there is not repeated."""
        fact = re.sub(r"\s+", " ", (fact or "").strip()).rstrip(".")
        with self._lock:
            n = self.find(title)
            if n is None:
                n = self.create(title, type, [fact] if fact else [], aliases, tags)
                return n, bool(fact)
            changed = False
            for a in aliases:
                if a and _norm(a) not in {_norm(x) for x in n.names()}:
                    n.aliases.append(a)
                    changed = True
            for t in tags:
                if t and t not in n.tags:
                    n.tags.append(t)
                    changed = True
            added = False
            if fact and _norm(fact) not in {_norm(f) for f in n.facts}:
                n.body = n.body.rstrip("\n") + f"\n- {fact}\n"
                added = changed = True
            if changed:
                self._write(n)
        if changed:
            self._emit("changed", n.id)
        return n, added

    def delete(self, nid: str) -> bool:
        """Only for the Brain page, after the user confirmed. Leaves a tombstone so the phone deletes its copy too."""
        with self._lock:
            n = self.notes.pop(nid, None)
            if n is None:
                return False
            try:
                (self.root / n.path).unlink()
            except OSError:
                pass
            self._index["notes"].pop(nid, None)
            self._index["deleted"][nid] = now_ms()
            self._save_index()
        self._emit("deleted", nid)
        return True

    # ------------------------------------------------------------------ daily log
    def log_line(self, text: str, when: dt.datetime = None, device: str = None):
        when = when or dt.datetime.now()
        title = when.strftime("%Y-%m-%d")
        clean = re.sub(r"\s+", " ", text or "").strip()[:240]
        line = f"{when.strftime('%H:%M')} · {device or self.device} · {clean}"
        with self._lock:
            n = self.find(title, types=("daily",))
            if n is None:
                n = Note(id=uuid.uuid4().hex, title=title, type="daily", body=f"# {title}\n- {line}\n")
            else:
                n.body = n.body.rstrip("\n") + f"\n- {line}\n"
            self._write(n)
        return n

    # ------------------------------------------------------------------ sync (docs/BRAIN.md §5)
    def manifest(self) -> dict:
        with self._lock:
            m = {n.id: [n.rev, n.content_hash()] for n in self.notes.values()}
            for nid, ts in self._index["deleted"].items():
                m[nid] = [int(ts), ""]
            return m

    def export(self, nid: str) -> dict:
        n = self.notes.get(nid)
        if n is None:
            ts = self._index["deleted"].get(nid)
            return {"id": nid, "deleted": True, "rev": int(ts or 0), "hash": "", "path": "", "content": ""}
        return {"id": n.id, "path": n.path, "rev": n.rev, "hash": n.content_hash(), "deleted": False, "content": n.serialize()}

    def wanted_by(self, peer_manifest: dict) -> list:
        """Ids the peer is missing or has older (ties: the bigger hash wins)."""
        mine = self.manifest()
        out = []
        for nid, (rev, h) in mine.items():
            theirs = peer_manifest.get(nid)
            if theirs is None:
                if h:                    # don't advertise tombstones of notes the peer never had
                    out.append(nid)
                continue
            trev, th = int(theirs[0]), str(theirs[1])
            if rev > trev or (rev == trev and h != th and h > th):
                out.append(nid)
        return out

    def apply_remote(self, item: dict) -> str:
        """Store a note from the peer. Returns 'stored' | 'deleted' | 'merged' | 'kept' (ours is newer) | 'bad'."""
        nid = str(item.get("id", "")).lower()
        if not re.fullmatch(r"[0-9a-f]{32}", nid):
            return "bad"
        rev = int(item.get("rev", 0) or 0)
        with self._lock:
            mine = self.notes.get(nid)
            if item.get("deleted"):
                if mine is not None and mine.rev > rev:
                    return "kept"
                if mine is not None:
                    try:
                        (self.root / mine.path).unlink()
                    except OSError:
                        pass
                    self.notes.pop(nid, None)
                    self._index["notes"].pop(nid, None)
                self._index["deleted"][nid] = max(rev, int(self._index["deleted"].get(nid, 0)))
                self._save_index()
                self._emit("deleted", nid)
                return "deleted"
            text = str(item.get("content", ""))
            if not text.startswith("---\n"):
                return "bad"
            n = Note.parse(text, "")
            n.id, n.rev = nid, rev or n.rev
            if mine is not None and mine.type == "daily" and n.type == "daily":
                n.body = merge_daily(mine.body, n.body)
                n.path = mine.path
                n.rev = max(mine.rev, n.rev)
                self._write(n, touch=False)
                self._emit("changed", nid)
                return "merged"
            if mine is not None and (mine.rev > n.rev or (mine.rev == n.rev and mine.content_hash() >= n.content_hash())):
                return "kept"
            if mine is not None:
                n.path = mine.path
            same_daily = self.find(n.title, types=("daily",)) if n.type == "daily" else None
            if same_daily is not None and same_daily.id != nid:        # both devices started today's note: merge into ours
                same_daily.body = merge_daily(same_daily.body, n.body)
                self._write(same_daily, touch=True)
                self._emit("changed", same_daily.id)
                return "merged"
            self._write(n, touch=False)
        self._emit("changed", nid)
        return "stored"

    # ------------------------------------------------------------------ the generated index note
    def write_index_note(self):
        groups = {}
        for n in self.all():
            if n.type != "daily":
                groups.setdefault(FOLDERS.get(n.type, "Topics"), []).append(n.title)
        lines = ["# Jarvis Brain", "", "_Generated by Jarvis. Edit the notes, not this page._", ""]
        for folder in sorted(groups):
            lines.append(f"## {folder}")
            lines += [f"- [[{t}]]" for t in sorted(groups[folder], key=str.lower)]
            lines.append("")
        try:
            (self.root / "_Index.md").write_text("\n".join(lines), encoding="utf-8")
        except OSError:
            pass


def merge_daily(a: str, b: str) -> str:
    """Union of two daily notes' lines, sorted by their HH:MM (stable), heading from `a`."""
    head = a.split("\n", 1)[0] if a.startswith("# ") else "# Day"
    seen, lines = set(), []
    for body in (a, b):
        for ln in body.split("\n"):
            if ln.startswith("- ") and ln not in seen:
                seen.add(ln)
                lines.append(ln)
    lines.sort(key=lambda ln: ln[2:7] if re.match(r"- \d\d:\d\d", ln) else "99:99")
    return head + "\n" + "\n".join(lines) + "\n"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s']", " ", (s or "").lower())).strip()


def _uniq(items) -> list:
    out, seen = [], set()
    for i in items or ():
        k = _norm(i)
        if i and k not in seen:
            seen.add(k)
            out.append(i)
    return out
