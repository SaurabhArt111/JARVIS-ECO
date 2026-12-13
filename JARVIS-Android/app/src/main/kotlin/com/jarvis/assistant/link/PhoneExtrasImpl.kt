package com.jarvis.assistant.link

import android.Manifest
import android.annotation.SuppressLint
import android.app.ActivityOptions
import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.graphics.Rect
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.CancellationSignal
import android.os.IBinder
import android.os.Looper
import android.provider.Settings
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.core.json.Json
import com.jarvis.core.link.LocationGroups
import com.jarvis.core.net.HttpClient
import com.jarvis.core.net.HttpRequest
import com.jarvis.core.ports.ActionResult
import com.jarvis.core.ports.GeoFix
import com.jarvis.core.ports.PhoneExtras
import com.jarvis.core.settings.Keys
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.async
import kotlin.coroutines.resume

/** The app side of [PhoneExtras]: GPS, the PC's location, Walls with Ear, split screen / floating windows and live location groups. */
class PhoneExtrasImpl(private val ctx: Context, private val c: AppContainer) : PhoneExtras {
    override val http: HttpClient get() = c.http

    // ============================================================ location
    fun locationPermitted() = ctx.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
        ctx.checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED

    fun locationOn(): Boolean {
        val lm = ctx.getSystemService(LocationManager::class.java) ?: return false
        return if (Build.VERSION.SDK_INT >= 28) lm.isLocationEnabled else lm.isProviderEnabled(LocationManager.GPS_PROVIDER) || lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)
    }

    /** Android does not let an app switch location on by itself: open the switch for the user (or post a notification that does when JARVIS isn't on screen). */
    fun askToTurnLocationOn() {
        val i = Intent(Settings.ACTION_LOCATION_SOURCE_SETTINGS).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (com.jarvis.assistant.platform.AppForeground.activityVisible) { try { ctx.startActivity(i); return } catch (_: Exception) { } }
        try {
            Ear.ensureChannel(ctx)
            val pi = PendingIntent.getActivity(ctx, 4831, i, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
            val n = Ear.builder(ctx).setSmallIcon(R.drawable.ic_notification).setContentTitle(ctx.getString(R.string.loc_off_title))
                .setContentText(ctx.getString(R.string.loc_off_text)).setContentIntent(pi).setAutoCancel(true).build()
            ctx.getSystemService(android.app.NotificationManager::class.java).notify(4832, n)
        } catch (_: Exception) { }
    }

    @SuppressLint("MissingPermission")
    override suspend fun location(fresh: Boolean): Pair<GeoFix?, String> {
        if (!locationPermitted()) return null to "JARVIS doesn't have location permission yet. Open JARVIS › Settings › Permissions › Location."
        if (!locationOn()) { askToTurnLocationOn(); return null to "Location is off on your phone. I opened the switch for you - turn it on and ask again." }
        val lm = ctx.getSystemService(LocationManager::class.java)!!
        val providers = listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER).filter { try { lm.isProviderEnabled(it) } catch (e: Exception) { false } }
        val last = providers.mapNotNull { try { lm.getLastKnownLocation(it) } catch (e: Exception) { null } }.maxByOrNull { it.time }
        val age = if (last != null) System.currentTimeMillis() - last.time else Long.MAX_VALUE
        // v1.3 "location connects smoothly": a precise fix from the last 20 s is as good as a new one, and the whole search now ends within
        // ~12 s (it could take 23 s before, longer than the PC waited, so the PC gave up and the answer was lost).
        if (last != null && (age < 20_000 && last.accuracy <= 60f || !fresh && age < 120_000)) return fix(last) to ""
        val cur = coroutineScope {
            // GPS and the network provider race; the first usable fix wins, GPS gets a little longer to be precise
            val gps = if (LocationManager.GPS_PROVIDER in providers) async { withTimeoutOrNull(10_000) { current(lm, LocationManager.GPS_PROVIDER) } } else null
            val net = if (LocationManager.NETWORK_PROVIDER in providers) async { withTimeoutOrNull(6_000) { current(lm, LocationManager.NETWORK_PROVIDER) } } else null
            val n = net?.await()
            if (n != null && n.accuracy <= 30f) { gps?.cancel(); n } else (gps?.await() ?: n)
        }
        val best = cur ?: last?.takeIf { age < 30 * 60_000L } ?: return null to "The phone couldn't get a position right now (no GPS signal?). Try again near a window."
        return fix(best) to ""
    }

    @SuppressLint("MissingPermission")
    private suspend fun current(lm: LocationManager, provider: String): Location? = suspendCancellableCoroutine { cont ->
        if (Build.VERSION.SDK_INT >= 30) {
            val cs = CancellationSignal()
            cont.invokeOnCancellation { cs.cancel() }
            try { lm.getCurrentLocation(provider, cs, ctx.mainExecutor) { l -> if (cont.isActive) cont.resume(l) } } catch (e: Exception) { if (cont.isActive) cont.resume(null) }
        } else {
            val l = object : LocationListener {
                override fun onLocationChanged(loc: Location) { lm.removeUpdates(this); if (cont.isActive) cont.resume(loc) }
                @Deprecated("old API") override fun onStatusChanged(p: String?, s: Int, e: android.os.Bundle?) {}
                override fun onProviderEnabled(p: String) {}
                override fun onProviderDisabled(p: String) {}
            }
            cont.invokeOnCancellation { lm.removeUpdates(l) }
            try { @Suppress("DEPRECATION") lm.requestSingleUpdate(provider, l, Looper.getMainLooper()) } catch (e: Exception) { if (cont.isActive) cont.resume(null) }
        }
    }

    private fun fix(l: Location) = GeoFix(l.latitude, l.longitude, l.accuracy.toDouble(), l.time, "phone")

    override suspend fun pcLocation(): Pair<GeoFix?, String> {
        val r = c.link.toolOnPc("location", emptyMap(), 20_000)
        val lat = Json.num(r.data["lat"]); val lon = Json.num(r.data["lon"])
        return if (r.ok && lat != null && lon != null) GeoFix(lat, lon, Json.num(r.data["acc"]) ?: 0.0, Json.num(r.data["at"])?.toLong() ?: 0L, Json.str(r.data["src"]) ?: "pc") to ""
        else null to r.text.ifEmpty { "Your PC didn't share its location." }
    }

    // ============================================================ Walls with Ear
    override suspend fun ear(action: String): ActionResult = when (action) {
        "stop", "off", "end" -> {
            val a = Ear.stopListening()
            if (Ear.sourceSid.isNotEmpty()) { EarService.stop(ctx); ActionResult.ok("Stopped streaming the phone's microphone.", verified = true) }
            else ActionResult.ok(a, verified = true)
        }
        "stream" -> {                                          // the PC listens to this phone: it has to start (ear_start), so ask it to
            val r = c.link.runOnPc("listen to my phone", "remote", 35_000)
            if (r.ok) ActionResult.ok(r.text.ifEmpty { "Your PC is listening to this phone's microphone." }, verified = true) else ActionResult.fail(r.text.ifEmpty { "Your PC couldn't start listening." })
        }
        else -> { val (ok, text) = Ear.listen(); if (ok) ActionResult.ok(text, verified = true) else ActionResult.fail(text) }
    }

    // ============================================================ split screen / floating window
    override suspend fun openSplit(appQuery: String, floating: Boolean): ActionResult = withContext(Dispatchers.Main) {
        val app = c.appLauncher.resolve(appQuery).firstOrNull() ?: return@withContext ActionResult.fail("I couldn't find $appQuery on this phone.")
        val launch = ctx.packageManager.getLaunchIntentForPackage(app.packageName) ?: return@withContext ActionResult.fail("${app.label} has no screen I can open.")
        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_LAUNCH_ADJACENT or Intent.FLAG_ACTIVITY_MULTIPLE_TASK)
        val freeform = ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_FREEFORM_WINDOW_MANAGEMENT) ||
            Settings.Global.getInt(ctx.contentResolver, "enable_freeform_support", 0) == 1
        if (floating && freeform) {
            val dm = ctx.resources.displayMetrics
            val w = (dm.widthPixels * 0.7).toInt(); val h = (dm.heightPixels * 0.45).toInt()
            val opts = ActivityOptions.makeBasic().setLaunchBounds(Rect((dm.widthPixels - w) / 2, dm.heightPixels / 6, (dm.widthPixels + w) / 2, dm.heightPixels / 6 + h))
            return@withContext try { ctx.startActivity(launch, opts.toBundle()); ActionResult.ok("Opened ${app.label} in a floating window.") } catch (e: Exception) { ActionResult.fail("This phone didn't open a floating window for ${app.label}.") }
        }
        // split screen: the accessibility service can switch it on; then the app opens in the other half
        val acc = com.jarvis.assistant.access.JarvisAccessibilityService.instance
        if (acc != null && !com.jarvis.assistant.platform.AppForeground.activityVisible) {
            try { acc.performGlobalAction(android.accessibilityservice.AccessibilityService.GLOBAL_ACTION_TOGGLE_SPLIT_SCREEN) } catch (_: Exception) { }
            delay(700)
        }
        try {
            ctx.startActivity(launch)
            val note = if (floating) " Floating windows aren't supported on this phone, so I used split screen." else ""
            ActionResult.ok("Opened ${app.label} next to the current app.$note If it opened full screen, this phone doesn't support split screen for it.")
        } catch (e: Exception) { ActionResult.fail("I couldn't open ${app.label} in split screen.") }
    }

    // ============================================================ live location groups
    override suspend fun shareLocation(minutes: Int, code: String): ActionResult {
        val base = LocationGroups.serverBase(c.serverUrl())
        // v1.4.2: no server (or not reachable) is fine for your own PC - the position goes straight over the encrypted link. Others need the server.
        if (base.isEmpty() && !c.link.connected()) return ActionResult.fail("Live location needs your PC connected or a JARVIS Server (Settings › PC link › Server) for other people.")
        val (f, why) = location(fresh = true)
        if (f == null) return ActionResult.fail(why)
        val group = LocationGroups.pretty(code.ifBlank { c.settings.get(Keys.LOCATION_GROUP) }.ifBlank { LocationGroups.newCode() })
        try { kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { LocationGroups.derive(group) } } catch (e: IllegalArgumentException) { return ActionResult.fail(e.message ?: "That group code isn't valid.") }
        c.settings.set(Keys.LOCATION_GROUP, group)
        c.settings.set(Keys.LOCATION_SHARE_UNTIL, (System.currentTimeMillis() + minutes * 60_000L).toString())
        val n = if (base.isEmpty()) { c.link.post(mapOf("t" to "loc", "lat" to f.lat, "lon" to f.lon, "acc" to f.accM, "at" to f.atMs,
            "until" to (System.currentTimeMillis() + minutes * 60_000L))); -2 } else upload(group, f, minutes)
        if (n < 0) {
            if (!c.link.connected()) return ActionResult.fail("The server didn't accept the location. Check the server address in Settings › PC link.")
            LocationShareService.start(ctx)
            return ActionResult.ok("Sharing your live location with ${c.link.pcName().ifBlank { "your PC" }} for $minutes minutes, directly over the link. " +
                (if (base.isEmpty()) "Add a JARVIS Server to share with other people too." else "The server isn't reachable, so other people won't see it until it is."), verified = true)
        }
        LocationShareService.start(ctx)
        return ActionResult.ok("Sharing your live location for $minutes minutes. Group code $group - give it to the people who should see you; they enter it in JARVIS (PC link › Live location). $n in the group now.", verified = true)
    }

    suspend fun upload(group: String, f: GeoFix, minutes: Int): Int {
        val (gid, key) = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { LocationGroups.derive(group) }
        val me = LocationGroups.memberId(c.linkStore.identity.id, gid)
        val until = c.settings.get(Keys.LOCATION_SHARE_UNTIL).toLongOrNull() ?: (System.currentTimeMillis() + minutes * 60_000L)
        val payload = Json.stringify(mapOf("n" to c.settings.userName().ifBlank { android.os.Build.MODEL }, "lat" to Math.round(f.lat * 1e6) / 1e6, "lon" to Math.round(f.lon * 1e6) / 1e6,
            "acc" to f.accM.toInt(), "at" to f.atMs, "src" to "phone", "until" to until))
        val ttl = ((until - System.currentTimeMillis()) / 1000).coerceIn(60, 86_400)
        c.link.post(mapOf("t" to "loc", "lat" to f.lat, "lon" to f.lon, "acc" to f.accM, "at" to f.atMs, "until" to until))   // the paired PC sees it too
        return try {
            val r = c.http.execute(HttpRequest("${LocationGroups.serverBase(c.serverUrl())}/api/loc/$gid", "POST", headers(),
                Json.stringify(mapOf("member" to me, "blob" to LocationGroups.seal(key, gid, payload), "ttl" to ttl)), 15_000))
            if (r.ok) Json.int(Json.parseObjectOrNull(r.text)?.get("members")) ?: 1 else -1
        } catch (e: Exception) { -1 }
    }

    private fun headers(): Map<String, String> {
        val h = mutableMapOf("Content-Type" to "application/json")
        c.settings.get(Keys.LINK_RELAY_TOKEN).trim().takeIf { it.isNotEmpty() }?.let { h["X-Jarvis-Token"] = it }
        return h
    }

    override suspend fun stopSharing(): ActionResult {
        c.settings.set(Keys.LOCATION_SHARE_UNTIL, "0")
        LocationShareService.stop(ctx)
        val group = c.settings.get(Keys.LOCATION_GROUP)
        if (group.isNotBlank()) try {
            val (gid, _) = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { LocationGroups.derive(group) }
            c.http.execute(HttpRequest("${LocationGroups.serverBase(c.serverUrl())}/api/loc/$gid/${LocationGroups.memberId(c.linkStore.identity.id, gid)}", "DELETE", headers(), byteArrayOf(), 10_000))
        } catch (_: Exception) { }
        return ActionResult.ok("Stopped sharing your location.", verified = true)
    }

    override suspend fun groupMembers(code: String): Pair<List<Map<String, Any?>>, String> {
        val group = code.ifBlank { c.settings.get(Keys.LOCATION_GROUP) }
        if (group.isBlank()) return emptyList<Map<String, Any?>>() to "You're not in a live location group yet. Say 'share my location' to start one, or enter a code under PC link › Live location."
        val base = LocationGroups.serverBase(c.serverUrl())
        if (base.isEmpty()) return emptyList<Map<String, Any?>>() to "Set your JARVIS Server address first (Settings › PC link)."
        val (gid, key) = try { kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { LocationGroups.derive(group) } } catch (e: Exception) { return emptyList<Map<String, Any?>>() to "That group code isn't valid." }
        val me = LocationGroups.memberId(c.linkStore.identity.id, gid)
        val myPcs = c.linkStore.peers().map { LocationGroups.memberId(it.id, gid) }.toSet()     // v1.4.5: the paired PC already has its own row
        return try {
            val r = c.http.execute(HttpRequest("$base/api/loc/$gid", headers = headers(), timeoutMs = 15_000))
            val list = Json.list(Json.parseObjectOrNull(r.text)?.get("members")).orEmpty().mapNotNull { o ->
                val m = Json.obj(o) ?: return@mapNotNull null
                val p = try { Json.parseObjectOrNull(LocationGroups.open(key, gid, Json.str(m["blob"]).orEmpty())) } catch (e: Exception) { null } ?: return@mapNotNull null
                mapOf("name" to (Json.str(p["n"]) ?: "?"), "lat" to Json.num(p["lat"]), "lon" to Json.num(p["lon"]), "at" to Json.num(p["at"])?.toLong(), "me" to (Json.str(m["member"]) == me), "pc" to (Json.str(m["member"]) in myPcs))
            }.filter { it["lat"] != null && it["lon"] != null }
            list to (if (list.isEmpty()) "Nobody in the group is sharing right now." else "")
        } catch (e: Exception) { emptyList<Map<String, Any?>>() to "The server couldn't be reached." }
    }
}

