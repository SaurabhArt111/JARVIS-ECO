# JARVIS / NULL - Voice & Text Desktop Assistant (v5.4)

Calm light/dark interface, a Siri-style **Dynamic Island**, voice + text control, multi-display window management,
cloud **and local** AI with automatic fallback. Windows 10/11 is the primary target.

## What's new in v5.5 (fast offline voice · Walls with Ear · live location · crash-proof)
* **Voice rewritten** (`Backend/voice/Sherpa.py`, sherpa-onnx in C++): "Hey Jarvis" keyword spotter (17 MB; nothing is transcribed until it hears its
  name, so no clips go to Google), Moonshine speech recognition (~0.15 s per command, offline, English) and the Piper "Alan" voice (≈15× real time).
  Downloaded by itself on first start (about 190 MB). Settings › Voice: recognition `auto | fast | google | whisper`, voice `auto | piper | edge | windows`,
  offline voice Alan / Northern English / Ryan. Commands end after 0.6 s of silence instead of 0.75 s. Needs `sherpa-onnx` **below 2.0**; version 2 dropped
  the phonemizer the Piper voices need.
* **The phone does phone things**: a `phone` tool plus wider handover rules. "call Rahul", "WhatsApp video call Priya" (asks to confirm), "open Instagram
  on my phone". An intent guard stops message/call tools when you didn't ask ("hi" can't send a WhatsApp any more).
* **Walls with Ear** (`Backend/link/ear.py`): "turn on my phone's mic and play it here", "stop listening". The phone can also listen to this PC.
  Settings › Phone link › *Let the phone listen*: ask (a prompt here, 20 s) / allow / off. A notification, the island and the tray show it while it runs.
* **Location** (`Backend/link/location.py`): "locate my phone" (its GPS through the link), "where am I", "share my location for 1 hour" (group code,
  end-to-end encrypted through JARVIS-Server), "who's where". Phone page › **Live location**.
* **Nearby places** (`Backend/ai/Places.py`): "find the best game zone within 10 km with a good price for PS games". Google Maps ratings and prices with a
  SerpAPI key, otherwise OpenStreetMap. Then "open the 2nd one".
* **Follow-ups** (`Backend/core/Followups.py`): "find the best songs of Alan Walker and play the 4th", "call him", "send it to her". Same rules as the
  phone (`docs/tests/followup_cases.json`).
* **Floating window**: "open Spotify in a floating window" (small, always on top, in the corner; "unfloat spotify" to undo); "open X in split screen" snaps it.
* **Crash reports + auto-restart**: `Backend/core/Watchdog.py` (a ~15 MB parent restarts Jarvis after a crash, or after 90 s without a UI heartbeat; at
  most 5 times in 10 minutes) and `Backend/core/Crash.py` (reports in `Data\Logs\crashes`, keys removed, sent to your JARVIS Server). Settings ›
  **Crashes & restarts**, including *Report a problem*. `--no-watchdog` for development.
* **Firewall check** on the Phone page (the usual reason the phone says "not connected") with an *Allow through firewall* button.
* **Smart App Control** (0xC0E9000x) is recognised as "Windows blocked the engine". The Windows "Bad Image" box is suppressed for helper programs.

### Building the .exe (auto-py-to-exe)
Don't add `Backend` as additional files: Python packages are compiled in automatically. Only `Frontend/Icons`, `Frontend/Graphics` and `Frontend/Voice`
are data. Run `auto_py_to_exe.bat` (it writes `auto-py-to-exe.json` with every option, including `collect_all sherpa_onnx` and the hidden imports),
or `build_exe.bat` for a plain PyInstaller build. Never pack `.env`; your keys live in `JarvisData\config.env` (sealed).

## What's new in v5.4 (the Brain · your phone · more AI)

* **Brain (sidebar › Brain).** Long-term memory as an **Obsidian-compatible vault** of linked Markdown notes in `Data\Brain` (or any folder you pick in
  Settings › Brain, for example an existing Obsidian vault). Rules write the memory, not the model, so it works offline and with the Quick model:
  "Rahul is my brother", "my favourite colour is blue", "Rahul lives in Pune", "when I say movie mode, set volume to 30 and open Netflix".
  "What do you know about Rahul?" is answered from the notes. "Call my brother" becomes "call Rahul". Every AI request carries a short MEMORY summary
  (Settings › Brain › *Memory sent to the AI*). A Daily note logs one line per request. The page has search, an editor, links and backlinks, a graph view
  and "Open in Obsidian". Formats and rules: `../docs/BRAIN.md`.
* **Phone (sidebar › Phone).** Pair JARVIS on Android with a 6-digit PIN (same Wi-Fi). After that they find each other by themselves: directly on the
  same network, through your **JARVIS Server** elsewhere (`../JARVIS-Server`, Settings › Phone link › Relay address).
  * "call Mom", "text Priya I'm late", "ring my phone", "turn on the flashlight" and "... on my phone" are **handed to the phone**. The phone hands you
    "snap Chrome left", "type ...", "lock my laptop".
  * Clipboard to the phone (automatic), from the phone, files both ways (`Downloads\JARVIS`), contacts, the phone's battery, phone notifications on the
    island (opt-in), find my phone, and "Run on phone".
  * Everything is end-to-end encrypted (SPAKE2 PIN pairing, AES-256-GCM). Allow Jarvis on **private networks** when Windows asks (TCP 47800, UDP 47801).
    Protocol: `../docs/LINK_PROTOCOL.md`.
* **More cloud AI.** **Google Gemini**, **Cohere** (back), **OpenRouter**, **Mistral**, **DeepSeek**, **Cerebras** and **Together AI**, each with its own
  key in Settings › AI › More cloud AI, plus *Preferred cloud*. Fallback across all of them is automatic, as before.
* **Tests.** `pip install pytest`, then `python -m pytest tests` (memory rules, the link over real sockets, the relay path, and a live check against the
  Android code). `tests/` is not part of the .exe.
