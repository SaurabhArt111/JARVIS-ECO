package com.jarvis.assistant.link

import android.app.Notification
import android.app.PendingIntent
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.AudioManager
import android.media.Ringtone
import android.media.RingtoneManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.BatteryManager
import android.os.Handler
import android.os.Looper
import android.provider.ContactsContract
import android.provider.MediaStore
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.platform.NotificationHelper
import com.jarvis.core.brain.Vault
import com.jarvis.core.json.Json
import com.jarvis.core.link.CmdResult
import com.jarvis.core.link.FileSink
import com.jarvis.core.link.LinkHost
import com.jarvis.core.link.LinkPeer
import com.jarvis.core.model.Origin
import com.jarvis.core.tools.ToolContext
import java.io.OutputStream

/**
 * What the paired PC may do on this phone (docs/LINK_PROTOCOL.md §7): run a request through the normal engine (same safety rules and lock-screen
 * policy as anything said to the phone), run one tool, ring the phone, set the clipboard, show a shared contact, look contacts up, save a received
 * file in Downloads/JARVIS, report status and share the Brain vault. Nothing here bypasses a permission: a missing one is reported back honestly.
 */
class AndroidLinkHost(private val ctx: Context, private val c: AppContainer) : LinkHost {
    private val main = Handler(Looper.getMainLooper())

    override suspend fun runCommand(text: String, peer: LinkPeer, speak: Boolean): CmdResult {
        val reply = c.engine.submit(text, Origin.REMOTE, c.lockState.read(), echo = true)
        // v1.4: the phone is waiting for an answer ("Your phone is locked. Do you want me to call …? Say yes") - kind "ask" tells the PC to
        // send the user's next reply here instead of starting the request again (that was the endless "say yes" loop).
        val asks = reply.extras["expect_reply"] == true || reply.extras["pending"] != null
        return CmdResult(reply.ok, reply.text, if (asks) "ask" else reply.kind.name.lowercase())
    }

    override suspend fun runTool(tool: String, args: Map<String, Any?>, peer: LinkPeer): CmdResult {
        if (tool == "ring") return PhoneRinger.ring(ctx, c, peer.name)
        if (tool == "stop_ring") { PhoneRinger.stop(ctx); return CmdResult(true, "Stopped ringing.") }
        if (tool == "location") {                     // "where is my phone" asked on the PC: the GPS position (location must be on; never switched on silently)
            val (f, why) = c.extras.location(fresh = Json.bool(args["fresh"]) != false)
            return if (f == null) CmdResult(false, why)
            else CmdResult(true, "Your phone is at %.5f, %.5f (within about %.0f m).".format(java.util.Locale.ROOT, f.lat, f.lon, f.accM),
                data = mapOf("lat" to f.lat, "lon" to f.lon, "acc" to f.accM, "at" to f.atMs, "src" to "phone"))
        }
        val ex = c.engine.executor.execute(tool, args, ToolContext(c.services, Origin.REMOTE, c.lockState.read(), c.engine.dialog))
        val o = ex.outcome
        return CmdResult(o.ok, o.reply?.text?.takeIf { it.isNotBlank() } ?: o.note)
    }

    override fun setClipboard(text: String, peer: LinkPeer) {
        com.jarvis.assistant.ui.MainActivity.lastClip = text            // not sent back to the PC when JARVIS gets the focus
        main.post {
            try {
                ctx.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(ClipData.newPlainText("JARVIS", text))
                LinkUi.received(ctx, ctx.getString(R.string.link_clip_received, peer.name))
            } catch (e: Exception) { c.appLog.w("Link", "setting the clipboard failed (${e.javaClass.simpleName})") }
        }
    }

