package com.jarvis.core.link

import com.jarvis.core.json.Json

data class LinkIdentity(val id: String, val name: String, val kind: String)

data class LinkPeer(
    val id: String,
    val name: String,
    val kind: String,
    val pairedAt: Long = 0,
    val lastAddress: String = "",
    val allowControl: Boolean = true,
)

/** Where pairings live. The app keeps link keys in the Keystore-backed secret store; tests keep them in memory. */
interface LinkStore {
    val identity: LinkIdentity
    fun keyFor(peerId: String): ByteArray?
    fun savePairing(peer: LinkPeer, key: ByteArray)
    fun peers(): List<LinkPeer>
    fun updatePeer(peerId: String, lastAddress: String? = null, allowControl: Boolean? = null)
    fun remove(peerId: String): Boolean
}

class InMemoryLinkStore(override val identity: LinkIdentity) : LinkStore {
    private val keys = LinkedHashMap<String, ByteArray>()
    private val meta = LinkedHashMap<String, LinkPeer>()
    @Synchronized override fun keyFor(peerId: String) = keys[peerId]
    @Synchronized override fun savePairing(peer: LinkPeer, key: ByteArray) { keys[peer.id] = key; meta[peer.id] = peer }
    @Synchronized override fun peers() = meta.values.toList()
    @Synchronized override fun updatePeer(peerId: String, lastAddress: String?, allowControl: Boolean?) {
        val p = meta[peerId] ?: return
        meta[peerId] = p.copy(lastAddress = lastAddress ?: p.lastAddress, allowControl = allowControl ?: p.allowControl)
    }
    @Synchronized override fun remove(peerId: String): Boolean { keys.remove(peerId); return meta.remove(peerId) != null }
}

/** The PC side's pairing window (only used by tests on Android; the phone is always the initiator when pairing). */
class PairingWindow(val pin: String, private val untilMs: Long, private val maxFails: Int = 5, private val now: () -> Long = { System.currentTimeMillis() }) {
    var fails = 0
        private set
    var paired: LinkPeer? = null
    val open get() = paired == null && fails < maxFails && now() < untilMs
    fun fail(): Int { fails++; return (maxFails - fails).coerceAtLeast(0) }
}

sealed class LinkEvent {
    data class Paired(val peer: LinkPeer) : LinkEvent()
    data class Open(val peer: LinkPeer) : LinkEvent()
    data class Message(val msg: Map<String, Any?>) : LinkEvent()
    data class Error(val code: String, val text: String) : LinkEvent()
}

/**
 * One JARVIS Link conversation without networking (docs/LINK_PROTOCOL.md §4-6), the same state machine as Desktop's Backend/link/session.py.
 * [receive] takes a frame and returns the frames to send back; events go to [onEvent]. Works the same on a LAN socket and through the relay.
 */
