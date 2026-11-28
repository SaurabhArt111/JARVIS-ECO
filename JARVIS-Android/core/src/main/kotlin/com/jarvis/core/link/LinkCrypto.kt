package com.jarvis.core.link

import java.math.BigInteger
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

class LinkCryptoException(message: String) : Exception(message)

/**
 * JARVIS Link cryptography (docs/LINK_PROTOCOL.md §4-6). Byte-for-byte the same as JARVIS Desktop's Backend/link/crypto.py; the fixed
 * vectors in core/src/test/resources/link-vectors.json are produced by the Python side and checked here.
 *
 * P-256 arithmetic is done with BigInteger (pairing runs it a few times; speed doesn't matter, and no library has to expose raw point
 * maths). AES-256-GCM, HMAC-SHA256 and SHA-256 come from the platform (javax.crypto), available on every Android version we support.
 */
object LinkCrypto {
    private val P = BigInteger("ffffffff00000001000000000000000000000000ffffffffffffffffffffffff", 16)
    private val A = P - BigInteger.valueOf(3)
    private val B = BigInteger("5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b", 16)
    val N: BigInteger = BigInteger("ffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551", 16)
    val G = Point(
        BigInteger("6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296", 16),
        BigInteger("4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5", 16),
    )
    val M: Point = decode(hex("02886e2f97ace46e55ba9dd7242579f2993b64e16ef3dcab95afd497333d8fa12f"))
    val NP: Point = decode(hex("03d8bbd6c639c62937b04d997f38c3770719c629d7014d49a24b4f98baa1292b49"))
    private val rnd = SecureRandom()

    /** An affine point; null stands for infinity where a point may be missing. */
    data class Point(val x: BigInteger, val y: BigInteger)

    private class Jac(val x: BigInteger, val y: BigInteger, val z: BigInteger) {
        val inf get() = z.signum() == 0
    }

    private val INF = Jac(BigInteger.ZERO, BigInteger.ONE, BigInteger.ZERO)
    private val TWO = BigInteger.valueOf(2)
    private val THREE = BigInteger.valueOf(3)
    private val FOUR = BigInteger.valueOf(4)
    private val EIGHT = BigInteger.valueOf(8)

    fun onCurve(p: Point?): Boolean {
        p ?: return false
        if (p.x.signum() < 0 || p.x >= P || p.y.signum() < 0 || p.y >= P) return false
        return (p.y * p.y - (p.x.pow(3) + A * p.x + B)).mod(P).signum() == 0
    }

    private fun jac(p: Point?) = if (p == null) INF else Jac(p.x, p.y, BigInteger.ONE)

    private fun affine(j: Jac): Point? {
        if (j.inf) return null
        val zi = j.z.modInverse(P)
        val zi2 = zi * zi % P
        return Point(j.x * zi2 % P, j.y * zi2 % P * zi % P)
    }

    private fun dbl(j: Jac): Jac {
        if (j.inf || j.y.signum() == 0) return INF
        val ysq = j.y * j.y % P
        val s = FOUR * j.x % P * ysq % P
        val zz = j.z * j.z % P
        val m = THREE * (j.x - zz) % P * (j.x + zz) % P
        val nx = (m * m - TWO * s).mod(P)
        val ny = (m * (s - nx) - EIGHT * ysq % P * ysq).mod(P)
        val nz = TWO * j.y % P * j.z % P
        return Jac(nx, ny, nz)
    }

    private fun add(p: Jac, q: Jac): Jac {
        if (p.inf) return q
        if (q.inf) return p
        val z1z1 = p.z * p.z % P
        val z2z2 = q.z * q.z % P
        val u1 = p.x * z2z2 % P
        val u2 = q.x * z1z1 % P
        val s1 = p.y * q.z % P * z2z2 % P
        val s2 = q.y * p.z % P * z1z1 % P
        if (u1 == u2) return if (s1 == s2) dbl(p) else INF
        val h = (u2 - u1).mod(P)
        val r = (s2 - s1).mod(P)
        val hh = h * h % P
        val hhh = h * hh % P
        val v = u1 * hh % P
        val nx = (r * r - hhh - TWO * v).mod(P)
        val ny = (r * (v - nx) - s1 * hhh).mod(P)
        val nz = h * p.z % P * q.z % P
        return Jac(nx, ny, nz)
    }

