# JARVIS: Desktop + Android + Relay

Three parts that work as one assistant:

| Folder | What | Language |
|---|---|---|
| `JARVIS-Desktop/` | The PC assistant (v5.4): island, voice, local and cloud AI, window control. Now also the **Brain** and the **Phone** page | Python 3.10+ / PyQt5 (Windows first) |
| `JARVIS-Android/` | The phone assistant (v0.2.0): voice, lock screen, island, tools. Now also **Home**, **Brain** and **PC link** | Kotlin (`:core` pure JVM + `:app` Android framework, no AndroidX) |
| `JARVIS-Relay/` | The bridge used only when PC and phone are **not** on the same network. Also a LAN dev server | Node.js 18+ |
| `docs/` | The shared contracts both apps follow: `LINK_PROTOCOL.md`, `BRAIN.md`, and the shared test tables in `docs/tests/` | |

```
              same Wi-Fi: direct, encrypted (preferred)
   ┌──────────── ws://<pc>:47800/link ─────────────┐
   │      UDP 47801 discovery · PIN pairing        │
JARVIS Android ─────── wss://relay/ws ─────── JARVIS Desktop
   │       (relay forwards ciphertext only)        │
   └── Brain vault ◄──────── sync ────────► Brain vault (Obsidian)
```

## What's new

### 1. The Brain: Obsidian-style memory that small local models can use
* A vault of **Markdown notes linked with `[[wikilinks]]`**: People, Places, Projects, Facts, Commands, Devices and a Daily log.
  The PC's vault opens directly in **Obsidian** (Brain page › "Open in Obsidian").
* Memory is written by **plain rules, not by the model**, so it works offline and with the 0.5B model. Examples:
  "Rahul is my brother", "my favourite colour is blue", "Rahul lives in Pune", "call me boss", "remember my car is on level 2",
  "when I say movie mode, set volume to 30 and open Netflix".
* Questions like "what do you know about Rahul?", "who is my sister?", "what's my favourite food?" and "what did I do yesterday?" are answered from the
  vault, again with no AI needed.
* **"call my brother"** becomes "call Rahul" before anything else runs. A learned command runs its steps in order, and each step can be handed to the
  other device.
* Every AI request gets a short, fixed-shape **MEMORY** block (≤ 900 characters by default), sized for small models.
* Passwords, PINs, OTPs and card numbers are never stored, and nothing is deleted by voice.
* PC and phone **sync** their vaults over the link. Newest wins, deletes travel, and Daily notes merge line by line.
* Optional: "Learn from conversations" lets the AI pick up to 3 durable facts per chat.

### 2. JARVIS Link: PC ⇄ phone
* **PIN pairing on the same Wi-Fi.** The PC shows a 6-digit PIN and the phone types it. It uses SPAKE2, so someone sniffing the Wi-Fi learns nothing,
  and an attacker gets one guess per attempt, with 5 tries per PIN.
* **Local first.** Phone and PC find each other by UDP broadcast and talk directly. Away from home, both meet on your relay. When the phone is back on the
  Wi-Fi, it switches to direct again by itself.
* **End-to-end encrypted.** AES-256-GCM with per-session keys and replay protection. The relay sees only a random room id and ciphertext.
* **Handover both ways.** Say "call Mom", "text Priya…", "ring my phone" or "open YouTube on my phone" to the PC, and the phone does it. Say "snap Chrome
  left", "type…", "lock my laptop" or "open VS Code on my computer" to the phone, and the PC does it. The other device runs the request through its
  own safety rules and lock-screen policy, and answers honestly.
* **Sharing.** Clipboard goes both ways (PC→phone automatically, phone→PC when you open JARVIS, from the Quick Settings tile, or from the share sheet).
  Files go both ways (≤ 512 MB, chunked, SHA-256 checked). You can share contacts, look up phone contacts from the PC, mirror phone notifications to the
  PC island (opt-in), see status (battery, CPU, what's playing), and use find-my-phone.
* **Remote panels.** The PC's Phone page has Ring, Send clipboard, Send file, Find contact and "Run on phone". The phone's PC link and Home screens have
  Play/pause, Volume, Screenshot, Lock PC, Send file and "Run on PC".

### 3. More AI providers on both
Groq, **Google Gemini** (via Google's OpenAI-compatible endpoint), **Cohere** (Chat API v2, now on the PC again), **OpenRouter**, **Mistral**,
**DeepSeek**, **Cerebras**, **Together AI**, any OpenAI-compatible server, Ollama, and Jarvis' own local AI on the PC. Each has its own key. There's a
"Preferred cloud" setting and automatic fallback down the list.

### 4. Android UI
Five tabs: **Home** (greeting, orb, PC card with live status and one-tap actions, today's schedule, memory, shortcuts), Chat, **Brain** (search, filters,
note view and editor, links, backlinks, touch graph), Reminders, Settings (now with PC link, Brain and the new providers). There's also a "Send to PC"
share target and a "Clipboard to PC" Quick Settings tile.

## Quick start

**PC**
```bat
cd JARVIS-Desktop
pip install -r requirements.txt        (adds websockets + cryptography)
python main.py
```
Open **Phone** in the sidebar and press **Pair a phone**. Allow Jarvis on *private networks* when Windows asks, or the phone can't find the PC.

**Phone:** build `JARVIS-Android` in Android Studio (see its README). Open Settings › **PC link**, tap your PC under "Find PCs on this Wi-Fi", type
the PIN, and press **Pair**.

**Relay (optional, for when you're away from home):** see `JARVIS-Relay/README.md`. On one machine, `npm install && npm run lan` is enough for testing.
For use from anywhere, deploy it behind HTTPS and put `wss://…/ws` (and the token) into both apps.

## What was verified (and what wasn't)

| Check | Result |
|---|---|
| Android `:core` JVM tests | **758 pass** (738 before + crypto vectors, handshake, shared handover table, shared memory table, byte-for-byte note format, engine memory/handover, Gemini provider) |
| Android `:app` compiled against the real API 36 `android.jar` + resource/manifest checks + androidTest type-check | **pass** |
| Desktop tests (`JARVIS-Desktop/tests`, new) | **18 pass**: memory, handover table, handshake, real-socket LAN pairing + commands + files + clipboard + Brain sync, wrong-PIN lockout, relay path, Engine integration |
| **Live cross-language end-to-end** (`tests/test_link_e2e.py`): the real Kotlin phone code against the real Python PC code over sockets, first direct, then through the Node relay | **pass**: pairing, commands both ways, tools, contacts, clipboard both ways, files both ways (multi-chunk), Brain sync both ways, relay fallback |
| Relay tests | **5 pass** |
| Desktop pages rendered headless (offscreen Qt) | Phone page and Brain page (editor + graph) render. Screenshots were checked |
| On a real phone / Windows PC | **Not run here.** As before, the Android app has never run on a device in this environment (no emulator), and Gradle can't download here. Build it in Android Studio. |

## Security notes
* Your uploaded `JARVIS-Desktop/.env` contained real API keys. It is **not** in this package. **Rotate those keys.** Jarvis keeps keys in the hidden,
  DPAPI-sealed `JarvisData\config.env` anyway.
* Link keys: DPAPI-sealed on the PC, Keystore-encrypted on the phone. Pairing works on the LAN only.
* The other device may refuse requests ("Let … control this PC/phone" switch on each side). Nothing is deleted by voice on either side.