/** Keeps the live location going (every 30 s) until the chosen end time. Foreground service of type location: its notification shows it is on. */
class LocationShareService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var job: Job? = null

    companion object {
        const val NOTIF = 4841
        fun start(ctx: Context) { try { val i = Intent(ctx, LocationShareService::class.java); if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i) } catch (_: Exception) { } }
        fun stop(ctx: Context) { try { ctx.stopService(Intent(ctx, LocationShareService::class.java)) } catch (_: Exception) { } }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val c = JarvisApp.container
        if (intent?.action == "stop") { scope.launch { c.extras.stopSharing() }; return START_NOT_STICKY }
        Ear.ensureChannel(this)
        val stopPi = PendingIntent.getService(this, 4842, Intent(this, LocationShareService::class.java).setAction("stop"), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n: Notification = Ear.builder(this).setSmallIcon(R.drawable.ic_notification).setOngoing(true).setContentTitle(getString(R.string.loc_live_title))
            .setContentText(getString(R.string.loc_live_text, c.settings.get(Keys.LOCATION_GROUP))).addAction(Notification.Action.Builder(null, getString(R.string.loc_stop), stopPi).build()).build()
        try {
            if (Build.VERSION.SDK_INT >= 30) startForeground(NOTIF, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION) else startForeground(NOTIF, n)
        } catch (e: Exception) { c.appLog.w("Location", "live location service refused (${e.javaClass.simpleName})"); stopSelf(); return START_NOT_STICKY }
        job?.cancel()
        job = scope.launch {
            while (isActive) {
                val until = c.settings.get(Keys.LOCATION_SHARE_UNTIL).toLongOrNull() ?: 0L
                if (System.currentTimeMillis() > until) break
                val (f, _) = c.extras.location(fresh = true)
                if (f != null) c.extras.upload(c.settings.get(Keys.LOCATION_GROUP), f, 60)
                delay(30_000)
            }
            stopForeground(STOP_FOREGROUND_REMOVE); stopSelf()
        }
        return START_STICKY
    }

    override fun onDestroy() { job?.cancel(); super.onDestroy() }
}