    fun mul(k0: BigInteger, p: Point?): Point? {
        var k = k0.mod(N)
        var acc = INF
        var base = jac(p)
        while (k.signum() > 0) {
            if (k.testBit(0)) acc = add(acc, base)
            base = dbl(base)
            k = k.shiftRight(1)
        }
        return affine(acc)
    }

    fun add(a: Point?, b: Point?): Point? = affine(add(jac(a), jac(b)))
    fun neg(p: Point?): Point? = p?.let { Point(it.x, (P - it.y).mod(P)) }

    fun encode(p: Point?): ByteArray {
        p ?: throw LinkCryptoException("point at infinity")
        return byteArrayOf(4) + fixed(p.x, 32) + fixed(p.y, 32)
    }

    fun decode(data: ByteArray): Point {
        val p = when {
            data.size == 65 && data[0].toInt() == 4 -> Point(BigInteger(1, data.copyOfRange(1, 33)), BigInteger(1, data.copyOfRange(33, 65)))
            data.size == 33 && (data[0].toInt() == 2 || data[0].toInt() == 3) -> {
                val x = BigInteger(1, data.copyOfRange(1, 33))
                var y = (x.pow(3) + A * x + B).mod(P).modPow((P + BigInteger.ONE).shiftRight(2), P)
                if (y.testBit(0) != (data[0].toInt() and 1 == 1)) y = P - y
                Point(x, y)
            }
            else -> throw LinkCryptoException("bad point encoding")
        }
        if (!onCurve(p)) throw LinkCryptoException("point not on the curve")
        return p
    }

    fun fixed(v: BigInteger, len: Int): ByteArray {
        val raw = v.toByteArray()
        return when {
            raw.size == len -> raw
            raw.size == len + 1 && raw[0].toInt() == 0 -> raw.copyOfRange(1, raw.size)
            raw.size < len -> ByteArray(len - raw.size) + raw
            else -> throw LinkCryptoException("number too large")
        }
    }

    // ------------------------------------------------------------------------------------------- hashes, MACs, KDF
    fun sha256(b: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(b)

    fun hmac(key: ByteArray, msg: ByteArray): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(msg)
    }

    fun hkdf(ikm: ByteArray, salt: ByteArray, info: ByteArray, length: Int): ByteArray {
        val prk = hmac(if (salt.isEmpty()) ByteArray(32) else salt, ikm)
        val out = java.io.ByteArrayOutputStream()
        var t = ByteArray(0)
        var i = 1
        while (out.size() < length) {
            t = hmac(prk, t + info + byteArrayOf(i.toByte()))
            out.write(t)
            i++
        }
        return out.toByteArray().copyOf(length)
    }

    fun ctEquals(a: ByteArray, b: ByteArray): Boolean = MessageDigest.isEqual(a, b)

    fun pinScalar(pin: String): BigInteger = BigInteger(1, sha256("JARVIS-LINK-PIN-v1".toByteArray() + pin.toByteArray(Charsets.US_ASCII))).mod(N)

    private fun lp(b: ByteArray): ByteArray = ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(b.size.toLong()).array() + b

    class Keys(val ke: ByteArray, val kcA: ByteArray, val kcB: ByteArray, val tt: ByteArray)

    /** One side of SPAKE2. role "I" (initiator, uses M) or "R" (responder, uses N). */
    class Spake2(val role: String, pin: String, private val idI: String, private val idR: String, scalar: BigInteger? = null) {
        val w: BigInteger = pinScalar(pin)
        private val s: BigInteger = scalar ?: randomScalar()
        val msg: ByteArray

        init {
            require(role == "I" || role == "R") { "role must be I or R" }
            msg = encode(add(mul(s, G), mul(w, if (role == "I") M else NP)))
        }

