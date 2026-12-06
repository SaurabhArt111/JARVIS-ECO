# December 2026 rework: JARVIS Desktop 5.9 · JARVIS Android 1.4 · JARVIS Server 3.0

## Update 5.9.0 / 1.4.0

**How the apps talk (E2EE, local first).** Both apps use the one server URL as an API only for accounts, reports, updates and as a meeting
point. Everything between your PC and phone (chat commands, results, files, clipboard, Walls-with-Ear audio, Bhandoor state, location) travels
inside one JARVIS Link session sealed with keys only the two devices have (`Backend/link/crypto.py`, `session.py`; Android `core/link`).
When both are on the same network the phone connects straight to the PC (`ws://<pc>:47800/link`), so files and media go over Wi-Fi with no
internet. The server relay is used only when they can't reach each other, and it only ever sees sealed frames. When the direct route
appears, the relay session is closed.

**Desktop 5.9.0**
* Talking over Jarvis: he no longer stops at his own echo. A real interruption is confirmed by what you said before speech is cut.
* Bhandoor protocol redesign (reference image): an empty centre, a thin horizon arc, the clock top-right, and the title bottom-left. An **Options** button
  in the corner holds *Unlock with PIN…*, *Turn the displays off* and *Which display is this?* "Seal" wording is gone ("Bhandoor mode").
  Touchpad 3/4-finger gestures are switched off while it is on (restored after), and Task View / Win+Tab / shell overlays are closed at once.
  After 3 wrong PINs the phone gets a notification.
* **Report a problem**: a proper dialog with a *Send to server* button and live status. Chat errors have a *Report* button next to *Try again*.
* Dynamic Island: video/streaming now uses the slim "Creating image…" bar (equaliser + title). Music while idle shows the same slim bar instead
  of the wave blob. (`IslandStreamStyle = Classic` and `IslandNowPlayingBar = 0` bring the old looks back.)
* Phone commands now run on the right device: a follow-up answer ("yes") goes to the phone that asked, with no loop. "turn off the song on PC"
  pauses the PC. "make volume 50%" sets 50. Brave search queries are no longer garbled. Jarvis knows about Link, Bhandoor and window control.
* Windows location off: the phone gets a rough IP estimate with a note, and the PC opens Settings > Privacy > Location (at most once per 10 min).
  Windows does not let an app switch location on by itself.

**Android 1.4.0**
* **Windows on your PC** (Your PC > Control): every open window per display. Focus, minimise, maximise/restore, snap left/right, move to the
  next display, close. Closing asks for your fingerprint/face/PIN first, and is a normal close: if the app has unsaved work, it asks to save on the
  PC and nothing is force-closed.
* Quick buttons on the Home PC card: *Send file*, *Windows*, *Bhandoor*. There is no need to go through Your PC first.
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
kept; the island's clipboard hook and Bhandoor's screen signals use decorated slots too. Regression test: `tests/test_clipboard_slot.py`.

**Android:** `StackOverflowError` when the assistant pill closed - the constructor callback was named `onClose`, the same as the Listener
method, so `close()` called itself forever. Renamed (`onDismiss`), and closing runs once. A crash is no longer reported twice.

**Admin panel:** GitHub-style dark and light themes (Light / Dark / Auto in the sidebar and on the sign-in page), copy buttons in the report
drawer (Copy report as Markdown, Copy JSON, and one per stack / log / message block), Copy device info, Copy log.

## Why it crashed (first analysis, 5.8.0)

**Desktop (every dump: `0xC0000005` in `python313.dll+0x89b14`).** All three minidumps crash on the Qt GUI thread, inside Python code that Qt
ran *while the same thread was inside a `ctypes` call into user32* (the island's "stay on top" timer calling `SetWindowPos`, Bhandoor's 250 ms
`SetForegroundWindow`, `GetWindowText` on Jarvis's own windows while listing windows). `ctypes.windll` releases the GIL for every call; those
functions make Windows call back into Qt synchronously, Qt runs Python handlers, and on Python 3.13 + PyQt5 that corrupts the frame stack
("Current thread … `<invalid frame>`"). Safe mode could not help because none of these calls are in the add-ons it switches off.
Fix: `Backend/core/Win32.py` — a thread-aware `user32` that keeps the GIL on the GUI thread (PyDLL; x64 has one calling convention) and
`InternalGetWindowText` (no message is sent at all). WindowControl, the island, Bhandoor, SystemControl and Messenger use it.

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
* **Bhandoor** redesign: clock, shield emblem, PIN dots + on-screen keypad, tries left, live countdown, shake on a wrong PIN; the PIN opens on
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
