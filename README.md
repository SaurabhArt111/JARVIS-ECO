# JARVIS: Desktop + Android + Server

Three parts that work as one assistant:

| Folder | What | Language |
|---|---|---|
| `JARVIS-Desktop/` | The PC assistant (v5.5): island, voice, local and cloud AI, window control. Now also the **Brain** and the **Phone** page | Python 3.10+ / PyQt5 (Windows first) |
| `JARVIS-Android/` | The phone assistant (v0.3.0): voice, lock screen, island, tools. Now also **Home**, **Brain** and **PC link** | Kotlin (`:core` pure JVM + `:app` Android framework, no AndroidX) |
| `JARVIS-Server/` | One Node server: the Link relay (used only when PC and phone are **not** on the same network), crash/issue reports with a super-admin panel (`/admin`), encrypted live-location groups. Also a LAN dev server | Node.js 18+ |
| `docs/` | The shared contracts both apps follow: `LINK_PROTOCOL.md`, `BRAIN.md`, and the shared test tables in `docs/tests/` | |

```
              same Wi-Fi: direct, encrypted (preferred)
   ┌──────────── ws://<pc>:47800/link ─────────────┐
   │      UDP 47801 discovery · PIN pairing        │
JARVIS Android ──── wss://server/ws ──── JARVIS Desktop
   │     (JARVIS-Server forwards ciphertext only;     │
   │      also crash reports + /admin + live location)│
   │       (relay forwards ciphertext only)        │
   └── Brain vault ◄──────── sync ────────► Brain vault (Obsidian)
```

## What's new in this update (Desktop 5.5 · Android 0.3.0 · Server 2.0)

### Fixed
* **"call XYZ" on the PC with the phone paired said "no option".** The PC now has a `phone` tool and hands calls, SMS, WhatsApp messages and calls,
  and anything said "on my phone" to the phone. More phrasings are recognised ("make a call to…", "give Rahul a call", "WhatsApp video call…").
* **"hi" sent a WhatsApp message.** Message and call tools now run only when your words actually ask for a message or call (an intent guard on every tool call).
* **Phone shows "not connected".** The PC page now detects when **Windows Firewall** blocks the link and offers an "Allow through firewall" button. The phone
  has a **Test connection** card that says exactly what fails (wrong Wi-Fi, firewall, JARVIS not running, server unreachable), and it reconnects whenever
  you open the app.
* **Android 13+ "Restricted setting"** for notification access and accessibility (sideloaded apps): JARVIS explains it and opens App info, where you allow it.
* **`llama-server.exe` "Bad Image" (0xC0E90002).** That is Windows **Smart App Control** blocking the unsigned llama.cpp DLL. The "Bad Image" error box
  no longer pops up (Windows may still show its own Smart App Control notice). Jarvis notices the block, says so in the app, and uses Ollama (signed)
  when it is installed.
* **Bottom tabs under the gesture bar** (HyperOS/MIUI): the inset now also counts the gesture zone. In landscape the tabs become a side rail.

### New
* **Fast offline voice on both** (sherpa-onnx, C++): "Hey Jarvis" keyword spotter (17 MB, nothing is transcribed until it hears its name), Moonshine
  speech recognition (0.15 s for a 3 s command here), and the Piper **"Alan"** voice (≈15× faster than real time). The PC and the phone use the same
  engine and models, so they sound and hear alike. They download by themselves (PC: first start; phone: on Wi-Fi), and the old engines stay as fallback.
* **Walls with Ear.** Listen live through the other device's microphone, like a one-way call: "turn on my phone's mic and play it here", "listen to my
  PC", "stop listening". It runs over the encrypted link (direct or through the server). The device being listened to decides (Ask / Allow / Off) and
  always shows that its microphone is live.
* **Live location**, like WhatsApp: "share my location for 2 hours", "where is my phone located", "where am I", "stop sharing". Groups of 2–20 people
  join with a code, end-to-end encrypted through JARVIS-Server. If location is off, Jarvis opens the switch for you, because Android doesn't let an app
  turn it on silently.
* **Nearby places with radius, price and rating:** "find the best game zone within 10 km with a good price for PS games". It uses Google Maps ratings
  and prices when a SerpAPI key is set, otherwise OpenStreetMap. Then "open the 2nd one" gives directions.
* **Follow-ups and multi-step:** "find the best songs of Alan Walker and play the 4th"; "call him", "message her that…", "send it to Priya" (sends what
  Jarvis just wrote). It's deterministic, so it works with a small local model or none, and both apps check against the same table
  (`docs/tests/followup_cases.json`).
