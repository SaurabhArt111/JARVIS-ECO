package com.jarvis.assistant.voice

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import com.jarvis.core.ports.SpeechChannel
import com.jarvis.core.ports.Speaker
import com.jarvis.core.settings.Keys
import com.jarvis.core.settings.Settings
import com.jarvis.core.util.BZip2InputStream
import com.jarvis.core.util.JarvisLog
import com.jarvis.core.util.Tar
import com.jarvis.core.wake.WakeDetection
import com.jarvis.core.wake.WakeWordEngine
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OfflineModelConfig
import com.k2fsa.sherpa.onnx.OfflineMoonshineModelConfig
import com.k2fsa.sherpa.onnx.OfflineRecognizer
import com.k2fsa.sherpa.onnx.OfflineRecognizerConfig
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import com.k2fsa.sherpa.onnx.FeatureConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.channelFlow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FilterInputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import kotlin.math.sqrt

/**
 * Jarvis' own voice on the phone - the same C++ engine (sherpa-onnx) and the same models as JARVIS Desktop (Backend/voice/Sherpa.py):
 *   wake word   "Hey Jarvis" keyword spotter, 17 MB, runs all the time at very low power, nothing leaves the phone
 *   speech in   Moonshine tiny, ~0.2 s for a command, offline (English)
 *   speech out  Piper "Alan" (British) - the Jarvis voice of the PC
 * The packs are .tar.bz2 files from the sherpa-onnx GitHub releases, unpacked on the phone with core's [BZip2InputStream] (only the files that are needed).
 * Android's own recogniser and voice stay as the fallback (other languages, packs not downloaded, Settings › Voice › Engine = system).
 */
class VoicePackStore(context: Context, private val settings: Settings, private val log: JarvisLog = JarvisLog.None) {
    data class Pack(val id: String, val title: String, val url: String, val sizeMb: Int, val marker: String, val keep: (String) -> Boolean)

    private val ctx = context.applicationContext
    val root = File(ctx.filesDir, "voice")

    companion object {
        private const val REL = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
        val KWS = Pack("kws", "Wake word (Hey Jarvis)", "$REL/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2", 17,
            "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx") { n -> n.endsWith(".int8.onnx") || n.endsWith("/tokens.txt") }
        val ASR = Pack("asr", "Speech recognition (Moonshine)", "$REL/asr-models/sherpa-onnx-moonshine-tiny-en-int8.tar.bz2", 107,
            "encode.int8.onnx") { n -> n.endsWith(".onnx") || n.endsWith("/tokens.txt") }
        val TTS = Pack("tts", "Jarvis voice (Piper Alan)", "$REL/tts-models/vits-piper-en_GB-alan-medium.tar.bz2", 67,
            "en_GB-alan-medium.onnx") { n -> n.endsWith(".onnx") || n.endsWith("/tokens.txt") || n.contains("/espeak-ng-data/") }
        val ALL = listOf(KWS, ASR, TTS)
        /** "HEY JARVIS" etc. as the keyword model's BPE tokens (same table as the desktop). */
        val KEYWORDS = mapOf("hey_jarvis" to "▁HE Y ▁JA R VI S", "ok_jarvis" to "▁O K ▁JA R VI S", "hi_jarvis" to "▁HI ▁JA R VI S", "jarvis" to "▁JA R VI S")
        val SENSITIVITY = mapOf("low" to (1.5f to 0.32f), "medium" to (2.4f to 0.2f), "high" to (3.0f to 0.12f), "max" to (3.6f to 0.08f))
        /** v1.4.2: the phrases, spelled out; turned into the model's own tokens from its tokens.txt (see [keywordsFile]). Sound-alikes help Indian /
         *  British / American accents ("jarvis" is often heard as "jarves", "jervis"). */
        val PHRASES = linkedMapOf("hey_jarvis" to "HEY JARVIS", "ok_jarvis" to "OK JARVIS", "okay_jarvis" to "OKAY JARVIS", "hi_jarvis" to "HI JARVIS",
            "jarvis" to "JARVIS", "hey_jervis" to "HEY JERVIS", "hey_jarves" to "HEY JARVES", "hey_jarvas" to "HEY JARVAS", "a_jarvis" to "A JARVIS")
        val GITHUB_HOSTS = setOf("github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com", "github-releases.githubusercontent.com")
    }

