package com.jarvis.core.link

import com.jarvis.core.brain.Vault
import com.jarvis.core.json.Json
import com.jarvis.core.util.JarvisLog
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.InputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap

data class LinkConfig(
    val enabled: Boolean = true,
    /** Try the PC directly on the local network (switch off to test the relay on one Wi-Fi). */
    val direct: Boolean = true,
    val relayUrl: String = "",
    val relayToken: String = "",
    /** "192.168.1.20" or "192.168.1.20:47800", used when discovery is blocked (guest networks, some routers). */
    val manualAddress: String = "",
    val autoAcceptFiles: Boolean = true,
    /** v1.4.6 "Anywhere": the PC's addresses on a private mesh network (Tailscale), as the PC reported them - tried when it isn't on this Wi-Fi. */
    val anywhere: List<String> = emptyList(),
)

data class CmdResult(val ok: Boolean, val text: String, val kind: String = "action", val offline: Boolean = false,
                     /** Extra fields of a tool result (e.g. lat / lon / acc of `location`). */
                     val data: Map<String, Any?> = emptyMap())

/** Where a received file goes; [finish] returns a short "where" text ("Downloads/JARVIS") or "" when it was discarded. */
interface FileSink {
    val out: OutputStream
    fun finish(ok: Boolean): String
}

/** What the engine needs from the link: is a PC paired / connected, and run a request there. */
interface PcLink {
    fun paired(): Boolean
    fun connected(): Boolean
    fun pcName(): String
    suspend fun runOnPc(text: String, origin: String = "voice", timeoutMs: Long = 30_000): CmdResult
    /** Barndoor protocol on the PC: "lock" | "unlock" | "status". */
    suspend fun bandoor(action: String, timeoutMs: Long = 15_000): CmdResult = CmdResult(false, "The PC link can't do that.", "error")
}

/** What the PC may do on this phone, implemented by the app (engine, clipboard, contacts, MediaStore, presence, the Brain vault). */
interface LinkHost {
    suspend fun runCommand(text: String, peer: LinkPeer, speak: Boolean): CmdResult
    suspend fun runTool(tool: String, args: Map<String, Any?>, peer: LinkPeer): CmdResult
    fun setClipboard(text: String, peer: LinkPeer)
    fun onContact(contact: Map<String, Any?>, peer: LinkPeer)
    suspend fun findContacts(query: String): List<Map<String, Any?>>
    fun openIncomingFile(name: String, size: Long, mime: String): FileSink?
    fun presence(): Map<String, Any?>
    fun vault(): Vault?
    fun onEvent(event: String, data: Map<String, Any?>) {}
    /** Walls with Ear (`ear_*`) and live location (`loc`) messages, docs/LINK_PROTOCOL.md §10-11. */
    fun onMessage(type: String, m: Map<String, Any?>) {}
}

data class PeerStatus(val peer: LinkPeer, val online: Boolean, val route: String, val presence: Map<String, Any?>, val sinceMs: Long)

data class LinkStatus(
    val peers: List<PeerStatus> = emptyList(),
    val found: List<FoundPc> = emptyList(),
    val relays: List<String> = emptyList(),
    val state: String = "idle",          // idle | searching | connecting | waiting_relay | connected | off
    val lastError: String = "",
) {
    val connected get() = peers.any { it.online }
    val pc get() = peers.firstOrNull { it.online }
}

/**
 * JARVIS Link on the phone (docs/LINK_PROTOCOL.md): finds the paired PC on the local network and connects directly, falls back to the relay
 * when the PC can't be reached, switches back to direct as soon as it can, and carries requests, clipboard, contacts, files and Brain sync.
 * The phone is always the one that dials (initiator on the LAN). All public functions are safe to call from any thread/coroutine.
 */
/** The PC's Barndoor lock as last reported by the PC. */
data class BandoorState(val locked: Boolean = false, val sinceMs: Long = 0L, val by: String = "", val hasPin: Boolean = false)

