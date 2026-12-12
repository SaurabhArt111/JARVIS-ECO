package com.jarvis.assistant.link

import android.app.Notification
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.platform.NotificationHelper
import com.jarvis.core.json.Json
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.SharedFlow
import java.net.DatagramPacket
import java.net.DatagramSocket
import java.net.InetSocketAddress

/**
 * v1.4.2 - lets the PC find this phone ("Find my phone" on the PC's Phone page).
 *
 * While JARVIS is open, or linked in the background, the phone listens on UDP 47802. The PC asks "find_phone" and the phone answers with its
 * name (to the PC's discovery port 47801). When the user picks this phone on the PC, the PC sends "pair_invite" with its PIN to THIS phone
 * only. The phone never pairs by itself: it asks "Pair with Asus-PC?" (dialog when open, notification otherwise) and pairs only after Pair is tapped.
 */
object PhoneBeacon {
    const val PORT = 47802
    private const val PC_PORT = 47801
    const val EXTRA_PC = "pair_pc"
    const val EXTRA_ADDR = "pair_addr"
    const val EXTRA_PIN = "pair_pin"

    data class Invite(val pcName: String, val address: String, val pin: String)

    private val _invites = MutableSharedFlow<Invite>(extraBufferCapacity = 4)
    val invites: SharedFlow<Invite> = _invites
    @Volatile var foreground = false

    private var users = 0
    private var thread: Thread? = null
    @Volatile private var sock: DatagramSocket? = null

    @Synchronized fun acquire(ctx: Context) {
        users++
        if (thread?.isAlive == true) return
        val app = ctx.applicationContext
        thread = Thread({ loop(app) }, "jarvis-phone-beacon").apply { isDaemon = true; start() }
    }

    @Synchronized fun release() {
        users = (users - 1).coerceAtLeast(0)
        if (users == 0) { try { sock?.close() } catch (_: Exception) { }; sock = null; thread = null }
    }

    private fun loop(ctx: Context) {
        val s = try { DatagramSocket(null).apply { reuseAddress = true; broadcast = true; bind(InetSocketAddress(PORT)) } } catch (e: Exception) { return }
        sock = s
        val buf = ByteArray(1500)
        val lastInvite = HashMap<String, Long>()
        var lastKick = 0L
        while (!s.isClosed) {
            val pkt = DatagramPacket(buf, buf.size)
            try { s.receive(pkt) } catch (e: Exception) { if (s.isClosed) break else continue }
            val m = Json.parseObjectOrNull(String(pkt.data, 0, pkt.length.coerceAtMost(1400), Charsets.UTF_8)) ?: continue
            if ((Json.int(m["jl"]) ?: 0) != 1) continue
            val from = pkt.address?.hostAddress ?: continue
            val pcId = Json.str(m["id"]).orEmpty().take(64)
            val pcName = Json.str(m["name"]).orEmpty().take(60).ifBlank { "PC" }
            val c = try { JarvisApp.container } catch (_: Exception) { continue }
            when (Json.str(m["t"])) {
                // v1.4.4: the paired PC announces itself every 3 s. Not connected? Connect now - no waiting for the next retry, no opening the app.
                "beacon" -> {
                    if (Json.str(m["kind"]) != "desktop" || c.linkStore.peers().none { it.id.equals(pcId, true) }) continue
                    if (c.link.status.value.connected || System.currentTimeMillis() - lastKick < 5_000) continue
                    lastKick = System.currentTimeMillis()
                    c.appLog.i("Link", "the paired PC is on this Wi-Fi: connecting")
                    c.link.kickNow()
                }
                "find_phone" -> {
                    val me = c.linkStore.identity
                    val reply = Json.stringify(mapOf("jl" to 1, "t" to "phone_here", "id" to me.id, "name" to me.name, "model" to android.os.Build.MODEL,
                        "paired" to c.linkStore.peers().any { it.id.equals(pcId, true) })).toByteArray()
                    try { s.send(DatagramPacket(reply, reply.size, pkt.address, PC_PORT)) } catch (_: Exception) { }
                }
                "pair_invite" -> {
                    val pin = Json.str(m["pin"]).orEmpty().filter { it.isDigit() }
                    val port = (Json.int(m["port"]) ?: 47800).coerceIn(1, 65535)
                    if (pin.length != 6 || c.linkStore.peers().any { it.id.equals(pcId, true) }) continue
                    if (System.currentTimeMillis() - (lastInvite[pcId + pin] ?: 0) < 20_000) continue      // the PC sends it 3x
                    lastInvite[pcId + pin] = System.currentTimeMillis()
                    val inv = Invite(pcName, "$from:$port", pin)
                    c.appLog.i("Link", "pairing request from a PC on this Wi-Fi")
                    if (!foreground || !_invites.tryEmit(inv)) notifyInvite(ctx, inv)
                }
            }
        }
    }

    private fun notifyInvite(ctx: Context, inv: Invite) {
        val c = JarvisApp.container
        val open = Intent().setClassName(ctx.packageName, "com.jarvis.assistant.ui.MainActivity")
            .putExtra(EXTRA_PC, inv.pcName).putExtra(EXTRA_ADDR, inv.address).putExtra(EXTRA_PIN, inv.pin)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val pi = PendingIntent.getActivity(ctx, 7302, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(ctx, NotificationHelper.CH_RESULTS).setSmallIcon(R.drawable.ic_notification).setAutoCancel(true)
            .setContentTitle(ctx.getString(R.string.pairreq_title, inv.pcName)).setContentText(ctx.getString(R.string.pairreq_text))
            .setContentIntent(pi).build()
        c.notificationHelper.post(7302, n)
    }
}
