package com.jarvis.assistant.data

import android.content.Context
import android.os.Build
import com.jarvis.assistant.di.AppContainer
import com.jarvis.core.json.Json
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.net.HttpRequest
import com.jarvis.core.net.NetPolicy
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.net.URI
import java.util.UUID

/**
 * Keeps the phone in touch with JARVIS Server (v1.3): crash / bug reports, the admin panel, remote commands and live location work without typing a URL.
 *
 * - ONE server URL, used like an API (core ServerUrl): Settings › PC link › Server, filled in by the PC over the encrypted link ("cfg"), else the
 *   build's JARVIS_SERVER_URL (JARVIS-Android/.env). No discovery on the network unless "ServerAutoDiscover" is switched on.
 * - Every 5 minutes: hello (POST /api/hello) and queued reports, in small batches (see [CrashReporter.upload]).
 * - The hello answer (JARVIS Server 3) can carry remote commands (message, sync_now, upload_logs, restart), an announcement and "update available".
 * - Plain http:// is used only for addresses on your own network ([NetPolicy]); the internet needs https / wss.
 */
object ServerSync {
    private const val INSTALL_KEY = "InstallId"
    const val USE_PC_SERVER = "LinkUsePcServer"
    @Volatile var lastHelloOk: Boolean? = null
        private set
    @Volatile var lastError: String = ""
        private set
    @Volatile var lastHelloAt: Long = 0L
        private set
    @Volatile var announcement: String = ""
        private set
    @Volatile var latestVersion: String = ""
        private set
    private val wake = Channel<Unit>(Channel.CONFLATED)
    private val acks = ArrayList<Map<String, Any?>>()
    private val seen = HashSet<String>()

    fun installId(c: AppContainer): String {
        c.settings.get(INSTALL_KEY).takeIf { it.length >= 8 }?.let { mirror(c, it); return it }
        val id = "ph-" + UUID.randomUUID().toString().replace("-", "").take(20)
        c.settings.set(INSTALL_KEY, id)
        mirror(c, id)
        return id
    }

    /** CrashReporter runs inside the crash handler, without the settings store: it reads the id from here. */
    private fun mirror(c: AppContainer, id: String) {
        try { val p = c.app.getSharedPreferences("jarvis_install", Context.MODE_PRIVATE); if (p.getString("id", "") != id) p.edit().putString("id", id).apply() } catch (_: Exception) { }
    }

    fun serverBase(c: AppContainer): String = com.jarvis.core.net.ServerUrl.httpBase(c.serverUrl())

    /** Why this address can't be used, or null when it can. */
    fun problemWith(url: String): String? {
        val u = url.trim()
        if (u.isEmpty()) return "No server URL yet. Your PC fills it in, or enter https://jarvis.example.com / http://<server-pc>:8787."
        val p = com.jarvis.core.net.ServerUrl.parse(u) ?: return "That doesn't look like an address. Example: http://192.168.1.50:8787 or https://jarvis.example.com"
        if (com.jarvis.core.net.ServerUrl.isLoopback(u)) return "localhost on the phone is the phone itself. Use the server PC's address on your Wi-Fi (http://192.168.x.x:8787) or your domain."
        if (!p.secure && !NetPolicy.isPrivateHost(p.host))
            return "${p.host} is on the internet: use https://. Plain http:// works only for addresses on your own Wi-Fi."
        return null
    }

    /** The PC's server settings arrived over the link. */
    fun adoptFromPc(c: AppContainer, m: Map<String, Any?>) {
        val url = com.jarvis.core.net.ServerUrl.httpBase(Json.str(m["api"]) ?: Json.str(m["server"]))
        if (url.isEmpty() || com.jarvis.core.net.ServerUrl.isLoopback(url)) return     // the PC's "localhost" is not reachable from the phone
        val mine = c.settings.get(Keys.LINK_RELAY_URL).trim()
        if (mine.isNotEmpty() && !c.settings.flag(USE_PC_SERVER, true)) return
        if (mine != url) {                       // v1.4.1: also rewrites an old "ws://host:8787/ws" to the API form "http://host:8787"
            c.settings.set(Keys.LINK_RELAY_URL, url.take(200))
            c.appLog.i("Server", "using the PC's JARVIS Server")
        }
        Json.str(m["token"])?.let { if (it != c.settings.get(Keys.LINK_RELAY_TOKEN)) c.settings.set(Keys.LINK_RELAY_TOKEN, it.take(200)) }
        Json.str(m["report_token"])?.let { if (it != c.settings.get("CrashReportToken")) c.settings.set("CrashReportToken", it.take(200)) }
        syncNow()
    }

