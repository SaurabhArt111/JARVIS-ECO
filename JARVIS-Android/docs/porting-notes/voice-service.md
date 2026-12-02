# Porting notes: wake word, audio, speech (`Backend/voice/Sherpa.py`, `Wake.py`, `Audio.py`, `TextToSpeech.py`)

Since 0.3.0 both apps use the **same C++ voice engine** (sherpa-onnx 1.13.x with its bundled ONNX Runtime) and the **same models**.

| Python (PC) | Android |
|---|---|
| `Sherpa.Kws` (keyword spotter, "Hey Jarvis") | `app/voice/SherpaVoice.kt` › `SherpaWakeEngine` (implements `core/wake/WakeWordEngine`) |
| `Sherpa.transcribe` (Moonshine tiny / base) | `SherpaListener` (own `AudioRecord` loop with an energy endpointer, then one decode) used by `VoiceInput` when the pack is installed |
| `Sherpa.synth` (Piper "Alan") + edge-tts fallback | `JarvisSpeaker` (AudioTrack, float PCM) + `platform/AndroidSpeaker` fallback |
| `Components` (downloads, `.tar.bz2` unpacking) | `VoicePackStore` + `core/util/BZip2.kt` / `Tar` (pure Kotlin, tested against Python's bz2 and the real pack) |
| `Wake.extract_command`, `is_dangling` | `core/wake/WakeText.kt` (JVM-tested) |
| `Wake.make_engine` (Jarvis KWS → Porcupine → OpenWakeWord → speech) | `app/voice/WakeController` (Jarvis KWS → Android speech → off; restart back-off; pause for calls / user / command) |
| `Audio.AudioHub` | `app/voice/AudioCapture` (16 kHz mono, silenced-microphone detection) |
| background thread | foreground service `AssistantForegroundService` (type microphone, visible notification) |

Keyword tokens: the spotter needs the keywords as BPE tokens of its `bpe.model`. They were computed once (`▁HE Y ▁JA R VI S` etc.) and are a constant
table in both apps, so neither needs sentencepiece at run time.

## What was verified
* On the PC side (same models): Piper speaks "Hey Jarvis, play the fourth song by Alan Walker" → the keyword spotter fires on "hey_jarvis" and stays quiet
  on ordinary speech → Moonshine returns the command text (`JARVIS-Desktop/tests/test_voice_sherpa.py`, needs the models).
* On Android: the vendored Kotlin bindings (`com.k2fsa.sherpa.onnx`, unchanged from v1.13.8) and everything using them compile against API 36;
  bzip2/tar unpacking is unit-tested, including against the real 20 MB keyword pack.

## What was not verified
* The native library on a real phone (the `.so` files come from the official release via the `fetchSherpaLibs` Gradle task), detection accuracy, latency
  and battery use on real devices, and background behaviour (Doze, OEM killers).

## Licences
sherpa-onnx: Apache-2.0. Keyword spotter (icefall / GigaSpeech): Apache-2.0. Moonshine: MIT. Piper voices: see each voice's MODEL_CARD (Alan: CC BY 4.0
style terms). Models are downloaded by the app, not bundled.
