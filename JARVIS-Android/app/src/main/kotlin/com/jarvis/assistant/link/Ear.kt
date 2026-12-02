package com.jarvis.assistant.link

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.core.json.Json
import com.jarvis.core.link.Ulaw
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.util.Base64
import java.util.UUID

/**
 * Walls with Ear on the phone (docs/LINK_PROTOCOL.md §11).
 *  - the PC asks to listen to this phone (`ear_start`): allowed by Settings › PC link › Walls with Ear (ask / allow / off). "Ask" shows a notification with
 *    Allow / Deny (20 s). Streaming runs in [EarService], a foreground service of type microphone with a notification that cannot be hidden while it lasts.
 *  - this phone listens to the PC ([listen]): sends `ear_start`, plays the PC's audio with a small jitter buffer, pings every 5 s.
 * Android only lets an app start using the microphone while it is visible or because the user just tapped its notification; when it can't, the PC is told
 * why ("open JARVIS on the phone once") instead of silence.
 */
object Ear {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    const val CHANNEL = "jarvis_ear"
    const val NOTIF_ASK = 4801
    const val NOTIF_LIVE = 4802
    const val RATE = 16000
    const val FRAME = 1600

    @Volatile var sourceSid: String = ""          // we stream to the PC
    @Volatile var lastPing = 0L
    @Volatile private var pendingSid: String = ""
    @Volatile private var askJob: Job? = null

    // listening to the PC
    @Volatile var sinkSid: String = ""
    @Volatile private var sinkState = ""
    @Volatile private var track: AudioTrack? = null
    private var pingJob: Job? = null