    fun dir(p: Pack) = File(root, p.id)
    fun ready(p: Pack): Boolean = File(dir(p), ".ok").isFile && (dir(p).walk().any { it.name == p.marker })
    fun kwsReady() = ready(KWS)
    fun asrReady() = ready(ASR)
    fun ttsReady() = ready(TTS)
    /** For the old "wake word models" UI: the wake word pack is there. */
    fun verified() = kwsReady()
    fun totalBytes(): Long = if (root.exists()) root.walk().filter { it.isFile }.sumOf { it.length() } else 0L
    fun deleteAll() { root.deleteRecursively(); Sherpa.release() }
    fun missing(): List<Pack> = ALL.filter { !ready(it) }
    fun missingMb(): Int = missing().sumOf { it.sizeMb }

    fun folderOf(p: Pack): File? = dir(p).walk().firstOrNull { it.name == p.marker }?.parentFile

    /** Downloads + unpacks what is missing (or [only]). Cold flow: runs while collected; cancelling stops it and removes the partial pack. */
    fun download(only: List<Pack> = missing()): Flow<ModelProgress> = channelFlow {
        root.mkdirs()
        for ((i, p) in only.withIndex()) {
            val part = File(root, p.id + ".part")
            part.deleteRecursively(); part.mkdirs()
            try {
                var conn: HttpURLConnection? = null
                var url = URL(p.url)
                for (hop in 0 until 6) {                         // follow GitHub's redirects by hand, HTTPS + GitHub hosts only
                    if (url.protocol != "https" || GITHUB_HOSTS.none { url.host == it || url.host.endsWith(".githubusercontent.com") }) throw java.io.IOException("refused a download from ${url.host}")
                    val cn = url.openConnection() as HttpURLConnection
                    cn.instanceFollowRedirects = false; cn.connectTimeout = 15_000; cn.readTimeout = 30_000
                    val code = cn.responseCode
                    if (code in 300..399) { url = URL(url, cn.getHeaderField("Location")); cn.disconnect(); continue }
                    if (code != 200) throw java.io.IOException("HTTP $code")
                    conn = cn; break
                }
                val c = conn ?: throw java.io.IOException("too many redirects")
                val total = c.contentLengthLong.takeIf { it > 0 } ?: (p.sizeMb * 1_048_576L)
                var bytes = 0L
                var lastEmit = 0L
                val counting = object : FilterInputStream(c.inputStream) {
                    override fun read(): Int { val b = super.read(); if (b >= 0) bytes++; return b }
                    override fun read(b: ByteArray, off: Int, len: Int): Int { val n = super.read(b, off, len); if (n > 0) bytes += n; return n }
                }
                val ctxJob = currentCoroutineContext()
                trySend(ModelProgress.Downloading(p.title, i + 1, only.size, 0, total))
                withContext(Dispatchers.IO) {
                    counting.use { raw ->
                        Tar.read(BZip2InputStream(raw)) { e, s ->
                            ctxJob.ensureActive()
                            if (bytes - lastEmit > 512 * 1024) { lastEmit = bytes; trySend(ModelProgress.Downloading(p.title, i + 1, only.size, bytes, total)) }
                            if (!p.keep(e.name) || e.name.contains("..")) return@read
                            val out = File(part, e.name)
                            out.parentFile?.mkdirs()
                            out.outputStream().use { s.copyTo(it, 64 * 1024) }
                        }
                    }
                }
                send(ModelProgress.Verifying)
                if (part.walk().none { it.name == p.marker }) throw java.io.IOException("the pack didn't contain ${p.marker}")
                File(part, ".ok").writeText("1")
                dir(p).deleteRecursively()
                if (!part.renameTo(dir(p))) throw java.io.IOException("couldn't move the pack into place")
                log.i("Voice", "installed the ${p.id} pack")
            } catch (e: CancellationException) {
                part.deleteRecursively(); throw e
            } catch (e: Exception) {
                part.deleteRecursively()
                log.w("Voice", "pack ${p.id} failed (${e.javaClass.simpleName})")
                send(ModelProgress.Failed("${p.title} couldn't be downloaded (${e.message ?: e.javaClass.simpleName}). Check the connection and try again."))
                return@channelFlow
            }
        }
        Sherpa.release()
        send(ModelProgress.Done)
    }.flowOn(Dispatchers.IO)