class LinkSession(
    val role: String,
    private val store: LinkStore,
    private val pin: String? = null,
    private val pairing: (() -> PairingWindow?)? = null,
    var expectPeer: String? = null,
    var onEvent: (LinkEvent) -> Unit = {},
    private val rng: (Int) -> ByteArray = { LinkCrypto.random(it) },
) {
    enum class State { NEW, PAIRING, AUTHING, OPEN, CLOSED }

    @Volatile var state = State.NEW
        private set
    var peer: LinkPeer? = null
        private set
    var closedReason = ""
        private set

    private var sp: LinkCrypto.Spake2? = null
    private var keys: LinkCrypto.Keys? = null
    private var nonceMe: ByteArray? = null
    private var noncePeer: ByteArray? = null
    private var sendKey: ByteArray? = null
    private var recvKey: ByteArray? = null
    private var sendN = 0L
    private var recvN = 0L

    private val me get() = store.identity

    private fun hello(mode: String, extra: Map<String, Any?> = emptyMap()): Map<String, Any?> =
        linkedMapOf<String, Any?>("t" to "hello", "v" to 1, "mode" to mode, "id" to me.id, "name" to me.name, "kind" to me.kind) + extra

    private fun fail(code: String, text: String = ""): List<Map<String, Any?>> {
        state = State.CLOSED
        closedReason = code
        onEvent(LinkEvent.Error(code, text))
        return listOf(if (text.isEmpty()) mapOf("t" to "error", "code" to code) else mapOf("t" to "error", "code" to code, "text" to text))
    }

    private fun ids(): Pair<String, String> = if (role == "I") me.id to peer!!.id else peer!!.id to me.id

    // ------------------------------------------------------------------------------------------- start
    fun start(mode: String): List<Map<String, Any?>> {
        check(role == "I") { "only the initiator starts" }
        if (mode == "pair") {
            require(!pin.isNullOrEmpty()) { "pairing needs the PIN" }
            state = State.PAIRING
            return listOf(hello("pair"))
        }
        return startAuth()
    }

    private fun startAuth(): List<Map<String, Any?>> {
        state = State.AUTHING
        nonceMe = rng(16)
        return listOf(hello("auth", mapOf("nonce" to LinkCrypto.hex(nonceMe!!))))
    }

    // ------------------------------------------------------------------------------------------- receive
    @Synchronized
    fun receive(msg: Map<String, Any?>): List<Map<String, Any?>> {
        if (state == State.CLOSED) return emptyList()
        val t = Json.str(msg["t"])
        return try {
            when {
                t == "error" -> {
                    state = State.CLOSED
                    closedReason = Json.str(msg["code"]) ?: "error"
                    onEvent(LinkEvent.Error(closedReason, Json.str(msg["text"]) ?: msg["left"]?.toString().orEmpty()))
                    emptyList()
                }
                t == "bye" -> { state = State.CLOSED; closedReason = "bye"; onEvent(LinkEvent.Error("bye", Json.str(msg["why"]).orEmpty())); emptyList() }
                state == State.OPEN -> {
                    if (t == "sec") onEvent(LinkEvent.Message(openFrame(msg)))
                    emptyList()
                }
                t == "hello" -> onHello(msg)
                t == "pake1" && role == "R" -> onPake1(msg)
                t == "pake2" && role == "I" -> onPake2(msg)
                t == "pake3" && role == "R" -> onPake3(msg)
                t == "pake4" && role == "I" -> onPake4(msg)
                t == "auth" && role == "R" -> onAuth(msg)
                t == "auth_ok" && role == "I" -> onAuthOk(msg)
                else -> emptyList()
            }
        } catch (e: LinkCryptoException) {
            fail("protocol", (e.message ?: "crypto").take(120))
        } catch (e: IllegalArgumentException) {
            fail("protocol", (e.message ?: "bad frame").take(120))
        } catch (e: NullPointerException) {
            fail("protocol", "missing field")
        } catch (e: ClassCastException) {
            fail("protocol", "bad field")
        }
    }

    private fun peerFrom(msg: Map<String, Any?>): LinkPeer {
        val pid = (Json.str(msg["id"]) ?: "").lowercase()
        require(pid.length == 32 && pid.all { it in "0123456789abcdef" }) { "bad device id" }
        return LinkPeer(pid, (Json.str(msg["name"]) ?: "").take(60).ifEmpty { "Device" }, (Json.str(msg["kind"]) ?: "").take(16).ifEmpty { "device" })
    }

    private fun nonceOf(msg: Map<String, Any?>): ByteArray {
        val n = LinkCrypto.hex(Json.str(msg["nonce"]) ?: "")
        require(n.size == 16) { "bad nonce" }
        return n
    }

    private fun onHello(msg: Map<String, Any?>): List<Map<String, Any?>> {
        if ((Json.int(msg["v"]) ?: 0) != 1) return fail("version", "This JARVIS uses a different link version. Update both apps.")
        val mode = Json.str(msg["mode"])
        val p = peerFrom(msg)
        if (role == "R") {
            return when (mode) {
                "pair" -> {
                    val w = pairing?.invoke()
                    if (w == null || !w.open) fail("not_pairing", "Open 'Pair a device' on the PC first.")
                    else { peer = p; state = State.PAIRING; listOf(hello("pair")) }
                }
                "auth" -> {
                    if (store.keyFor(p.id) == null) fail("not_paired", "This device isn't paired. Pair it again with a PIN.")
                    else {
                        peer = p; state = State.AUTHING
                        noncePeer = nonceOf(msg)
                        nonceMe = rng(16)
                        listOf(hello("auth", mapOf("nonce" to LinkCrypto.hex(nonceMe!!))))
                    }
                }
                else -> fail("protocol", "unknown mode")
            }
        }
        if (expectPeer != null && p.id != expectPeer) return fail("wrong_peer", "A different device answered.")
        if (mode == "pair" && state == State.PAIRING) {
            peer = p
            val (i, r) = ids()
            sp = LinkCrypto.Spake2("I", pin!!, i, r)
            return listOf(mapOf("t" to "pake1", "X" to LinkCrypto.hex(sp!!.msg)))
        }
        if (mode == "auth" && state == State.AUTHING) {
            peer = p
            val key = store.keyFor(p.id) ?: return fail("not_paired", "That PC doesn't know this phone any more. Pair again.")
            noncePeer = nonceOf(msg)
            val (macI, _) = LinkCrypto.authMacs(key, me.id, p.id, nonceMe!!, noncePeer!!)
            return listOf(mapOf("t" to "auth", "mac" to LinkCrypto.hex(macI)))
        }
        return emptyList()
    }

    // ------------------------------------------------------------------------------------------- pairing
    private fun onPake1(msg: Map<String, Any?>): List<Map<String, Any?>> {
        if (state != State.PAIRING) return emptyList()
        val w = pairing?.invoke()
        if (w == null || !w.open) return fail("not_pairing", "The pairing window closed.")
        val (i, r) = ids()
        sp = LinkCrypto.Spake2("R", w.pin, i, r)
        keys = sp!!.finish(LinkCrypto.hex(Json.str(msg["X"])!!))
        return listOf(mapOf("t" to "pake2", "Y" to LinkCrypto.hex(sp!!.msg)))
    }

    private fun onPake2(msg: Map<String, Any?>): List<Map<String, Any?>> {
        val s = sp ?: return emptyList()
        if (state != State.PAIRING) return emptyList()
        val k = s.finish(LinkCrypto.hex(Json.str(msg["Y"])!!))
        keys = k
        return listOf(mapOf("t" to "pake3", "mac" to LinkCrypto.hex(LinkCrypto.hmac(k.kcA, k.tt))))
    }

    private fun onPake3(msg: Map<String, Any?>): List<Map<String, Any?>> {
        val k = keys ?: return emptyList()
        if (state != State.PAIRING) return emptyList()
        val w = pairing?.invoke()
        if (!LinkCrypto.ctEquals(LinkCrypto.hex(Json.str(msg["mac"])!!), LinkCrypto.hmac(k.kcA, k.tt))) {
            val left = w?.fail() ?: 0
            state = State.CLOSED
            closedReason = "bad_pin"
            onEvent(LinkEvent.Error("bad_pin", left.toString()))
            return listOf(mapOf("t" to "error", "code" to "bad_pin", "left" to left))
        }
        val linkKey = rng(32)
        val inner = linkedMapOf<String, Any?>("linkKey" to LinkCrypto.hex(linkKey), "id" to me.id, "name" to me.name, "kind" to me.kind)
        val box = LinkCrypto.seal(k.ke, Json.stringify(inner).toByteArray(), "JL1-PAIR".toByteArray())
        val p = peer!!
        store.savePairing(p, linkKey)
        w?.paired = p
        onEvent(LinkEvent.Paired(p))
        state = State.NEW
        return listOf(mapOf("t" to "pake4", "mac" to LinkCrypto.hex(LinkCrypto.hmac(k.kcB, k.tt)), "box" to LinkCrypto.b64(box)))
    }

    private fun onPake4(msg: Map<String, Any?>): List<Map<String, Any?>> {
        val k = keys ?: return emptyList()
        if (state != State.PAIRING) return emptyList()
        if (!LinkCrypto.ctEquals(LinkCrypto.hex(Json.str(msg["mac"])!!), LinkCrypto.hmac(k.kcB, k.tt))) return fail("bad_peer", "The PC couldn't prove it knows the PIN.")
        val inner = Json.parseObjectOrNull(String(LinkCrypto.open(k.ke, LinkCrypto.unb64(Json.str(msg["box"])!!), "JL1-PAIR".toByteArray())))
            ?: return fail("bad_peer", "Pairing data didn't match.")
        val p = peer!!
        if (Json.str(inner["id"]) != p.id) return fail("bad_peer", "Pairing data didn't match.")
        val key = LinkCrypto.hex(Json.str(inner["linkKey"])!!)
        require(key.size == 32) { "bad link key" }
        store.savePairing(p, key)
        onEvent(LinkEvent.Paired(p))
        expectPeer = p.id
        return startAuth()
    }

    // ------------------------------------------------------------------------------------------- auth
    private fun onAuth(msg: Map<String, Any?>): List<Map<String, Any?>> {
        if (state != State.AUTHING) return emptyList()
        val p = peer!!
        val key = store.keyFor(p.id) ?: return fail("not_paired")
        val (macI, macR) = LinkCrypto.authMacs(key, p.id, me.id, noncePeer!!, nonceMe!!)
        if (!LinkCrypto.ctEquals(LinkCrypto.hex(Json.str(msg["mac"])!!), macI)) return fail("auth_failed", "The keys don't match. Pair the devices again.")
        openKeys(key, noncePeer!!, nonceMe!!)
        state = State.OPEN
        onEvent(LinkEvent.Open(p))
        return listOf(mapOf("t" to "auth_ok", "mac" to LinkCrypto.hex(macR)))
    }

    private fun onAuthOk(msg: Map<String, Any?>): List<Map<String, Any?>> {
        if (state != State.AUTHING) return emptyList()
        val p = peer!!
        val key = store.keyFor(p.id) ?: return fail("not_paired")
        val (_, macR) = LinkCrypto.authMacs(key, me.id, p.id, nonceMe!!, noncePeer!!)
        if (!LinkCrypto.ctEquals(LinkCrypto.hex(Json.str(msg["mac"])!!), macR)) return fail("auth_failed", "The PC's answer didn't check out. Pair the devices again.")
        openKeys(key, nonceMe!!, noncePeer!!)
        state = State.OPEN
        onEvent(LinkEvent.Open(p))
        return emptyList()
    }

    private fun openKeys(key: ByteArray, nI: ByteArray, nR: ByteArray) {
        val (kIR, kRI) = LinkCrypto.sessionKeys(key, nI, nR)
        if (role == "I") { sendKey = kIR; recvKey = kRI } else { sendKey = kRI; recvKey = kIR }
        sendN = 0
        recvN = 0
    }

    // ------------------------------------------------------------------------------------------- secure frames
    @Synchronized
    fun seal(obj: Map<String, Any?>): Map<String, Any?> {
        check(state == State.OPEN) { "session not open" }
        sendN++
        val blob = LinkCrypto.seal(sendKey!!, Json.stringify(obj).toByteArray(Charsets.UTF_8), "JL1".toByteArray(), LinkCrypto.counterNonce(sendN))
        return linkedMapOf("t" to "sec", "n" to sendN, "c" to LinkCrypto.b64(blob.copyOfRange(12, blob.size)))
    }

    private fun openFrame(msg: Map<String, Any?>): Map<String, Any?> {
        val n = (msg["n"] as? Number)?.toLong() ?: throw LinkCryptoException("bad counter")
        if (n <= recvN) throw LinkCryptoException("replayed frame")
        val plain = LinkCrypto.open(recvKey!!, LinkCrypto.counterNonce(n) + LinkCrypto.unb64(Json.str(msg["c"])!!), "JL1".toByteArray())
        recvN = n
        return Json.parseObjectOrNull(String(plain, Charsets.UTF_8)) ?: throw LinkCryptoException("frame is not an object")
    }
}
