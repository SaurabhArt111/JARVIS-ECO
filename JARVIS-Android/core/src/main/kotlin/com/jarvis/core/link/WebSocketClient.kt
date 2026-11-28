package com.jarvis.core.link

import java.io.BufferedInputStream
import java.io.EOFException
import java.io.IOException
import java.io.InputStream
import java.io.OutputStream
import java.net.InetSocketAddress
import java.net.Socket
import java.net.URI
import java.security.MessageDigest
import java.util.Base64
import javax.net.ssl.SNIHostName
import javax.net.ssl.SSLSocket
import javax.net.ssl.SSLSocketFactory

/**
 * A small RFC 6455 WebSocket client (text frames, ping/pong, close, fragmented messages) over a plain or TLS socket - no libraries, like the
 * rest of the app (JdkHttpClient). Blocking: [readText] waits for the next text message; [sendText] may be called from any thread.
 * `ws://` is allowed only for private LAN / loopback addresses (the app's network security config enforces the same).
 */
class WebSocketClient private constructor(private val socket: Socket, private val input: InputStream, private val output: OutputStream, private val maxMessage: Int) {
    private val writeLock = Any()
    @Volatile var closed = false
        private set

    companion object {
        private const val GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

        @Throws(IOException::class)
        fun connect(url: String, connectTimeoutMs: Int = 8000, readTimeoutMs: Int = 75_000, maxMessage: Int = 1 shl 20): WebSocketClient {
            val uri = URI(url)
            val secure = when (uri.scheme?.lowercase()) {
                "wss" -> true
                "ws" -> false
                else -> throw IOException("not a ws:// or wss:// address")
            }
            val host = uri.host ?: throw IOException("no host in $url")
            if (!secure && !isPrivateHost(host)) throw IOException("ws:// is only allowed on the local network; use wss:// for $host")
            val port = if (uri.port > 0) uri.port else if (secure) 443 else 80
            val raw = Socket()
            raw.connect(InetSocketAddress(host, port), connectTimeoutMs)
            raw.tcpNoDelay = true
            val sock: Socket = if (secure) {
                val ssl = (SSLSocketFactory.getDefault() as SSLSocketFactory).createSocket(raw, host, port, true) as SSLSocket
                try {
                    val params = ssl.sslParameters
                    params.serverNames = listOf(SNIHostName(host))
                    params.endpointIdentificationAlgorithm = "HTTPS"
                    ssl.sslParameters = params
                } catch (e: Exception) { /* old platforms: hostname checked by the default verifier */ }
                ssl.startHandshake()
                ssl
            } else raw
            sock.soTimeout = connectTimeoutMs
            val input = BufferedInputStream(sock.getInputStream())
            val output = sock.getOutputStream()
            val key = Base64.getEncoder().encodeToString(LinkCrypto.random(16))
            val path = (uri.rawPath?.ifEmpty { "/" } ?: "/") + (uri.rawQuery?.let { "?$it" } ?: "")
            val hostHeader = if ((secure && port == 443) || (!secure && port == 80)) host else "$host:$port"
            val req = "GET $path HTTP/1.1\r\nHost: $hostHeader\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: $key\r\n" +
                "Sec-WebSocket-Version: 13\r\nUser-Agent: JARVIS-Android\r\n\r\n"
            output.write(req.toByteArray(Charsets.US_ASCII))
            output.flush()
            val status = readLine(input)
            if (!status.startsWith("HTTP/1.1 101")) { sock.close(); throw IOException("server refused the WebSocket (${status.take(40)})") }
            var accept = ""
            while (true) {
                val line = readLine(input)
                if (line.isEmpty()) break
                val i = line.indexOf(':')
                if (i > 0 && line.substring(0, i).trim().equals("Sec-WebSocket-Accept", true)) accept = line.substring(i + 1).trim()
            }
            val expect = Base64.getEncoder().encodeToString(MessageDigest.getInstance("SHA-1").digest((key + GUID).toByteArray()))
            if (accept != expect) { sock.close(); throw IOException("bad WebSocket handshake") }
            sock.soTimeout = readTimeoutMs
            return WebSocketClient(sock, input, output, maxMessage)
        }

        /** 10/8, 172.16/12, 192.168/16, 169.254/16, 100.64/10 (CGNAT, e.g. Tailscale), loopback, *.local, IPv6 ULA / link-local. */
        fun isPrivateHost(host: String): Boolean {
            val h = host.lowercase().trim('[', ']')
            if (h == "localhost" || h.endsWith(".local") || h == "10.0.2.2") return true
            val p = h.split('.').mapNotNull { it.toIntOrNull() }
            if (p.size == 4 && h.count { it == '.' } == 3) {
                return p[0] == 10 || p[0] == 127 || (p[0] == 172 && p[1] in 16..31) || (p[0] == 192 && p[1] == 168) ||
                    (p[0] == 169 && p[1] == 254) || (p[0] == 100 && p[1] in 64..127)
            }
            return h == "::1" || h.startsWith("fc") || h.startsWith("fd") || h.startsWith("fe80")
        }

        private fun readLine(input: InputStream): String {
            val sb = StringBuilder()
            while (true) {
                val c = input.read()
                if (c < 0) throw EOFException("connection closed during the handshake")
                if (c == '\n'.code) break
                if (c != '\r'.code) sb.append(c.toChar())
                if (sb.length > 8192) throw IOException("handshake line too long")
            }
            return sb.toString()
        }
    }