    fun keywordsFile(): File {
        val (boost, thr) = SENSITIVITY[settings.get(Keys.WAKE_SENSITIVITY).lowercase()] ?: SENSITIVITY.getValue("medium")
        val f = File(root, "keywords.txt")
        // v1.4.2: tokens come from the model's own vocabulary. The hand-written token strings could contain pieces the model doesn't know, and such a
        // keyword is silently ignored - one reason "Hey Jarvis" was missed. Greedy longest-match over tokens.txt; hand-written list as a fallback.
        val vocab = try {
            File(dir(KWS).walk().firstOrNull { it.name == "tokens.txt" }?.path ?: "").readLines().mapNotNull { it.trim().substringBefore(' ').takeIf { t -> t.isNotEmpty() } }.toSet()
        } catch (_: Exception) { emptySet() }
        fun tokenize(phrase: String): String? {
            val out = ArrayList<String>()
            for (w in phrase.uppercase().split(' ').filter { it.isNotBlank() }) {
                var rest = "▁$w"
                while (rest.isNotEmpty()) {
                    val piece = (rest.length downTo 1).map { rest.substring(0, it) }.firstOrNull { it in vocab } ?: return null
                    out += piece; rest = rest.substring(piece.length)
                }
            }
            return out.joinToString(" ")
        }
        val lines = if (vocab.size > 50) PHRASES.mapNotNull { (name, ph) -> tokenize(ph)?.let { "$it :$boost #$thr @$name\n" } } else emptyList()
        f.writeText(lines.joinToString("").ifEmpty { KEYWORDS.entries.joinToString("") { (name, toks) -> "$toks :$boost #$thr @$name\n" } })
        return f
    }
}

/** Loaded engines, shared (loading a model takes ~0.5-2 s; they stay in memory while JARVIS runs). */
object Sherpa {
    @Volatile private var asr: OfflineRecognizer? = null
    @Volatile private var tts: OfflineTts? = null
    private val lock = Any()
    /** v1.3: one native recognition at a time, and never [release] while one runs (freeing the model under a running decode crashed natively). */
    val decodeLock = Any()
    private fun threads() = Runtime.getRuntime().availableProcessors().coerceIn(1, 4) / 2 + 1

    fun libraryLoaded(): Boolean = try { System.loadLibrary("sherpa-onnx-jni"); true } catch (e: Throwable) { false }

    fun recognizer(store: VoicePackStore): OfflineRecognizer? = synchronized(lock) {
        asr ?: run {
            val d = store.folderOf(VoicePackStore.ASR) ?: return null
            if (!libraryLoaded()) return null
            OfflineRecognizer(null, OfflineRecognizerConfig(featConfig = FeatureConfig(sampleRate = 16000, featureDim = 80), modelConfig = OfflineModelConfig(
                moonshine = OfflineMoonshineModelConfig(preprocessor = "$d/preprocess.onnx", encoder = "$d/encode.int8.onnx",
                    uncachedDecoder = "$d/uncached_decode.int8.onnx", cachedDecoder = "$d/cached_decode.int8.onnx"),
                tokens = "$d/tokens.txt", numThreads = threads()))).also { asr = it }
        }
    }

    fun voice(store: VoicePackStore): OfflineTts? = synchronized(lock) {
        tts ?: run {
            val d = store.folderOf(VoicePackStore.TTS) ?: return null
            if (!libraryLoaded()) return null
            OfflineTts(null, OfflineTtsConfig(model = OfflineTtsModelConfig(vits = OfflineTtsVitsModelConfig(model = "$d/${VoicePackStore.TTS.marker}",
                tokens = "$d/tokens.txt", dataDir = "$d/espeak-ng-data",
                // v1.4.2: a calmer delivery - less random emphasis (noise), a touch slower; "Alan" sounded hard and too forceful
                noiseScale = 0.52f, noiseScaleW = 0.7f, lengthScale = 1.06f), numThreads = threads()), maxNumSentences = 1)).also { tts = it }
        }
    }

