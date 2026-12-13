# December 2026 rework: JARVIS Desktop 5.9 · JARVIS Android 1.4 · JARVIS Server 3.0

## Update 5.9.7 / 1.4.6

**Continuity-style: Nearby and Anywhere**
* Nearby (Bluetooth, opt-in on both): the phone sends a tiny low-power Bluetooth signal whose code changes every 10 minutes and that
  only the paired PC can recognise. The PC hears it without Wi-Fi ("Bluetooth: nearby" on the Phone page).
  Walk-away lock (opt-in) locks Windows when the phone has been gone for 1-10 minutes. It only ever locks, never unlocks.
  The PC needs the optional `bleak` package (setup installs it; a failure there only turns this feature off).
* Anywhere (Tailscale): the PC reports its Tailscale address inside the encrypted link. Away from home the phone connects to it
  directly, end-to-end encrypted, with no JARVIS Server needed. Other addresses: Settings key `LinkExtraAddresses`.
  (The JARVIS Server relay keeps working as before when it is reachable.)

**Fixes**
* Barndoor: sealing kept nobody at the keyboard, so Windows slept (Modern Standby) and dropped Wi-Fi and the phone link. The PC now
  stays awake while sealed (key `BandoorKeepAwake`); "Turn displays off" lets the screen sleep but not the PC.
* Live location: your own PC (or phone) no longer appears a second time as a group member ("You's live location").
  Pins close together fan out side by side. The map doesn't zoom in closer than street level. Subtitles get two lines.
  "Updated 1 min ago". Only your own phone shows its accuracy circle.
* Report a problem: the status line no longer pushes the checkbox over the text box, and it says plainly when the server is unreachable.

**Less power**
* PC: Windows 11 Efficiency mode (green leaf) and below-normal priority while Jarvis is idle and its window is hidden or minimised.
  Full speed again the moment it listens, thinks, speaks or is shown (key `EfficiencyMode`). Phosphor draws half the frames while idle.
* Phone: orbs, the voice line and Phosphor draw fewer frames while idle and in Battery Saver. The PC-beacon Wi-Fi lock is held only
  while the screen is on; turning the screen on reconnects at once.

**Customize (PC)**
* Sections: Orb · App icon · Island · Theme, one at a time. A big live preview of the chosen orb with Idle / Listening / Thinking / Speaking.
  The tiles are still pictures that animate on hover (five live orbs used a lot of GPU). Theme, accent colour and text size can be changed
  right there.

## Update 5.9.6 / 1.4.5

**Live location, redesigned after the mockup (phone and PC)**
* A big satellite map with roads and place names (Esri World Imagery; the street map is one tap away), white round pins with the
  phone / PC / person icon, and round buttons in the corner: show me, show everyone, satellite or street map.
* Under it, one row per live location: "Phone's live location · Updated just now · Stop sharing", "PC's live location", each group
  member with Directions, and the group code. Share opens 15 min / 1 h / 8 h.

**Android**
* Chat order: a reply that is never stored (an error) used to sink below newer messages. Everything is in time order now.
* "open WhatsApp Chhichhore chat", "open the Chhichhore group in WhatsApp", "open my chat with Priya on WhatsApp" open the chat and
  never call. Contacts open through WhatsApp's chat link. Groups (no link exists) are found inside WhatsApp by the accessibility
  service, only with Settings › Integrations › "Find chats in WhatsApp" on.
* "Start a WhatsApp call with X?" now understands "yes call Rishabh Maurya" (calls the corrected name) instead of cancelling.
* Island pull-down: 1:1 with the finger, a tick when it will open, a quick flick opens it, and the content fades in as it grows.
* Fix: "clear recent apps" wasn't passed through to the accessibility service (and couldn't read the screen). Both work now.

**Desktop**
* Tooltips wrap at a maximum width and grow downwards. A first line becomes the bold title.
* Phone card buttons show the next step: Ring → Stop ringing, Locate → Locating… → Locate again (shown on the map),
  Send file → Sending… → Send another…, Send clipboard → Sent ✓, Find contact → Find another, Listen → Stop listening.

## Update 5.9.5 / 1.4.4

