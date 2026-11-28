package com.jarvis.core.link

import com.jarvis.core.json.Json
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.Inet4Address
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.SocketTimeoutException

/** A JARVIS PC (or a dev relay) heard on the local network (docs/LINK_PROTOCOL.md §2). */
data class FoundPc(val id: String, val name: String, val address: String, val port: Int, val pairing: Boolean, val seenAtMs: Long)

/**
 * UDP discovery on port 47801: sends a probe to every broadcast address and collects the beacons PCs answer with (they also announce
 * themselves every 3 s). On Android the caller must hold a WifiManager.MulticastLock while this runs, or broadcasts are filtered.
 */
open class LanDiscovery(private val identity: () -> LinkIdentity, private val port: Int = PORT) {
    companion object {
        const val PORT = 47801

        fun broadcastAddresses(): List<String> {
            val out = linkedSetOf("255.255.255.255")
            try {
                for (ni in NetworkInterface.getNetworkInterfaces().toList()) {
                    if (!ni.isUp || ni.isLoopback) continue
                    for (ia in ni.interfaceAddresses) {
                        val b = ia.broadcast ?: continue
                        if (ia.address is Inet4Address) out += b.hostAddress
                    }
                }
            } catch (e: Exception) { }
            return out.toList()
        }

        fun parse(data: ByteArray, len: Int, from: String, nowMs: Long): Any? {
            if (len > 1024) return null
            val m = Json.parseObjectOrNull(String(data, 0, len, Charsets.UTF_8)) ?: return null
            if ((Json.int(m["jl"]) ?: 0) != 1) return null
            return when (Json.str(m["t"])) {
                "beacon" -> {
                    val id = Json.str(m["id"]) ?: return null
                    if (Json.str(m["kind"]) != "desktop" || id.length != 32) return null
                    FoundPc(id.lowercase(), (Json.str(m["name"]) ?: "PC").take(60), from, (Json.int(m["port"]) ?: 47800).coerceIn(1, 65535), Json.bool(m["pairing"]) == true, nowMs)
                }
                "relay" -> Json.str(m["url"])?.takeIf { it.startsWith("ws://") || it.startsWith("wss://") }?.take(200)
                else -> null
            }
        }
    }

    data class Result(val pcs: List<FoundPc>, val relays: List<String>)

    /** Probes for [timeoutMs] and returns what answered (newest first). Blocking: call from Dispatchers.IO. */
    open fun probe(timeoutMs: Int = 1500): Result {
        val pcs = LinkedHashMap<String, FoundPc>()
        val relays = linkedSetOf<String>()
        val sock = try {
            DatagramSocket(null).apply { reuseAddress = true; broadcast = true; bind(InetSocketAddress(0)) }
        } catch (e: Exception) { return Result(emptyList(), emptyList()) }
        // also listen on 47801 for the periodic beacons (may fail if another app holds it; the probe answers come to our own port)
        val listen = try { DatagramSocket(null).apply { reuseAddress = true; broadcast = true; bind(InetSocketAddress(port)) } } catch (e: Exception) { null }
        try {
            val me = identity()
            val probe = Json.stringify(mapOf("jl" to 1, "t" to "probe", "id" to me.id, "kind" to me.kind)).toByteArray()
            for (addr in broadcastAddresses()) {
                try { sock.send(DatagramPacket(probe, probe.size, InetAddress.getByName(addr), port)) } catch (e: Exception) { }
            }
            val end = System.currentTimeMillis() + timeoutMs
            val buf = ByteArray(1500)
            while (System.currentTimeMillis() < end) {
                for (s in listOfNotNull(sock, listen)) {
                    s.soTimeout = 100
                    val pkt = DatagramPacket(buf, buf.size)
                    try {
                        s.receive(pkt)
                        when (val r = parse(pkt.data, pkt.length, pkt.address.hostAddress ?: continue, System.currentTimeMillis())) {
                            is FoundPc -> pcs[r.id] = r
                            is String -> relays += r
                        }
                    } catch (e: SocketTimeoutException) { }
                }
            }
        } finally {
            sock.close()
            listen?.close()
        }
        return Result(pcs.values.sortedByDescending { it.seenAtMs }, relays.toList())
    }
}
