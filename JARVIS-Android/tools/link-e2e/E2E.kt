// Live end-to-end check of JARVIS Link: the real Kotlin phone-side code (core/link, core/brain) against the real Python PC-side code
// (JARVIS-Desktop/Backend/link) over real sockets - first directly, then through the Node relay. Driven by JARVIS-Desktop/tests/test_link_e2e.py.
// Not part of the app. Args: <pcPort> <pin> <relayUrl> <workDir>
import com.jarvis.core.brain.Vault
import com.jarvis.core.link.CmdResult
import com.jarvis.core.link.FileSink
import com.jarvis.core.link.InMemoryLinkStore
import com.jarvis.core.link.LinkClient
import com.jarvis.core.link.LinkConfig
import com.jarvis.core.link.LinkCrypto
import com.jarvis.core.link.LinkHost
import com.jarvis.core.link.LinkIdentity
import com.jarvis.core.link.LinkPeer
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import java.io.File
import java.io.OutputStream
import kotlin.system.exitProcess

fun out(s: String) { println(s); System.out.flush() }

fun main(args: Array<String>) { runBlocking { run(args) } }

suspend fun run(args: Array<String>) {
    val port = args[0].toInt()
    val pin = args[1]
    val relay = args[2]
    val work = File(args[3]).apply { mkdirs() }
    val store = InMemoryLinkStore(LinkIdentity(LinkCrypto.newDeviceId(), "Kotlin Phone", "android"))
    val vault = Vault(File(work, "vault"), "android")
    vault.create("Groceries", "topic", listOf("Milk"))
    val host = object : LinkHost {
        override suspend fun runCommand(text: String, peer: LinkPeer, speak: Boolean): CmdResult { out("GOTCMD $text"); return CmdResult(true, "Phone did: $text") }
        override suspend fun runTool(tool: String, args: Map<String, Any?>, peer: LinkPeer) = CmdResult(true, "tool $tool")
        override fun setClipboard(text: String, peer: LinkPeer) = out("CLIP $text")
        override fun onContact(contact: Map<String, Any?>, peer: LinkPeer) = out("CONTACT ${contact["name"]}")
        override suspend fun findContacts(query: String) = listOf(mapOf("name" to "Rahul Sharma", "phones" to listOf("+91 98765 43210"), "emails" to emptyList<String>()))
        override fun openIncomingFile(name: String, size: Long, mime: String): FileSink {
            val f = File(work, "in-$name")
            val os = f.outputStream()
            return object : FileSink {
                override val out: OutputStream = os
                override fun finish(ok: Boolean): String { os.close(); if (!ok) f.delete(); out("FILEIN $name ${if (ok) f.length() else -1}"); return if (ok) "Downloads/JARVIS" else "" }
            }
        }
        override fun presence() = mapOf<String, Any?>("battery" to 55, "net" to "wifi")
        override fun vault() = vault
        override fun onMessage(type: String, m: Map<String, Any?>) { if (type == "cfg") out("CFG ${m["server"]}") }
    }
    var cfg = LinkConfig(direct = true, manualAddress = "127.0.0.1:$port")
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    val client = LinkClient(store, host, { cfg }, scope)

    val p = client.pair("127.0.0.1:$port", pin)
    out("PAIR ${p.ok} ${p.text}")
    if (!p.ok) exitProcess(2)
    client.start()
    out("CMD " + client.runOnPc("snap chrome left").text)
    out("TOOL " + client.toolOnPc("system", mapOf("action" to "volume_set", "value" to "30")).text)
    out("CLIPSENT " + client.sendClipboard("from kotlin"))
    out("CONTACTSENT " + client.sendContact(mapOf("name" to "Priya", "phones" to listOf("+91 1"), "emails" to emptyList<String>())))
    val blob = File(work, "blob.bin").apply { writeBytes(ByteArray(450_000) { (it * 31 % 251).toByte() }) }
    out("FILE " + client.sendFile("blob.bin", blob.length(), "application/octet-stream", { blob.inputStream() }).ok)
    repeat(100) { if (vault.find("Rahul") == null) delay(50) }
    out("BRAIN " + (vault.find("Rahul")?.facts ?: emptyList<String>()))
    val bl = client.bandoor("lock")
    out("BANDLOCK ${bl.ok} locked=${client.bandoorState.value.locked}")
    val bu = client.bandoor("unlock")
    out("BANDUNLOCK ${bu.ok} locked=${client.bandoorState.value.locked}")
    out("READY")
    repeat(200) { delay(50) }                        // the PC sends a command, the clipboard and a file now

    // ---- relay phase: the "phone" leaves the Wi-Fi
    client.stop()
    cfg = LinkConfig(direct = false, relayUrl = relay)
    client.start()
    repeat(300) { if (!client.connected()) delay(50) }
    out("RELAY connected=${client.connected()} route=${client.status.value.pc?.route}")
    out("RELAYCMD " + client.runOnPc("lock my pc").text)
    out("RELAYREADY")
    repeat(100) { delay(50) }
    client.stop()
    out("DONE")
    exitProcess(0)
}