**Fixes**
* Android crashed when opening PC Link (pairing): the tab order was read before the page was attached. Fixed.
* Phosphor no longer shows a faint box: the glow's haze floor is cut and it fades out at the edges (phone and PC).
* Print Screen on the PC opens Windows' crop overlay again while Jarvis runs (Jarvis' keyboard hook made it take a full screenshot).
  Settings key `PrintScreenSnip` turns this off.
* Speech: the orbs now draw at the lowest thread priority, at most ~25-30 fps, and smaller on software graphics (emulators), so
  offline speech recognition gets the CPU first.

**Phone ↔ PC**
* Auto-connect: the phone listens for the paired PC's Wi-Fi beacon (every 3 s) and connects as soon as it hears it. No more opening
  the app or pressing Retry. Retries are at most 20 s apart, and the link service also starts with the wake-word and island services.
* Long-press Send file, Windows, Barndoor and Live map on Home for their options (all windows, show desktop, side by side, lock /
  unlock / status, open map, where is my PC…).

**Quick-assist bar**
* New layout: the orb floats above the bar with no background. When an answer appears, it shrinks and docks on the card's corner
  (animated). The dotted waveform is now a flowing voice line.

**Dynamic Island**
* Redesigned card: title with move and close in the corner, bigger text, and Talk / Type / Open buttons with labels.
  Type opens the mini chat under the island.
* Pull the island down and it stretches with your finger into the card. Let go past a third of the way and it settles open;
  otherwise it springs back.

**Less text**
* Setting explanations and helper lines are tips now: hover (PC) or long-press / tap the ⓘ (phone). "Show descriptions" in
  Appearance brings the old text back. On the PC, icon-only buttons show what they do on hover.

## Update 5.9.4 / 1.4.3

**Fixes**
* Android build: six strings had an unescaped `'` or `"` (`map_no_server` and others), which aapt2 rejects. The offline checker
  (`tools/offline-verify/check_res.py`) now catches these.
* Android freeze (ANR) when sharing location: the group key (PBKDF2) was worked out on the main thread every time. It now runs in the
  background, once per code. The join box only checks that the code looks right.
* setup_desktop.bat step 5 now checks each part in its own Python process (`Backend/setup/check_install.py`) and says which one failed.
  One bad native package (onnxruntime / sherpa-onnx) used to end the step with no message. Optional parts only give a warning.
* Bottom sheets scroll when they are tall (up to ~85 % of the screen). Drag the handle, or drag down from the top of the list, to close.
* A reminder with no subject ("set the reminder on 11 am") asks what it is for. The AI is told never to reuse an earlier reminder's text.

**PC control from the phone**
* Long-press Play/pause, Volume, Lock, Screenshot, Clipboard or File (on Home and in PC Link › Control) for more options:
  previous / next / stop, a volume slider and mute, displays off / sleep / restart / shut down (restart and shut down ask first),
  screenshot to the phone, the PC's clipboard to the phone.
* Windows on your PC: ⋯ (or long-press a window) opens a sheet with every action: bring to front, minimise, maximise / restore,
  snap to a half, a corner or the centre, float on top (small always-on-top window), move to any display, and close (fingerprint).
* PC Link: once the PC is connected, Status moves to the last tab and Control opens first.

**Looks**
* Phosphor has no black box any more. Desktop: new Background "None" (the default) draws only the glow. Android: drawn
  see-through, so only the light shows on the page.
* Android orbs: Classic, Phosphor, Particles, Glass and Aura (Settings › Appearance › Home orb). The quick-assist bar and JARVIS Live
  show an orb too (Settings › Appearance › Quick-assist bar orb: same as Home, any style, or none).