    override fun onContact(contact: Map<String, Any?>, peer: LinkPeer) {
        val name = contact["name"]?.toString().orEmpty().take(80)
        val phones = (contact["phones"] as? List<*>)?.mapNotNull { it?.toString() }.orEmpty()
        val emails = (contact["emails"] as? List<*>)?.mapNotNull { it?.toString() }.orEmpty()
        val insert = Intent(ContactsContract.Intents.Insert.ACTION).setType(ContactsContract.RawContacts.CONTENT_TYPE)
            .putExtra(ContactsContract.Intents.Insert.NAME, name)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        phones.firstOrNull()?.let { insert.putExtra(ContactsContract.Intents.Insert.PHONE, it) }
        emails.firstOrNull()?.let { insert.putExtra(ContactsContract.Intents.Insert.EMAIL, it) }
        val pi = PendingIntent.getActivity(ctx, 7301, insert, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(ctx, NotificationHelper.CH_RESULTS).setSmallIcon(R.drawable.ic_notification).setAutoCancel(true)
            .setContentTitle(ctx.getString(R.string.link_contact_title, peer.name))
            .setContentText(listOf(name, phones.firstOrNull().orEmpty()).filter { it.isNotEmpty() }.joinToString(" · "))
            .setContentIntent(pi).setVisibility(Notification.VISIBILITY_PRIVATE)
            .addAction(Notification.Action.Builder(null, ctx.getString(R.string.link_contact_save), pi).build())
            .build()
        c.notificationHelper.post(7300, n)
    }

    override suspend fun findContacts(query: String): List<Map<String, Any?>> {
        val r = c.services.contacts.search(query, 5)
        return r.matches.map { m -> mapOf("name" to m.displayName, "phones" to m.numbers.map { it.number }, "emails" to emptyList<String>()) }
    }

    override fun openIncomingFile(name: String, size: Long, mime: String): FileSink? {
        val resolver = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime.ifBlank { "application/octet-stream" })
            put(MediaStore.MediaColumns.RELATIVE_PATH, "Download/JARVIS")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = try { resolver.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, values) } catch (e: Exception) { null } ?: return null
        val os = try { resolver.openOutputStream(uri) } catch (e: Exception) { null } ?: run { resolver.delete(uri, null, null); return null }
        return object : FileSink {
            override val out: OutputStream = os
            override fun finish(ok: Boolean): String {
                try { os.close() } catch (e: Exception) { }
                return if (ok) {
                    resolver.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
                    LinkUi.fileReceived(ctx, c, name, uri)
                    "Downloads/JARVIS"
                } else { try { resolver.delete(uri, null, null) } catch (e: Exception) { }; "" }
            }
        }
    }

    override fun presence(): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        out["kind"] = "android"
        try {
            val bm = ctx.getSystemService(BatteryManager::class.java)
            if (bm != null) { out["battery"] = bm.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY); out["charging"] = bm.isCharging }
        } catch (e: Exception) { }
        try {
            val cm = ctx.getSystemService(ConnectivityManager::class.java)
            val caps = cm?.getNetworkCapabilities(cm.activeNetwork)
            out["net"] = when {
                caps == null -> "offline"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "Wi-Fi"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "mobile data"
                else -> "online"
            }
        } catch (e: Exception) { }
        try {
            val am = ctx.getSystemService(AudioManager::class.java)
            if (am != null) out["ringer"] = when (am.ringerMode) { AudioManager.RINGER_MODE_SILENT -> "silent"; AudioManager.RINGER_MODE_VIBRATE -> "vibrate"; else -> "normal" }
        } catch (e: Exception) { }
        out["locked"] = c.lockState.read().deviceLocked
        try { c.services.media.nowPlaying()?.let { t -> out["playing"] = (t.title + if (t.artist.isNotBlank()) " - ${t.artist}" else "").take(100) } } catch (e: Exception) { }
        out["caps"] = listOf("calls", "sms", "contacts", "notifications", "clipboard", "files", "flashlight", "ring", "ear", "location", "whatsapp_calls")
        return out
    }

    override fun vault(): Vault? = if (c.settings.flag(com.jarvis.core.settings.Keys.BRAIN_ENABLED, true)) c.brain.vault else null

    override fun onMessage(type: String, m: Map<String, Any?>) {
        when {
            type.startsWith("ear_") -> Ear.onMessage(ctx, type, m)
            type == "loc" -> {}                       // the PC doesn't send live positions (it has no GPS)
            type == "cfg" -> com.jarvis.assistant.data.ServerSync.adoptFromPc(c, m)
            type == "bandoor_state" -> {
                LinkService.refresh(ctx)
                // v1.4: someone is guessing the Bhandoor PIN on the PC - from the 3rd wrong try the phone says so, with what to do
                val wrong = (m["wrong"] as? Number)?.toInt() ?: 0
                if (m["locked"] == true && wrong >= 3 && wrong != lastWrongTold) {
                    lastWrongTold = wrong
                    val wait = (m["wait"] as? Number)?.toInt() ?: 0
                    c.notificationHelper.postServerMessage(ctx.getString(R.string.band_wrong_title, wrong),
                        ctx.getString(R.string.band_wrong_text) + (if (wait > 0) " " + ctx.getString(R.string.band_wrong_wait, wait) else ""))
                }
                if (m["locked"] != true) lastWrongTold = 0
            }
        }
    }

    @Volatile private var lastWrongTold = 0

    override fun onEvent(event: String, data: Map<String, Any?>) {
        when (event) {
            "paired" -> LinkUi.received(ctx, ctx.getString(R.string.link_paired_toast, data["peer"]?.toString().orEmpty()))
            "file" -> if (data["state"] == "failed") LinkUi.received(ctx, ctx.getString(R.string.link_file_failed, data["name"]?.toString().orEmpty()))
        }
        LinkService.refresh(ctx)
    }
}

