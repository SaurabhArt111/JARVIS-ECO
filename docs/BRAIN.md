# JARVIS Brain – the shared memory (Obsidian-compatible)

JARVIS remembers people, preferences, facts, projects, places, learned commands and what happened each day as a **vault of
Markdown notes linked with `[[wikilinks]]`**, the same format Obsidian uses. You can open the Desktop vault in Obsidian
(Settings › Brain › "Open in Obsidian") and browse the graph there too, or use JARVIS's own Brain page and graph.

Why notes and links instead of a vector database: a 0.5B–3B local model cannot reliably use a long, unstructured memory.
JARVIS does the remembering in code. Plain rules write the notes, ranked keyword + link search finds them, and the model only
receives a short, fixed-shape list of facts:

```
MEMORY (what you know about the user – use it, never invent more):
- Rahul [person]: user's brother; phone contact "Rahul Sharma"; lives in Pune. Links: Mom, Pune
- Movie mode [command]: when the user says "movie mode" → set volume to 30; open netflix
```

Small models handle this well. Bigger models get the same block, and optionally a "learn from conversation" pass (§6).

## 1. Vault layout

| Folder | `type` | What goes there |
|---|---|---|
| `People/` | person | family, friends, colleagues ("Rahul is my brother") |
| `Places/` | place | home, office, cities |
| `Projects/` | project | ongoing work ("JARVIS Android") |
| `Facts/` | fact, preference | "my favourite colour is blue", "I prefer Brave" |
| `Commands/` | command | learned shortcuts ("when I say movie mode …") |
| `Devices/` | device | paired devices (written by the link) |
| `Topics/` | topic | anything else |
| `Daily/` | daily | `YYYY-MM-DD.md`, one line per request JARVIS handled |
| `_Index.md` | – | generated map of the vault (regenerated, never synced) |

Desktop vault: `%LOCALAPPDATA%\Jarvis\Data\Brain` (setting `BrainPath` overrides). Android vault: app-private `files/brain`
(exportable as a zip). Both sides keep `.jarvis/index.json` (hashes, revisions, tombstones) next to the notes. Obsidian ignores it.

## 2. Note format

```markdown
---
id: 3f9c0d1e8a7b4c2d9e0f1a2b3c4d5e6f
type: person
aliases: [my brother, Rahul Sharma]
tags: [family]
created: 2026-11-28T11:54:00+05:30
rev: 1764311040123
device: desktop
---
# Rahul
- Relation: user's brother
- Phone contact: "Rahul Sharma"
- Lives in [[Pune]]
```

* Front matter is a strict subset of YAML: `key: value` and `key: [a, b, c]` only. Unknown keys are kept as they are.
* `id`: 32 hex chars, never changes. `rev`: epoch milliseconds of the last change (used for sync). `device`: who wrote it last.
* The file name is the title (`/\:*?"<>|` replaced by `-`). Title = first `# ` heading, else the file name.
* Facts are `- ` bullet lines. `[[Title]]` and `[[Title|label]]` are links. Links to missing notes are allowed (Obsidian shows them as unresolved).
* Notes edited outside JARVIS (in Obsidian) are detected by content hash: they get `rev = file modification time` at the next scan.

## 3. Writing memory (deterministic, works offline and with no AI)

Same rules and test table in `Backend/brain/capture.py` and `core/brain/Capture.kt`:

| You say | Note |
|---|---|
| "remember (that) my car is parked on level 2" | `Facts/` fact, or appended to the person/place it mentions |
| "my favourite colour is blue" / "my birthday is 5 June" | `Facts/` preference "Favourite colour: blue" |
| "Rahul is my brother" / "my brother is Rahul" / "my brother's name is Rahul" | `People/Rahul` with relation + alias "my brother" |
| "Rahul lives in Pune" / "Rahul works at Infosys" | bullet on `People/Rahul`, link `[[Pune]]` |
| "call me boss" | preference "Call the user: boss" |
| "when I say movie mode, set volume to 30 and open netflix" | `Commands/Movie mode` with steps |
| "what do you know about Rahul" / "what do you remember about …" | answered from the vault, no AI needed |
| "forget …" | refused: deleting memory is done by the user on the Brain page (same rule as everything else: nothing is deleted by voice) |

Passwords, PINs, OTPs, CVVs and card numbers are never stored ("I won't keep passwords in my memory.").

## 4. Using memory

* **Alias expansion:** "call my brother" → "call Rahul" before routing (also before handover to the phone).
* **Commands:** a request that equals a command's trigger or alias runs its steps in order, each through the normal engine
  (so a step can say "on my phone …" and be handed over).
* **Recall block** for every AI call: top notes by score = 6 × title/alias hit + 3 × tag hit + term frequency in bullets
  (BM25-lite, stop words removed) + 1 for notes linked from a hit; max 5 notes, max `BrainPromptChars` (default 900) characters.
  Notes of type `daily` are only used for "what did I do yesterday / on Monday".
* **Daily log:** each handled request appends `- 11:54 · desktop · "call mom" → Calling Mom on your phone.` to today's note
  (personal text is not written while the phone is locked).

## 5. Sync between Desktop and Android

On every link connection both sides send `brain_manifest` (`{id: [rev, hash]}`), then send the notes the other side is missing
or has with a lower `rev` (`brain_notes`). Ties are broken by hash. Deleted notes (only deletable by the user in the UI) are
kept as tombstones for 30 days and sync as `deleted: true`. `Daily/` notes merge line by line instead of last-writer-wins.

## 6. Learning from conversation (optional)

Setting `BrainAutoLearn` (default Off). After a chat turn, an AI call asks for at most 3 durable facts as JSON lines
`{"title":..,"type":..,"fact":..}`. They are only written if they pass the same secret filter as §3. Deterministic capture
(§3) is always on.