        fun finish(peerMsg: ByteArray): Keys {
            val peer = decode(peerMsg)
            val theirs = if (role == "I") NP else M
            val k = mul(s, add(peer, neg(mul(w, theirs)))) ?: throw LinkCryptoException("bad key share")
            val peer65 = encode(peer)
            val (x, y) = if (role == "I") msg to peer65 else peer65 to msg
            val tt = lp(idI.toByteArray()) + lp(idR.toByteArray()) + lp(x) + lp(y) + lp(encode(k)) + lp(fixed(w, 32))
            val okm = hkdf(sha256(tt), ByteArray(32), "JARVIS-LINK-PAIR-v1".toByteArray(), 96)
            return Keys(okm.copyOfRange(0, 32), okm.copyOfRange(32, 64), okm.copyOfRange(64, 96), tt)
        }
    }

    fun randomScalar(): BigInteger {
        while (true) {
            val b = ByteArray(32).also { rnd.nextBytes(it) }
            val k = BigInteger(1, b)
            if (k.signum() > 0 && k < N) return k
        }
    }

    // ------------------------------------------------------------------------------------------- AEAD
    /** nonce ‖ ciphertext ‖ tag. */
    fun seal(key: ByteArray, plain: ByteArray, aad: ByteArray, nonce: ByteArray = random(12)): ByteArray {
        val c = Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, nonce))
        c.updateAAD(aad)
        return nonce + c.doFinal(plain)
    }

    fun open(key: ByteArray, blob: ByteArray, aad: ByteArray): ByteArray {
        if (blob.size < 28) throw LinkCryptoException("sealed data too short")
        return try {
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), GCMParameterSpec(128, blob.copyOfRange(0, 12)))
            c.updateAAD(aad)
            c.doFinal(blob, 12, blob.size - 12)
        } catch (e: Exception) {
            throw LinkCryptoException("could not open sealed data")
        }
    }

    fun counterNonce(n: Long): ByteArray = ByteArray(4) + ByteBuffer.allocate(8).putLong(n).array()

    // ------------------------------------------------------------------------------------------- auth / ids
    fun authMacs(linkKey: ByteArray, idI: String, idR: String, nI: ByteArray, nR: ByteArray): Pair<ByteArray, ByteArray> {
        val body = idI.toByteArray() + idR.toByteArray() + nI + nR
        return hmac(linkKey, "JL1-I".toByteArray() + body) to hmac(linkKey, "JL1-R".toByteArray() + body)
    }

    fun sessionKeys(linkKey: ByteArray, nI: ByteArray, nR: ByteArray): Pair<ByteArray, ByteArray> {
        val okm = hkdf(linkKey, nI + nR, "JARVIS-LINK-SESSION-v1".toByteArray(), 64)
        return okm.copyOfRange(0, 32) to okm.copyOfRange(32, 64)
    }

    fun roomId(linkKey: ByteArray): String = hex(hmac(linkKey, "JL1-ROOM".toByteArray()).copyOf(16))
    fun devHash(deviceId: String): String = hex(sha256(deviceId.toByteArray()).copyOf(8))
    fun newDeviceId(): String = hex(random(16))
    fun random(n: Int): ByteArray = ByteArray(n).also { rnd.nextBytes(it) }

    fun hex(b: ByteArray): String {
        val sb = StringBuilder(b.size * 2)
        for (x in b) sb.append(String.format("%02x", x.toInt() and 0xff))
        return sb.toString()
    }

    fun hex(s: String): ByteArray {
        val t = s.trim().lowercase()
        if (t.length % 2 != 0 || t.any { it !in "0123456789abcdef" }) throw LinkCryptoException("bad hex")
        return ByteArray(t.length / 2) { i -> t.substring(i * 2, i * 2 + 2).toInt(16).toByte() }
    }

    fun b64(b: ByteArray): String = Base64.getEncoder().encodeToString(b)
    fun unb64(s: String): ByteArray = try { Base64.getDecoder().decode(s) } catch (e: IllegalArgumentException) { throw LinkCryptoException("bad base64") }
}