    fun ensureChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = ctx.getSystemService(NotificationManager::class.java)
            if (nm.getNotificationChannel(CHANNEL) == null)
                nm.createNotificationChannel(NotificationChannel(CHANNEL, ctx.getString(R.string.ear_channel), NotificationManager.IMPORTANCE_HIGH))
        }
    }

    private fun post(m: Map<String, Any?>) = JarvisApp.container.link.post(m)

    fun onMessage(ctx: Context, type: String, m: Map<String, Any?>) {
        val sid = Json.str(m["sid"]).orEmpty().take(16)
        when (type) {
            "ear_start" -> onStart(ctx, sid)
            "ear_ping" -> if (sid == sourceSid) lastPing = SystemClock.elapsedRealtime()
            "ear_stop" -> {
                if (sid == sourceSid) EarService.stop(ctx)
                if (sid == pendingSid) { pendingSid = ""; cancelAsk(ctx) }
                if (sid == sinkSid) endSink()
            }
            "ear_state" -> if (sid == sinkSid) {
                sinkState = Json.str(m["state"]).orEmpty()
                if (sinkState == "ended" || sinkState == "denied") { lastWhy = Json.str(m["why"]).orEmpty(); endSink() }
            }
            "ear_audio" -> if (sid == sinkSid && sinkState == "live") {
                val data = try { Base64.getDecoder().decode(Json.str(m["d"]).orEmpty()) } catch (e: Exception) { return }
                val pcm = Ulaw.decode(data)
                try { track?.write(pcm, 0, pcm.size, AudioTrack.WRITE_NON_BLOCKING) } catch (_: Exception) { }
            }
        }
    }

    @Volatile var lastWhy = ""

    private fun onStart(ctx: Context, sid: String) {
        val c = JarvisApp.container
        val policy = c.settings.get(Keys.EAR_ALLOW).ifBlank { "ask" }.lowercase()
        fun deny(why: String) { post(mapOf("t" to "ear_state", "sid" to sid, "state" to "denied", "why" to why)) }
        if (policy == "off") return deny("Walls with Ear is switched off on the phone (Settings › PC link)")
        if (ctx.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return deny("the phone hasn't given JARVIS microphone permission")
        if (sourceSid.isNotEmpty()) return deny("the phone's microphone is already being streamed")
        if (policy == "allow") { if (!EarService.start(ctx, sid)) deny("Android didn't let JARVIS start the microphone from the background - open JARVIS on the phone once and try again"); return }
        // ask: a notification with Allow / Deny; refused after 20 s
        pendingSid = sid
        ensureChannel(ctx)
        val allow = PendingIntent.getBroadcast(ctx, 4811, Intent(ctx, EarDecisionReceiver::class.java).setAction("allow").putExtra("sid", sid), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val denyPi = PendingIntent.getBroadcast(ctx, 4812, Intent(ctx, EarDecisionReceiver::class.java).setAction("deny").putExtra("sid", sid), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = builder(ctx).setSmallIcon(R.drawable.ic_notification).setContentTitle(ctx.getString(R.string.ear_ask_title))
            .setContentText(ctx.getString(R.string.ear_ask_text, c.link.pcName())).setPriority(Notification.PRIORITY_HIGH).setCategory(Notification.CATEGORY_CALL)
            .setTimeoutAfter(20_000).setAutoCancel(true)
            .addAction(Notification.Action.Builder(null, ctx.getString(R.string.ear_allow), allow).build())
            .addAction(Notification.Action.Builder(null, ctx.getString(R.string.ear_deny), denyPi).build()).build()
        try { ctx.getSystemService(NotificationManager::class.java).notify(NOTIF_ASK, n) } catch (_: SecurityException) { pendingSid = ""; return deny("notifications are blocked on the phone, so nobody could allow it") }
        askJob?.cancel()
        askJob = scope.launch { delay(20_000); if (pendingSid == sid) { pendingSid = ""; cancelAsk(ctx); deny("nobody allowed it on the phone") } }
    }

    fun decide(ctx: Context, sid: String, allow: Boolean) {
        cancelAsk(ctx)
        if (sid != pendingSid) return
        pendingSid = ""; askJob?.cancel()
        if (!allow) { post(mapOf("t" to "ear_state", "sid" to sid, "state" to "denied", "why" to "it was refused on the phone")); return }
        if (!EarService.start(ctx, sid)) post(mapOf("t" to "ear_state", "sid" to sid, "state" to "denied", "why" to "Android didn't let JARVIS start the microphone"))
    }

    private fun cancelAsk(ctx: Context) { try { ctx.getSystemService(NotificationManager::class.java).cancel(NOTIF_ASK) } catch (_: Exception) { } }

    @Suppress("DEPRECATION")
    fun builder(ctx: Context): Notification.Builder = if (Build.VERSION.SDK_INT >= 26) Notification.Builder(ctx, CHANNEL) else Notification.Builder(ctx)

    // ============================================================ this phone listens to the PC
    /** Starts hearing the PC's microphone. Returns (ok, text) once the PC accepted, refused or didn't answer (25 s). */
    suspend fun listen(): Pair<Boolean, String> {
        val link = JarvisApp.container.link
        if (!link.connected()) return false to "Your PC isn't connected right now."
        if (sinkSid.isNotEmpty() && sinkState == "live") return true to "Already listening to your PC."
        val sid = UUID.randomUUID().toString().replace("-", "").take(8)
        val buf = AudioTrack.getMinBufferSize(RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT).coerceAtLeast(FRAME * 2 * 3)
        val t = try {
            AudioTrack.Builder()
                .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_MEDIA).setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
                .setAudioFormat(AudioFormat.Builder().setSampleRate(RATE).setEncoding(AudioFormat.ENCODING_PCM_16BIT).setChannelMask(AudioFormat.CHANNEL_OUT_MONO).build())
                .setBufferSizeInBytes(buf).setTransferMode(AudioTrack.MODE_STREAM).build()
        } catch (e: Exception) { return false to "I couldn't open the speaker (${e.javaClass.simpleName})." }
        track = t; t.play()
        sinkSid = sid; sinkState = "asking"; lastWhy = ""
        link.post(mapOf("t" to "ear_start", "sid" to sid, "rate" to RATE, "codec" to "ulaw"))
        val until = SystemClock.elapsedRealtime() + 25_000
        while (SystemClock.elapsedRealtime() < until) {
            if (sinkSid != sid) return false to "Walls with Ear didn't start: ${lastWhy.ifEmpty { "it was refused on the PC" }}."
            if (sinkState == "live") {
                pingJob?.cancel()
                pingJob = scope.launch { while (isActive && sinkSid == sid) { link.post(mapOf("t" to "ear_ping", "sid" to sid)); delay(5_000) } }
                return true to "Listening to your PC's microphone. Say 'stop listening' to end it."
            }
            delay(100)
        }
        stopListening()
        return false to "Your PC didn't accept in time (it asks on the PC unless Walls with Ear is set to Allow there)."
    }

    fun stopListening(): String {
        val sid = sinkSid
        if (sid.isEmpty()) return "I wasn't listening to the PC."
        JarvisApp.container.link.post(mapOf("t" to "ear_stop", "sid" to sid))
        endSink()
        return "Stopped listening to your PC."
    }

    private fun endSink() {
        sinkSid = ""; sinkState = ""
        pingJob?.cancel()
        track?.let { try { it.stop(); it.release() } catch (_: Exception) { } }
        track = null
    }
}

class EarDecisionReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Ear.decide(context, intent.getStringExtra("sid").orEmpty(), intent.action == "allow")
    }
}

