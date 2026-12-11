package com.jarvis.assistant.live

import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.PixelFormat
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.view.Gravity
import android.view.WindowManager
import android.widget.Toast
import com.jarvis.assistant.JarvisApp
import com.jarvis.assistant.R
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.platform.AppForeground
import com.jarvis.assistant.platform.Intents
import com.jarvis.assistant.ui.AssistantActivity
import com.jarvis.assistant.ui.kit.MainThread
import com.jarvis.assistant.ui.kit.Themes
import com.jarvis.assistant.voice.VoiceEvent
import com.jarvis.core.engine.EngineState
import com.jarvis.core.model.Origin
import com.jarvis.core.model.Requirement
import com.jarvis.core.ports.PermState
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * JARVIS Live: a hands-free conversation in a floating bar over any app (see [LiveBarView]).
 *
 * Loop: listen → send what was heard to the engine (origin VOICE, so the reply is spoken) → wait until JARVIS has finished speaking → listen again.
 * Two silent turns in a row pause the loop (the bar stays; tap the mic to go on). The bar closes with ✕, a swipe down, or the notification.
 *
 * A foreground service of type microphone, started from the visible app (or the island), so the microphone keeps working when the user switches apps.
 * The persistent notification is the always-visible "microphone is on" signal; nothing is recorded or kept.
 */