    fun release() = synchronized(decodeLock) { synchronized(lock) {
        try { asr?.release() } catch (_: Throwable) { }
        try { tts?.release() } catch (_: Throwable) { }
        asr = null; tts = null
    } }
}

/** "Hey Jarvis" with sherpa-onnx's keyword spotter (replaces the ONNX Runtime openWakeWord engine; same [WakeWordEngine] contract). */
class SherpaWakeEngine private constructor(private val kws: KeywordSpotter, private var stream: OnlineStream) : WakeWordEngine {
    override val phrase: String = "Hey Jarvis"
    private val buf = FloatArray(16000)

    companion object {
        fun create(store: VoicePackStore): SherpaWakeEngine? {
            val d = store.folderOf(VoicePackStore.KWS) ?: return null
            if (!Sherpa.libraryLoaded()) return null
            fun pick(base: String) = File(d, d.list()?.firstOrNull { it.startsWith(base) && it.endsWith(".int8.onnx") } ?: "$base.onnx").path
            val kws = KeywordSpotter(null, KeywordSpotterConfig(featConfig = FeatureConfig(sampleRate = 16000, featureDim = 80),
                modelConfig = OnlineModelConfig(transducer = OnlineTransducerModelConfig(encoder = pick("encoder"), decoder = pick("decoder"), joiner = pick("joiner")),
                    tokens = "$d/tokens.txt", numThreads = 1, provider = "cpu"), keywordsFile = store.keywordsFile().path))
            return SherpaWakeEngine(kws, kws.createStream())
        }
    }

    override fun feed(pcm: ShortArray, length: Int): WakeDetection? {
        val n = minOf(length, buf.size)
        for (i in 0 until n) buf[i] = pcm[i] / 32768f
        stream.acceptWaveform(buf.copyOf(n), 16000)
        var hit: WakeDetection? = null
        while (kws.isReady(stream)) {
            kws.decode(stream)
            val r = kws.getResult(stream)
            if (r.keyword.isNotBlank()) { hit = WakeDetection(1f, System.currentTimeMillis(), r.keyword.replace('_', ' ')); kws.reset(stream) }
        }
        return hit
    }

    override fun reset() { try { stream.release() } catch (_: Throwable) { }; stream = kws.createStream() }
    override fun close() { try { stream.release() } catch (_: Throwable) { }; try { kws.release() } catch (_: Throwable) { } }
}

/**
 * One spoken request recognised on the phone with Moonshine: own microphone loop with an energy endpointer (like the desktop: speech starts after ~100 ms
 * above the noise floor, ends after 0.6 s of quiet, at most 12 s), then a single decode (~0.2 s). Same events as [VoiceInput].
 */
class SherpaListener(private val ctx: Context, private val store: VoicePackStore, private val log: JarvisLog) {
    @SuppressLint("MissingPermission")
    fun listenOnce(): Flow<VoiceEvent> = callbackFlow {
        if (ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            trySend(VoiceEvent.Failed(VoiceError.NO_PERMISSION, VoiceInput.errorText(VoiceError.NO_PERMISSION))); close(); return@callbackFlow
        }
        val job = launch(Dispatchers.IO) {
            // v1.3: nothing in here may escape - an exception used to end the flow with an error and close the app
            try { capture(this@callbackFlow) } catch (ce: CancellationException) { throw ce } catch (t: Throwable) {
                log.w("Voice", "offline listening failed (${t.javaClass.simpleName})")
                trySend(VoiceEvent.Failed(VoiceError.AUDIO, VoiceInput.errorText(VoiceError.AUDIO)))
            }
            close()
        }
        awaitClose { job.cancel() }
    }

