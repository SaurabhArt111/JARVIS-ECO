package com.jarvis.assistant.data

import android.content.Context
import android.os.Build
import com.jarvis.assistant.di.AppContainer
import com.jarvis.core.json.Json
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.net.HttpRequest
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.UUID

/**
 * Keeps the phone in touch with JARVIS Server, so crash / bug reports, the admin panel and live location work without typing a URL (v1.1).
 *
 * - The PC hands its server address to the phone over the encrypted link ("cfg"), and a server on the same Wi-Fi announces itself
 *   (UDP 47801). Either fills in Settings › PC link › Server when it is empty, or always with "Use the PC's server" on (the default).
 * - Every 5 minutes: hello (POST /api/hello, for the admin panel's Devices page) and queued reports (crashes, errors, "Report a problem").
 */
object ServerSync {
    private const val INSTALL_KEY = "InstallId"
    const val USE_PC_SERVER = "LinkUsePcServer"
    @Volatile var lastHelloOk: Boolean? = null
        private set
    @Volatile var lastError: String = ""
        private set

    fun installId(c: AppContainer): String {
        c.settings.get(INSTALL_KEY).takeIf { it.length >= 8 }?.let { return it }
        val id = "ph-" + UUID.randomUUID().toString().replace("-", "").take(20)
        c.settings.set(INSTALL_KEY, id)
        return id
    }

    fun serverBase(c: AppContainer): String = LocationGroups.serverBase(c.settings.get(Keys.LINK_RELAY_URL).trim())

    /** The PC's server settings arrived over the link. */
    fun adoptFromPc(c: AppContainer, m: Map<String, Any?>) {
        val url = Json.str(m["server"])?.trim().orEmpty()
        if (!(url.startsWith("ws://") || url.startsWith("wss://"))) return
        val mine = c.settings.get(Keys.LINK_RELAY_URL).trim()
        if (mine.isNotEmpty() && !c.settings.flag(USE_PC_SERVER, true)) return
        if (mine != url) {
            c.settings.set(Keys.LINK_RELAY_URL, url.take(200))
            c.appLog.i("Server", "using the PC's JARVIS Server")
        }
        Json.str(m["token"])?.let { if (it != c.settings.get(Keys.LINK_RELAY_TOKEN)) c.settings.set(Keys.LINK_RELAY_TOKEN, it.take(200)) }
        Json.str(m["report_token"])?.let { if (it.isNotEmpty()) c.settings.set("CrashReportToken", it.take(200)) }
        c.scope.launch { try { tick(c.app, c) } catch (e: CancellationException) { throw e } catch (_: Exception) { } }
    }

    /** A server heard on this Wi-Fi, used when none is set. */
    private fun adoptFromLan(c: AppContainer) {
        if (c.settings.get(Keys.LINK_RELAY_URL).isNotBlank()) return
        val url = c.link.status.value.relays.firstOrNull() ?: return
        c.settings.set(Keys.LINK_RELAY_URL, url)
        c.appLog.i("Server", "found a JARVIS Server on this Wi-Fi")
    }

    suspend fun hello(ctx: Context, c: AppContainer): Boolean {
        val base = serverBase(c)
        if (base.isEmpty() || !c.settings.flag(Keys.CRASH_REPORTS, true)) return false
        val st = c.link.status.value
        val pkg = try { ctx.packageManager.getPackageInfo(ctx.packageName, 0).versionName ?: "" } catch (e: Exception) { "" }
        val body = mapOf(
            "app" to "android", "install" to installId(c), "name" to (c.settings.get(Keys.LINK_DEVICE_NAME).ifBlank { Build.MODEL }).take(80),
            "device" to "${Build.MANUFACTURER} ${Build.MODEL}".take(160), "os" to "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})", "version" to pkg,
            "link" to mapOf("paired" to st.peers.isNotEmpty(), "connected" to st.connected, "route" to (st.pc?.route ?: ""), "peer" to (st.pc?.peer?.name ?: st.peers.firstOrNull()?.peer?.name ?: "")),
            "pending" to CrashReporter.pendingCount(ctx),
        )
        val headers = mutableMapOf("Content-Type" to "application/json")
        c.settings.get("CrashReportToken").takeIf { it.isNotEmpty() }?.let { headers["X-Jarvis-Token"] = it }
        return try {
            val r = c.http.execute(HttpRequest("$base/api/hello", "POST", headers, Json.stringify(body), 10_000))
            lastHelloOk = r.ok; lastError = if (r.ok) "" else "HTTP ${r.status}"
            r.ok
        } catch (e: CancellationException) { throw e } catch (e: Exception) { lastHelloOk = false; lastError = e.javaClass.simpleName; false }
    }

    suspend fun tick(ctx: Context, c: AppContainer) {
        adoptFromLan(c)
        hello(ctx, c)
        val token = c.settings.get("CrashReportToken").ifBlank { c.settings.get(Keys.LINK_RELAY_TOKEN) }.trim()
        val n = CrashReporter.upload(ctx, c.http, c.settings.get(Keys.LINK_RELAY_URL).trim(), token, c.settings.flag(Keys.CRASH_REPORTS, true))
        if (n > 0) c.appLog.i("Server", "sent $n report(s) to the JARVIS Server")
    }

    fun start(ctx: Context, c: AppContainer) {
        c.scope.launch {
            delay(20_000)
            while (true) {
                try { tick(ctx, c) } catch (e: CancellationException) { throw e } catch (_: Exception) { }
                delay(if (c.settings.get(Keys.LINK_RELAY_URL).isBlank()) 60_000 else 5 * 60_000L)
            }
        }
    }
}
