package com.jarvis.core.net

import java.net.URI

/**
 * THE JARVIS Server address, used like an API base (v1.3; same rules as the desktop's Backend/core/Server.py).
 *
 * Any spelling works: "192.168.1.50:8787", "http://host:8787", "https://jarvis.example.com", "ws://host:8787/ws", "wss://host/ws",
 * with an optional path prefix ("https://example.com/jarvis"). From it:
 *   [httpBase]  http(s)://host[:port][/prefix]       reports, check-in, /api/info, live location
 *   [wsUrl]     ws(s)://host[:port][/prefix]/ws      the PC-link relay
 * There is no discovery on the network: the apps use exactly this address (Settings, the PC's "cfg", or the build's JARVIS_SERVER_URL).
 */
object ServerUrl {
    data class Parts(val secure: Boolean, val host: String, val port: Int, val path: String)

    fun parse(url: String?): Parts? {
        var u = url?.trim().orEmpty()
        if (u.isEmpty()) return null
        if (!u.contains("://")) u = "http://$u"
        val uri = try { URI(u) } catch (e: Exception) { return null }
        val secure = when (uri.scheme?.lowercase()) { "http", "ws" -> false; "https", "wss" -> true; else -> return null }
        val host = uri.host?.takeIf { it.isNotBlank() } ?: return null
        val path = (uri.path ?: "").replace(Regex("/(ws|api(/.*)?|health|admin(/.*)?)/?$"), "").trimEnd('/')
        return Parts(secure, host, uri.port, path)
    }

    private fun join(scheme: String, p: Parts, suffix: String): String {
        val h = if (p.host.contains(':') && !p.host.startsWith("[")) "[${p.host}]" else p.host
        val def = if (p.secure) 443 else 80
        return "$scheme://$h${if (p.port <= 0 || p.port == def) "" else ":${p.port}"}${p.path}$suffix"
    }

    fun httpBase(url: String?): String = parse(url)?.let { join(if (it.secure) "https" else "http", it, "") } ?: ""
    fun wsUrl(url: String?): String = parse(url)?.let { join(if (it.secure) "wss" else "ws", it, "/ws") } ?: ""
    fun isLoopback(url: String?): Boolean = parse(url)?.host?.lowercase()?.removePrefix("[")?.removeSuffix("]") in setOf("localhost", "127.0.0.1", "::1")

    /** On the Android emulator, "localhost" of the PC is 10.0.2.2. */
    fun forEmulator(url: String): String {
        val p = parse(url) ?: return url
        return if (isLoopback(url)) (if (p.secure) "https" else "http") + "://10.0.2.2" + (if (p.port > 0) ":${p.port}" else "") + p.path else url
    }
}