    @SuppressLint("MissingPermission")
    private suspend fun capture(out: kotlinx.coroutines.channels.ProducerScope<VoiceEvent>) {
        val rec0 = try { Sherpa.recognizer(store) } catch (t: Throwable) { log.w("Voice", "offline model did not load (${t.javaClass.simpleName})"); null }
        if (rec0 == null) { out.trySend(VoiceEvent.Failed(VoiceError.UNAVAILABLE, "The offline speech model isn't ready.")); return }
        val rate = 16000
        val min = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT).coerceAtLeast(rate)
        var ar: AudioRecord? = null
        for (attempt in 0 until 3) {                 // the wake word may still be letting go of the microphone: try again shortly
            val a = try { AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, min) } catch (e: Exception) { null }
            if (a != null && a.state == AudioRecord.STATE_INITIALIZED) {
                val started = try { a.startRecording(); a.recordingState == AudioRecord.RECORDSTATE_RECORDING } catch (e: Exception) { false }
                if (started) { ar = a; break }
                try { a.stop() } catch (_: Exception) { }
            }
            try { a?.release() } catch (_: Exception) { }
            kotlinx.coroutines.delay(250L * (attempt + 1))
        }
        val rec = ar ?: run { out.trySend(VoiceEvent.Failed(VoiceError.BUSY, VoiceInput.errorText(VoiceError.BUSY))); return }
        val frame = ShortArray(512)
        var audio = ShortArray(rate * 4)
        var n = 0
        var floor = 0.004f
        var run = 0; var silence = 0; var voiced = 0
        var inSpeech = false
        val pre = ArrayDeque<ShortArray>()
        val frameS = 512f / rate
        var elapsed = 0f
        fun append(src: ShortArray, len: Int) {
            if (n + len > audio.size) audio = audio.copyOf(maxOf(audio.size * 2, n + len))
            System.arraycopy(src, 0, audio, n, len); n += len
        }
        try {
            out.trySend(VoiceEvent.Ready)
            while (out.isActive) {
                var got = 0
                while (got < frame.size) { val r = rec.read(frame, got, frame.size - got); if (r <= 0) break; got += r }
                if (got <= 0) break
                elapsed += frameS
                var sum = 0.0
                for (i in 0 until got) { val v = frame[i] / 32768.0; sum += v * v }
                val rms = sqrt(sum / got).toFloat()
                out.trySend(VoiceEvent.Level((rms * 9f).coerceIn(0f, 1f)))
                if (!inSpeech) {
                    if (rms < floor * 2.2f) floor = maxOf(0.0015f, floor * 0.97f + rms * 0.03f)
                    pre.addLast(frame.copyOf(got)); if (pre.size > 10) pre.removeFirst()
                    run = if (rms > maxOf(floor * 3.2f, 0.009f)) run + 1 else 0
                    if (run >= 3) { inSpeech = true; out.trySend(VoiceEvent.Speaking); pre.forEach { f -> append(f, f.size) }; pre.clear(); voiced = 3; silence = 0 }
                    else if (elapsed > 7f) { out.trySend(VoiceEvent.Failed(VoiceError.NO_MATCH, VoiceInput.errorText(VoiceError.NO_MATCH))); return }
                } else {
                    append(frame, got)
                    val sp = rms > maxOf(floor * 2.4f, 0.007f)
                    silence = if (sp) 0 else silence + 1
                    if (sp) voiced++
                    if (silence * frameS >= 0.6f || n >= rate * 12) break
                }
            }
        } finally {
            try { rec.stop() } catch (_: Exception) { }
            try { rec.release() } catch (_: Exception) { }
        }
        if (!out.isActive) return
        if (!inSpeech || voiced * frameS < 0.2f) { out.trySend(VoiceEvent.Failed(VoiceError.NO_MATCH, VoiceInput.errorText(VoiceError.NO_MATCH))); return }
        val samples = FloatArray(n + rate / 5) { i -> if (i < n) audio[i] / 32768f else 0f }
        val t0 = System.currentTimeMillis()
        val text = synchronized(Sherpa.decodeLock) {
            try {
                val r = Sherpa.recognizer(store) ?: return@synchronized ""        // released meanwhile (packs re-downloaded): nothing to decode with
                val st = r.createStream()
                try { st.acceptWaveform(samples, rate); r.decode(st); r.getResult(st).text.trim() } finally { st.release() }
            } catch (e: Throwable) { log.w("Voice", "offline recognition failed (${e.javaClass.simpleName})"); "" }
        }
        log.i("Voice", "offline recognition: ${System.currentTimeMillis() - t0} ms for ${n / rate.toFloat()} s")
        out.trySend(if (text.isEmpty()) VoiceEvent.Failed(VoiceError.NO_MATCH, VoiceInput.errorText(VoiceError.NO_MATCH)) else VoiceEvent.Final(text))
    }
}

