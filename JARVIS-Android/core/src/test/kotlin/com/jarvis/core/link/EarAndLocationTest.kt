package com.jarvis.core.link

import com.jarvis.core.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

class EarAndLocationTest {
    private fun res(n: String) = Json.parseObjectOrNull(EarAndLocationTest::class.java.getResourceAsStream("/$n")!!.bufferedReader().readText())!!
    private fun ByteArray.hex() = joinToString("") { "%02x".format(it) }
    private fun String.unhex() = chunked(2).map { it.toInt(16).toByte() }.toByteArray()

    @Test fun ulawMatchesDesktop() {
        val v = res("ear-vectors.json")
        val pcm = Json.list(v["pcm"])!!.map { Json.int(it)!!.toShort() }.toShortArray()
        assertEquals(Json.str(v["ulaw_hex"]), Ulaw.encode(pcm).hex())
        assertEquals(Json.list(v["decoded"])!!.map { Json.int(it) }, Ulaw.decode(Json.str(v["ulaw_hex"])!!.unhex()).map { it.toInt() })
    }

    @Test fun locationGroupCryptoMatchesDesktop() {
        val v = res("location-vectors.json")
        val (gid, key) = LocationGroups.derive(Json.str(v["code"])!!)
        assertEquals(Json.str(v["gid"]), gid)
        assertEquals(Json.str(v["key_hex"]), key.hex())
        assertEquals(Json.str(v["member"]), LocationGroups.memberId(Json.str(v["device_id"])!!, gid))
        val plain = LocationGroups.open(key, gid, Json.str(v["blob"])!!)
        assertEquals(Json.obj(v["payload"]), Json.parseObjectOrNull(plain))
        val again = LocationGroups.seal(key, gid, plain, Json.str(v["nonce_hex"])!!.unhex())
        assertEquals(Json.str(v["blob"]), again)                     // same compact JSON + nonce -> same bytes as Python
        try { LocationGroups.open(key, "0".repeat(32), Json.str(v["blob"])!!); fail("bound to its group") } catch (e: Exception) { }
        val code = LocationGroups.newCode()
        assertEquals(12, LocationGroups.normalize(code).length)
        assertTrue(LocationGroups.distanceKm(12.9716, 77.5946, 13.0827, 80.2707) in 285.0..295.0)
        assertEquals("http://192.168.1.5:8787", LocationGroups.serverBase("ws://192.168.1.5:8787/ws"))
    }
}