    /** v1.4.1: the setting always holds the API address (http(s)://host[:port]); older versions stored the relay socket (ws://…/ws). */
    fun normalizeStored(c: AppContainer) {
        val raw = c.settings.get(Keys.LINK_RELAY_URL).trim()
        if (raw.isEmpty()) return
        val base = com.jarvis.core.net.ServerUrl.httpBase(raw)
        if (base.isNotEmpty() && base != raw) { c.settings.set(Keys.LINK_RELAY_URL, base); c.appLog.i("Server", "server address tidied to its API form") }
    }

    /** A server heard on this Wi-Fi, used when none is set. */
    /** Only with "ServerAutoDiscover" switched on by hand (v1.3: the app uses the configured URL, like an API, and does not look around). */
    private fun adoptFromLan(c: AppContainer) {
        if (!c.settings.flag("ServerAutoDiscover", false) || c.serverUrl().isNotBlank()) return
        val url = c.link.status.value.relays.firstOrNull() ?: return
        c.settings.set(Keys.LINK_RELAY_URL, com.jarvis.core.net.ServerUrl.httpBase(url).ifEmpty { url })
        c.appLog.i("Server", "found a JARVIS Server on this Wi-Fi")
    }

    private fun token(c: AppContainer) = c.reportToken()

    suspend fun hello(ctx: Context, c: AppContainer): Boolean {
        normalizeStored(c)
        val base = serverBase(c)
        if (base.isEmpty() || !c.settings.flag(Keys.CRASH_REPORTS, true)) return false
        problemWith(c.serverUrl())?.let { lastHelloOk = false; lastError = it; return false }
        val st = c.link.status.value
        val pkg = try { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "" } catch (e: Exception) { "" }
        val sending = synchronized(acks) { ArrayList(acks).also { acks.clear() } }
        val body = mapOf(
            "app" to "android", "install" to installId(c), "name" to (c.settings.get(Keys.LINK_DEVICE_NAME).ifBlank { Build.MODEL }).take(80),
            "device" to "${Build.MANUFACTURER} ${Build.MODEL}".take(160), "os" to "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})", "version" to pkg,
            "link" to mapOf("paired" to st.peers.isNotEmpty(), "connected" to st.connected, "route" to (st.pc?.route ?: ""), "peer" to (st.pc?.peer?.name ?: st.peers.firstOrNull()?.peer?.name ?: "")),
            "pending" to CrashReporter.pendingCount(ctx), "acks" to sending,
        )
        val headers = mutableMapOf("Content-Type" to "application/json")
        token(c).takeIf { it.isNotEmpty() }?.let { headers["X-Jarvis-Token"] = it }
        return try {
            val r = c.http.execute(HttpRequest("$base/api/hello", "POST", headers, Json.stringify(body), 10_000))
            lastHelloOk = r.ok; lastHelloAt = System.currentTimeMillis()
            lastError = if (r.ok) "" else when (r.status) { 401 -> "the server wants a report token"; 403 -> "this phone is blocked on the server"; else -> "HTTP ${r.status}" }
            if (!r.ok) synchronized(acks) { acks.addAll(0, sending) }
            else try { Json.parseObjectOrNull(r.text)?.let { handleAnswer(ctx, c, it) } } catch (e: Exception) { c.appLog.w("Server", "answer not understood (${e.javaClass.simpleName})") }
            r.ok
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            synchronized(acks) { acks.addAll(0, sending) }
            lastHelloOk = false; lastHelloAt = System.currentTimeMillis(); lastError = e.message?.take(120) ?: e.javaClass.simpleName; false
        }
    }

    private suspend fun handleAnswer(ctx: Context, c: AppContainer, a: Map<String, Any?>) {
        (a["announcement"] as? Map<*, *>)?.let { ann ->
            val text = ann["text"]?.toString()?.trim().orEmpty()
            if (text.isNotEmpty() && text != c.settings.get("ServerAnnouncementSeen")) {
                c.settings.set("ServerAnnouncementSeen", text); announcement = text
                c.notificationHelper.postServerMessage("JARVIS Server", text)
            }
        }
        (a["latest"] as? Map<*, *>)?.let { l ->
            val v = l["version"]?.toString().orEmpty()
            val mine = try { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "" } catch (e: Exception) { "" }
            if (v.isNotEmpty() && newer(v, mine)) {
                latestVersion = v
                if (v != c.settings.get("UpdateNoticeSeen")) {
                    c.settings.set("UpdateNoticeSeen", v)
                    c.notificationHelper.postServerMessage("JARVIS $v is available", l["notes"]?.toString()?.ifBlank { null } ?: "Tap to download the new version.", l["url"]?.toString().orEmpty())
                }
            }
        }
        (a["commands"] as? List<*>)?.forEach { (it as? Map<*, *>)?.let { cmd -> run(ctx, c, cmd) } }
    }

