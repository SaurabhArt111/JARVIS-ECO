package com.jarvis.core.net

/**
 * Where plain (unencrypted) HTTP is acceptable (v1.3).
 *
 * A JARVIS Server on the home Wi-Fi has no certificate, so the phone must be able to say hello and send crash reports to
 * `http://192.168.1.20:8787`. Everything on the internet stays HTTPS-only. Android's network security config cannot express IP ranges, so it
 * allows cleartext in general and this rule, enforced by [JdkHttpClient] for every request, does the real filtering.
 */
object NetPolicy {
    private val LOCAL_SUFFIXES = listOf(".local", ".lan", ".home", ".home.arpa", ".internal")

    /** Loopback, RFC 1918 (10/8, 172.16/12, 192.168/16), CGNAT 100.64/10 (Tailscale), link-local 169.254/16, IPv6 ULA / link-local, mDNS names. */
    fun isPrivateHost(host: String?): Boolean {
        val h = host?.trim()?.lowercase()?.removePrefix("[")?.removeSuffix("]") ?: return false
        if (h.isEmpty()) return false
        if (h == "localhost" || h == "::1" || h == "10.0.2.2") return true
        if (LOCAL_SUFFIXES.any { h.endsWith(it) }) return true
        val p = h.split('.')
        if (p.size == 4 && p.all { it.toIntOrNull() in 0..255 }) {
            val a = p[0].toInt(); val b = p[1].toInt()
            return a == 10 || a == 127 || (a == 172 && b in 16..31) || (a == 192 && b == 168) || (a == 100 && b in 64..127) || (a == 169 && b == 254)
        }
        if (h.contains(':')) return h.startsWith("fc") || h.startsWith("fd") || h.startsWith("fe80")
        return false
    }
}