/** "Find my phone": rings the alarm sound at full alarm volume for 30 s, with a notification to stop it. */
object PhoneRinger {
    @Volatile private var ringtone: Ringtone? = null
    private val stopper = Handler(Looper.getMainLooper())
    const val NOTIF_ID = 7310

    fun ring(ctx: Context, c: AppContainer, from: String): CmdResult {
        return try {
            stop(ctx)
            val uri = RingtoneManager.getActualDefaultRingtoneUri(ctx, RingtoneManager.TYPE_ALARM) ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            val r = RingtoneManager.getRingtone(ctx, uri) ?: return CmdResult(false, "The phone has no ringtone it can play.")
            r.audioAttributes = AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_ALARM).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build()
            if (android.os.Build.VERSION.SDK_INT >= 28) r.isLooping = true
            ctx.getSystemService(AudioManager::class.java)?.let { am -> am.setStreamVolume(AudioManager.STREAM_ALARM, am.getStreamMaxVolume(AudioManager.STREAM_ALARM), 0) }
            r.play()
            ringtone = r
            stopper.postDelayed({ stop(ctx) }, 30_000)
            val stopPi = PendingIntent.getService(ctx, 7311, Intent(ctx, LinkService::class.java).setAction(LinkService.ACTION_STOP_RING), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val n = Notification.Builder(ctx, NotificationHelper.CH_REMINDERS).setSmallIcon(R.drawable.ic_notification).setOngoing(true)
                .setContentTitle(ctx.getString(R.string.link_ring_title)).setContentText(ctx.getString(R.string.link_ring_text, from))
                .setContentIntent(stopPi).addAction(Notification.Action.Builder(null, ctx.getString(R.string.link_ring_stop), stopPi).build()).build()
            c.notificationHelper.post(NOTIF_ID, n)
            CmdResult(true, "Your phone is ringing (30 seconds).")
        } catch (e: Exception) {
            CmdResult(false, "The phone couldn't ring (${e.javaClass.simpleName}).")
        }
    }

    fun stop(ctx: Context) {
        stopper.removeCallbacksAndMessages(null)
        try { ringtone?.stop() } catch (e: Exception) { }
        ringtone = null
        try { ctx.getSystemService(android.app.NotificationManager::class.java)?.cancel(NOTIF_ID) } catch (e: Exception) { }
    }
}