    private fun newer(a: String, b: String): Boolean {
        val pa = a.split('.', '-').map { it.toIntOrNull() ?: 0 }; val pb = b.split('.', '-').map { it.toIntOrNull() ?: 0 }
        for (i in 0 until maxOf(pa.size, pb.size)) { val d = pa.getOrElse(i) { 0 } - pb.getOrElse(i) { 0 }; if (d != 0) return d > 0 }
        return false
    }

    private suspend fun run(ctx: Context, c: AppContainer, cmd: Map<*, *>) {
        val id = cmd["id"]?.toString()?.take(24).orEmpty()
        if (id.isEmpty()) return
        if (!seen.add(id)) { ack(id, true, "already done"); return }
        val args = cmd["args"] as? Map<*, *> ?: emptyMap<String, Any?>()
        val (ok, text) = try {
            when (cmd["type"]?.toString()) {
                "message" -> { c.notificationHelper.postServerMessage(args["title"]?.toString()?.ifBlank { null } ?: "JARVIS Server", args["text"]?.toString().orEmpty()); true to "shown" }
                "sync_now" -> { val n = CrashReporter.upload(ctx, c.http, c.serverUrl(), token(c), true); true to "sent $n report(s)" }
                "upload_logs" -> {
                    CrashReporter.queue(ctx, "issue", "Log requested by the server admin", logs = com.jarvis.core.util.LogRedactor.redact(c.appLog.readTail(24 * 1024), 20_000),
                        note = "Sent by a remote command from the JARVIS Server panel.")
                    val n = CrashReporter.upload(ctx, c.http, c.serverUrl(), token(c), true); true to "log sent ($n)"
                }
                "restart", "safe_mode" -> {
                    // services come back through the same path as after a crash; the app process itself is left alone
                    c.link.kickNow(); true to "reconnecting the PC link"
                }
                else -> false to "unknown command"
            }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { false to "${e.javaClass.simpleName}: ${e.message}".take(200) }
        c.appLog.i("Server", "remote command ${cmd["type"]}: $text")
        ack(id, ok, text)
    }

    private fun ack(id: String, ok: Boolean, text: String) = synchronized(acks) { acks.add(mapOf("id" to id, "ok" to ok, "text" to text)) }

    suspend fun tick(ctx: Context, c: AppContainer) {
        adoptFromLan(c)
        hello(ctx, c)
        val n = CrashReporter.upload(ctx, c.http, c.serverUrl(), token(c), c.settings.flag(Keys.CRASH_REPORTS, true))
        if (n > 0) c.appLog.i("Server", "sent $n report(s) to the JARVIS Server")
        if (synchronized(acks) { acks.isNotEmpty() }) hello(ctx, c)
    }

    /** Hello + reports right away (new server address, a crash report was queued, the "Send now" button). */
    fun syncNow() { wake.trySend(Unit) }

    /** The "Test server" button: each step in plain words, stopping at the first failure. */
    suspend fun test(ctx: Context, c: AppContainer): List<Pair<Boolean, String>> {
        val out = ArrayList<Pair<Boolean, String>>()
        val url = c.serverUrl().ifBlank { c.settings.get(Keys.LINK_RELAY_URL).trim() }
        problemWith(url)?.let { return listOf(false to it) }
        val base = serverBase(c)
        try {
            val r = c.http.execute(HttpRequest("$base/api/info", "GET", emptyMap(), null, 8_000))
            if (r.status == 404) {
                val h = c.http.execute(HttpRequest("$base/health", "GET", emptyMap(), null, 8_000))
                if (!h.ok) return out + (false to "The address answers, but it is not a JARVIS Server (HTTP ${r.status}).")
                out += true to "JARVIS Server (an older version: update it for remote commands and big reports)"
            } else if (r.ok) {
                val info = Json.parseObjectOrNull(r.text).orEmpty()
                out += true to "JARVIS Server ${info["version"] ?: ""}".trim()
                if (Json.bool(info["reportTokenRequired"]) == true && token(c).isEmpty()) out += false to "The server needs a report token (the PC passes it on, or copy it from the admin panel)."
            } else return out + (false to "The server answered HTTP ${r.status}.")
        } catch (e: CancellationException) { throw e } catch (e: Exception) {
            return out + (false to "Can't reach $base (${e.message ?: e.javaClass.simpleName}). Same Wi-Fi as the server? Is it started with --interface lan and allowed through the PC's firewall?")
        }
        out += if (hello(ctx, c)) true to "Check-in accepted - this phone shows on the server's Devices page" else false to "Check-in failed: $lastError"
        return out
    }

    fun start(ctx: Context, c: AppContainer) {
        c.scope.launch {
            withTimeoutOrNull(20_000) { wake.receive() }
            while (true) {
                try { tick(ctx, c) } catch (e: CancellationException) { throw e } catch (_: Exception) { }
                withTimeoutOrNull(if (c.serverUrl().isBlank()) 60_000L else 5 * 60_000L) { wake.receive() }
            }
        }
    }
}