* New packages: `websockets`, `cryptography` (in requirements.txt).

## What's new in v5.3 (one-file .exe that builds, JARVIS instead of Python)

* **The one-file build works - with auto-py-to-exe too.** `Isolated subprocess crashed while importing package 'openwakeword'`
  (exit code 3221225477) came from the openwakeword package: PyInstaller imports every package in a helper process, and openwakeword drags in
  scikit-learn + SciPy, whose DLLs clash with ONNX Runtime there. Jarvis no longer uses that package at all - `Backend/voice/OnnxWake.py`
  runs the same three openWakeWord models with ONNX Runtime directly (scores identical to openwakeword 0.5.1), and the build leaves
  openwakeword / scikit-learn / SciPy out (about 150 MB smaller). The models (about 4 MB) download when you switch on **Offline wake word**
  on the Local AI page. You can `pip uninstall openwakeword scikit-learn scipy` if nothing else of yours needs them.
* **Two ways to build `dist\JARVIS.exe`:**
  * `build_exe.bat` - runs PyInstaller with `JARVIS.spec` (one file, no console, icon, version info, resources). Recommended.
  * `build_with_auto_py_to_exe.bat` - writes `auto-py-to-exe.json` with this folder's paths (`python JARVIS.spec`) and opens
    auto-py-to-exe with every option already filled in; just press **Convert .py to .exe**. (Or in auto-py-to-exe: Settings > Configuration >
    Import Config From JSON File.)
  * **auto-py-to-exe set up by hand** - fine too: Script `main.py`, **One File**, **Window Based**, Icon `Frontend\Graphics\Jarvis.ico`;
    Additional Files: **only** the folder `Frontend` (destination `Frontend/`); Advanced: `--name JARVIS`, `--version-file version_info.txt`,
    `--exclude-module` `openwakeword`, `sklearn`, `scipy`. Do **not** add `.env` (your API keys would be inside the .exe for anyone to
    unpack), `Backend`, `README.md`, `requirements.txt`, `.gitignore` or the .bat / .spec files - PyInstaller finds the code by itself.
* **`Isolated subprocess crashed while importing package 'onnxruntime'`** (exit code 3221225477): PyInstaller's helper always loads Qt
  (PyQt5) first, and ONNX Runtime loaded after Qt crashes on Windows. `sitecustomize.py` in this folder makes that helper load ONNX Runtime
  first - automatically, for build_exe.bat, auto-py-to-exe and plain `pyinstaller` alike, without any extra option. (main.py uses the same
  order when Jarvis runs.) Keep the file next to `main.py`; it does nothing anywhere else.
* **"Python" in Task Manager.** Run from source, Windows names the process after the program that runs it - `pythonw.exe`, described as
  "Python" (and a virtual environment shows two: its small launcher plus the real interpreter). Only the built `JARVIS.exe` can carry its own
  name and icon there. Inside Jarvis, its own window is now listed as **JARVIS** with the Jarvis icon (Displays page, window cards) instead
  of "Pythonw".
* **A clean folder.** Only what Jarvis needs ships now: `main.py`, `Backend/`, `Frontend/`, the build files (incl. `sitecustomize.py`) and this README. No `Data/`,
  `Components/`, `tools/` or `tests/` - your data and downloads live in `%LOCALAPPDATA%\Jarvis` (created on the first start), and the
  auto-py-to-exe settings come from `JARVIS.spec` itself. There is no `.env` in the folder either: settings and keys are in the hidden
  `JarvisData\config.env` (add or change keys in Settings; `.env.example` lists them).
* The built .exe is not code-signed, so Windows Smart App Control / SmartScreen may still warn about it the first time.

## What's new in v5.2 (understand, then act · your folders · better search)