* **WhatsApp voice and video calls** from the phone, after you confirm.
* **Split screen and floating windows:** "open YouTube in split screen", "open Calculator in a floating window" on the phone (where the phone supports it)
  and on the PC (a small window that stays on top in the corner).
* **Rotation.** The phone app works in landscape, and the **Dynamic Island stays at the camera** (or wherever you put it) when you rotate. It becomes a
  slim pill on that edge and opens upright beside it.
* **Crashes:** each app writes a report, **restarts itself** (PC: a tiny watchdog that also catches freezes; phone: the alarm service brings back the wake
  word, link and island; server: a supervisor), and sends reports to your server.
* **JARVIS-Server** (was JARVIS-Relay) now has a **super-admin panel** at `/admin` with every report from every device, stack traces, logs,
  resolve/delete, server events and restarts. See `JARVIS-Server/README.md`.

### Your questions
* **auto-py-to-exe: do I add the Backend folder?** No. Python code (`Backend/`, `Frontend/GUI/`) is found and compiled into the exe automatically. Only
  data folders go into "Additional files": `Frontend/Icons`, `Frontend/Graphics`, `Frontend/Voice`. Easiest is `auto_py_to_exe.bat`, which fills in every
  setting (including the new voice engine's DLLs, which need "collect all: sherpa_onnx"), or `build_exe.bat`, which skips the GUI. Never add `.env`.
  "One Directory" starts faster than "One File" and is less often flagged by antivirus.
* **Kotlin or C/C++/C#?** Kotlin stays for the app, because Android's APIs (calls, notifications, overlays, permissions) are Kotlin/Java. The heavy,
  latency-critical part, the voice, now runs in **C++** (sherpa-onnx + ONNX Runtime) through JNI on Android and through Python bindings on the PC. That's
  the same split Google and Apple use. One honest limit: a wake word with **no microphone running at all** ("Hey Google" on a locked phone) needs a DSP
  hotword that only system apps can use. JARVIS listens with a tiny, low-power keyword model in a foreground service, which is the closest any regular
  app can get.

## Earlier (Brain, Link, providers)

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

**JARVIS-Server (optional; for away from home, crash reports, the admin panel and live location):** see `JARVIS-Server/README.md`. On one machine, `npm install && npm run lan` is enough for testing; the admin password is printed on first start.
For use from anywhere, deploy it behind HTTPS and put `wss://…/ws` (and the token) into both apps.

## What was verified (and what wasn't)

| Check | Result |
|---|---|
| Android `:core` JVM tests | **729 pass**. New: bzip2/tar (also against the real 20 MB voice pack), follow-ups (shared table), mu-law and live-location crypto (vectors shared with Python), island rotation (+3000 random layouts), WhatsApp call flow. The 40 tests of the removed ONNX Runtime wake engine are gone with it |
| Android `:app` compiled against the real API 36 `android.jar` (including the vendored sherpa-onnx Kotlin API) + resource/manifest checks | **pass** |
| Desktop tests | **89 pass**: crash reports + watchdog restart (real child process), follow-ups, places ranking, location crypto vectors, mu-law vectors, intent guard, Link, Brain |
| Voice round trip on this machine (`JARVIS_VOICE_MODELS=… pytest tests/test_voice_sherpa.py`) | **pass**: Piper speaks → keyword spotter wakes on "Hey Jarvis" (not on ordinary speech) → Moonshine transcribes the command |
| Live cross-language end-to-end (Kotlin phone ⇄ Python PC through JARVIS-Server) | **pass** |
| JARVIS-Server tests | **11 pass**: relay, reports, admin sign-in + CSRF guard, password change, location groups, and the supervisor bringing a killed server back |
| On a real phone / Windows PC | **Not run here** (no emulator, no Windows, Gradle can't download here). Build in Android Studio: the first build downloads the sherpa-onnx native libraries (~46 MB, task `fetchSherpaLibs`). |

## Security notes
* Your uploaded `JARVIS-Desktop/.env` contained real API keys. It is **not** in this package. **Rotate those keys.** Jarvis keeps keys in the hidden,
  DPAPI-sealed `JarvisData\config.env` anyway.
* Link keys: DPAPI-sealed on the PC, Keystore-encrypted on the phone. Pairing works on the LAN only.
* The other device may refuse requests ("Let … control this PC/phone" switch on each side). Nothing is deleted by voice on either side.