class LinkClient(
    private val store: LinkStore,
    private val host: LinkHost,
    private val config: () -> LinkConfig,
    private val scope: CoroutineScope,
    private val log: JarvisLog = JarvisLog.None,
    private val discovery: LanDiscovery = LanDiscovery({ store.identity }),
    private val pcPort: Int = 47800,
    private val dial: (String, Int) -> WebSocketClient = { url, timeout -> WebSocketClient.connect(url, connectTimeoutMs = timeout) },
    private val nowMs: () -> Long = { System.currentTimeMillis() },
    /** Called when the PC reports its "Anywhere" addresses, so the app can keep them for next time. */
    private val onPcAddresses: (List<String>) -> Unit = {},
) : PcLink {
    companion object {
        const val CHUNK = 192 * 1024
        const val MAX_FILE = 512L * 1024 * 1024
        private val RESULT_KEYS = mapOf("cmd_result" to "cmd", "tool_result" to "tool", "contact_result" to "contact", "file_accept" to "accept", "file_reject" to "accept", "file_saved" to "saved")
    }

    private inner class Conn(val ws: WebSocketClient, val session: LinkSession, val route: String) {
        @Volatile var peer: LinkPeer? = null
        @Volatile var presence: Map<String, Any?> = emptyMap()
        @Volatile var lastRx = nowMs()
        val since = nowMs()
        val opened = CompletableDeferred<String>()          // "" = open, else the error code
        var job: Job? = null
        fun sendRaw(m: Map<String, Any?>) = ws.sendText(Json.stringify(m))
        fun send(m: Map<String, Any?>) = synchronized(this) { ws.sendText(Json.stringify(session.seal(m))) }
        fun close(why: String) {
            if (session.state == LinkSession.State.OPEN) try { send(mapOf("t" to "bye", "why" to why)) } catch (e: Exception) { }
            ws.close()
        }
    }

    private val _status = MutableStateFlow(LinkStatus())
    val status: StateFlow<LinkStatus> = _status
    /** The PC's Barndoor lock (pushed by the PC on connect and on every change). */
    val bandoorState = MutableStateFlow(BandoorState())

    /** v1.4.1: files on their way in either direction, for the progress bar and notification. Finished ones stay ~6 s so the UI can show "Sent". */
    data class Transfer(val id: String, val name: String, val size: Long, val done: Long, val outgoing: Boolean,
                        val state: String = "running", val text: String = "", val startedMs: Long = System.currentTimeMillis()) {
        val fraction: Float get() = if (size <= 0) 0f else (done.toFloat() / size).coerceIn(0f, 1f)
    }
    private val _transfers = MutableStateFlow<Map<String, Transfer>>(emptyMap())
    val transfers: StateFlow<Map<String, Transfer>> = _transfers
    private var lastTick = 0L

    private fun track(t: Transfer, force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (!force && t.state == "running" && now - lastTick < 120 && t.done < t.size) return       // at most ~8 updates a second
        lastTick = now
        _transfers.value = (_transfers.value + (t.id to t)).filterValues { it.state == "running" || now - it.startedMs < 600_000 }
        if (t.state != "running") scope.launch { delay(6_000); _transfers.value = _transfers.value - t.id }
    }
    @Volatile private var active: Conn? = null
    private val pending = ConcurrentHashMap<String, CompletableDeferred<Map<String, Any?>>>()
    private val incoming = ConcurrentHashMap<String, Incoming>()
    private var supervisor: Job? = null
    private val kick = kotlinx.coroutines.channels.Channel<Unit>(kotlinx.coroutines.channels.Channel.CONFLATED)
    @Volatile private var found: List<FoundPc> = emptyList()
    @Volatile private var relays: List<String> = emptyList()
    @Volatile private var state = "idle"
    @Volatile private var lastError = ""
    private var brainJob: Job? = null

    private class Incoming(val name: String, val size: Long, val sha: String, val sink: FileSink, val conn: Any) {
        var seq = 0
        var got = 0L
        val digest: MessageDigest = MessageDigest.getInstance("SHA-256")
    }

    // ============================================================================================ lifecycle
    fun start() {
        if (supervisor?.isActive == true) return
        supervisor = scope.launch(Dispatchers.IO) { supervise() }
        host.vault()?.listeners?.add { _, _ -> brainChanged() }
    }

    fun stop() {
        supervisor?.cancel()
        supervisor = null
        active?.close("stopped")
        active = null
        setState("off")
    }

    /** Network changed, the app came to the foreground, a setting changed: try again now. */
    fun kickNow() { kick.trySend(Unit) }

    private fun setState(s: String, error: String? = null) {
        state = s
        if (error != null) lastError = error
        publish()
    }

    private fun publish() {
        val c = active
        _status.value = LinkStatus(
            store.peers().map { p ->
                val on = c != null && c.peer?.id == p.id && c.session.state == LinkSession.State.OPEN
                PeerStatus(p, on, if (on) c!!.route else "", if (on) c!!.presence else emptyMap(), if (on) c!!.since else 0)
            },
            found, relays, state, lastError,
        )
    }

    private suspend fun supervise() {
        var backoff = 2_000L
        var lastProbe = 0L
        while (scope.isActive) {
            val cfg = config()
            val pc = store.peers().firstOrNull { it.kind == "desktop" } ?: store.peers().firstOrNull()
            if (!cfg.enabled || pc == null) {
                setState(if (!cfg.enabled) "off" else "idle")
                waitKick(15_000)
                continue
            }
            val cur = active
            if (cur != null && cur.session.state == LinkSession.State.OPEN && cur.ws.closed.not()) {
                // connected: through the relay, look for the PC on the LAN every 30 s and switch when it is there
                if (cur.route == "relay" && cfg.direct && nowMs() - lastProbe > 30_000) {
                    lastProbe = nowMs()
                    val lan = tryLan(pc, cfg, probe = true)
                    if (lan != null) { log.i("Link", "the PC is reachable directly again: leaving the relay"); cur.close("direct connection is active") }
                }
                waitKick(10_000)
                continue
            }
            if (cur != null && cur.route == "relay" && !cur.ws.closed && !cur.opened.isCompleted) {
                // waiting in the relay room for the PC; keep looking on the LAN meanwhile
                if (cfg.direct && nowMs() - lastProbe > 15_000) {
                    lastProbe = nowMs()
                    if (tryLan(pc, cfg, probe = true) != null) { cur.ws.close(); continue }
                }
                waitKick(5_000)
                continue
            }
            active = null
            setState("searching")
            var conn: Conn? = null
            if (cfg.direct) { lastProbe = nowMs(); conn = tryLan(pc, cfg, probe = true) }
            if (conn == null && cfg.relayUrl.isNotBlank()) conn = tryRelay(pc, cfg)
            if (conn == null) {
                setState("idle")
                waitKick(backoff)
                backoff = (backoff * 2).coerceAtMost(20_000)       // v1.4.4: at most 20 s between tries (the PC's beacon also triggers one at once)
            } else backoff = 2_000
        }
    }

    private suspend fun waitKick(ms: Long) { withTimeoutOrNull(ms) { kick.receive() } }

    // ============================================================================================ discovery / connecting
    suspend fun discover(timeoutMs: Int = 1500): List<FoundPc> = withContext(Dispatchers.IO) {
        val r = try { discovery.probe(timeoutMs) } catch (e: Exception) { LanDiscovery.Result(emptyList(), emptyList()) }
        found = r.pcs
        if (r.relays.isNotEmpty()) relays = r.relays
        publish()
        r.pcs
    }

    private fun parseAddress(a: String): Pair<String, Int>? {
        val t = a.trim().removePrefix("ws://").removeSuffix("/link").trimEnd('/')
        if (t.isEmpty()) return null
        val i = t.lastIndexOf(':')
        return if (i > 0 && t.substring(i + 1).all { it.isDigit() }) t.substring(0, i) to t.substring(i + 1).toInt() else t to pcPort
    }

    private suspend fun tryLan(pc: LinkPeer, cfg: LinkConfig, probe: Boolean): Conn? {
        val cands = LinkedHashSet<Pair<String, Int>>()
        if (probe) discover(1200).filter { it.id == pc.id }.forEach { cands += it.address to it.port }
        parseAddress(pc.lastAddress)?.let { cands += it }
        parseAddress(cfg.manualAddress)?.let { cands += it }
        cfg.anywhere.mapNotNull { parseAddress(it) }.forEach { cands += it }       // away from home: the PC over Tailscale, still end-to-end encrypted
        for ((addr, port) in cands) {
            setState("connecting")
            val c = openDirect(addr, port, LinkSession("I", store, expectPeer = pc.id)) ?: continue
            if (withTimeoutOrNull(8_000) { c.opened.await() } == "") {
                store.updatePeer(pc.id, lastAddress = "$addr:$port")
                return c
            }
            c.ws.close()
        }
        return null
    }

    private suspend fun openDirect(addr: String, port: Int, s: LinkSession): Conn? = withContext(Dispatchers.IO) {
        val ws = try { dial("ws://$addr:$port/link", 3_000) } catch (e: Exception) { log.d("Link", "no PC at $addr:$port (${e.javaClass.simpleName})"); return@withContext null }
        val c = Conn(ws, s, "lan")
        startReader(c, initial = s.start("auth"))
        c
    }

    private suspend fun tryRelay(pc: LinkPeer, cfg: LinkConfig): Conn? = withContext(Dispatchers.IO) {
        val key = store.keyFor(pc.id) ?: return@withContext null
        setState("connecting")
        val ws = try { dial(cfg.relayUrl.trim(), 8_000) } catch (e: Exception) {
            setState("idle", "Couldn't reach the relay (${e.message?.take(80) ?: e.javaClass.simpleName})")
            return@withContext null
        }
        val me = store.identity
        val initiator = me.id < pc.id
        val s = if (initiator) LinkSession("I", store, expectPeer = pc.id) else LinkSession("R", store)
        val c = Conn(ws, s, "relay")
        try {
            c.sendRaw(mapOf("r" to "join", "room" to LinkCrypto.roomId(key), "dev" to LinkCrypto.devHash(me.id), "kind" to me.kind, "token" to cfg.relayToken))
        } catch (e: Exception) { ws.close(); return@withContext null }
        active = c
        setState("waiting_relay")
        startReader(c, initial = emptyList(), relayInitiator = initiator)
        val r = withTimeoutOrNull(4_000) { c.opened.await() }
        if (r != null && r != "") { ws.close(); if (active === c) active = null; return@withContext null }
        c
    }

    /** Pair with the PC at [address] using the [pin] it shows. Same Wi-Fi only. */
    suspend fun pair(address: String, pin: String): CmdResult {
        val (addr, port) = parseAddress(address) ?: return CmdResult(false, "Enter the PC's address.")
        val digits = pin.filter { it.isDigit() }
        if (digits.length != 6) return CmdResult(false, "The PIN has 6 digits.")
        val s = LinkSession("I", store, pin = digits)
        val ws = withContext(Dispatchers.IO) {
            try { dial("ws://$addr:$port/link", 4_000) } catch (e: Exception) { null }
        } ?: return CmdResult(false, "I can't reach the PC at $addr. Check that both are on the same Wi-Fi and that Windows allowed JARVIS on private networks.")
        val c = Conn(ws, s, "lan")
        active?.close("pairing a new device")
        active = c
        startReader(c, initial = s.start("pair"))
        val r = withTimeoutOrNull(20_000) { c.opened.await() } ?: "timeout"
        if (r == "") {
            c.peer?.let { store.updatePeer(it.id, lastAddress = "$addr:$port") }
            kickNow()
            return CmdResult(true, "Paired with ${c.peer?.name ?: "your PC"}.")
        }
        ws.close()
        if (active === c) active = null
        publish()
        return CmdResult(false, when (r) {
            "bad_pin" -> "That PIN wasn't right. Check the PIN on the PC and try again."
            "not_pairing" -> "Press “Pair a phone” on the PC first (Jarvis › Phone)."
            "timeout" -> "The PC didn't answer in time."
            else -> "Pairing failed ($r)."
        })
    }

    /**
     * Step-by-step check of the way to the PC, in plain words, for the "Test connection" button: broadcast discovery, then a TCP connect to every known
     * address (a timeout almost always means Windows Firewall, "refused" means JARVIS isn't running there), then the relay.
     */
    suspend fun diagnose(): List<Pair<Boolean, String>> = withContext(Dispatchers.IO) {
        val out = ArrayList<Pair<Boolean, String>>()
        val pc = store.peers().firstOrNull() ?: return@withContext listOf(false to "No PC is paired yet.")
        val cfg = config()
        if (connected()) out += true to "Connected to ${pcName()} (${active?.route ?: ""})."
        val hit = discover(1500).firstOrNull { it.id == pc.id }
        out += if (hit != null) true to "${pc.name} answered the network broadcast from ${hit.address}."
        else false to "${pc.name} didn't answer the broadcast. Some routers block broadcasts - that's fine if an address below works."
        val addrs = LinkedHashSet<Pair<String, Int>>()
        hit?.let { addrs += it.address to it.port }
        parseAddress(pc.lastAddress)?.let { addrs += it }
        parseAddress(cfg.manualAddress)?.let { addrs += it }
        cfg.anywhere.mapNotNull { parseAddress(it) }.forEach { addrs += it }
        if (addrs.isEmpty()) out += false to "No address for ${pc.name} is known. Enter it under “PC address” (on the PC: Jarvis › Phone shows it)."
        for ((a, port) in addrs) {
            out += try {
                java.net.Socket().use { it.connect(java.net.InetSocketAddress(a, port), 3000) }
                true to "$a:$port accepts connections."
            } catch (e: java.net.SocketTimeoutException) {
                false to "$a:$port doesn't answer. Windows Firewall is probably blocking JARVIS: on the PC open Jarvis › Phone › “Allow through firewall”."
            } catch (e: java.net.ConnectException) {
                false to "$a:$port refused the connection: JARVIS isn't running on the PC, or its phone link is switched off."
            } catch (e: java.net.NoRouteToHostException) {
                false to "$a is not reachable from this network. Are the phone and the PC on the same Wi-Fi?"
            } catch (e: Exception) {
                false to "$a:$port: ${e.javaClass.simpleName}."
            }
        }
        if (cfg.relayUrl.isNotBlank()) {
            out += try { dial(cfg.relayUrl.trim(), 6000).close(); true to "The relay at ${cfg.relayUrl} is reachable." }
            catch (e: Exception) { false to "The relay at ${cfg.relayUrl} isn't reachable (${e.message?.take(60) ?: e.javaClass.simpleName})." }
        } else if (!connected()) out += false to "No relay is set, so away from this Wi-Fi the PC can't be reached."
        kickNow()
        out
    }

    fun unpair(peerId: String) {
        if (active?.peer?.id == peerId) { active?.close("unpaired"); active = null }
        store.remove(peerId)
        publish()
    }

    // ============================================================================================ reading a connection
    private fun startReader(c: Conn, initial: List<Map<String, Any?>>, relayInitiator: Boolean = false) {
        val events = java.util.Collections.synchronizedList(ArrayList<LinkEvent>())
        c.session.onEvent = { events += it }
        c.job = scope.launch(Dispatchers.IO) {
            val session = c.session
            try {
                for (m in initial) c.sendRaw(m)
                val ping = launch { keepAlive(c) }
                while (isActive) {
                    val raw = c.ws.readText() ?: break
                    c.lastRx = nowMs()
                    val msg = Json.parseObjectOrNull(raw) ?: continue
                    if (msg.containsKey("r") && !msg.containsKey("t")) {
                        when (Json.str(msg["r"])) {
                            "peer" -> if (Json.str(msg["state"]) == "online" && relayInitiator && session.state == LinkSession.State.NEW) {
                                for (out in session.start("auth")) c.sendRaw(out)
                            } else if (Json.str(msg["state"]) == "offline" && session.state == LinkSession.State.OPEN) break
                            "error" -> { setState("idle", "The relay refused the connection (${Json.str(msg["code"])})."); break }
                        }
                        continue
                    }
                    for (out in session.receive(msg)) c.sendRaw(out)
                    while (events.isNotEmpty()) handleEvent(c, events.removeAt(0))
                    if (session.state == LinkSession.State.CLOSED) break
                }
                ping.cancel()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                log.d("Link", "connection ended (${e.javaClass.simpleName})")
            } finally {
                c.ws.close()
                if (!c.opened.isCompleted) c.opened.complete(session.closedReason.ifEmpty { "closed" })
                if (active === c) { active = null; publish(); kickNow() }
                incoming.entries.removeIf { (_, inc) -> (inc.conn === c).also { if (it) inc.sink.finish(false) } }
                if (c.peer != null) host.onEvent("disconnected", mapOf("peer" to c.peer!!.name))
            }
        }
    }

    private suspend fun keepAlive(c: Conn) {
        while (true) {
            delay(20_000)
            if (nowMs() - c.lastRx > 60_000) { c.ws.close(); return }
            if (c.session.state == LinkSession.State.OPEN) try { c.send(mapOf("t" to "ping", "ts" to nowMs())) } catch (e: Exception) { return } else c.ws.ping()
        }
    }

    private suspend fun handleEvent(c: Conn, ev: LinkEvent) {
        when (ev) {
            is LinkEvent.Paired -> host.onEvent("paired", mapOf("peer" to ev.peer.name))
            is LinkEvent.Open -> {
                c.peer = ev.peer
                val old = active
                if (old != null && old !== c) old.close("replaced")
                active = c
                c.opened.complete("")
                setState("connected", "")
                log.i("Link", "connected to ${ev.peer.name} (${c.route})")
                host.onEvent("connected", mapOf("peer" to ev.peer.name, "route" to c.route))
                scope.launch(Dispatchers.IO) {
                    try {
                        c.send(mapOf("t" to "presence") + host.presence())
                        sendManifest(c)
                    } catch (e: Exception) { }
                }
            }
            is LinkEvent.Message -> {
                // requests that take time run on their own; everything else (file chunks, sync, results) in arrival order
                val slow = Json.str(ev.msg["t"]) in setOf("cmd", "tool", "contact_query")
                val work: suspend () -> Unit = {
                    try { dispatch(c, ev.msg) } catch (e: CancellationException) { throw e } catch (e: Exception) { log.w("Link", "handling ${Json.str(ev.msg["t"])} failed", e) }
                }
                if (slow) scope.launch(Dispatchers.IO) { work() } else work()
            }
            is LinkEvent.Error -> {
                if (!c.opened.isCompleted) c.opened.complete(ev.code)
                if (ev.code !in setOf("bye")) setState(state, when (ev.code) {
                    "not_paired", "auth_failed" -> "The PC doesn't recognise this phone any more. Pair again."
                    "bad_pin" -> "Wrong PIN."
                    else -> ev.text.ifEmpty { ev.code }
                })
            }
        }
    }

    // ============================================================================================ incoming messages
    private suspend fun dispatch(c: Conn, m: Map<String, Any?>) {
        val t = Json.str(m["t"]) ?: return
        val peer = c.peer ?: return
        when (t) {
            "ping" -> c.send(mapOf("t" to "pong", "ts" to m["ts"]))
            "pong" -> {}
            "presence" -> {
                c.presence = m - "t"; publish()
                Json.list(m["addrs"])?.mapNotNull { Json.str(it) }?.filter { it.length in 7..60 }?.take(4)?.let { if (it != config().anywhere) onPcAddresses(it) }
            }
            in RESULT_KEYS -> pending.remove("${RESULT_KEYS[t]}:${Json.str(m["id"]) ?: Json.str(m["fid"])}")?.complete(m)
            "cmd" -> {
                val text = Json.str(m["text"])?.trim().orEmpty().take(2000)
                val res = when {
                    !peer.allowControl -> CmdResult(false, "Control from ${peer.name} is switched off on this phone.", "blocked")
                    text.isEmpty() -> CmdResult(false, "The request was empty.", "error")
                    else -> try { host.runCommand(text, peer, Json.bool(m["speak"]) == true) } catch (e: CancellationException) { throw e } catch (e: Exception) { CmdResult(false, "That failed on the phone (${e.javaClass.simpleName}).", "error") }
                }
                c.send(mapOf("t" to "cmd_result", "id" to m["id"], "ok" to res.ok, "text" to res.text, "kind" to res.kind))
            }
            "tool" -> {
                val res = if (!peer.allowControl) CmdResult(false, "Control from ${peer.name} is switched off on this phone.")
                else try { host.runTool(Json.str(m["tool"]).orEmpty(), Json.obj(m["args"]).orEmpty(), peer) } catch (e: CancellationException) { throw e } catch (e: Exception) { CmdResult(false, "That failed on the phone.") }
                c.send(res.data + mapOf("t" to "tool_result", "id" to m["id"], "ok" to res.ok, "text" to res.text))
            }
            "clip" -> Json.str(m["text"])?.take(100_000)?.takeIf { it.isNotEmpty() }?.let { host.setClipboard(it, peer); host.onEvent("clip", mapOf("text" to it.take(80))) }
            "contact" -> host.onContact(m - "t", peer)
            "contact_query" -> {
                val list = try { host.findContacts(Json.str(m["q"]).orEmpty()) } catch (e: CancellationException) { throw e } catch (e: Exception) { emptyList() }
                c.send(mapOf("t" to "contact_result", "id" to m["id"], "contacts" to list.take(5)))
            }
            "file_offer" -> onFileOffer(c, m)
            "file_chunk" -> onFileChunk(c, m)
            "file_done" -> onFileDone(c, m)
            "brain_manifest" -> onManifest(c, m)
            "brain_notes" -> onBrainNotes(m)
            "ear_start", "ear_stop", "ear_ping", "ear_state", "ear_audio", "loc" -> host.onMessage(t, m)
            "bandoor_state" -> {                                   // Barndoor protocol on the PC: an answer to our request, or a change pushed by the PC
                bandoorState.value = BandoorState(Json.bool(m["locked"]) == true, Json.num(m["since"])?.toLong() ?: 0L, Json.str(m["by"]).orEmpty(), Json.bool(m["has_pin"]) == true)
                Json.str(m["id"])?.let { pending.remove("bandoor:$it")?.complete(m) }
                host.onMessage(t, m)
            }
            "cfg" -> host.onMessage(t, m)                          // the PC's server settings (relay / crash reports), over the encrypted link
            "bye" -> c.ws.close()
        }
    }

    // ============================================================================================ outgoing requests
    private suspend fun request(obj: Map<String, Any?>, key: String, timeoutMs: Long): Map<String, Any?>? {
        val c = active?.takeIf { it.session.state == LinkSession.State.OPEN } ?: return null
        val d = CompletableDeferred<Map<String, Any?>>()
        pending[key] = d
        return try {
            withContext(Dispatchers.IO) { c.send(obj) }
            withTimeoutOrNull(timeoutMs) { d.await() }
        } catch (e: CancellationException) { throw e } catch (e: Exception) { null } finally { pending.remove(key) }
    }

    override fun paired(): Boolean = store.peers().isNotEmpty()
    override fun connected(): Boolean = active?.session?.state == LinkSession.State.OPEN
    override fun pcName(): String = active?.peer?.name ?: store.peers().firstOrNull()?.name ?: "your PC"

    /** Hand a request to the PC and wait for its honest answer. */
    override suspend fun runOnPc(text: String, origin: String, timeoutMs: Long): CmdResult {
        if (!connected()) return CmdResult(false, "Your PC isn't connected right now. Open JARVIS on the PC, or check Settings › PC link.", "error", offline = true)
        val id = UUID.randomUUID().toString().replace("-", "")
        val r = request(mapOf("t" to "cmd", "id" to id, "text" to text, "origin" to origin, "speak" to false), "cmd:$id", timeoutMs)
            ?: return CmdResult(false, "Your PC didn't answer in time.", "error")
        return CmdResult(Json.bool(r["ok"]) == true, Json.str(r["text"]).orEmpty(), Json.str(r["kind"]) ?: "action")
    }

    suspend fun toolOnPc(tool: String, args: Map<String, Any?> = emptyMap(), timeoutMs: Long = 20_000): CmdResult {
        if (!connected()) return CmdResult(false, "Your PC isn't connected right now.", offline = true)
        val id = UUID.randomUUID().toString().replace("-", "")
        val r = request(mapOf("t" to "tool", "id" to id, "tool" to tool, "args" to args), "tool:$id", timeoutMs) ?: return CmdResult(false, "Your PC didn't answer in time.")
        return CmdResult(Json.bool(r["ok"]) == true, Json.str(r["text"]).orEmpty(), data = r - setOf("t", "id", "ok", "text"))
    }

    /** Barndoor protocol: "lock" seals the PC behind its full-screen lock, "unlock" opens it, "status" asks. */
    override suspend fun bandoor(action: String, timeoutMs: Long): CmdResult {
        if (!connected()) return CmdResult(false, "Your PC isn't connected right now, so I can't reach the Barndoor protocol.", "error", offline = true)
        val id = UUID.randomUUID().toString().replace("-", "")
        val r = request(mapOf("t" to "bandoor", "id" to id, "action" to action), "bandoor:$id", timeoutMs) ?: return CmdResult(false, "Your PC didn't answer in time.", "error")
        return CmdResult(Json.bool(r["ok"]) == true, Json.str(r["text"]).orEmpty(), if (Json.bool(r["ok"]) == true) "action" else "error")
    }

    // ---- ordered stream for Walls with Ear audio (one sender, so frames arrive in order)
    private val outbound = kotlinx.coroutines.channels.Channel<Map<String, Any?>>(64, kotlinx.coroutines.channels.BufferOverflow.DROP_OLDEST)
    private val outboundJob = scope.launch(Dispatchers.IO) {
        for (m in outbound) { val c = active?.takeIf { it.session.state == LinkSession.State.OPEN } ?: continue; try { c.send(m) } catch (e: Exception) { } }
    }

    /** Sends one message on the secure link, in order with the other [post]ed ones. False when no PC is connected. */
    fun post(obj: Map<String, Any?>): Boolean {
        if (!connected()) return false
        return outbound.trySend(obj).isSuccess
    }

    fun sendClipboard(text: String): Boolean = send(mapOf("t" to "clip", "text" to text.take(100_000)))
    fun sendContact(contact: Map<String, Any?>): Boolean = send(mapOf("t" to "contact") + contact)
    fun sendNotification(app: String, title: String, text: String): Boolean = send(mapOf("t" to "notif", "app" to app, "title" to title, "text" to text, "ts" to nowMs()))
    fun pushPresence(): Boolean = send(mapOf("t" to "presence") + host.presence())

    private fun send(obj: Map<String, Any?>): Boolean {
        val c = active?.takeIf { it.session.state == LinkSession.State.OPEN } ?: return false
        scope.launch(Dispatchers.IO) { try { c.send(obj) } catch (e: Exception) { } }
        return true
    }

    // ============================================================================================ files
    /** Sends a file to the PC (Downloads\JARVIS there). [open] is called twice: once to hash, once to send. */
    suspend fun sendFile(name: String, size: Long, mime: String, open: () -> InputStream, onProgress: (Long, Long) -> Unit = { _, _ -> }): CmdResult = withContext(Dispatchers.IO) {
        val c = active?.takeIf { it.session.state == LinkSession.State.OPEN } ?: return@withContext CmdResult(false, "Your PC isn't connected right now.", offline = true)
        if (size > MAX_FILE) return@withContext CmdResult(false, "That file is bigger than 512 MB.")
        val md = MessageDigest.getInstance("SHA-256")
        open().use { ins -> val b = ByteArray(1 shl 16); while (true) { val n = ins.read(b); if (n < 0) break; md.update(b, 0, n) } }
        val fid = UUID.randomUUID().toString().replace("-", "")
        track(Transfer(fid, name, size, 0, true, text = "Waiting for ${pcName()}…"), force = true)
        val ans = request(mapOf("t" to "file_offer", "fid" to fid, "name" to name.take(120), "size" to size, "mime" to mime, "sha256" to LinkCrypto.hex(md.digest())), "accept:$fid", 90_000)
            ?: return@withContext CmdResult(false, "The PC didn't answer.").also { track(Transfer(fid, name, size, 0, true, "failed", it.text), true) }
        if (Json.str(ans["t"]) != "file_accept") return@withContext CmdResult(false, "The PC declined the file" + (Json.str(ans["why"])?.let { ": $it" } ?: "") + ".")
            .also { track(Transfer(fid, name, size, 0, true, "failed", it.text), true) }
        val saved = CompletableDeferred<Map<String, Any?>>()
        pending["saved:$fid"] = saved
        var sent = 0L
        var seq = 0
        open().use { ins ->
            val buf = ByteArray(CHUNK)
            while (true) {
                var n = 0
                while (n < CHUNK) { val r = ins.read(buf, n, CHUNK - n); if (r < 0) break; n += r }
                if (n == 0) break
                c.send(mapOf("t" to "file_chunk", "fid" to fid, "seq" to seq, "data" to LinkCrypto.b64(buf.copyOf(n))))
                seq++; sent += n
                onProgress(sent, size)
                track(Transfer(fid, name, size, sent, true, text = if (c.route == "lan") "Same Wi-Fi · direct" else "Through the server · encrypted"))
                if (c.route == "relay") delay(20)
                if (n < CHUNK) break
            }
        }
        c.send(mapOf("t" to "file_done", "fid" to fid))
        val res = withTimeoutOrNull(120_000) { saved.await() }
        pending.remove("saved:$fid")
        (if (res != null && Json.bool(res["ok"]) == true) CmdResult(true, "Sent $name to ${pcName()}.") else CmdResult(false, "The PC couldn't save $name."))
            .also { track(Transfer(fid, name, size, if (it.ok) size else sent, true, if (it.ok) "done" else "failed", it.text), true) }
    }

    private fun onFileOffer(c: Conn, m: Map<String, Any?>) {
        val fid = Json.str(m["fid"]).orEmpty().take(40)
        val size = (m["size"] as? Number)?.toLong() ?: -1L
        val name = (Json.str(m["name"]) ?: "file").substringAfterLast('/').substringAfterLast('\\').take(120).ifEmpty { "file" }
        val sink = if (fid.isEmpty() || size < 0 || size > MAX_FILE || !config().autoAcceptFiles) null else host.openIncomingFile(name, size, Json.str(m["mime"]).orEmpty())
        if (sink == null) {
            c.send(mapOf("t" to "file_reject", "fid" to fid, "why" to if (size > MAX_FILE) "too big" else "receiving files is off on the phone"))
            return
        }
        incoming[fid] = Incoming(name, size, Json.str(m["sha256"]).orEmpty().lowercase(), sink, c)
        track(Transfer(fid, name, size, 0, false, text = "From ${pcName()}"), force = true)
        host.onEvent("file", mapOf("state" to "receiving", "name" to name, "size" to size))
        c.send(mapOf("t" to "file_accept", "fid" to fid))
    }

    private fun onFileChunk(c: Conn, m: Map<String, Any?>) {
        val fid = Json.str(m["fid"]).orEmpty()
        val inc = incoming[fid] ?: return
        if (inc.conn !== c) return
        if ((m["seq"] as? Number)?.toInt() != inc.seq) {
            incoming.remove(fid); inc.sink.finish(false)
            c.send(mapOf("t" to "file_saved", "fid" to fid, "ok" to false, "where" to "chunks out of order"))
            return
        }
        val data = LinkCrypto.unb64(Json.str(m["data"]).orEmpty())
        inc.got += data.size
        if (inc.got > inc.size) { incoming.remove(fid); inc.sink.finish(false); return }
        inc.sink.out.write(data)
        inc.digest.update(data)
        inc.seq++
        track(Transfer(fid, inc.name, inc.size, inc.got, false, text = "From ${pcName()}"))
    }

    private fun onFileDone(c: Conn, m: Map<String, Any?>) {
        val fid = Json.str(m["fid"]).orEmpty()
        val inc = incoming.remove(fid) ?: return
        val ok = inc.got == inc.size && (inc.sha.isEmpty() || LinkCrypto.hex(inc.digest.digest()) == inc.sha)
        val where = try { inc.sink.finish(ok) } catch (e: Exception) { "" }
        val saved = ok && where.isNotEmpty()
        track(Transfer(fid, inc.name, inc.size, inc.got, false, if (saved) "done" else "failed", if (saved) "Saved in $where" else "Couldn't save it"), true)
        host.onEvent("file", mapOf("state" to if (saved) "saved" else "failed", "name" to inc.name, "where" to where))
        c.send(mapOf("t" to "file_saved", "fid" to fid, "ok" to saved, "where" to if (saved) where else "checksum mismatch"))
    }

    // ============================================================================================ brain sync (docs/BRAIN.md §5)
    private fun sendManifest(c: Conn) {
        val v = host.vault() ?: return
        c.send(mapOf("t" to "brain_manifest", "notes" to v.manifest()))
    }

    private fun onManifest(c: Conn, m: Map<String, Any?>) {
        val v = host.vault() ?: return
        val theirs = Json.obj(m["notes"]) ?: return
        val batch = ArrayList<Map<String, Any?>>()
        var size = 0
        for (id in v.wantedBy(theirs)) {
            val item = v.export(id)
            val n = (Json.str(item["content"])?.length ?: 0) + 200
            if (batch.isNotEmpty() && size + n > 600_000) { c.send(mapOf("t" to "brain_notes", "notes" to ArrayList(batch))); batch.clear(); size = 0 }
            batch += item; size += n
        }
        if (batch.isNotEmpty()) c.send(mapOf("t" to "brain_notes", "notes" to batch))
    }

    private fun onBrainNotes(m: Map<String, Any?>) {
        val v = host.vault() ?: return
        var changed = 0
        for (item in Json.list(m["notes"]).orEmpty().take(500)) {
            val r = Json.obj(item)?.let { v.applyRemote(it) } ?: continue
            if (r == "stored" || r == "deleted" || r == "merged") changed++
        }
        if (changed > 0) host.onEvent("brain", mapOf("changed" to changed))
    }

    /** A note changed here: offer it to the PC (debounced 2 s). */
    fun brainChanged() {
        brainJob?.cancel()
        brainJob = scope.launch(Dispatchers.IO) {
            delay(2_000)
            active?.takeIf { it.session.state == LinkSession.State.OPEN }?.let { try { sendManifest(it) } catch (e: Exception) { } }
        }
    }
}
