package com.jarvis.assistant.link

import android.app.Activity
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.OpenableColumns
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import kotlinx.coroutines.launch

/**
 * "Send to PC": the target in Android's share sheet (text, links, photos, any file, contact cards) and the "Send clipboard to PC" action of the
 * notification and the Quick Settings tile. Invisible: it does its job and closes. Android 10+ lets an app read the clipboard only while it has the
 * focus, which is why the clipboard is read in [onWindowFocusChanged] of this (briefly focused) activity and not by the background service.
 */
class ShareToPcActivity : Activity() {
    companion object { const val ACTION_SEND_CLIPBOARD = "com.jarvis.assistant.link.SEND_CLIPBOARD" }

    private val c get() = JarvisApp.container
    private var handled = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (intent?.action != ACTION_SEND_CLIPBOARD) { handled = true; handle(intent); finish() }
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus || handled) return
        handled = true
        val text = try { getSystemService(ClipboardManager::class.java)?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(this)?.toString() } catch (e: Exception) { null }
        when {
            text.isNullOrBlank() -> LinkUi.received(this, getString(R.string.link_clip_empty))
            !c.link.connected() -> LinkUi.received(this, getString(R.string.link_not_connected))
            c.link.sendClipboard(text) -> LinkUi.received(this, getString(R.string.link_clip_sent, c.link.pcName()))
        }
        finish()
    }

    private fun handle(i: Intent?) {
        i ?: return
        if (!c.link.connected()) { LinkUi.received(this, getString(R.string.link_not_connected)); return }
        val type = i.type.orEmpty()
        val uris: List<Uri> = when (i.action) {
            Intent.ACTION_SEND -> listOfNotNull(stream(i))
            Intent.ACTION_SEND_MULTIPLE -> streams(i)
            else -> emptyList()
        }
        if (type.contains("vcard", true) && uris.isNotEmpty()) { sendVcard(uris[0]); return }
        if (uris.isEmpty()) {
            val text = i.getStringExtra(Intent.EXTRA_TEXT)?.take(100_000)
            if (!text.isNullOrBlank() && c.link.sendClipboard(text)) LinkUi.received(this, getString(R.string.link_clip_sent, c.link.pcName()))
            return
        }
        val app = applicationContext
        LinkUi.received(app, getString(R.string.link_sending, uris.size))
        c.scope.launch {
            for (u in uris) {
                val (name, size) = meta(u)
                val r = c.link.sendFile(name, size, contentResolver.getType(u) ?: "application/octet-stream", { contentResolver.openInputStream(u) ?: throw java.io.IOException("can't read $name") })
                LinkUi.received(app, r.text)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun stream(i: Intent): Uri? = if (Build.VERSION.SDK_INT >= 33) i.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java) else i.getParcelableExtra(Intent.EXTRA_STREAM)

    @Suppress("DEPRECATION")
    private fun streams(i: Intent): List<Uri> = (if (Build.VERSION.SDK_INT >= 33) i.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java) else i.getParcelableArrayListExtra(Intent.EXTRA_STREAM)).orEmpty().take(20)

    private fun meta(u: Uri): Pair<String, Long> {
        var name = u.lastPathSegment ?: "file"
        var size = -1L
        try {
            contentResolver.query(u, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cur ->
                if (cur.moveToFirst()) {
                    cur.getString(0)?.let { name = it }
                    if (!cur.isNull(1)) size = cur.getLong(1)
                }
            }
        } catch (e: Exception) { }
        if (size < 0) size = try { contentResolver.openInputStream(u)?.use { s -> var n = 0L; val b = ByteArray(1 shl 16); while (true) { val r = s.read(b); if (r < 0) break; n += r }; n } ?: 0L } catch (e: Exception) { 0L }
        return name.substringAfterLast('/') to size
    }

    /** Minimal vCard reading (FN / TEL / EMAIL) - enough for a contact shared from the Contacts app. */
    private fun sendVcard(u: Uri) {
        val text = try { contentResolver.openInputStream(u)?.bufferedReader()?.use { it.readText().take(64_000) } } catch (e: Exception) { null } ?: return
        var name = ""
        val phones = ArrayList<String>()
        val emails = ArrayList<String>()
        for (raw in text.lines()) {
            val line = raw.trim()
            val key = line.substringBefore(':').substringBefore(';').uppercase()
            val value = line.substringAfter(':', "").trim()
            when (key) { "FN" -> if (name.isEmpty()) name = value; "TEL" -> phones += value; "EMAIL" -> emails += value }
        }
        if (name.isEmpty() && phones.isEmpty()) return
        if (c.link.sendContact(mapOf("name" to name, "phones" to phones.take(5), "emails" to emails.take(3)))) LinkUi.received(this, getString(R.string.link_contact_sent, name, c.link.pcName()))
    }
}
