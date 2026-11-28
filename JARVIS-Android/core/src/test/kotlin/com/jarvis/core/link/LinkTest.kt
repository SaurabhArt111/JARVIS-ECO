package com.jarvis.core.link

import com.jarvis.core.json.Json
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.math.BigInteger

private fun res(name: String): String = LinkCryptoTest::class.java.getResourceAsStream("/$name")!!.bufferedReader().readText()

/** Fixed vectors produced by JARVIS Desktop (tests/make_link_vectors.py): both implementations must agree byte for byte. */
class LinkCryptoTest {
    private val v = Json.parseObjectOrNull(res("link-vectors.json"))!!
    private fun s(k: String) = Json.str(v[k])!!

    @Test fun spake2MatchesDesktop() {
        val a = LinkCrypto.Spake2("I", s("pin"), s("idI"), s("idR"), BigInteger(s("x"), 16))
        val b = LinkCrypto.Spake2("R", s("pin"), s("idI"), s("idR"), BigInteger(s("y"), 16))
        assertEquals(s("w"), LinkCrypto.hex(LinkCrypto.fixed(a.w, 32)))
        assertEquals(s("X"), LinkCrypto.hex(a.msg))
        assertEquals(s("Y"), LinkCrypto.hex(b.msg))
        val ka = a.finish(b.msg)
        val kb = b.finish(a.msg)
        assertEquals(s("TT"), LinkCrypto.hex(ka.tt))
        assertEquals(s("Ke"), LinkCrypto.hex(ka.ke))
        assertEquals(s("Ke"), LinkCrypto.hex(kb.ke))
        assertEquals(s("KcA"), LinkCrypto.hex(ka.kcA))
        assertEquals(s("KcB"), LinkCrypto.hex(kb.kcB))
        assertEquals(s("macA"), LinkCrypto.hex(LinkCrypto.hmac(ka.kcA, ka.tt)))
    }

    @Test fun authSessionRoomAndFrameMatchDesktop() {
        val key = LinkCrypto.hex(s("linkKey"))
        val (ai, ar) = LinkCrypto.authMacs(key, s("idI"), s("idR"), LinkCrypto.hex(s("nI")), LinkCrypto.hex(s("nR")))
        assertEquals(s("authI"), LinkCrypto.hex(ai))
        assertEquals(s("authR"), LinkCrypto.hex(ar))
        val (kIR, kRI) = LinkCrypto.sessionKeys(key, LinkCrypto.hex(s("nI")), LinkCrypto.hex(s("nR")))
        assertEquals(s("kIR"), LinkCrypto.hex(kIR))
        assertEquals(s("kRI"), LinkCrypto.hex(kRI))
        val frame = LinkCrypto.seal(kIR, "{\"t\":\"ping\",\"ts\":1}".toByteArray(), "JL1".toByteArray(), LinkCrypto.counterNonce(1))
        assertEquals(s("frame1"), LinkCrypto.b64(frame.copyOfRange(12, frame.size)))
        assertEquals("{\"t\":\"ping\",\"ts\":1}", String(LinkCrypto.open(kIR, frame, "JL1".toByteArray())))
        assertEquals(s("room"), LinkCrypto.roomId(key))
        assertEquals(s("dev"), LinkCrypto.devHash(s("idI")))
        assertEquals(s("hkdf"), LinkCrypto.hex(LinkCrypto.hkdf("ikm".toByteArray(), "salt".toByteArray(), "info".toByteArray(), 42)))
    }

    @Test fun curveBasics() {
        assertTrue(LinkCrypto.onCurve(LinkCrypto.G))
        assertNull(LinkCrypto.mul(LinkCrypto.N, LinkCrypto.G))
        val p = LinkCrypto.mul(BigInteger.valueOf(12345), LinkCrypto.G)
        assertEquals(p, LinkCrypto.decode(LinkCrypto.encode(p)))
        try { LinkCrypto.decode(ByteArray(65).also { it[0] = 4 }); error("accepted a bad point") } catch (e: LinkCryptoException) { }
        try { LinkCrypto.open(ByteArray(32), ByteArray(40), "x".toByteArray()); error("opened garbage") } catch (e: LinkCryptoException) { }
    }
}

class LinkSessionTest {
    private fun id(c: Char) = c.toString().repeat(32)

    private fun pump(a: LinkSession, b: LinkSession, first: List<Map<String, Any?>>) {
        val q = ArrayDeque<Pair<LinkSession, Map<String, Any?>>>()
        first.forEach { q += b to it }
        while (q.isNotEmpty()) {
            val (dst, f) = q.removeFirst()
            val src = if (dst === a) b else a
            val wire = Json.parseObjectOrNull(Json.stringify(f))!!
            dst.receive(wire).forEach { q += src to it }
        }
    }