/** The Piper "Alan" voice (like the PC) when downloaded and chosen; Android's voice otherwise or when Piper fails. */
class JarvisSpeaker(context: Context, private val settings: Settings, private val store: VoicePackStore, private val fallback: Speaker, private val log: JarvisLog) : Speaker {
    private val ctx = context.applicationContext
    private val audio = ctx.getSystemService(AudioManager::class.java)
    private val gate = Mutex()
    @Volatile private var track: AudioTrack? = null
    @Volatile private var speaking = false
    @Volatile private var generation = 0

    private fun usePiper() = settings.get(Keys.VOICE_TTS).ifBlank { "auto" }.lowercase() != "system" && store.ttsReady()

    override suspend fun speak(text: String, channel: SpeechChannel): Boolean {
        if (!usePiper()) return fallback.speak(text, channel)
        val gen = ++generation
        return gate.withLock {
            withContext(Dispatchers.IO) {
                val tts = try { Sherpa.voice(store) } catch (e: Throwable) { null } ?: return@withContext fallback.speak(text, channel)
                val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
                    .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build()).build()
                audio.requestAudioFocus(focus)
                speaking = true
                try {
                    val parts = text.split(Regex("(?<=[.!?])\\s+")).map { it.trim() }.filter { it.isNotEmpty() }.ifEmpty { listOf(text) }
                    val speed = settings.get(Keys.SPEECH_RATE).toFloatOrNull()?.coerceIn(0.6f, 1.8f) ?: 1.05f
                    for (p in parts) {
                        if (gen != generation) return@withContext true
                        val a = tts.generate(p, 0, speed)
                        if (a.samples.isEmpty()) continue
                        play(if (settings.flag("VoiceSoft", true)) soften(a.samples, a.sampleRate) else a.samples, a.sampleRate, gen)
                    }
                    true
                } catch (e: Throwable) {
                    log.w("Speech", "Piper failed (${e.javaClass.simpleName}); using the system voice")
                    fallback.speak(text, channel)
                } finally {
                    speaking = false
                    audio.abandonAudioFocusRequest(focus)
                }
            }
        }
    }

    /** v1.4.2 "softer voice": rounds off the harsh top end (gentle low-pass blended in), evens the loudness to a comfortable level
     *  instead of near full scale, and fades each sentence in and out so it never starts with a click. Settings key VoiceSoft (on). */
    private fun soften(x: FloatArray, rate: Int): FloatArray {
        if (x.isEmpty()) return x
        val y = FloatArray(x.size)
        val rc = 1.0 / (2 * Math.PI * 5200.0)
        val dt = 1.0 / rate
        val a = (dt / (rc + dt)).toFloat()
        var lp = 0f
        var peak = 1e-6f
        for (i in x.indices) {
            lp += a * (x[i] - lp)
            val v = 0.55f * lp + 0.45f * x[i]
            y[i] = v
            val m = kotlin.math.abs(v); if (m > peak) peak = m
        }
        val g = (0.62f / peak).coerceAtMost(1.6f)
        val fade = (rate * 0.012).toInt().coerceAtMost(y.size / 4)
        for (i in y.indices) {
            var v = y[i] * g
            if (i < fade) v *= i.toFloat() / fade
            if (i > y.size - fade) v *= (y.size - i).toFloat() / fade
            y[i] = v
        }
        return y
    }

    private fun play(samples: FloatArray, rate: Int, gen: Int) {
        val t = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ASSISTANT).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(rate).setEncoding(AudioFormat.ENCODING_PCM_FLOAT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
            .setBufferSizeInBytes(maxOf(AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_FLOAT), samples.size * 4))
            .setTransferMode(AudioTrack.MODE_STATIC).build()
        track = t
        try {
            t.write(samples, 0, samples.size, AudioTrack.WRITE_BLOCKING)
            t.play()
            val ms = samples.size * 1000L / rate
            val until = System.currentTimeMillis() + ms + 80
            while (System.currentTimeMillis() < until && gen == generation) Thread.sleep(20)
        } finally {
            try { t.stop() } catch (_: Exception) { }
            t.release(); if (track === t) track = null
        }
    }

    override fun stop() { generation++; try { track?.stop() } catch (_: Exception) { }; fallback.stop() }
    override fun isSpeaking(): Boolean = speaking || fallback.isSpeaking()
}