* From source, Jarvis now runs as `JARVIS.exe` (a copy of the .venv's pythonw launcher), so Task Manager shows JARVIS instead of
  pythonw.exe. The Python interpreter can still appear under it. `build_exe.bat` builds a real single JARVIS.exe.

## Fix 5.9.3 - Barndoor lock-out
* The Options menu vanished as soon as it opened: the cover re-raised itself every 250 ms above the menu. It now leaves any open menu or dialog alone.
* Ctrl+Shift+Alt+D could be swallowed by Barndoor's own key blocking. It is now part of that same hook, and the cover handles it itself.
* More ways to the PIN box: Enter, starting to type digits, or clicking the "Enter ↵" part of the pill. A click on the cover gives it the keyboard.
* Safety: Jarvis never restarts in Barndoor mode when no PIN exists (Barndoor PIN or security PIN), since that would leave no way out.
* Recovery if ever needed: Ctrl+Alt+Del → Task Manager → end Jarvis (pythonw.exe), or Safe Mode, then delete `Data\bandoor.json`.


## Update 5.9.2 / 1.4.2

**Location**
* The PC dot was in Delhi because Windows location wasn't available (its Python package wasn't installed), so it fell back to the internet
  address, which points at the provider's hub. Order now: Windows location → your phone's GPS while it's on the same Wi-Fi → Settings › General ›
  Default weather city (e.g. Surat) → internet address, with a large "rough" circle and a note saying which one it is.
  `winrt-Windows.Devices.Geolocation` is now in requirements.txt.
* No raw `HTTPConnectionPool…localhost:8787` errors: the map says the server isn't reachable and that phone ↔ PC still works directly.
* Sharing works without a server: phone → PC goes straight over the encrypted link. The server is only needed to reach other people.
  The phone map's first fix is a fresh GPS reading.

**Android 1.4.2**
* The Dynamic Island comes back by itself when JARVIS is reopened (no more off/on + Preview). It is laid out again once the screen
  cutout is known.
* The quick JARVIS pill no longer closes by itself after answering. You close it (✕, tap outside, back). `AssistAutoClose` restores the old way.
* "+" on the pill works: it opens the chat sheet. It used to restart and close the pill.
* "yes call", "haan call", "ok go ahead" count as yes; "yes call" used to cancel the WhatsApp call.
* Softer voice (Settings › Voice, on by default): calmer Piper settings, the harsh top end rounded off, comfortable loudness, no clicks.
* Wake word: the phrases are now built from the model's own vocabulary; before, unknown pieces made a phrase silently never fire. Sound-alikes
  (jervis, jarves) are added, "max" sensitivity works, and "Listen for Hey Jarvis: Always / Screen on / Charging" releases the mic when you want.
* Calls: "pick up / answer the call", "hang up / cut the call" run at once. Volumes per stream: call, ring, alarm, notification, media
  ("set call volume to 80"); plain "volume up" during a call changes the call volume.
* "Clear my recent apps" presses the system's Clear all; locked apps stay (accessibility service).
* Call history: "who do I call the most", "missed calls". With the call-log permission (asked with phone calls), close name
  matches are ordered by how often you call them, and a misheard name goes to the sound-alike you call far more than anyone else.