* **Understand, then act.** The small command reader proposes actions; before anything runs, every proposal is checked against your own
  words (`Backend/ai/Understand.py`): the time comes from what you said (never from Jarvis' previous answer), the reminder / task / note text is
  your words minus the command and the time, repeats ("every day", "on weekdays", "every Monday") are recognised, and if something essential
  is missing Jarvis asks once ("What should I remind you about?") and then finishes the same request. The two real failures -
  "set reminder for 2:00 p.m. to continue on Jarvis Android and dxc control" and "reminder for 2:20 continue on Jarvis Android setup" - are now
  tests. The confirmation repeats what was understood ("Reminder set for 2:20 PM today: continue on Jarvis Android setup.").
* **A more capable reader.** It no longer sees Jarvis' own answers (it copied from them), sees earlier requests only when you say "it" /
  "that", and gets the most similar examples from a bank of ~40 worked examples with every request. *Command reader* (Local AI page):
  Automatic uses the Balanced 1.5B model when installed and the PC has 6 GB+, Quick otherwise. (Fine-tuning a model needs a graphics card and a
  training set; the checks above fix this class of mistakes for any model.)
* **Your folders.** Pictures Jarvis creates go to **Pictures\Jarvis**, everything it writes for you to **Documents\Jarvis** (both follow
  OneDrive / moved folders); chats, notes, reminders, speech and logs stay in %LOCALAPPDATA%\Jarvis\Data. Settings moved from a visible `.env`
  to the hidden **JarvisData\config.env** (moved automatically; API keys inside are still sealed with Windows DPAPI). Older pictures and
  documents are moved once. Settings > Safety & data has buttons for each folder.
* **JARVIS in Windows.** The packaged app (build_exe.bat) now carries a version resource, so Task Manager, file properties and Windows prompts
  show "JARVIS" with its icon; windows are titled JARVIS. (Run from source, Task Manager shows "Python" - and two of them, because a virtual
  environment's pythonw.exe starts the real Python as a child. Use JARVIS.exe for the proper name.)
* **Web search.** Searches, then reads the top pages in parallel (plus the Wikipedia summary for "who / what is" questions), keeps only the
  passages that answer the question, and the answer starts with the direct answer, says how recent time-sensitive facts are, and admits when
  the sources don't say. Sources are listed under the answer in the chat (not spoken).
* **Formatting.** Typed questions get tidy answers - **bold** key facts, bullet lists, numbered steps, `code` - rendered in the chat and the
  island; spoken answers stay plain sentences.

## What's new in v5.1 (Windows-blocked engine, PIN-guarded radios, island modules, new sidebar)

* **"Part of this app has been blocked … mtmd.dll".** That is Windows' *Smart App Control*: llama.cpp's authors don't sign their Windows
  programs, and Smart App Control blocks unsigned files it doesn't know yet - with no per-program exception (open upstream issue). Jarvis now
  recognises the block (Code Integrity exit codes + the Smart App Control state), stops retrying the same files, and:
  1. looks through recent llama.cpp builds in the background for one whose files Windows accepts (it decides per file; in your case it allowed
     llama-server.exe and refused mtmd.dll) and pins it;
  2. meanwhile reads commands with **Ollama** if it is installed (its programs are signed) - "Use Ollama instead" on the Local AI page starts it
     and fetches a 400 MB model; otherwise the cloud AI or the offline command parser takes over;
  3. explains the choices on the Local AI page (try other builds / use Ollama / Smart App Control settings / try again). Offline Whisper is
     covered the same way (speech falls back to Google).
* **Greeting voice.** It is spoken at login too now (*Also when Jarvis starts with Windows*), after waiting a few seconds for the network so the
  natural voice is used; the audio player can no longer be started twice at once (that race could leave it silent); the log says exactly why
  when a greeting stays quiet (voice muted / setting off).
* **Voice.** Speech output: phrase cache (greetings and confirmations play instantly, also offline), one retry for a dropped connection, the
  player restarts by itself when the output device changes (headphones / Bluetooth). Speech input: when Google can't be reached, the offline
  Whisper (if installed) understands the sentence instead of failing. Wake word: may come a few words in ("okay so Jarvis, open Chrome") or at the
  end ("open Chrome, Jarvis"), and near-misses ("jervis", "jarvus") count; a mention ("tell me about Jarvis the movie") doesn't.
* **Wi-Fi, Bluetooth, mobile hotspot, airplane mode** - by voice or text ("turn off wifi", "switch on bluetooth and the hotspot"), through
  Windows' own radio APIs. Every switch asks for your **PIN** first (Settings > Safety & data > Security PIN; 4-8 digits; spoken digits work).
  Wrong PIN = nothing switched; three wrong tries lock it for five minutes. Only a salted hash is stored, and the PIN never appears in the chat,
  the log or Jarvis' memory. Airplane mode = every radio off (Windows has no public switch for it); turning it off brings back the radios
  that were on.
* **Dynamic Island modules** (hover the island, or right-click > Modules): Music, Today, Focus timer (Pomodoro 25/5/15), To-do (tick off / add),
  File Shelf (drop files on the island, drag them out anywhere), Clipboard (last copies, memory only), Water (glasses against a goal), System.
  Arrows, mouse wheel or dots move between them; header shows the date and time, a chat button and close. Pick and order them in Settings >
  Island modules.
* **Live activities**: charger connected / on battery / battery low, headphones or speakers connected, copied (text / link / image / files),
  screenshot saved (click to open), focus session over. Each can be switched off.
* **Interface.** A new sidebar: app header with live AI status, Ctrl+K search (pages and settings), grouped sections with coloured icon tiles,
  talk button and version at the bottom; it becomes a slim icon rail in narrow windows. Settings sections use the same tiles. Light and dark
  themes are kept (no forced black).

## What's new in v5 (a new brain, natural conversation, clean project layout)

* **A new brain, built around Jarvis' own AI.** Speech recognition often mishears ("open crow", "set valium to 40"), so its text is no longer run
  as a command directly. The small **Quick model on your PC** reads every request first, fixes the slips and turns it into actions - in about a
  second, even on an old i3 with 2 GB of memory. Its answer is forced into a fixed JSON shape by the engine (a grammar), so the 0.5B model cannot
  ramble or invent a tool, and its instructions stay cached in the engine so only your words are read each time. It is warmed up the moment the
  wake word is heard. (`Backend/ai/Interpreter.py`, `Backend/ai/Brain.py`)
* **Conversation goes to the best AI available right now**, automatically: the cloud when you're online and have a key, the bigger local model
  when you're not, the Quick model on small PCs. Long writing and multi-step work go to the full agent. No internet -> everything stays local;
  an AI failing -> the next one answers. *Where AI runs*: Automatic / Only this PC / Only the cloud.
* **Fewer, clearer AIs.** Kept: Jarvis AI (local, default), Groq (fast free cloud), one OpenAI-compatible slot (OpenAI, OpenRouter, Gemini ...)
  and Ollama, which is simply used if it is already running - nothing to set up. Removed: Cohere, the separate "decision model" router and the
  provider pickers.
* **Three model choices, none above 3B** - quick answers matter more than size: *Quick* Qwen2.5 0.5B (400 MB, installed automatically),
  *Balanced* Qwen2.5 1.5B (4 GB+ RAM), *Smart* Qwen2.5 3B (8 GB+ RAM). Small PCs get a small context and batch; your own `.gguf` can still be added.
* **Automatic download.** On the very first start Jarvis downloads its engine and the Quick model in the background (about 430 MB, once) - no
  clicks. When an engine finishes installing and no model is there, the Quick model follows by itself. Progress shows in the title bar and banner.
* **Engine download fixed.** llama.cpp's "Latest" GitHub release (v0.8.0) now holds only source code; the Windows programs are in nightly
  pre-releases (b11960 ...) that it points to with `nightly-tag.txt`. Jarvis follows that pointer and also checks recent pre-releases - this was the
  "No download is available for Local AI engine" error. Same safety net for whisper.cpp.
* **Talk naturally - and interrupt.** Start speaking while Jarvis talks and it stops at once and listens, like a person (it learns how loud its own
  voice is in your mic and ignores captures that are just its own words; best with headphones). After a spoken answer the mic stays open a few
  seconds, so you can carry on without the wake word. The conversation style is warmer and shorter. (Settings > Voice: *Let me interrupt Jarvis*,
  *Keep listening after an answer*.)
* **Crash fix on the Local AI page.** Rows were freed while one of their own buttons was still handling the click; widgets are now retired safely
  (`widgets.discard`) everywhere lists are rebuilt.
* **Clean project layout** (below): `Backend/` and `Frontend/GUI/` are split into sub-packages by area.

### Project layout
```
main.py
Backend/
  core/          Engine (the pipeline), Config, Safety, Pin (security PIN), Health, Secrets, Startup, Eco, TempClean, ComSafe, Context, Dialog, Greeting, Result, Util
  ai/            Brain, Interpreter, LLM (providers + auto switching), LocalLLM (own engine), Runner, Agent, Tools, Skills (offline parser),
                 Chatbot (memory + voice), RealtimeSearchEngine (web search)
  voice/         Audio (mic, barge-in), Wake, WhisperLocal, TextToSpeech, Ducking
  system/        Apps, Automation, WindowControl, SystemControl, Radios (Wi-Fi / Bluetooth / hotspot / airplane), DeviceInfo, Organizer
  integrations/  Browsers, Media, NowPlaying, ImageGeneration, Messenger, WhatsApp / Telegram
  productivity/  Scheduler (reminders, timers), Tasks, Notes, Agenda, Focus (focus timer, water, file shelf), TimeParse
  addons/        Components (downloads, updates, removal), Features (switch on -> auto-install)
Frontend/GUI/
  main_window, theme, widgets, icons, dialogs, ...   shared building blocks
  pages/         home, chat, productivity, localai, settings, control, device, skills, customize, designer
  island/        the Dynamic Island, its widgets and modules (deck + live activities)
  visuals/       orbs, glass, cards, image viewer, virtual chat list
```

## What's new in v4.4 (own offline AI engine, Productivity, add-on manager)

* **Jarvis runs its own AI - no Ollama, no other app.** Jarvis downloads the official `llama.cpp` engine (a ~30 MB program) and small GGUF models
  and runs them itself on 127.0.0.1, only while needed (idle models unload after a few minutes, so they use no memory while you do something else).
  Everything stays on the PC. Open **Local AI & add-ons** in the sidebar (or say "open local AI").
* **Two roles.** A *fast* model (default **Qwen2.5 0.5B**, ~400 MB, understands tool calls) handles system commands, short requests and background
  work; an optional *smart* model - recommended for your RAM / graphics card - handles real conversations and reasoning. The catalog goes from
  135M parameters (SmolLM2) through 0.36B / 0.5B / 1B / 1.5B / 2B / 3B up to 7B, and you can **add your own `.gguf`** (a file on the PC, used in place,
  or a download link).
* **Acceleration and resources.** Automatic: Vulkan for any dedicated graphics card (NVIDIA / AMD / Intel Arc), CUDA on request (NVIDIA, a little faster),
  otherwise the processor; tiny models always prefer the processor build. If a graphics build fails, Jarvis falls back to the processor by itself.
  Low priority process, thread count that leaves cores free, RAM guard before loading, idle unload. Settings: *Where AI runs*, *Prefer offline*,
  graphics, threads, keep-loaded minutes.
* **Offline first, cloud optional.** *Where AI runs*: Local only / Cloud only / Automatic. In Automatic, simple commands and background work go to the
  local model first (Prefer offline: Auto / On / Off); cloud keys (Groq, Cohere, OpenAI-compatible) and Ollama remain optional fallbacks.
* **Add-on manager with automatic dependencies.** Switching on a feature downloads, installs and configures what it needs - **Offline speech
  recognition** (whisper.cpp + a Whisper model, with a size picker), **Offline wake word** (openwakeword), **Porcupine**, **Smarter offline
  conversations**. Downloads start only when a feature goes from Off to On (never silently at start-up), resume after a break, verify checksums, and
  can be cancelled. Every piece is its own component: **Check for updates**, **Update**, **Remove**, **Open folder**. Removing something keeps it
  removed. A first-run card offers the engine + starter model once.
* **Productivity section** (sidebar): *Today*, *Reminders*, *Tasks*, *Notes*, *Timers*, *Schedule* (week view) and *Trash*. Add, edit, pin, search,
  mark done, snooze and delete from the UI; reminders can repeat (daily / weekdays / weekly / monthly); running timers survive a restart. Deleting
  moves things to the Trash with **Undo**; only you can empty the Trash, after a confirmation. Voice / AI can create and complete items but never
  delete them. Say "what's on my agenda" or "add a task ...".
* **UI polish.** Larger, clearer sidebar buttons, readable cards with consistent spacing, status pills, inline progress for downloads, and
  fixes for primary buttons losing their colour inside scroll pages.
* Not testable in the build sandbox (needs Windows / internet): the real downloads from GitHub / Hugging Face and the Windows-only process handling.
  Everything else runs against a fake release server and a fake `llama-server` in `tests/`. Components live in `%LOCALAPPDATA%\Jarvis\Components`.

## What's new in v4.3 (data that stays, security, temp clean-up, start with Windows, lighter)

* **Taskbar island over a full-screen video or game.** The taskbar is hidden behind a full-screen window, so the island used to float a taskbar's height
  above the bottom edge. It now drops to the very bottom of that display (also when the taskbar is auto-hidden or not there at all) and goes back to
  standing on the taskbar when the full-screen window closes. Switch: `IslandFullscreenBottom`.
* **Your data lives in `%LOCALAPPDATA%\Jarvis`** (settings `.env`, `Data\` with chats, notes, reminders, pictures, logs). A one-file `.exe` unpacks itself
  into `%TEMP%\_MEIxxxx` and that folder is deleted when it closes - nothing of yours is kept there any more. On the first start the old `.env` and `Data/`
  next to the program are **copied** over (never overwritten, nothing deleted at the old place). Afterwards you can delete the old `.env` from the project
  folder - it still holds your keys in plain text. `JARVIS_HOME` (or `JARVIS_ENV` / `JARVIS_DATA`) overrides the place.
* **Security.** API keys and tokens are sealed with Windows' own per-user encryption (DPAPI) inside `.env` (`dpapi:...`): a copy of the file on another
  PC or account is useless, and keys from an older install are sealed on the first start. Keys are scrubbed from the log file and from error texts, the
  settings file is not rewritten when nothing changed, terminals / Windows folder / Jarvis itself stay protected, and the no-delete rule below is unchanged.
  Honest limit: DPAPI protects against other accounts and stolen copies of the file, not against malware already running as you.
* **"Clear my temp files".** Say or type it ("clean the temp folder", "delete all temp files", "clear %temp%") and Jarvis empties `%TEMP%` /
  `AppData\Local\Temp`, **leaving everything that is open or in use** (Windows refuses to delete those, and Jarvis never forces it or closes anything), files
  younger than a minute, its own data folder and every `_MEI...` folder (a running one-file app lives there). Links are never followed. It only works when the
  request is *only* about temp files - "delete temp files and my photos" is still refused. Code: `Backend/core/TempClean.py`.
* **Start with Windows** (Settings > General, on by default; or say "start with Windows off"). One value in your own `Run` key - no admin rights, no scheduled
  task. It starts `--startup`: waits for the desktop, goes straight to the tray (no window, no spoken greeting) and runs at a lower priority for the first
  minute so logging in stays quick. It repairs itself if you move the folder. Respects Task Manager > Startup apps. Code: `Backend/core/Startup.py`.
* **Lighter and smoother.** Animation timers stop while their page or window is hidden (no more 25 wake-ups a second for nothing); while no window is open and
  nothing is happening Jarvis runs in Windows' efficiency mode (EcoQoS) and hands unused RAM back; fewer, cheaper garbage collections; the Whisper model no
  longer takes every core; the island outline is not recalculated every frame. Switch: Settings > General > *Save power and RAM*. Code: `Backend/core/Eco.py`.
  It is full speed again the instant you talk, type or open a window.

* **Building the .exe:** run `build_exe.bat` (instead of auto-py-to-exe). It fixes `Isolated subprocess crashed while importing package 'openwakeword'`
  (exit code 3221225477): PyInstaller imports all packages in one helper process and ONNX Runtime crashes it when loaded after Qt / scipy; the script makes the
  helper load ONNX Runtime first, the same trick `main.py` uses. It does not pack `.env` (your keys would sit inside the .exe) - the .exe reads and writes
  `%LOCALAPPDATA%\Jarvis` and, on the first start, copies a `.env` it finds next to it. Still using auto-py-to-exe? Run `set PYTHONPATH=<project>\tools\pyi_preload`
  in the same terminal before starting it, and drop the `.env`, `Backend` and `tools` entries from "Additional files".

* **"Porcupine not available (No module named 'pvporcupine')"** means an access key is set but the package is missing: `pip install pvporcupine` (now in
  `requirements.txt`). Until then a chosen Porcupine falls back to the free OpenWakeWord before the speech method, and the note is logged once per run.
* **`Data/` next to the program is no longer used** (see above). After the first start copied it, keep it only as a backup; the old `.env` should go.

Things I could not test here (no Windows in the sandbox): the real Win32 calls (fullscreen detection, EcoQoS, DPAPI, registry). They are small, wrapped in
try/except and covered by tests with fakes. Exclusive-fullscreen games (not borderless) hide every overlay on some systems - that is a Windows limit.

## What's new in v4.2 (crash fixes + island polish)

**Fixed**
* **Random native crashes** (`Data/Logs/crash.log`: "comtypes ... unknwn.py in Release", with an innocent-looking frame below it). Windows audio (volume,
  audio sessions, loudness meter, brightness) used COM on short-lived threads that were torn down while interface pointers were still alive; the pointers
  were then released by whichever thread ran Python's garbage collector. All COM now lives on ONE long-lived worker thread (`Backend/core/ComSafe.py`), pointers
  are released there, two double-release bugs are gone, and the GPU poller / volume slider no longer spawn a thread per tick or mouse move.
* **StreamSync never triggered** - the video detection asked windows for a `focused` field that does not exist (it is `active`), failed quietly and always
  answered "no video". It now finds the right window of a multi-window browser, the display it is on, and whether it is full screen; the Taskbar shape
  supports StreamSync too (the bar hangs from the top of the display, then the island goes back to the taskbar). *Customize > Dynamic Island > only for
  full-screen videos* limits it to full-screen playback.
* **"Creating image…" stuck after the picture arrived** - the label is now painted from the real state of the picture jobs (never from a remembered event),
  re-checked every second, and expires after 15 minutes.
* **Taskbar island floating above the taskbar** - on mixed-DPI / multi-display setups Qt's coordinates were off; the island is now placed in physical pixels
  from the display's work area, sunk 2 px into the taskbar, verified every 2 s (and after a display or taskbar change).
**New**
* **Chat session** - keep chatting within 5 minutes (*Customize > Chat session*) and tapping the island opens the whole scrolling conversation, which then
  stays open until you have been idle that long. After a longer break you get just a small input bar. A new *input bar only* button minimises the
  conversation without losing it.
* **Taskbar island blends with the taskbar** - it reads the colour of your real taskbar (the pixels next to it, else Windows' light / dark and accent
  settings), is a little see-through like it, with the taskbar's own hairline edge and no seam where they meet. *Customize > Blend with the taskbar*.
* **StreamSync for full-screen games** - when Windows reports a full-screen game (also while it is quiet, e.g. in a menu), the island becomes the
  StreamSync bar with the game's name. (Games in true exclusive full screen hide every overlay - use borderless / windowed full screen.)
* **Softer lights** - the StreamSync rim and the island outline are much less bright. The classic flowing glass Listening bar is back (the experimental
  one and its glowing rim were removed).

## v4.1 (fixes from real-PC testing + new designs)

**Fixed**
* **Black island on tap** - the chat panel could end up invisible when it resized while opening. It now always appears (regression test included).
* **"Set volume to 40" without doing it** - the AI sometimes *said* it was done without calling the tool. Requests that obviously need a tool
  (volume, open / close, reminders, "what are my reminders", "which song" ...) now force a real tool call, and the false-claim detector understands
  phrasing like "The volume has been set to 40%".
* **Audio ducking lowered Jarvis instead of other apps** - Jarvis's own audio is now recognised whatever process Windows attributes it to
  (this process, its launcher / terminal, the interpreter). Settings > Audio ducking > *Test ducking* shows exactly which apps it sees;
  `Data/Logs/jarvis.log` says what was lowered.
* **Garbled image replies and wrong shapes** - image requests get a fixed reply (no second AI call), wall-of-dots output is never shown, and
  "9:16", "16 by 9", "portrait", "tall" ... really change the picture's shape (and are not painted into the picture).
* **WhatsApp / Telegram** - the old scripts typed blindly (into a terminal, if that was in front). `Backend/integrations/Messenger.py` checks the app window before
  every key, refuses to type elsewhere, handles PyAutoGUI's mouse-corner fail-safe in plain words, and reports the REAL outcome afterwards.
* The main window is clamped to the display it opens on (the "Unable to set geometry" warning).

**New**
* **Notch** redrawn from your SVG, plus a **Taskbar** shape that rises from the top of the taskbar and grows upward (Customize > Dynamic Island > Shape).
* **StreamSync mode** - when a video plays on the island's own display the island becomes the slim trapezoid bar from your design (title scrolls, equalizer
  moves). Click it for controls: previous / -10 s / play / +10 s / next, volume, Ask Jarvis, Hide for this video. A video on another display changes
  nothing; waking Jarvis always shows the listening look, then returns to the bar. Settings: *StreamSync for videos*.
* **Music widget** redesigned: colours from the album art, gradient spectrum, scrolling title, pulsing play button, volume. The idle beat wave now uses thin
  separated bars like your design.
* **Picture previews** keep the picture's real shape (no square crop), are bigger on the island, and open in an in-app **viewer** (click the picture):
  zoom, pan, variations, copy, save a copy. Open / Folder / Copy sit under every picture.
* **Dialogs** (import / export, colour picker, picture viewer) use native Windows file dialogs, a themed colour picker and dark title bars.
* **Siri-style wake word** - install `openwakeword` and say **"Hey Jarvis"**: a tiny always-on engine listens, and speech recognition runs only after it
  fires (before, every sound was sent to Google speech-to-text just to look for "Jarvis"). Settings > Voice: engine (auto / openwakeword / porcupine /
  speech / off) and sensitivity. Porcupine still works with a key.

## What's new in v4

**One brain.** Everything you say - typed or spoken - now goes to the chat AI *first*. It fixes speech-recognition slips, decides what you
meant and calls **tools** (`Backend/ai/Tools.py`: open / close, windows, reminders, notes, timers, music, search, weather, system, messages, calls,
documents, images, keyboard, calculator, Jarvis itself). One sentence can hold several requests - *"what's on my display, put Chrome and Edge
side by side, and what do you know about X"* runs the window tools and answers the question in one reply, with one memory. Tools only act and
report; the AI words the answer and never claims something happened unless a tool confirms it (`Backend/ai/Agent.py`). If no AI is reachable, the
offline command parser still runs simple commands. Settings > AI > *One brain, many tools* (turn it off to get the older layered routing).

**Fixed from your chat log.** "is their any reminder for 3:30pm today?" is answered from your real reminders (tool `reminder` -> list with a time
filter; the offline parser handles the typo too). "Which song is playing?" uses Windows' media session (`Backend/integrations/NowPlaying.py`: title, artist, app,
position - Spotify, YouTube, Apple Music, VLC, any browser tab); without the optional `winrt` packages it falls back to window titles. A double
submit of the same text within 1.5 s is ignored.

**System protection.** Jarvis never closes terminals (cmd, PowerShell, Windows Terminal, conhost, wsl ...), itself or what started it, Windows
shell/system processes, or anything that lives inside `C:\Windows` / System32 (harmless built-ins like Notepad and Calculator can still be closed).
It never types or presses keys into a terminal, and never opens, searches or edits anything inside the Windows folder. (`Backend/core/Safety.py`)

**Audio ducking.** While Jarvis speaks, every other app's sound fades to a chosen level and returns smoothly to *exactly* where it was
(`Backend/voice/Ducking.py`, Settings > Audio ducking). Apps that start playing mid-sentence are ducked too, Jarvis's own voice is never lowered, replies
in a row don't make the music pump, and if Jarvis is killed mid-sentence the volumes are restored at the next start.

**Dynamic Island, redesigned** (`Frontend/GUI/island/island.py`)
* **Idle:** a floating *pill* or a *notch* attached to the top edge (your design), with a lit dot - or, while music plays, a live **beat wave**
  that follows the real output loudness. Hover it during music to open the player. Middle-click pauses / resumes. Right-click for a menu.
* **Tap = chat.** One input line; send and the latest messages appear, the island grows with each new message up to a fixed maximum height (then it
  scrolls), with a **speaker switch (Jarvis speaks / stays silent)**, *open the full chat*, *input bar only* and *close*. A bare input bar folds back
  after 3-4 s of inactivity; a conversation stays for the whole chat session (5 min by default). Never while you type, hover, or Jarvis is working or
  speaking. Reopen any time - within the session with the whole conversation, later with a fresh bar.
* **Listening look:** *Bar* (island bar with orb + ribbon) or *Orb* (just the orb you chose on the Home page, no background, size up to 150 px).
* **Widgets** from your design - Music, Reminder calendar, Hardware monitor, Weather - appear when you ask for them (or from the right-click menu).
* **Beyond a notification pill:** sized by its content (no clipping), follows the display you pick, stays above full-screen apps, shows a mini
  dot-matrix animation while a picture is being made.

**Pictures** (`Backend/integrations/ImageGeneration.py`): the best available model through Hugging Face Inference Providers - Qwen-Image 2512, then FLUX.1-dev,
Z-Image-Turbo, FLUX.1-schnell (or one model you choose) - with the free Pollinations service as an automatic fallback. Your dot-matrix video is
re-created natively (`Frontend/GUI/island/dotmatrix.py`, resolution independent, follows your accent): it plays in the chat and on the island, and the
dots swell and dissolve into the finished picture. Files go to `Data/Images`, never overwritten. (The original video is kept in `docs/reference`.)

**Customize** - *Glass* now has two looks from your files: **Sheets** (the new floating light sheets; default) and **Classic** (the crystal bead),
a bubble on/off switch, ribbon shapes (Flow / Bars / Line), colour, glow, thickness, speed and presets. *Reactor, Particles* (background black /
transparent / theme, dot count, size, colour ...) and a **redesigned Aura** (liquid glass marble with a voice ring, sparks and palettes) have
their own options too. All options apply live everywhere. The island has its own designer with a live preview.

**Chat page** shows *every* message ever exchanged in a **virtualized list** (only what is on screen exists as widgets: 5,000 messages open in ~0.1 s),
with day separators, search and a count. **Commands page** rebuilt: search, categories, pinned and recent commands, "needs AI / Windows / internet"
tags, a try-your-own box. **Settings page** gained One brain, Audio ducking and Images sections, scroll-aware navigation, and export / import of
settings (API keys are never exported).

## Earlier updates
### v3 notes

**One shared brain instead of three that couldn't see each other.** The command router, the chat AI and the features that actually do things
now share the same memory (`Backend/ai/Chatbot.py`) and the same live picture of the world (`Backend/core/Context.py`): what Jarvis can do, your real
notes / reminders / timers, and the last thing it did. So "what's on my note" is answered from your notes, never invented, and Jarvis can
no longer claim "I've added a reminder" when nothing was written (a guard replaces such claims with an honest message).

**Notes & reminders** (`Backend/system/Organizer.py`) - add, list, reschedule, edit, add-to, mark done, cancel. Works with "it / that / again / the last one /
the one about milk", asks follow-up questions instead of guessing ("What should I remind you about?" - and your next message is the answer),
and a note that contains a date + time ("meeting tomorrow at 10 am") also becomes a reminder. Nothing is ever deleted: "cancel" only flags a reminder,
edits keep the old wording in `history`, and `Data/Notes/notes.json` replaces the old text file (your `notes.txt` is imported once, then left alone).

**Smart times** (`Backend/productivity/TimeParse.py`) - "5 o'clock", "5 pm", "five thirty", "half past five", "in an hour and a half", "tomorrow at 7", "on 14 october",
"friday at 6". With no AM/PM the nearest time still ahead is used (4 PM + "5 o'clock" = 5 PM today; 6 PM + "5 o'clock" = tomorrow). Say "today" for a time that
already passed and Jarvis asks instead of guessing. Alarms ("wake me up at 7") lean AM.

**Open / play where you said** - "open youtube on brave browser", "open github.com in chrome", "open report.pdf in notepad" now use the app you named
(and say so honestly if it isn't installed) instead of a Google search. "Play ..." first pauses whatever is already playing (browser tab, Spotify, VLC ...)
or reuses the YouTube tab that's already open, so you don't get a pile of tabs and two songs at once.

**Greeting** - "Good morning, sir." / "You're up late." by the clock when Jarvis starts (plus today's reminders). Settings > General: on/off and spoken/silent.
Saying "hello", "hey Jarvis" or "good night" gets a time-aware answer too.

**Loaders** - a small spinner shows while Jarvis thinks (chat + Home), while it tests keys, loads models, checks or downloads Ollama models, starts an app,
and while a desktop shortcut is created.

**App icon** (Customize > App icon) - drawn from the orb designs in your accent colour: Follow my orb, Glass, Reactor, Particles, Aura, Classic (your
original), or **your own image**. Round or rounded-square, applied instantly to the window, taskbar, tray and title bar. "Create desktop shortcut"
makes a Jarvis shortcut with the icon (`Data/Icons/app_icon.ico`).

**Second round of fixes**

- **Saying what you're about to do now does it.** "Well planning to play GTA V now", "let's play minecraft", "I'm going to watch YouTube" open the game / app / site instead of
  getting a chatty reply. "Play GTA V" starts the game (not a YouTube search) when it is installed. Games are found in **Steam** (all library drives), the **Epic** launcher,
  Start Menu / Desktop shortcuts and `.url` launchers, with abbreviations ("gta v", "gta 5", "cs2", "cod", "mc") and roman/number spellings handled.
- **The chat AI can no longer pretend.** If a chat answer says "Opening X" / "I've opened/set ..." it did nothing, so Jarvis now re-reads your message as a command and really runs it;
  if there's nothing to run, it says so honestly.
- **Several commands in one sentence all run.** "open chrome and spotify", "open chrome, spotify and notepad", "set volume to 30 and brightness to 50", "mute and take a screenshot".
  Names that contain "and" (Tom and Jerry, Simon and Garfunkel) and notes ("buy milk and eggs") are never cut in half. An installed app now beats a website of the same name
  (Spotify, WhatsApp, Telegram). If one part of a mixed request fails or is for the AI, the other parts still happen and are reported - and nothing runs twice.
- **Wake-up and greeting are written to the chat log** (saying just "Jarvis" is logged with the reply), so the AI remembers what it just said (e.g. "Winding down, or still working?").
- `Data/.gitignore` updated (notes, reminders, icons, generated speech and recovery files stay private; empty `.keep` files keep the folders). **Data/ was cleared** - chat, logs, notes,
  reminders and generated sound are gone, so Jarvis starts fresh.

**Bugs fixed along the way** - chat history was sent to Groq with an extra `ts` field, which Groq rejects (HTTP 400), so chat kept falling back;
reminders could be saved as junk text such as "14 of" or "of ."; a timer could crash after a theme change (`QLabel has been deleted`).

Try: *"remind me to call mom at 5 o'clock"* - *"reschedule it to 6"* - *"make a note dentist tomorrow at 11 am"* - *"what's on my notes"* -
*"open youtube on brave"* - *"play faded"* (while something else is playing).

## Quick start
```
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements.txt
python main.py              (add --hidden to start in the tray)
```
Or double-click `run_jarvis.bat` (installs, starts, and restarts after a hard crash).
On the first start Jarvis downloads its own offline AI by itself (about 430 MB, once). Optionally add a free Groq key in **Settings > AI** for cloud conversation.

## Summon it
Say **"Jarvis ..."** or **"Null ..."**, press **Ctrl+Shift+Space** (listen) / **Ctrl+Alt+K** (type), click the orb, or use the tray icon.
**Dynamic Island:** a small pill is always at the top of your screen (Settings > Island: *Always show the mini island*). Click it to chat; double-click it to open the main window.

## AI: providers, fallback, local
* **Jarvis AI (on this PC)** is the default and is set up automatically: the Quick model understands commands; add Balanced or Smart on the
  Local AI page for better offline conversation.
* **Groq** (free key at console.groq.com) and one **OpenAI-compatible** service are optional cloud AIs; **Ollama** is used if it is running.
* **Automatic switching:** commands stay on the PC; conversation uses the cloud when online, the PC otherwise. A failing AI is paused for a few
  minutes (cooldown) and the next one answers. See the title-bar AI pill, Settings > AI > Diagnostics, or say "AI status".
* **Groq 404 `model_not_found`** for every model means the key's *project* has no model access: console.groq.com > Settings > Limits
  (enable models) or create a key in another project. Settings > AI > Test tells you exactly this.
* Say "use local AI" / "use cloud AI" / "use automatic AI" any time.

## Microphone (one source of truth)
A single audio hub owns the mic. States everywhere in the UI: **Off** (device released) / **On** / **Listening** / **Problem**.
Master switch: title-bar "Mic" pill, Settings > Voice, tray menu, or say "stop listening". It also fixes cut-off commands ("close the ...") by
waiting for the rest of the sentence, and never hears Jarvis's own voice.

## Home visual
The **Customize** page (side nav) > *Home orb*, with live previews you can switch between Idle / Listening / Thinking / Speaking, saved instantly: **Glass** (default: floating light sheets that follow your voice and stretch into a ribbon; a classic crystal-bead look is one switch away), **Reactor**, **Particles** or **Aura** - each with its own options below the tiles. The island uses the same orb (or the glass wave in its bar) while listening, thinking and speaking.

Volume and brightness are real sliders (Home > Sound & display, and in the island): click or drag, mouse wheel and arrow keys fine-tune, and they follow the hardware volume keys.
On short screens (e.g. 1366x768) the Home page switches to a compact layout and its side columns scroll instead of overlapping.

## Where generated sound lives
`Data/Sound/replies/` and `Data/Sound/reminders/`: three rotating files each (`part_1.mp3` ... `part_3.mp3`), overwritten in turn - three are needed so the next
sentence can be prepared while the current one plays. Reminders are spoken through their own folder. (Older versions left `speech_a/b/c.mp3` in `Data/`; they are unused and safe for you to remove.)

## Highlights
Displays & windows with real app icons, drag-and-drop between displays, snap/move/focus/close controls, "identify displays" - Device page with the
full hardware report - screenshots (all displays / one display / one window / region) with preview - installed-app index (says honestly when an app
isn't installed) - browser tasks open in the island with a countdown and a browser/app picker - reminders and timers are **spoken** - tooltips on every control.

## Safety - no deletion, by design
Delete/erase/uninstall/wipe/clear requests are refused at three layers (your text, the AI's decision, no executor exists). The one exception is the
temp-file clean-up described in v4.3 (your own temp folder only, nothing in use, nothing forced). New files never overwrite
old ones; closing an app only asks it to close; Lock and Sleep are the only power actions. Terminals, Jarvis itself and the Windows folder are
protected (see *System protection* above). Resetting an orb / island option only changes that setting - never your content.

## Troubleshooting
If Jarvis ever closes by itself, send `%LOCALAPPDATA%\\Jarvis\\Data\\Logs\\crash.log` and `jarvis.log` - they name the exact cause.
Logs: `%LOCALAPPDATA%\\Jarvis\\Data\\Logs\\jarvis.log` (settings: the hidden `%LOCALAPPDATA%\\Jarvis\\JarvisData\\config.env`); native crashes: `...\\Data\\Logs\\crash.log`. PyAudio on Windows: `pip install pipwin && pipwin install pyaudio`.

## Optional packages
* `winrt-*` (in requirements.txt): richer "now playing" (cover art, position, seek, real prev / next). Without them the title comes from window titles.
* `huggingface_hub`: the best image route (all Hugging Face providers); without it plain HTTPS to the hf-inference router is used, then Pollinations.
* `faster-whisper` is no longer needed: Whisper runs through the downloadable whisper.cpp engine (Settings > Voice, or the Local AI page).
* Audio ducking and the beat wave need `pycaw` + `comtypes` (Windows).

## Tests
The automated tests (420+, against fakes - no real settings, audio or network) are kept out of this folder to keep it clean.

## Where things live
See *Project layout* in the v5 notes at the top.
