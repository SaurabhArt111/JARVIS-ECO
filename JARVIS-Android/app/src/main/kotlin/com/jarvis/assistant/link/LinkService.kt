package com.jarvis.assistant.link

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.widget.Toast
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.platform.Intents
import com.jarvis.assistant.platform.NotificationHelper
import com.jarvis.assistant.ui.MainActivity
import com.jarvis.core.link.LanDiscovery
import com.jarvis.core.link.LinkIdentity
import com.jarvis.core.link.LinkStatus
import com.jarvis.core.ports.NotificationInfo
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/**
 * Keeps JARVIS Link running while a PC is paired: a foreground service of type "connectedDevice" (the type Android has for exactly this - staying
 * connected to the user's other device), with a quiet notification that says where the PC is and has "Send clipboard" and "Disconnect" buttons.
 * It reacts to network changes at once (Wi-Fi joined -> try the PC directly). Stops itself when nothing is paired or the link is switched off.
 */
class LinkService : Service() {
    private lateinit var c: AppContainer
    private var scope: CoroutineScope? = null
    private var statusJob: Job? = null
    private var netCallback: ConnectivityManager.NetworkCallback? = null
    private var foreground = false

    companion object {
        const val ACTION_START = "com.jarvis.assistant.link.START"
        const val ACTION_STOP = "com.jarvis.assistant.link.STOP"
        const val ACTION_REFRESH = "com.jarvis.assistant.link.REFRESH"
        const val ACTION_STOP_RING = "com.jarvis.assistant.link.STOP_RING"
        const val CH_LINK = "jarvis_link"
        const val ID_LINK = 4010
        @Volatile var running = false
            private set

        /** Starts the service when the link is on and a PC is paired (call from the visible app or the boot receiver). */
        fun startIfPaired(ctx: Context) {
            val c = JarvisApp.container
            if (!c.settings.flag(Keys.LINK_ENABLED, true) || c.linkStore.peers().isEmpty()) return
            try {
                val i = Intent(ctx, LinkService::class.java).setAction(ACTION_START)
                if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
            } catch (e: Exception) {
                c.appLog.w("Link", "could not start the link service (${e.javaClass.simpleName})")
            }
        }

        fun stop(ctx: Context) { try { ctx.startService(Intent(ctx, LinkService::class.java).setAction(ACTION_STOP)) } catch (e: Exception) { } }
        fun refresh(ctx: Context) { if (running) try { ctx.startService(Intent(ctx, LinkService::class.java).setAction(ACTION_REFRESH)) } catch (e: Exception) { } }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        PhoneBeacon.acquire(this)          // v1.4.2: the PC can find this phone ("Find my phone") while it is linked
        super.onCreate()
        c = JarvisApp.container
        BleNearby.start(this, c)                                   // v1.4.6: opt-in Bluetooth "Nearby" for the PC
        try { registerReceiver(screenRx, android.content.IntentFilter().apply { addAction(Intent.ACTION_SCREEN_ON); addAction(Intent.ACTION_SCREEN_OFF) }) } catch (_: Exception) { }
        getSystemService(NotificationManager::class.java)?.createNotificationChannel(
            NotificationChannel(CH_LINK, getString(R.string.link_channel), NotificationManager.IMPORTANCE_MIN).apply {
                description = getString(R.string.link_channel_desc); setShowBadge(false); lockscreenVisibility = Notification.VISIBILITY_SECRET
            },
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!enterForeground(c.link.status.value)) { stopSelf(); return START_NOT_STICKY }
        when (intent?.action) {
            ACTION_STOP -> { shutDown(); return START_NOT_STICKY }
            ACTION_STOP_RING -> { PhoneRinger.stop(this); return START_STICKY }
            ACTION_REFRESH -> { c.link.kickNow(); return START_STICKY }
        }
        if (!c.settings.flag(Keys.LINK_ENABLED, true) || c.linkStore.peers().isEmpty()) { shutDown(); return START_NOT_STICKY }
        if (scope == null) {
            val s = CoroutineScope(SupervisorJob() + Dispatchers.Main)
            scope = s
            c.link.start()
            statusJob = s.launch { c.link.status.collect { st -> update(st) } }
            s.launch { c.link.transfers.collect { all -> Transfers.notify(this@LinkService, all) } }
            watchNetwork()
        }
        running = true
        c.link.kickNow()
        return START_STICKY
    }