    @Test fun pairThenAuthThenSecureFrames() {
        val pc = InMemoryLinkStore(LinkIdentity(id('b'), "PC", "desktop"))
        val phone = InMemoryLinkStore(LinkIdentity(id('a'), "Phone", "android"))
        val window = PairingWindow("482913", Long.MAX_VALUE)
        val pcEvents = ArrayList<LinkEvent>()
        val r = LinkSession("R", pc, pairing = { window }, onEvent = { pcEvents += it })
        val i = LinkSession("I", phone, pin = "482913")
        pump(i, r, i.start("pair"))
        assertEquals(LinkSession.State.OPEN, r.state)
        assertEquals(LinkSession.State.OPEN, i.state)
        assertArrayEquals(pc.keyFor(phone.identity.id), phone.keyFor(pc.identity.id))
        assertTrue(pcEvents.any { it is LinkEvent.Paired })
        val frame = i.seal(mapOf("t" to "clip", "text" to "héllo"))
        r.receive(Json.parseObjectOrNull(Json.stringify(frame))!!)
        assertEquals(LinkEvent.Message(mapOf("t" to "clip", "text" to "héllo")), pcEvents.last())
        r.receive(Json.parseObjectOrNull(Json.stringify(frame))!!)          // replay closes the session
        assertEquals(LinkSession.State.CLOSED, r.state)
        // reconnect with the stored key
        val r2 = LinkSession("R", pc)
        val i2 = LinkSession("I", phone, expectPeer = pc.identity.id)
        pump(i2, r2, i2.start("auth"))
        assertEquals(LinkSession.State.OPEN, i2.state)
        assertEquals(LinkSession.State.OPEN, r2.state)
    }

    @Test fun wrongPinIsCountedAndNothingIsStored() {
        val pc = InMemoryLinkStore(LinkIdentity(id('b'), "PC", "desktop"))
        val phone = InMemoryLinkStore(LinkIdentity(id('a'), "Phone", "android"))
        val window = PairingWindow("111111", Long.MAX_VALUE, maxFails = 2)
        repeat(2) {
            val r = LinkSession("R", pc, pairing = { window })
            val i = LinkSession("I", phone, pin = "222222")
            pump(i, r, i.start("pair"))
            assertEquals("bad_pin", r.closedReason)
            assertEquals("bad_pin", i.closedReason)
        }
        assertFalse(window.open)
        assertNull(pc.keyFor(phone.identity.id))
        val i = LinkSession("I", phone, pin = "111111")
        pump(i, LinkSession("R", pc, pairing = { window }), i.start("pair"))
        assertEquals("not_pairing", i.closedReason)
    }

    @Test fun anImpostorPcIsRejected() {
        val pc = InMemoryLinkStore(LinkIdentity(id('b'), "PC", "desktop"))
        val other = InMemoryLinkStore(LinkIdentity(id('c'), "Other", "desktop"))
        val phone = InMemoryLinkStore(LinkIdentity(id('a'), "Phone", "android"))
        phone.savePairing(LinkPeer(pc.identity.id, "PC", "desktop"), ByteArray(32) { 1 })
        val i = LinkSession("I", phone, expectPeer = pc.identity.id)
        other.savePairing(LinkPeer(phone.identity.id, "Phone", "android"), ByteArray(32) { 2 })
        pump(i, LinkSession("R", other), i.start("auth"))
        assertEquals("wrong_peer", i.closedReason)
    }
}

class HandoffTest {
    @Test fun sharedTable() {
        val cases = Json.list(Json.parseObjectOrNull(res("handoff_cases.json"))!!["cases"])!!
        for (raw in cases) {
            val c = Json.obj(raw)!!
            val r = Handoff.route(Json.str(c["text"])!!, Json.str(c["here"])!!)
            assertEquals("target for $c", Json.str(c["target"]), r.target)
            val tool = Json.str(c["tool"])
            if (tool != null) assertEquals("tool for $c", tool, r.tool)
            else if (Json.str(c["target"]) != "local" || Json.str(c["out"]) != null) assertEquals("text for $c", Json.str(c["out"]) ?: Json.str(c["text"]), r.text)
        }
    }
}

class DiscoveryParseTest {
    @Test fun beaconsAndRelays() {
        val b = """{"jl":1,"t":"beacon","id":"${"ab".repeat(16)}","name":"Saurabh-PC","kind":"desktop","port":47800,"pairing":true}""".toByteArray()
        val pc = LanDiscovery.parse(b, b.size, "192.168.1.20", 5) as FoundPc
        assertEquals(FoundPc("ab".repeat(16), "Saurabh-PC", "192.168.1.20", 47800, true, 5), pc)
        val r = """{"jl":1,"t":"relay","url":"ws://192.168.1.20:8787/ws"}""".toByteArray()
        assertEquals("ws://192.168.1.20:8787/ws", LanDiscovery.parse(r, r.size, "x", 0))
        val junk = """{"t":"beacon"}""".toByteArray()
        assertNull(LanDiscovery.parse(junk, junk.size, "x", 0))
        assertNotNull(WebSocketClient.isPrivateHost("192.168.1.5").takeIf { it })
        assertTrue(WebSocketClient.isPrivateHost("10.0.0.2"))
        assertTrue(WebSocketClient.isPrivateHost("100.101.1.2"))
        assertFalse(WebSocketClient.isPrivateHost("8.8.8.8"))
        assertFalse(WebSocketClient.isPrivateHost("relay.example.com"))
    }
}
