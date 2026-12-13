package com.jarvis.assistant.link

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothManager
import android.bluetooth.le.AdvertiseCallback
import android.bluetooth.le.AdvertiseData
import android.bluetooth.le.AdvertiseSettings
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import com.jarvis.assistant.di.AppContainer
import com.jarvis.core.link.LinkCrypto
import java.nio.ByteBuffer

/**
 * v1.4.6 - "Nearby": a tiny Bluetooth LE signal that lets the paired PC notice this phone is close (walk-away lock), even without Wi-Fi.
 * Payload: manufacturer data 0xFFFF = "J" + first 8 bytes of HMAC-SHA256(link key, "JL1-BLE" + 10-minute window). It changes every
 * 10 minutes and only the PC that holds the pairing key can recognise it - nobody else can follow the phone by it. Low-power,
 * non-connectable, no device name. Opt-in (Settings › PC link › Nearby), needs the "Nearby devices" permission on Android 12+.
 */
object BleNearby {
    const val KEY = "BleNearby"
    private const val COMPANY = 0xFFFF
    private const val WINDOW_S = 600L
    private val main = Handler(Looper.getMainLooper())
    private var callback: AdvertiseCallback? = null
    private var rotate: Runnable? = null
    @Volatile var status: String = "off"; private set

    fun token(key: ByteArray, window: Long): ByteArray =
        LinkCrypto.hmac(key, "JL1-BLE".toByteArray() + ByteBuffer.allocate(8).putLong(window).array()).copyOf(8)

    fun permitted(ctx: Context) = Build.VERSION.SDK_INT < 31 || ctx.checkSelfPermission(Manifest.permission.BLUETOOTH_ADVERTISE) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission")
    fun start(ctx: Context, c: AppContainer) {
        stop(ctx)
        if (!c.settings.flag(KEY, false)) { status = "off"; return }
        if (!permitted(ctx)) { status = "needs the Nearby devices permission"; return }
        val adapter = ctx.getSystemService(BluetoothManager::class.java)?.adapter
        if (adapter == null || !adapter.isEnabled) { status = "Bluetooth is off"; scheduleRotate(ctx, c, 60_000); return }
        val adv = adapter.bluetoothLeAdvertiser ?: run { status = "this phone can't send Bluetooth LE signals"; return }
        val pc = c.linkStore.peers().firstOrNull() ?: run { status = "no PC paired"; return }
        val key = c.linkStore.keyFor(pc.id) ?: return
        val now = System.currentTimeMillis() / 1000
        val settings = AdvertiseSettings.Builder()
            .setAdvertiseMode(AdvertiseSettings.ADVERTISE_MODE_LOW_POWER)
            .setTxPowerLevel(AdvertiseSettings.ADVERTISE_TX_POWER_LOW)
            .setConnectable(false).setTimeout(0).build()
        val data = AdvertiseData.Builder().setIncludeDeviceName(false).setIncludeTxPowerLevel(false)
            .addManufacturerData(COMPANY, byteArrayOf('J'.code.toByte()) + token(key, now / WINDOW_S)).build()
        val cb = object : AdvertiseCallback() {
            override fun onStartSuccess(settingsInEffect: AdvertiseSettings?) { status = "on" }
            override fun onStartFailure(errorCode: Int) { status = "couldn't start ($errorCode)" }
        }
        callback = cb
        try { adv.startAdvertising(settings, data, cb) } catch (e: Exception) { status = "couldn't start"; callback = null }
        scheduleRotate(ctx, c, ((WINDOW_S - now % WINDOW_S) + 3) * 1000)       // a new code at the next 10-minute mark
    }

    private fun scheduleRotate(ctx: Context, c: AppContainer, delayMs: Long) {
        rotate?.let { main.removeCallbacks(it) }
        val r = Runnable { start(ctx.applicationContext, c) }
        rotate = r
        main.postDelayed(r, delayMs)
    }

    @SuppressLint("MissingPermission")
    fun stop(ctx: Context) {
        rotate?.let { main.removeCallbacks(it) }; rotate = null
        val cb = callback ?: return
        callback = null
        try { if (permitted(ctx)) ctx.getSystemService(BluetoothManager::class.java)?.adapter?.bluetoothLeAdvertiser?.stopAdvertising(cb) } catch (_: Exception) { }
    }
}
