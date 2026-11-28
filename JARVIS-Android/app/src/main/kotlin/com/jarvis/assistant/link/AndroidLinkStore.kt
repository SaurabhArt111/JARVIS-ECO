package com.jarvis.assistant.link

import android.os.Build
import com.jarvis.core.json.Json
import com.jarvis.core.link.LinkCrypto
import com.jarvis.core.link.LinkIdentity
import com.jarvis.core.link.LinkPeer
import com.jarvis.core.link.LinkStore
import com.jarvis.core.settings.Keys
import com.jarvis.core.settings.Settings

/**
 * This phone's JARVIS Link identity and its paired PCs. Peer names/addresses live in the ordinary settings; each 32-byte link key lives in the
 * Keystore-encrypted secret store (setting names ending in "Secret" are secrets, see [Settings.isSecret]), so they are never in backups or exports.
 */
class AndroidLinkStore(private val settings: Settings) : LinkStore {
    private val lock = Any()

    override val identity: LinkIdentity
        get() = synchronized(lock) {
            var id = settings.get(Keys.LINK_DEVICE_ID)
            if (id.length != 32) { id = LinkCrypto.newDeviceId(); settings.set(Keys.LINK_DEVICE_ID, id) }
            val name = settings.get(Keys.LINK_DEVICE_NAME).ifBlank { (Build.MODEL ?: "Android phone").take(40) }
            LinkIdentity(id, name, "android")
        }

    private fun keyName(peerId: String) = "LinkKey${peerId}Secret"

    private fun load(): MutableList<LinkPeer> = Json.list(Json.parse(settings.get(Keys.LINK_PEERS).ifBlank { "[]" })).orEmpty().mapNotNull { raw ->
        val m = Json.obj(raw) ?: return@mapNotNull null
        val id = Json.str(m["id"]) ?: return@mapNotNull null
        LinkPeer(id, Json.str(m["name"]) ?: "PC", Json.str(m["kind"]) ?: "desktop", (m["pairedAt"] as? Number)?.toLong() ?: 0L,
            Json.str(m["lastAddress"]).orEmpty(), Json.bool(m["allowControl"]) != false)
    }.toMutableList()

    private fun save(list: List<LinkPeer>) {
        settings.set(Keys.LINK_PEERS, Json.stringify(list.map {
            mapOf("id" to it.id, "name" to it.name, "kind" to it.kind, "pairedAt" to it.pairedAt, "lastAddress" to it.lastAddress, "allowControl" to it.allowControl)
        }))
    }

    override fun keyFor(peerId: String): ByteArray? = synchronized(lock) {
        val hex = settings.get(keyName(peerId))
        if (hex.length != 64) return null
        return try { LinkCrypto.hex(hex) } catch (e: Exception) { null }
    }

    override fun savePairing(peer: LinkPeer, key: ByteArray) = synchronized(lock) {
        val list = load()
        val old = list.firstOrNull { it.id == peer.id }
        list.removeAll { it.id == peer.id }
        list += peer.copy(pairedAt = System.currentTimeMillis(), lastAddress = old?.lastAddress ?: peer.lastAddress, allowControl = old?.allowControl ?: true)
        settings.set(keyName(peer.id), LinkCrypto.hex(key))
        save(list)
    }

    override fun peers(): List<LinkPeer> = synchronized(lock) { load() }

    override fun updatePeer(peerId: String, lastAddress: String?, allowControl: Boolean?) = synchronized(lock) {
        val list = load()
        val i = list.indexOfFirst { it.id == peerId }
        if (i < 0) return
        list[i] = list[i].copy(lastAddress = lastAddress ?: list[i].lastAddress, allowControl = allowControl ?: list[i].allowControl)
        save(list)
    }

    override fun remove(peerId: String): Boolean = synchronized(lock) {
        val list = load()
        val removed = list.removeAll { it.id == peerId }
        save(list)
        settings.set(keyName(peerId), null)
        removed
    }
}