    private fun watchNetwork() {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) { c.link.kickNow() }
            override fun onLost(network: Network) { c.link.kickNow() }
        }
        try { cm.registerDefaultNetworkCallback(cb); netCallback = cb } catch (e: Exception) { }
    }

    private fun notification(st: LinkStatus): Notification {
        val open = PendingIntent.getActivity(this, 4011, Intent(this, MainActivity::class.java).putExtra(Intents.EXTRA_OPEN_PAGE, "link")
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val clip = PendingIntent.getActivity(this, 4012, Intent(this, ShareToPcActivity::class.java).setAction(ShareToPcActivity.ACTION_SEND_CLIPBOARD)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val stop = PendingIntent.getService(this, 4013, Intent(this, LinkService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val pc = st.pc
        val title = when {
            pc != null -> getString(R.string.link_notif_connected, pc.peer.name)
            st.state == "waiting_relay" -> getString(R.string.link_notif_waiting)
            st.state == "searching" || st.state == "connecting" -> getString(R.string.link_notif_searching)
            else -> getString(R.string.link_notif_offline)
        }
        val text = when {
            pc != null -> getString(if (pc.route == "lan") R.string.link_route_lan else R.string.link_route_relay)
            st.lastError.isNotEmpty() -> st.lastError
            else -> getString(R.string.link_notif_hint)
        }
        val b = Notification.Builder(this, CH_LINK).setSmallIcon(R.drawable.ic_notification).setOngoing(true).setShowWhen(false)
            .setContentTitle(title).setContentText(text).setContentIntent(open).setVisibility(Notification.VISIBILITY_SECRET)
        if (pc != null) b.addAction(Notification.Action.Builder(null, getString(R.string.link_send_clipboard), clip).build())
        b.addAction(Notification.Action.Builder(null, getString(R.string.link_disconnect), stop).build())
        return b.build()
    }

    private fun enterForeground(st: LinkStatus): Boolean {
        if (foreground) return true
        return try {
            if (Build.VERSION.SDK_INT >= 29) startForeground(ID_LINK, notification(st), android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
            else startForeground(ID_LINK, notification(st))
            foreground = true
            true
        } catch (e: Exception) {
            c.appLog.w("Link", "startForeground refused (${e.javaClass.simpleName})")
            false
        }
    }

    private fun update(st: LinkStatus) {
        try { getSystemService(NotificationManager::class.java)?.notify(ID_LINK, notification(st)) } catch (e: Exception) { }
        hearBeacons(!st.connected)
    }

    /** v1.4.4: while the PC isn't connected, keep receiving its Wi-Fi broadcasts (many phones drop them without a multicast lock), so the
     *  link comes back by itself the moment the PC is on the same network. Released again once connected, to save battery. */
    private var beaconLock: WifiManager.MulticastLock? = null
    private fun hearBeacons(want: Boolean) {
        // v1.4.6: only while the screen is on - all night with the PC off would cost battery. Screen on again (or the next retry) catches up.
        val interactive = try { getSystemService(android.os.PowerManager::class.java)?.isInteractive != false } catch (_: Exception) { true }
        val on = want && interactive
        try {
            if (on && beaconLock?.isHeld != true) {
                beaconLock = (applicationContext.getSystemService(Context.WIFI_SERVICE) as? WifiManager)?.createMulticastLock("jarvis-pc-beacon")
                    ?.apply { setReferenceCounted(false); acquire() }
            } else if (!on) { beaconLock?.release(); beaconLock = null }
        } catch (_: Exception) { }
    }

    private fun shutDown() {
        hearBeacons(false)
        running = false
        c.link.stop()
        statusJob?.cancel()
        scope?.cancel()
        scope = null
        netCallback?.let { cb -> try { getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(cb) } catch (e: Exception) { } }
        netCallback = null
        if (Build.VERSION.SDK_INT >= 24) stopForeground(STOP_FOREGROUND_REMOVE) else @Suppress("DEPRECATION") stopForeground(true)
        foreground = false
        stopSelf()
    }

    /** v1.4.6: screen on → listen for the PC again and retry at once (you're about to use it); screen off → stop listening (battery). */
    private val screenRx = object : android.content.BroadcastReceiver() {
        override fun onReceive(ctx: Context?, i: Intent?) {
            val connected = c.link.status.value.connected
            hearBeacons(!connected)
            if (i?.action == Intent.ACTION_SCREEN_ON && !connected) c.link.kickNow()
        }
    }

    override fun onDestroy() {
        try { unregisterReceiver(screenRx) } catch (_: Exception) { }
        BleNearby.stop(this)
        PhoneBeacon.release()
        if (running) shutDown()
        super.onDestroy()
    }
}

/** LAN discovery holding a Wi-Fi multicast lock only while it listens (without it many phones drop broadcast packets). */
class AndroidLanDiscovery(private val ctx: Context, identity: () -> LinkIdentity) : LanDiscovery(identity) {
    override fun probe(timeoutMs: Int): Result {
        val wifi = ctx.applicationContext.getSystemService(WifiManager::class.java)
        val lock = try { wifi?.createMulticastLock("jarvis-link")?.apply { setReferenceCounted(false); acquire() } } catch (e: Exception) { null }
        return try { super.probe(timeoutMs) } finally { try { lock?.release() } catch (e: Exception) { } }
    }
}

/** Phone notifications on the PC (only with "Show phone notifications on the PC" on, and never JARVIS's own or ongoing ones). */
object LinkMirror {
    private var last = ""
    fun onPosted(c: AppContainer, n: NotificationInfo) {
        if (!c.settings.flag(Keys.LINK_MIRROR_NOTIFICATIONS, false) || !c.link.connected()) return
        val sig = n.packageName + n.title + n.text
        if (sig == last) return
        last = sig
        c.link.sendNotification(n.appLabel, n.title.take(80), n.text.take(160))
    }
}

/** Small visible confirmations for link events (toasts on the main thread; a notification for received files). */
object LinkUi {
    fun received(ctx: Context, text: String) {
        android.os.Handler(android.os.Looper.getMainLooper()).post { try { Toast.makeText(ctx.applicationContext, text, Toast.LENGTH_SHORT).show() } catch (e: Exception) { } }
    }

    fun fileReceived(ctx: Context, c: AppContainer, name: String, uri: Uri) {
        val view = Intent(Intent.ACTION_VIEW).setData(uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        val pi = PendingIntent.getActivity(ctx, 7320 + (name.hashCode() and 0xff), view, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(ctx, NotificationHelper.CH_RESULTS).setSmallIcon(R.drawable.ic_notification).setAutoCancel(true)
            .setContentTitle(ctx.getString(R.string.link_file_received, name)).setContentText(ctx.getString(R.string.link_file_where))
            .setContentIntent(pi).setVisibility(Notification.VISIBILITY_PRIVATE).build()
        c.notificationHelper.post(7320 + (name.hashCode() and 0xff), n)
    }
}