* PC controls bottom sheet (⋯ on Home's PC card, or long-press it): media, a PC volume slider, mute, lock, clipboard, Barndoor, live map and
  the open windows (bring to front / minimise).
* Pairing request from the PC: "Pair with <PC>?" (dialog, or a notification when JARVIS isn't open). It pairs only if you tap Pair.
* Home orb: Classic or **Phosphor** (Settings › Appearance).

**Desktop 5.9.2**
* **Phosphor** orb style (Customize › Home orb and the app icon): the supplied shader on the GPU, reacting to listening / speaking / thinking,
  with options for colour, background, size, distance, turbulence, brightness, spectrum and speed. Without OpenGL it falls back to a painted version
  (`PhosphorGL = Off` forces it).
* **Find my phone** (Phone page): lists phones with JARVIS open on this Wi-Fi. Pick one, and it gets a pairing request (no PIN typing).
* "connect to phone" / "pair my phone" now opens the Phone page and says what the link is doing, instead of searching for an app.
* Island modules scroll up/down (clipboard history keeps 40, tasks, downloads with a scroll thumb). Pages change with a sideways swipe or
  Shift+wheel.
* A "Phone" submenu in the tray menu and the island's right-click menu: ring, send clipboard, battery, where is it, Walls with Ear, Barndoor.

**Setup scripts:** `JARVIS-Desktop/setup_desktop.bat` installs Python 3.13 if needed, the VC++ runtime (onnxruntime / sherpa-onnx /
PyAudio), the .venv and packages, and checks the microphone and location parts. `JARVIS-Server/setup_server.bat` installs Node.js LTS and runs npm
install. `JARVIS-Android/setup_android_build.bat` installs JDK 17 and builds the APK (the SDK comes from Android Studio). The phone app itself
needs no C/C++ setup; its voice models download in the app. `pvporcupine` is pinned below 4 to match the bundled Jarvis.ppn.


## Update 5.9.1 / 1.4.1

**Crashes from your reports**
* Desktop "stopped responding for 1796588513 s": the watchdog read the heartbeat file while it was being rewritten (empty = "no heartbeat since
  1970") and killed a healthy Jarvis. The heartbeat is now written to a temp file and renamed. An unreadable value no longer counts, three checks in
  a row must agree, and a PC that slept doesn't count as a hang. The touchpad broadcast that runs when Barndoor ends now goes through a
  worker thread, and "turn the displays off" posts instead of sending, so neither can freeze the window.
* Android `NoSuchElementException` in `AndroidSpeaker.stop` (closing the pill while speech ended): safe iteration.

**Barndoor** (renamed everywhere): the background is your HTML scene redrawn in Qt (disc, under-rim light, blurred glow layers, crisp
rim, breathing crown, vignette), cached per display. The title and status line no longer overlap, and the Options pill is centred on them. "Barndoor protocol"
and "barn door protocol" are understood by voice, and the old spellings still are.

**Android 1.4.1**
* Settings search (every switch and slider on every page, plus PC link tabs). A result opens its page and flashes the row.
* Swipe left / right between the PC link tabs.
* Walls with Ear: Ask | Allow | Off as one control at the top of the Ear tab.
* Windows on your PC: real app icons and names ("Google Chrome") from the PC, a cleaner card (icon, app, title, state, one action bar). Tap a
  card to bring the window to the front. Windows are grouped by display.
* File progress both ways: a notification with a progress bar, plus a progress card on Home and PC link ("4.2 of 12 MB · Same Wi-Fi · direct").
  The PC shows the same in a small corner panel.
* Home's PC card is an even 4 x 2 grid of quick tiles (Play/pause, Volume +, Lock, Clipboard, Send file, Windows, Barndoor, Live map).
* Live location map (WhatsApp style): an OpenStreetMap map with you, everyone in your group and your PC. You can share for 15 min / 1 h / 8 h
  with a countdown and Stop, copy / send / join a group code, and see each person's distance and "updated x min ago", with Directions.
* The long-press-Home assistant now floats over the screen like the in-app pill. It used to open on a solid dark page.
* Faster: a clear single command ("call Mom", "open WhatsApp", "flashlight on", "timer 5 minutes") runs at once without an AI round trip.
  Settings key FastCommands=Off restores the old way.
* "open flashlight" / "close the torch" / "turn the flashlight off".
* "Desktop Jarvis off mic", "PC Jarvis, lock", "tell my PC to remind me at 6", "ask my phone to set an alarm" go to the right device.
  The PC understands "off mic" / "mic on".
* Server: the address is always stored as the API address (old `ws://…/ws` values are tidied). The Server tab shows "Up to date with the server ·
  checked in 1 min ago", the announcement and any newer version, and it checks in when opened.
* Settings › Diagnostics: "Send the log and errors to my JARVIS Server" and "Send to server" on a saved crash.

**Desktop 5.9.1**
* Live map on the Phone page (PC, phone, group members), with distances.
* Settings › "Send log to server" (recent warnings and errors pre-filled in the Report dialog).
* The Customize preview shows the new slim video / music island.
* **Skills Jarvis writes itself**: "make a skill that converts rupees to dollars". The AI writes a small Python skill and a strict check refuses
  imports outside a short list, file access, os / subprocess, eval and anything that deletes. You read and approve it on Commands › My skills,
  and only then does it run, in a separate Python process with a 20 s limit. Tests: `tests/test_skillmaker.py`.

**Admin panel:** device search, and one-click "Ask for its log" / "Send queued reports" / "Restart the app" on each device.

**Still to do:** iPhone-Mirroring-style screen casting (planned as its own update). Phone-side skills are not done: the phone can ask the PC
to make one.


## Update 5.9.0 / 1.4.0

**How the apps talk (E2EE, local first).** Both apps use the one server URL as an API only for accounts, reports, updates and as a meeting
point. Everything between your PC and phone (chat commands, results, files, clipboard, Walls-with-Ear audio, Barndoor state, location) travels
inside one JARVIS Link session sealed with keys only the two devices have (`Backend/link/crypto.py`, `session.py`; Android `core/link`).
When both are on the same network the phone connects straight to the PC (`ws://<pc>:47800/link`), so files and media go over Wi-Fi with no
internet. The server relay is used only when they can't reach each other, and it only ever sees sealed frames. When the direct route
appears, the relay session is closed.

**Desktop 5.9.0**
* Talking over Jarvis: he no longer stops at his own echo. A real interruption is confirmed by what you said before speech is cut.
* Barndoor protocol redesign (reference image): an empty centre, a thin horizon arc, the clock top-right, and the title bottom-left. An **Options** button
  in the corner holds *Unlock with PIN…*, *Turn the displays off* and *Which display is this?* "Seal" wording is gone ("Barndoor mode").
  Touchpad 3/4-finger gestures are switched off while it is on (restored after), and Task View / Win+Tab / shell overlays are closed at once.
  After 3 wrong PINs the phone gets a notification.
* **Report a problem**: a proper dialog with a *Send to server* button and live status. Chat errors have a *Report* button next to *Try again*.
* Dynamic Island: video/streaming now uses the slim "Creating image…" bar (equaliser + title). Music while idle shows the same slim bar instead
  of the wave blob. (`IslandStreamStyle = Classic` and `IslandNowPlayingBar = 0` bring the old looks back.)
* Phone commands now run on the right device: a follow-up answer ("yes") goes to the phone that asked, with no loop. "turn off the song on PC"
  pauses the PC. "make volume 50%" sets 50. Brave search queries are no longer garbled. Jarvis knows about Link, Barndoor and window control.
* Windows location off: the phone gets a rough IP estimate with a note, and the PC opens Settings > Privacy > Location (at most once per 10 min).
  Windows does not let an app switch location on by itself.

**Android 1.4.0**
* **Windows on your PC** (Your PC > Control): every open window per display. Focus, minimise, maximise/restore, snap left/right, move to the
  next display, close. Closing asks for your fingerprint/face/PIN first, and is a normal close: if the app has unsaved work, it asks to save on the
  PC and nothing is force-closed.
* Quick buttons on the Home PC card: *Send file*, *Windows*, *Barndoor*. There is no need to go through Your PC first.
* Settings: sliders for speech rate, text size, agent steps, image count, prompt size, keep-history, wake sensitivity and island timeout.
  Side-by-side choices for theme, AI mode, image quality, lock privacy and storage.
* "open flashlight" / "close the torch" / "turn the flashlight off" work. They used to be treated as opening an app.
* A question the PC asks back while the phone is locked now waits for your answer instead of repeating.

**Not in this update:** iPhone-Mirroring-style phone-to-PC screen casting, a WhatsApp-style live-location *map* between the two apps
(sharing works; the map view doesn't exist yet), and the speed-up of calling/opening apps on Android. See the summary in chat.


## Update 5.8.2 / 1.3.2 - the real crash causes (from your new reports)

**Desktop:** the user32 change in 5.8.0 was NOT the cause - 5.8.1 still crashed. Decoding the Python bytecode stored in the three minidumps
showed every crash happens in the same function: the clipboard-sync closure `changed()` in `Backend/link/host.py`, connected to
`QClipboard.dataChanged`. Qt called it after the function object had already been freed (closure and globals NULL), so the first copy after
a while killed the process - safe mode never switched it off. Fixed: a `@pyqtSlot` method on the long-lived QObject, the clipboard wrapper
kept; the island's clipboard hook and Barndoor's screen signals use decorated slots too. Regression test: `tests/test_clipboard_slot.py`.

**Android:** `StackOverflowError` when the assistant pill closed - the constructor callback was named `onClose`, the same as the Listener
method, so `close()` called itself forever. Renamed (`onDismiss`), and closing runs once. A crash is no longer reported twice.

**Admin panel:** GitHub-style dark and light themes (Light / Dark / Auto in the sidebar and on the sign-in page), copy buttons in the report
drawer (Copy report as Markdown, Copy JSON, and one per stack / log / message block), Copy device info, Copy log.

## Why it crashed (first analysis, 5.8.0)

**Desktop (every dump: `0xC0000005` in `python313.dll+0x89b14`).** All three minidumps crash on the Qt GUI thread, inside Python code that Qt
ran *while the same thread was inside a `ctypes` call into user32* (the island's "stay on top" timer calling `SetWindowPos`, Barndoor's 250 ms
`SetForegroundWindow`, `GetWindowText` on Jarvis's own windows while listing windows). `ctypes.windll` releases the GIL for every call; those
functions make Windows call back into Qt synchronously, Qt runs Python handlers, and on Python 3.13 + PyQt5 that corrupts the frame stack
("Current thread … `<invalid frame>`"). Safe mode could not help because none of these calls are in the add-ons it switches off.
Fix: `Backend/core/Win32.py` — a thread-aware `user32` that keeps the GIL on the GUI thread (PyDLL; x64 has one calling convention) and
`InternalGetWindowText` (no message is sent at all). WindowControl, the island, Barndoor, SystemControl and Messenger use it.

**Android (mic → "JARVIS keeps stopping").** Any exception inside the offline recogniser (the microphone still held by the wake word for a few
ms, a model failing to load, `AudioRecord.startRecording` refusing) escaped the listening flow into the assistant pill / island / Live bar,
where nothing caught it. Now `VoiceInput.listenOnce()` never throws, waits until the wake word has really released the mic, retries the
recorder, falls back to the phone's recogniser, and native decoding is serialized so the model can't be freed mid-decode. Native crashes and
ANRs that the Java handler can't see are now read from Android's exit history at the next start and reported.

**Reports never reached the server (both apps).** The apps sent their whole queue (≈700 KB) in one request; the server cut every body over
96 KB → the apps saw a network error and kept everything queued (`pending: 34` on your server). Android also blocked plain HTTP to LAN
addresses. Fixed on all three sides (batches, 413 handling, 4 MB server limit, gzip, HTTP allowed only for private addresses).

## What's new
* **JARVIS Server 3** (rewritten): `--interface lan | local | all | "Wi-Fi" | <address>` and `npm run pick`, `.env`, public address,
  hosting files (Docker, Caddy, nginx, systemd, Windows starter), multi-user super-admin with roles and 2-step sign-in, live dashboard,
  remote commands to devices, block devices, ban addresses, "fixed in version" + regressions, tags, comments, broadcast announcements,
  update notices, server log, backup, metrics. See `JARVIS-Server/README.md`.
* **Barndoor** redesign: clock, shield emblem, PIN dots + on-screen keypad, tries left, live countdown, shake on a wrong PIN; the PIN opens on
  the display you use; displays plugged in / removed / rescaled are re-covered within a second.
* **Settings (desktop)**: one page per section with a heading (no more endless scroll), big cards split into focused groups, search across all
  sections, a JARVIS Server card with **Test server** (step by step), report token, delivery status, "Send queued reports now".
* **Island (desktop)**, ideas from the notch-app video made for Windows: **Downloads** (files arriving live with speed; click to open) and
  **Stopwatch** (laps, best / worst marked) modules.
* **Android**: camera ring hugs the lens (cutout path, API 31+, or an estimate from the padded bounding rect) + Settings › Island › Camera ring
  calibration; location answers within ~12 s (GPS + network race), desktop waits longer and uses positions the phone pushed recently;
  Test server shows every step; report token field; server announcements / update notices / remote commands.

## Verified here
* Server: `npm test` — 11 suites green (relay, big/gzip batches, 413, regressions, commands, roles, 2-step, interfaces, metrics, locations).
* Desktop: `pytest tests/` — 100 passed, 2 skipped (incl. a new test reproducing the 96 KB bug); screens rendered offscreen.
* Android: `:core` 741 unit tests pass; `:core` + `:app` Kotlin compile against android-36 and resource checks pass (no Gradle/AGP in the
  sandbox: build the APK in Android Studio).
