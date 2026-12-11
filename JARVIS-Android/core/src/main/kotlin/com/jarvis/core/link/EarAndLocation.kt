package com.jarvis.core.link

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec
import kotlin.math.asin
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/** G.711 mu-law for Walls with Ear (docs/LINK_PROTOCOL.md §11; vectors in docs/tests/ear-vectors.json, same as the desktop). */
object Ulaw {
    private const val BIAS = 0x84
    private const val CLIP = 32635
    private val DEC = ShortArray(256) { i ->
        val u = i.inv() and 0xFF
        val sign = u and 0x80; val exp = (u shr 4) and 7; val mant = u and 0x0F
        val mag = (((mant shl 3) + BIAS) shl exp) - BIAS
        (if (sign != 0) -mag else mag).toShort()
    }

    fun encode(pcm: ShortArray, off: Int = 0, len: Int = pcm.size): ByteArray = ByteArray(len) { i -> encodeSample(pcm[off + i].toInt()) }

    fun encodeSample(sample: Int): Byte {
        var s = sample
        val sign = if (s < 0) 0x80 else 0
        if (s < 0) s = -s
        if (s > CLIP) s = CLIP
        s += BIAS
        var exp = 7; var mask = 0x4000
        while (exp > 0 && (s and mask) == 0) { exp--; mask = mask shr 1 }
        val mant = (s shr (exp + 3)) and 0x0F
        return ((sign or (exp shl 4) or mant).inv() and 0xFF).toByte()
    }

    fun decode(data: ByteArray): ShortArray = ShortArray(data.size) { DEC[data[it].toInt() and 0xFF] }
}

/** Live location groups: everything is derived from the invite code (docs/LINK_PROTOCOL.md §10; vectors in docs/tests/location-vectors.json). */
object LocationGroups {
    const val ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    const val CODE_LEN = 12
    private const val ROUNDS = 120_000
    private val SALT = "JARVIS-LOC1".toByteArray()
    private val rnd = SecureRandom()

    fun newCode(): String {
        val raw = String(CharArray(CODE_LEN) { ALPHABET[rnd.nextInt(ALPHABET.length)] })
        return "${raw.substring(0, 4)}-${raw.substring(4, 8)}-${raw.substring(8)}"
    }

    fun normalize(code: String): String = code.uppercase().filter { it in ALPHABET }
    fun pretty(code: String): String = normalize(code).let { if (it.length == CODE_LEN) "${it.substring(0, 4)}-${it.substring(4, 8)}-${it.substring(8)}" else it }

    /** Cheap shape check (no key stretching) - safe on the main thread. */
    fun isValid(code: String): Boolean = normalize(code).length == CODE_LEN

    private val derived = java.util.concurrent.ConcurrentHashMap<String, Pair<String, ByteArray>>()

    /** (group id hex, 32-byte key). Deliberately slow (PBKDF2) the first time per code, then remembered: call it off the main thread.
     *  v1.4.3: it ran on the main thread when "Share" was tapped and froze the app (ANR). */
    fun derive(code: String): Pair<String, ByteArray> {
        val c = normalize(code)
        require(c.length == CODE_LEN) { "A group code has 12 letters and digits, like 7KQ4-M2XP-9RTA." }
        derived[c]?.let { return it.first to it.second.copyOf() }
        val f = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
        val out = f.generateSecret(PBEKeySpec(c.toCharArray(), SALT, ROUNDS, 48 * 8)).encoded
        val r = out.copyOfRange(0, 16).hex() to out.copyOfRange(16, 48)
        derived[c] = r
        return r.first to r.second.copyOf()
    }

    fun memberId(deviceId: String, gid: String): String =
        MessageDigest.getInstance("SHA-256").digest("$deviceId|$gid".toByteArray()).hex().substring(0, 16)

    fun seal(key: ByteArray, gid: String, json: String, nonce: ByteArray = ByteArray(12).also { rnd.nextBytes(it) }): String {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        c.updateAAD(gid.toByteArray(Charsets.US_ASCII))
        return Base64.getEncoder().encodeToString(nonce + c.doFinal(json.toByteArray(Charsets.UTF_8)))
    }

    /** @throws javax.crypto.AEADBadTagException when the blob isn't from this group. */
    fun open(key: ByteArray, gid: String, blob: String): String {
        val raw = Base64.getDecoder().decode(blob)
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, raw.copyOfRange(0, 12)))
        c.updateAAD(gid.toByteArray(Charsets.US_ASCII))
        return String(c.doFinal(raw.copyOfRange(12, raw.size)), Charsets.UTF_8)
    }

    fun distanceKm(aLat: Double, aLon: Double, bLat: Double, bLon: Double): Double {
        val p1 = Math.toRadians(aLat); val p2 = Math.toRadians(bLat)
        val dp = p2 - p1; val dl = Math.toRadians(bLon - aLon)
        val h = sin(dp / 2) * sin(dp / 2) + cos(p1) * cos(p2) * sin(dl / 2) * sin(dl / 2)
        return 2 * 6371.0 * asin(sqrt(h))
    }

    fun mapsLink(lat: Double, lon: Double, label: String = ""): String =
        if (label.isEmpty()) "https://www.google.com/maps/search/?api=1&query=%.6f,%.6f".format(java.util.Locale.ROOT, lat, lon)
        else "https://www.google.com/maps/search/?api=1&query=" + java.net.URLEncoder.encode(label, "UTF-8") + "%%20%.6f,%.6f".format(java.util.Locale.ROOT, lat, lon)

    /** http(s)://host:port from the Link server address (ws(s)://host:port/ws). */
    fun serverBase(linkUrl: String): String = com.jarvis.core.net.ServerUrl.httpBase(linkUrl)   // any spelling: host:port, http(s)://, ws(s)://…/ws

    private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
}
