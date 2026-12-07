<div align="center">

# J.A.R.V.I.S.

**One personal assistant across your PC and your phone, with a voice that works offline, encrypted pairing, and nothing in the cloud that you didn't choose.**

![Desktop](https://img.shields.io/badge/Desktop-5.7-22D3EE?style=flat-square)
![Android](https://img.shields.io/badge/Android-1.1.0-4C9BFF?style=flat-square)
![Server](https://img.shields.io/badge/Server-2.1-8E8CFF?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![Kotlin](https://img.shields.io/badge/Kotlin-2.0-7F52FF?style=flat-square&logo=kotlin&logoColor=white)
![C++](https://img.shields.io/badge/Voice-C%2B%2B%20(sherpa--onnx)-00599C?style=flat-square&logo=cplusplus&logoColor=white)
![Node](https://img.shields.io/badge/Node.js-18%2B-339933?style=flat-square&logo=nodedotjs&logoColor=white)

[Architecture](#architecture) · [Pairing](#pairing-and-connection) · [Command flow](#how-a-command-travels) · [Barndoor](#barndoor-protocol) · [What's new](#whats-new) · [Quick start](#quick-start) · [Crash safety](#crash-safety) · [Security](#security-model) · [Repository layout](#repository-layout)

</div>

---

## Overview

| Component | What it is | Stack |
|---|---|---|
| **[JARVIS Desktop](JARVIS-Desktop/)** | The PC assistant: Dynamic Island, wake word, local and cloud AI, window and media control, the Brain vault, and the Phone page | Python 3.10+, PyQt5, Windows first |
| **[JARVIS Android](JARVIS-Android/)** | The phone assistant: Gemini-style chat, **JARVIS Live** floating bar, Dynamic Island, lock-screen assistant, calls and messages, Brain, PC link | Kotlin. `:core` is pure JVM (729 unit tests), `:app` uses the Android framework directly (no AndroidX, no XML layouts) |
| **[JARVIS Server](JARVIS-Server/)** | Optional. Link relay for when the devices are on different networks, crash reports with a super-admin panel, encrypted live-location groups | Node.js 18+ |
| **Voice engine** | "Hey Jarvis" keyword spotter, Moonshine speech recognition, Piper "Alan" voice. Same models on both devices | C++ (sherpa-onnx + ONNX Runtime) through JNI (Android) and Python bindings (PC) |
| **[docs/](docs/)** | Shared contracts both apps implement: [`LINK_PROTOCOL.md`](docs/LINK_PROTOCOL.md), [`BRAIN.md`](docs/BRAIN.md), and cross-language test tables in `docs/tests/` | |

> **Why these languages?** Android's system APIs (calls, overlays, notifications, accessibility) are Kotlin/Java, so the app is Kotlin. The part where speed matters, the voice, is **C++** on both devices. Go and Python are not used on Android, because neither can reach those APIs without a Kotlin layer in between.

---

## Architecture

```mermaid
flowchart LR
    subgraph PHONE["📱 JARVIS Android (Kotlin)"]
        direction TB
        UI["UI<br/>Chat · Home · Brain · Settings"]
        LIVE["JARVIS Live<br/>floating bar"]
        ISL_A["Dynamic Island<br/>overlay"]
        ENG_A["Assistant engine<br/>(:core, pure JVM)"]
        VOICE_A["Voice (C++)<br/>KWS · ASR · TTS"]
        TOOLS_A["Phone tools<br/>calls · SMS · WhatsApp · alarms · location"]
        LINK_A["Link client"]
        BRAIN_A[("Brain vault")]
        UI & LIVE & ISL_A --> ENG_A
        VOICE_A <--> ENG_A
        ENG_A --> TOOLS_A
        ENG_A <--> BRAIN_A
        ENG_A <--> LINK_A
    end

    subgraph PC["🖥️ JARVIS Desktop (Python)"]
        direction TB
        GUI["PyQt5 GUI<br/>+ Dynamic Island"]
        ENG_D["Engine + agent loop"]
        VOICE_D["Voice (C++)<br/>KWS · ASR · TTS"]
        TOOLS_D["PC tools<br/>windows · media · apps · files"]
        LINK_D["Link host<br/>ws :47800 · UDP :47801"]
        BRAIN_D[("Brain vault<br/>(Obsidian)")]
        WD["Watchdog<br/>restart + safe mode"]
        GUI --> ENG_D
        VOICE_D <--> ENG_D
        ENG_D --> TOOLS_D
        ENG_D <--> BRAIN_D
        ENG_D <--> LINK_D
        WD -. supervises .-> ENG_D
    end

    subgraph SRV["☁️ JARVIS Server (Node.js, optional)"]
        RELAY["/ws relay<br/>ciphertext only"]
        REP["/api/report<br/>+ /admin panel"]
        LOC["/api/loc<br/>encrypted groups"]
    end

    AI["AI providers<br/>Groq · Gemini · Cohere · OpenRouter · Ollama · local"]

    LINK_A <== "same Wi-Fi: direct, AES-256-GCM" ==> LINK_D
    LINK_A <-. "elsewhere: relayed, still end-to-end encrypted" .-> RELAY
    RELAY <-.-> LINK_D
    ENG_A -. crash reports .-> REP
    ENG_D -. crash reports .-> REP
    TOOLS_A -. live location .-> LOC
    ENG_A -. optional .-> AI
    ENG_D -. optional .-> AI
```

Both apps run the **same assistant design**: a request comes in (voice, text, island, lock screen, or the other device), passes through a safety guard and the Brain (memory), is handled by deterministic rules or by an AI agent with tools, and the reply is delivered as speech plus a visual card. The rules work with **no AI at all**, so calls, reminders, timers, memory and handover keep working offline or with a 0.5B local model.

### Inside the Android app

```mermaid
flowchart TB
    subgraph SURFACES["Surfaces (what you see)"]
        CHAT["Chat screen<br/>greeting · suggestion cards · composer pill"]
        LIVEBAR["Live bar overlay<br/>waveform · transcript · mic · ✕"]
        ISLAND["Island overlay<br/>pill ⇄ card"]
        LOCK["Lock-screen assistant"]
    end
    subgraph SERVICES["Foreground services"]
        LISTEN["AssistantForegroundService<br/>wake word (microphone)"]
        LIVESVC["LiveBarService<br/>conversation loop (microphone)"]
        ISLSVC["IslandService<br/>(specialUse)"]
        LINKSVC["LinkService<br/>(connectedDevice)"]
    end
    BUS(["AssistantBus<br/>listening · heard · done · failed · levels"])
    CORE["DefaultAssistantEngine (:core)<br/>guard → Brain → follow-ups → handoff → agent / offline parser → delivery"]

    LISTEN -- ShowRequest --> BUS
    BUS --> ISLAND & LOCK
    CHAT & LIVEBAR & ISLAND --> CORE
    LIVESVC --> LIVEBAR
    ISLSVC --> ISLAND
    CORE -- "state + events" --> CHAT & ISLAND & LIVEBAR
    CORE <--> LINKSVC
```

---

## Pairing and connection

Pairing happens **once, on your own Wi-Fi**, with a 6-digit PIN. It uses **SPAKE2** (RFC 9382, P-256), so the PIN never crosses the network. Someone sniffing the Wi-Fi learns nothing, and an attacker gets one guess per attempt, with five attempts per PIN.

```mermaid
sequenceDiagram
    autonumber
    participant P as 📱 Phone
    participant D as 🖥️ Desktop
    Note over D: "Pair a phone" shows a 6-digit PIN<br/>(valid 5 min, 5 tries)
    P->>D: UDP 47801 probe
    D-->>P: beacon {id, name, port 47800, pairing: true}
    Note over P: You type the PIN
    P->>D: ws://pc:47800/link hello(mode=pair)
    D-->>P: hello(mode=pair)
    P->>D: pake1  X = x·G + w·M
    D-->>P: pake2  Y = y·G + w·N
    Note over P,D: Both derive K. A wrong PIN gives different keys
    P->>D: pake3  HMAC(KcA, transcript)
    D-->>P: pake4  HMAC(KcB, transcript) + sealed 32-byte link key
    Note over P: link key → Android Keystore
    Note over D: link key → Windows DPAPI
```

After pairing, every connection starts with a mutual HMAC challenge using the link key. Then HKDF derives two per-session AES-256-GCM keys, and frames carry replay counters.

### How the devices find each other

```mermaid
flowchart TD
    START([Phone wants the PC]) --> DISC{UDP 47801 discovery<br/>finds the PC?}
    DISC -- yes --> DIRECT["Direct WebSocket<br/>ws://pc:47800/link"]
    DISC -- no --> LAST{Last working address<br/>or manual address answers?}
    LAST -- yes --> DIRECT
    LAST -- no --> SRVQ{JARVIS Server<br/>configured?}
    SRVQ -- yes --> RELAY["Relay room<br/>room = HMAC(linkKey, JL1-ROOM)"]
    SRVQ -- no --> OFF[Offline<br/>local features keep working]
    DIRECT --> AUTH[Mutual auth + session keys]
    RELAY --> AUTH
    AUTH --> UP([Linked 🔒])
    RELAY -. "back on the same Wi-Fi" .-> DIRECT
```

The relay **only forwards ciphertext**. It sees a random room id and opaque frames. It never sees names, keys, commands, files, or the audio of *Walls with Ear*. Full wire format: [`docs/LINK_PROTOCOL.md`](docs/LINK_PROTOCOL.md).

---

## How a command travels

Both apps use the same handover rules (`Handoff`, with a shared test table), so a request reaches whichever device can actually do it.

```mermaid
sequenceDiagram
    autonumber
    actor U as You (at the PC)
    participant D as 🖥️ Desktop engine
    participant L as Link (E2E encrypted)
    participant A as 📱 Android engine
    participant T as Phone tools
    U->>D: "Hey Jarvis, call Mom"
    D->>D: Brain: "Mom" → contact · Handoff: only the phone can call
    D->>L: cmd {text: "call Mom", origin: remote}
    L->>A: sealed frame
    A->>A: its own safety rules + lock-screen policy<br/>"Let PC control this phone" switch
    A->>T: place call (after confirmation if required)
    T-->>A: ok
    A-->>L: reply {ok, text: "Calling Mom"}
    L-->>D: sealed frame
    D-->>U: 🔊 "Calling Mom on your phone"
```

| Said to | Example | Runs on |
|---|---|---|
| PC | "call Mom", "text Priya I'm late", "ring my phone", "where is my phone" | 📱 phone |
| Phone | "snap Chrome left", "lock my laptop", "type hello", "open VS Code on my computer" | 🖥️ PC |
| Either | "… on my phone" / "… on my PC" | the device you named |
| Either | "turn on my phone's mic and play it here" (*Walls with Ear*) | source device asks, then streams 16 kHz µ-law |

Nothing is ever deleted by voice, on either device. Each device can refuse remote control.

---

## Barndoor protocol

Say **"activate Barndoor protocol"** to JARVIS on the phone (or tap **PC link › Control PC › Seal PC**) and the PC is sealed: a full-screen lock covers every display and stays above every window. It opens again from the phone, or at the PC with **Ctrl+Shift+Alt+D** and the Barndoor PIN.

```mermaid
sequenceDiagram
    autonumber
    actor U as You (phone)
    participant A as 📱 Android
    participant L as Link (E2E encrypted)
    participant D as 🖥️ Desktop
    participant S as Barndoor screen
    U->>A: "activate Barndoor protocol"
    A->>L: bandoor action=lock
    L->>D: sealed frame
    D->>D: PIN set? control allowed? → seal, save state (survives restarts)
    D->>S: cover every display, always on top,<br/>swallow Alt+Tab / Alt+F4 / Win / Ctrl+Esc
    D-->>A: bandoor_state locked=true
    alt open at the PC
        U->>S: Ctrl+Shift+Alt+D → PIN
        S->>D: PIN ok (5 tries, then 30 s, 60 s … pause)
    else open from the phone
        U->>A: "unlock my PC" (phone must be unlocked)
        A->>D: bandoor action=unlock
    end
    D->>S: remove the screen
    D-->>A: bandoor_state locked=false (pushed)
```

Set the PIN on the PC in **Settings › General › Barndoor protocol** (without its own PIN the Security PIN is used; without any PIN the PC refuses to seal, so it can never be locked out for good). Honest limit: **Ctrl+Alt+Del** belongs to Windows and no app can block it; the lock takes the top again within a quarter of a second afterwards.

---

## What's new

### Desktop 5.7 · Android 1.1 · Server 2.1

**Speed (Desktop).** Everyday requests no longer go through the full agent:
* **Instant phrases**, no AI at all, in milliseconds: "what are my reminders today", "what's on tomorrow", "set volume to 40", "pause", "next song", "set a timer for 5 minutes", "open chrome", "take a screenshot", "lock my PC", "what time is it".
* **The decision model is back** (the original Jarvis's Cohere approach): one short call to the fastest AI you have a key for (Cohere Command R7B first, then Groq / Cerebras / Gemini …) sorts the request into `open … / play … / reminder … / general … / realtime …`, and each part runs directly. Only multi-step jobs go to the full agent. Settings › AI brain › **How Jarvis thinks**: Fast (default) or Agent.
* The listen shortcut is now **Ctrl+Shift+Space** (old Ctrl+Shift+J / Ctrl+Alt+J settings move over by themselves).

**PC ⇄ phone binding.**
* The link was already solid in tests; the real reasons it "never connected" were setup ones. Now: if `websockets` / `cryptography` are missing, the PC **says so and installs them itself**; a JARVIS Server on the Wi-Fi is **found automatically**; and the PC **hands its server address to the phone** over the encrypted link, so away-from-home, live location and reports work after setting one URL once.
* **Barndoor protocol** (above).
* The phone's **PC link page is split into tabs**: Status · Control PC · Ear & location · Server & reports · Settings.

**Crash and bug reports actually arrive.** Both apps used to send only when a server URL had been typed by hand. Now the server is found / shared automatically, reports go out **every 5 minutes** (not only at start), Android also sends **errors** (not only crashes), and both apps **check in** so the admin panel can show them.

**Super-admin panel 2.1** (`/admin`): Overview with 14-day chart and latest issues, **Devices** (online, version, link state, safe mode, last crash), **Reports** with bulk resolve / delete and CSV / JSON export, **Relay**, **Live locations** (counts only), Events, Settings.

![Admin overview](docs/admin-overview.png)

**Live location groups** now push changes instantly (Server-Sent Events, `GET /api/loc/<group>/stream`), stay alive between slow updates, and work as soon as either app knows the server.

**Android.**
* **Dynamic Island styles:** **Camera ring** (default): two short glowing arcs left and right of the punch-hole camera, nothing above or below, while JARVIS waits; the full island appears the moment you give a command. **Notch**: a black notch from the top edge. **Pill**: the floating pill (pages leave room for it).
* **Hold Power / Home** → only a glowing **listening pill** at the bottom, no sheet and no dimmed background, with your words and the last few answers above it. It answers aloud, listens once more for a follow-up, and closes itself. "Full chat" opens the sheet. (Settings › Assistant: Pill or Sheet.)
* **Microphone fix:** the wake word kept the microphone open while the chat, the pill or Live listened, so Android gave one of them silence. Every listener now takes the mic through one arbiter and the wake word steps aside.
* **"What can JARVIS do?"** is split into sections (Talk & info · Plan & notes · Phone & apps · Device · Needs attention) with pages of five.
* **The same orb icon as JARVIS Desktop.**

<details>
<summary>Android 1.0.0 · Desktop 5.6</summary>

### Android 1.0.0: rebuilt interface

The app layer was redesigned from scratch on top of the existing, tested `:core`.

* **New "Arc" design system.** Deep navy surfaces with a soft accent glow, glass cards, pill buttons, gradient accents, and tinted icon badges. Every screen picks it up through the same `Ui`/`Palette` tokens.
* **Floating pill navigation.** A glass capsule that hovers above the gesture bar. The selected tab expands to show its label. In landscape it becomes a slim rail.
* **Gemini-style chat.** A large gradient "Hello, sir" greeting with suggestion cards you can tap to send. Replies read like a page, with a small glyph and full-width text, rather than as bubbles. Your messages are soft pills. The composer is **one rounded bar: `+` · message · mic**. The mic turns into a live waveform while listening, and a send arrow appears when you type.
* **JARVIS Live**, a new floating bar that works over any app, like Gemini Live. It shows an animated waveform, a live transcript and reply card, an **Open chat** chip, and `+` · 🎙 · ✕ buttons. It runs a hands-free loop: listen, answer aloud, then listen again. It pauses after two silent turns, and closes with ✕ or a swipe down. You can start it from **Home › Go Live** or **Chat › + › Start JARVIS Live**. It uses a foreground service of type `microphone`, so the notification always shows that the mic is on.
* **Dynamic Island fixes for the flicker and blinking off seen in the videos:**
  * The window no longer resizes in the middle of an animation. It grows *before* the pill expands and shrinks *once*, after the collapse has finished. Updates that arrive during the collapse redraw inside the window instead of moving it.
  * The expanded card's text is clipped to the animated pill, so it no longer spills out as a dark box.
  * The window is only updated when its rectangle actually changes.
  * **"Hide while JARVIS is open" is now off by default.** Before, it removed the island every time the app came to the front, which looked like the island switching off. Even when the setting is on, the island now hides only when it is idle.
  * **"Always visible" is now on by default**, so the island stays as a resting pill instead of disappearing between requests.
* **Cleanup:** the dead openWakeWord / ONNX Runtime wake engine was removed (the app files, the 7 `:core` classes, and their tests and models), along with the separate `onnxruntime-android` dependency. sherpa-onnx brings its own runtime.

### Desktop 5.6: crash diagnosis and safe mode

The reports showed **6 native crashes** (`0xC0000005`, access violation) that Python's traceback cannot see. `faulthandler` printed only `<invalid frame>`.

* **The faulting module is now recorded.** A native exception filter (`Backend/core/NativeCrash.py`, which uses `SetUnhandledExceptionFilter`) writes `native crash: 0xC0000005 (access violation) in <module>+0x… (thread N)` to `crash.log`, plus a **minidump** in `Data/Logs/crashes/`, keeping the last 3. Watchdog reports now name the module in their title.
* **Automatic safe mode.** After repeated crashes, the watchdog restarts JARVIS with `JARVIS_SAFE_MODE=1`, which turns off audio ducking (pycaw/COM), the loudness meter and the media-session reader. If it crashes again, it restarts with `JARVIS_SAFE_MODE=2`, which also turns off the microphone listener. A notification says which features are off. Safe mode clears itself once the app runs stably.
* **The most likely cause is audio ducking.** It rescanned COM audio sessions every 0.6 s and touched sessions that had already expired. It now rescans every 2 s and skips expired sessions.
* Two packages were missing from the setup that sent the logs: `pip install websockets` (the Link could not start) and `pip install "sherpa-onnx<2"` (the fast voice engine).

</details>

<details>
<summary>Earlier releases (Desktop 5.5 · Android 0.3.0 · Server 2.0)</summary>

* Offline voice on both devices (sherpa-onnx): "Hey Jarvis" keyword spotting, Moonshine ASR, Piper "Alan" TTS.
* **Walls with Ear**: listen live through the other device's microphone, with the source's consent and a visible mic indicator.
* **Live location groups** (2–20 people, end-to-end encrypted), "where is my phone", nearby places with radius, price and rating.
* Deterministic follow-ups ("play the 4th one", "call him", "send it to Priya"), WhatsApp voice and video calls, split screen and floating windows.
* The phone hands calls and messages over from the PC. Windows Firewall detection, a phone connection test, and fixes for the Android 13 "restricted setting".
* **JARVIS Server** with a super-admin panel, crash reports from all three parts, and auto-restart everywhere.
* The **Brain**: an Obsidian-style vault of linked Markdown notes, written by rules rather than by the model, and synced between devices.
* More AI providers: Groq, Gemini, Cohere, OpenRouter, Mistral, DeepSeek, Cerebras, Together, any OpenAI-compatible server, and Ollama.

</details>

---

## Quick start

### 1 · Desktop (Windows)

```bat
cd JARVIS-Desktop
pip install -r requirements.txt
pip install websockets "sherpa-onnx<2"
python main.py
```

Open **Phone** in the sidebar and choose **Pair a phone**. When Windows asks, allow JARVIS on **private networks**. Press **Ctrl+Shift+Space** anywhere to talk.

### 2 · Android

1. Open `JARVIS-Android/` in **Android Studio** (Ladybug or newer, JDK 17).
2. **Build › Make Project**. The first build downloads the sherpa-onnx native libraries (about 46 MB, Gradle task `fetchSherpaLibs`).
3. Run it on a phone with Android 10 (API 29) or later.
4. In **Settings › PC link**, tap your PC under *Find PCs on this Wi-Fi*, type the PIN, and choose **Pair**.
5. Optional: allow **Display over other apps** to use the Island and JARVIS Live.

### 3 · Server (optional)

```bash
cd JARVIS-Server
npm install
npm run lan        # listen on this PC's LAN addresses (or: npm start -- --interface "Wi-Fi" / npm run pick); the admin password is printed on first start
```

To use it from anywhere, host it behind HTTPS (Docker / Caddy / nginx files in `JARVIS-Server/deploy`), set its public address in the admin panel and enter `wss://your.domain/ws` on the PC (the phone gets it from the PC). What changed in this round: [`CHANGES-2026-12.md`](CHANGES-2026-12.md). See [`JARVIS-Server/README.md`](JARVIS-Server/README.md).

---

## Crash safety

```mermaid
flowchart LR
    subgraph Desktop
        W[Watchdog] -->|spawn| J[JARVIS]
        J -->|native crash| NC[NativeCrash filter<br/>module + minidump]
        NC --> LOG[(crash.log<br/>crashes/*.dmp)]
        J -->|exit / hang| W
        W -->|"restart n<br/>JARVIS_SAFE_MODE 0 / 1 / 2"| J
    end
    subgraph Android
        KA[KeepAlive alarm] -->|revive| SV[Wake · Link · Island services]
    end
    subgraph Server
        SUP[supervisor.js] -->|restart + heartbeat| APP[app.js]
    end
    W -->|report| ADM[(JARVIS Server<br/>/admin)]
    SV -->|report| ADM
    APP -->|report| ADM
```

If the desktop app still crashes, send `Data/Logs/crash.log` together with the newest `.dmp` file from `Data/Logs/crashes/`. The module name in the log points straight at the cause.

---

## Security model

| Concern | How it is handled |
|---|---|
| Pairing | Local network only. SPAKE2 with the PIN as the password, 5 attempts per PIN, and a PIN that expires after 5 minutes |
| Link keys | Sealed with DPAPI on the PC and kept in the Android Keystore on the phone |
| Traffic | AES-256-GCM with per-session HKDF keys and replay counters. The relay sees only ciphertext |
| Remote control | A "Let <device> control this device" switch on each side. The receiving device applies its own safety rules and lock-screen policy |
| Microphone | The Live bar, the wake word and Walls with Ear each run as a foreground service of type `microphone`, with a persistent notification. Walls with Ear asks the source device first by default |
| Destructive actions | Nothing is deleted by voice, on either device |
| Secrets in memory | Passwords, PINs, OTPs and card numbers are never written to the Brain |
| API keys | Kept in the sealed `JarvisData\config.env` on the PC and in the encrypted store on Android. **`.env` and `local.properties` are never shipped.** |

---

## Verification

| Check | Result |
|---|---|
| Android `:core` unit tests (offline compiler + JUnit) | **736 pass** (new: island ring / notch geometry, Barndoor phrases) |
| Kotlin phone ⇄ Python PC, real sockets, LAN then relay | **pass** (now also: server address handed over, Barndoor lock / unlock) |
| Android resources and manifest (R generation, string escaping, XML) | pass |
| Android `:app` Kotlin against the real `android.jar` | **Not run for 1.1.0.** The Android SDK can't be downloaded in the build sandbox. Build it in Android Studio |
| Desktop tests (`pytest`) | **100 pass** (new: fast brain phrases and decision parsing, Barndoor PIN / pause / persistence / over the real link) |
| Barndoor screen (offscreen Qt) | covers, opens with the PIN |
| JARVIS Server tests | **14 pass** (new: devices, bulk + export, live location stream) |
| On a real phone or Windows PC | Not run here |

---

## Repository layout

```
JARVIS/
├── JARVIS-Desktop/          Python app (Backend/, Frontend/, tests/, main.py, watchdog)
├── JARVIS-Android/
│   ├── core/                pure-Kotlin engine, rules, Brain, Link crypto, island geometry (+ tests)
│   └── app/                 Android layer
│       └── src/main/kotlin/com/jarvis/assistant/
│           ├── ui/          kit (design system), chat, home, brain, library, reminders, settings, link
│           ├── live/        JARVIS Live floating bar (service + view)
│           ├── island/      Dynamic Island overlay
│           ├── service/     wake-word foreground service, AssistantBus
│           ├── voice/       sherpa-onnx KWS / ASR / TTS, platform fallback
│           └── link/        PC link client, file and clipboard sharing, Walls with Ear
├── JARVIS-Server/           Node.js relay, reports, /admin, location groups
└── docs/                    LINK_PROTOCOL.md, BRAIN.md, shared test tables
```

---

<div align="center">
<sub>Built for one user and two devices. No telemetry. Crash reports go only to the server you configure, and you can turn them off.</sub>
</div>