class LiveBarService : Service(), LiveBarView.Listener {
    private lateinit var c: AppContainer
    private lateinit var scope: CoroutineScope
    private var wm: WindowManager? = null
    private var view: LiveBarView? = null
    private var loop: Job? = null
    private var listenJob: Job? = null
    private var foreground = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        c = JarvisApp.container
        scope = CoroutineScope(SupervisorJob() + MainThread + c.appLog.coroutineHandler)
        wm = getSystemService(WindowManager::class.java)
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (!enterForeground()) { stopSelf(); return START_NOT_STICKY }
        if (intent?.action == ACTION_STOP) { shutDown(); return START_NOT_STICKY }
        if (!Settings.canDrawOverlays(this)) { shutDown(); return START_NOT_STICKY }
        if (view == null && !attach()) { shutDown(); return START_NOT_STICKY }
        startLoop()
        return START_NOT_STICKY // after a crash the user starts Live again; a bar that pops up by itself would be a surprise
    }

    override fun onDestroy() {
        loop?.cancel(); listenJob?.cancel()
        c.engine.setListening(false)
        detach()
        scope.cancel()
        running = false
        super.onDestroy()
    }

    // ------------------------------------------------------------------------------------------------ foreground
    private fun enterForeground(): Boolean {
        if (foreground) return true
        val stop = android.app.PendingIntent.getService(
            this, 7301, Intent(this, LiveBarService::class.java).setAction(ACTION_STOP),
            android.app.PendingIntent.FLAG_IMMUTABLE or android.app.PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = c.notificationHelper.listeningNotification(
            getString(R.string.live_notification),
            listOf(android.app.Notification.Action.Builder(null, getString(R.string.live_close), stop).build()),
        )
        return try {
            if (Build.VERSION.SDK_INT >= 30) startForeground(NOTIFICATION_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
            else startForeground(NOTIFICATION_ID, n)
            foreground = true
            running = true
            true
        } catch (e: Exception) {
            // ForegroundServiceStartNotAllowedException / SecurityException (microphone permission withdrawn)
            c.appLog.w("Live", "could not start in the foreground (${e.javaClass.simpleName})")
            false
        }
    }

    private fun shutDown() {
        loop?.cancel(); listenJob?.cancel()
        detach()
        if (foreground) { stopForeground(STOP_FOREGROUND_REMOVE); foreground = false }
        running = false
        stopSelf()
    }

    // ------------------------------------------------------------------------------------------------ window
    private fun attach(): Boolean {
        val pal = Themes.palette(this, c.settings)
        val v = LiveBarView(this, pal.accent, pal.accent2, com.jarvis.assistant.ui.kit.Orbs.forPill(c.settings)).also { it.listener = this }
        val dm = resources.displayMetrics
        val maxW = (560 * dm.density).toInt()
        val lp = WindowManager.LayoutParams(
            if (dm.widthPixels > maxW) maxW else WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED,   // v1.4.3: the orb styles need it (the Phosphor orb draws with the GPU)
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
            y = navBarHeight()
            windowAnimations = android.R.style.Animation_InputMethod // slides up from the bottom, like the keyboard
            title = "JARVIS Live"
        }
        return try {
            wm?.addView(v, lp)
            view = v
            AppForeground.overlayShown = true
            true
        } catch (e: Exception) {
            c.appLog.w("Live", "could not add the Live bar (${e.javaClass.simpleName})")
            false
        }
    }

    private fun detach() {
        val v = view ?: return
        view = null
        try { wm?.removeViewImmediate(v) } catch (_: Exception) { }
        AppForeground.overlayShown = com.jarvis.assistant.platform.IslandState.running
    }

    private fun navBarHeight(): Int {
        val id = resources.getIdentifier("navigation_bar_height", "dimen", "android")
        return if (id != 0) resources.getDimensionPixelSize(id) else 0
    }

    // ------------------------------------------------------------------------------------------------ conversation loop
    private fun startLoop() {
        if (loop?.isActive == true) return
        loop = scope.launch {
            var silent = 0
            while (true) {
                val heard = listen()
                if (heard == null) {
                    silent++
                    if (silent >= 2) { view?.setPhase(LiveBarView.Phase.IDLE, getString(R.string.live_paused)); break }
                    continue
                }
                silent = 0
                view?.setText(heard, user = true)
                view?.setPhase(LiveBarView.Phase.THINKING, null)
                val reply = try {
                    c.engine.submit(heard, Origin.VOICE, c.lockState.read())
                } catch (e: CancellationException) { throw e } catch (e: Exception) {
                    c.appLog.w("Live", "request failed (${e.javaClass.simpleName})")
                    null
                }
                view?.setText(reply?.text ?: getString(R.string.svc_failed))
                // let JARVIS finish speaking before the microphone opens again (it would hear itself otherwise)
                view?.setPhase(LiveBarView.Phase.SPEAKING, null)
                withTimeoutOrNull(60_000) {
                    delay(300)
                    c.engine.state.first { it != EngineState.SPEAKING && it != EngineState.THINKING }
                }
                delay(250)
            }
        }
    }

    /** One listening turn. Null when nothing was understood. */
    private suspend fun listen(): String? {
        if (c.permissions.state(Requirement.MICROPHONE) != PermState.GRANTED) {
            view?.setText(getString(R.string.live_need_mic)); return null
        }
        c.speaker.stop()
        var heard: String? = null
        view?.setPhase(LiveBarView.Phase.LISTENING, null)
        c.engine.setListening(true)
        try {
            withTimeoutOrNull(20_000) {
                c.voice.listenOnce().collect { e ->
                    when (e) {
                        is VoiceEvent.Level -> view?.setLevel(e.value)
                        is VoiceEvent.Partial -> view?.setText(e.text, user = true)
                        is VoiceEvent.Final -> heard = e.text
                        is VoiceEvent.Failed -> view?.setPhase(LiveBarView.Phase.LISTENING, e.message)
                        else -> {}
                    }
                }
            }
        } finally {
            c.engine.setListening(false)
            view?.setLevel(0f)
        }
        return heard?.trim()?.takeIf { it.isNotEmpty() }
    }

    // ------------------------------------------------------------------------------------------------ LiveBarView.Listener
    override fun onMic() {
        if (loop?.isActive == true) {
            loop?.cancel(); loop = null
            c.engine.cancel(); c.speaker.stop(); c.engine.setListening(false)
            view?.setPhase(LiveBarView.Phase.IDLE, getString(R.string.live_paused))
        } else startLoop()
    }

    override fun onPlus() = openChat(listen = false)

    override fun onOpenChat() = openChat(listen = false)

    override fun onClose() { c.engine.cancel(); c.speaker.stop(); shutDown() }

    private fun openChat(listen: Boolean) {
        val i = Intent().setClassName(packageName, Intents.ASSISTANT_ACTIVITY).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(AssistantActivity.EXTRA_LISTEN, listen)
        try { startActivity(i) } catch (e: Exception) { c.appLog.w("Live", "could not open the chat (${e.javaClass.simpleName})") }
        shutDown()
    }

    companion object {
        private const val NOTIFICATION_ID = 7300
        const val ACTION_SHOW = "${Intents.PKG}.action.LIVE_SHOW"
        const val ACTION_STOP = "${Intents.PKG}.action.LIVE_STOP"

        @Volatile var running = false
            private set

        /**
         * Opens the Live bar. Asks for "display over other apps" first when it is missing, and for the microphone through the app when that is missing.
         * Call from a visible activity (or an overlay), where Android allows starting a microphone foreground service.
         */
        fun show(ctx: Context) {
            if (!Settings.canDrawOverlays(ctx)) {
                Toast.makeText(ctx, R.string.live_need_overlay, Toast.LENGTH_LONG).show()
                try {
                    ctx.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + ctx.packageName)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                } catch (_: Exception) { }
                return
            }
            if (JarvisApp.container.permissions.state(Requirement.MICROPHONE) != PermState.GRANTED) {
                Toast.makeText(ctx, R.string.live_need_mic, Toast.LENGTH_LONG).show()
                return
            }
            try {
                ctx.startForegroundService(Intent(ctx, LiveBarService::class.java).setAction(ACTION_SHOW))
                // go home so the bar floats over the user's other apps, as Live does
                if (ctx is android.app.Activity) ctx.moveTaskToBack(true)
            } catch (e: Exception) {
                JarvisApp.container.appLog.w("Live", "could not start Live (${e.javaClass.simpleName})")
            }
        }

        fun stop(ctx: Context) {
            if (!running) return
            try { ctx.startService(Intent(ctx, LiveBarService::class.java).setAction(ACTION_STOP)) } catch (_: Exception) { }
        }
    }
}