    fun sendText(text: String) = sendFrame(0x1, text.toByteArray(Charsets.UTF_8))

    private fun sendFrame(opcode: Int, payload: ByteArray) {
        if (closed && opcode != 0x8) throw IOException("closed")
        val mask = LinkCrypto.random(4)
        val header = java.io.ByteArrayOutputStream()
        header.write(0x80 or opcode)
        val n = payload.size
        when {
            n < 126 -> header.write(0x80 or n)
            n < 65536 -> { header.write(0x80 or 126); header.write(n shr 8); header.write(n and 0xff) }
            else -> { header.write(0x80 or 127); for (i in 7 downTo 0) header.write(((n.toLong() shr (8 * i)) and 0xff).toInt()) }
        }
        header.write(mask)
        val masked = ByteArray(n) { i -> (payload[i].toInt() xor mask[i and 3].toInt()).toByte() }
        synchronized(writeLock) {
            output.write(header.toByteArray())
            output.write(masked)
            output.flush()
        }
    }

    fun ping() = try { sendFrame(0x9, ByteArray(0)) } catch (e: IOException) { }

    /** The next text message, or null when the connection closed. Answers pings; skips binary messages. */
    fun readText(): String? {
        val buf = java.io.ByteArrayOutputStream()
        var msgOpcode = -1
        while (true) {
            val b0 = input.read()
            if (b0 < 0) { closed = true; return null }
            val b1 = readByte()
            val fin = b0 and 0x80 != 0
            val opcode = b0 and 0x0f
            var len = (b1 and 0x7f).toLong()
            if (len == 126L) len = ((readByte() shl 8) or readByte()).toLong()
            else if (len == 127L) { len = 0; repeat(8) { len = (len shl 8) or readByte().toLong() } }
            val masked = b1 and 0x80 != 0
            val mask = if (masked) ByteArray(4) { readByte().toByte() } else null
            if (len > maxMessage) { close(1009); throw IOException("message too big") }
            val data = ByteArray(len.toInt())
            var off = 0
            while (off < data.size) {
                val r = input.read(data, off, data.size - off)
                if (r < 0) { closed = true; return null }
                off += r
            }
            if (mask != null) for (i in data.indices) data[i] = (data[i].toInt() xor mask[i and 3].toInt()).toByte()
            when (opcode) {
                0x8 -> { try { sendFrame(0x8, data.copyOf(minOf(2, data.size))) } catch (e: IOException) { }; closed = true; socket.close(); return null }
                0x9 -> { try { sendFrame(0xA, data) } catch (e: IOException) { } }
                0xA -> {}
                0x0, 0x1, 0x2 -> {
                    if (opcode != 0x0) msgOpcode = opcode
                    buf.write(data)
                    if (buf.size() > maxMessage) { close(1009); throw IOException("message too big") }
                    if (fin) {
                        if (msgOpcode == 0x1) return String(buf.toByteArray(), Charsets.UTF_8)
                        buf.reset()
                        msgOpcode = -1
                    }
                }
                else -> { close(1002); throw IOException("bad opcode $opcode") }
            }
        }
    }

    private fun readByte(): Int {
        val b = input.read()
        if (b < 0) throw EOFException("connection closed")
        return b
    }

    fun close(code: Int = 1000) {
        if (closed) return
        try { sendFrame(0x8, byteArrayOf((code shr 8).toByte(), (code and 0xff).toByte())) } catch (e: IOException) { }
        closed = true
        try { socket.close() } catch (e: IOException) { }
    }
}