/** Streams the microphone to the PC while the PC listens. Foreground service of type microphone: its notification is the "mic is live" indicator. */
class EarService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null

    companion object {
        fun start(ctx: Context, sid: String): Boolean = try {
            val i = Intent(ctx, EarService::class.java).putExtra("sid", sid)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
            true
        } catch (e: Exception) { JarvisApp.container.appLog.w("Ear", "could not start the microphone service (${e.javaClass.simpleName})"); false }

        fun stop(ctx: Context) { try { ctx.stopService(Intent(ctx, EarService::class.java)) } catch (_: Exception) { } }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    @SuppressLint("MissingPermission")
    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val sid = intent?.getStringExtra("sid").orEmpty()
        val c = JarvisApp.container
        Ear.ensureChannel(this)
        val stopPi = PendingIntent.getService(this, 4821, Intent(this, EarService::class.java).setAction("stop"), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        if (intent?.action == "stop") { finish(); return START_NOT_STICKY }
        val n = Ear.builder(this).setSmallIcon(R.drawable.ic_notification).setOngoing(true).setContentTitle(getString(R.string.ear_live_title))
            .setContentText(getString(R.string.ear_live_text, c.link.pcName())).setCategory(Notification.CATEGORY_CALL)
            .addAction(Notification.Action.Builder(null, getString(R.string.ear_stop), stopPi).build()).build()
        try {
            if (Build.VERSION.SDK_INT >= 30) startForeground(Ear.NOTIF_LIVE, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE) else startForeground(Ear.NOTIF_LIVE, n)
        } catch (e: Exception) {
            c.link.post(mapOf("t" to "ear_state", "sid" to sid, "state" to "denied", "why" to "Android didn't let JARVIS use the microphone from the background - open JARVIS on the phone once"))
            stopSelf(); return START_NOT_STICKY
        }
        if (sid.isEmpty() || Ear.sourceSid.isNotEmpty()) return START_NOT_STICKY
        Ear.sourceSid = sid; Ear.lastPing = SystemClock.elapsedRealtime()
        val maxMs = c.settings.int(Keys.EAR_MAX_MINUTES, 60).coerceIn(1, 240) * 60_000L
        job = scope.launch {
            val minBuf = AudioRecord.getMinBufferSize(Ear.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT).coerceAtLeast(Ear.FRAME * 4)
            val rec = try { AudioRecord(MediaRecorder.AudioSource.MIC, Ear.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, minBuf) } catch (e: Exception) { null }
            if (rec == null || rec.state != AudioRecord.STATE_INITIALIZED) {
                c.link.post(mapOf("t" to "ear_state", "sid" to sid, "state" to "denied", "why" to "the phone's microphone is busy or blocked"))
                finish(); return@launch
            }
            c.link.post(mapOf("t" to "ear_state", "sid" to sid, "state" to "live"))
            c.appLog.i("Ear", "streaming the microphone to the PC")
            val t0 = SystemClock.elapsedRealtime()
            val buf = ShortArray(Ear.FRAME)
            var seq = 0
            try {
                rec.startRecording()
                while (isActive && Ear.sourceSid == sid) {
                    val now = SystemClock.elapsedRealtime()
                    if (now - Ear.lastPing > 20_000 || now - t0 > maxMs) break
                    var got = 0
                    while (got < Ear.FRAME && isActive) { val r = rec.read(buf, got, Ear.FRAME - got); if (r <= 0) break; got += r }
                    if (got <= 0) break
                    c.link.post(mapOf("t" to "ear_audio", "sid" to sid, "seq" to seq++, "d" to Base64.getEncoder().encodeToString(Ulaw.encode(buf, 0, got))))
                }
            } finally {
                try { rec.stop() } catch (_: Exception) { }
                rec.release()
                c.link.post(mapOf("t" to "ear_state", "sid" to sid, "state" to "ended"))
                finish()
            }
        }
        return START_NOT_STICKY
    }

    private fun finish() {
        Ear.sourceSid = ""
        try { stopForeground(STOP_FOREGROUND_REMOVE) } catch (_: Exception) { }
        stopSelf()
    }

    override fun onDestroy() { Ear.sourceSid = ""; job?.cancel(); super.onDestroy() }
}
