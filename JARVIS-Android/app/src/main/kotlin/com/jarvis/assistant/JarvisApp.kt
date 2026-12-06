package com.jarvis.assistant

import android.app.Application
import com.jarvis.assistant.data.CrashHandler
import com.jarvis.assistant.di.AppContainer
import com.jarvis.assistant.platform.AppForeground
import kotlinx.coroutines.launch

/**
 * Process entry point. Order: crash handler first (so even a failure while building the graph leaves a record), then foreground tracking, then the object graph.
 * Receivers and services reach the graph through [container]; it exists before any of them runs because Android creates the Application first.
 */
class JarvisApp : Application() {
    override fun onCreate() {
        super.onCreate()
        val c = AppContainer(this)
        container = c
        CrashHandler.install(this, c.appLog)
        CrashHandler.restartHook = { ctx -> reviveAfterCrash(ctx, c) }
        AppForeground.install(this)
        c.scope.launch(kotlinx.coroutines.Dispatchers.IO) { com.jarvis.assistant.data.CrashReporter.collectExitReasons(this@JarvisApp) }  // native crashes / ANRs of the last run
        try { c.start() } catch (e: Exception) { c.appLog.e("App", "start-up step failed; carrying on (${e.javaClass.simpleName})", e) }
        com.jarvis.assistant.data.ServerSync.start(this, c)  // find / adopt the JARVIS Server, say hello, send queued crash + bug reports (every 5 min)
        c.scope.launch {                                   // Jarvis' voice pack, once, on Wi-Fi only (Settings › Voice to switch off or start it now)
            kotlinx.coroutines.delay(60_000)
            val cm = getSystemService(android.net.ConnectivityManager::class.java)
            val last = c.settings.get("VoicePacksTriedAt").toLongOrNull() ?: 0L
            if (c.settings.flag(com.jarvis.core.settings.Keys.VOICE_PACKS_AUTO, true) && c.voicePacks.missing().isNotEmpty() && cm != null && !cm.isActiveNetworkMetered &&
                cm.activeNetwork != null && System.currentTimeMillis() - last > 6 * 3600_000L) {
                c.settings.set("VoicePacksTriedAt", System.currentTimeMillis().toString())
                c.appLog.i("Voice", "downloading the Jarvis voice pack on Wi-Fi")
                try { c.voicePacks.download().collect { } } catch (e: Exception) { c.appLog.w("Voice", "voice pack download stopped (${e.javaClass.simpleName})") }
            }
        }
    }

    /** Bring back, a moment after a crash, whatever was running: the wake-word listener, the PC link and the island (the alarm service outlives this process). */
    private fun reviveAfterCrash(ctx: android.content.Context, c: AppContainer) {
        val ka = com.jarvis.assistant.platform.KeepAlive
        if (c.settings.flag(com.jarvis.core.settings.Keys.BACKGROUND_LISTENING, false))
            ka.arm(ctx, com.jarvis.assistant.service.AssistantForegroundService::class.java, 9301, ka.ACTION_REVIVE, c.appLog)
        if (c.settings.flag(com.jarvis.core.settings.Keys.LINK_ENABLED, true) && com.jarvis.assistant.link.LinkService.running)
            ka.arm(ctx, com.jarvis.assistant.link.LinkService::class.java, 9302, com.jarvis.assistant.link.LinkService.ACTION_START, c.appLog)
        if (c.settings.flag(com.jarvis.core.settings.Keys.ISLAND_ENABLED, false))
            ka.arm(ctx, com.jarvis.assistant.island.IslandService::class.java, 9303, com.jarvis.assistant.platform.Intents.ACTION_ISLAND_START, c.appLog)
    }

    companion object {
        lateinit var container: AppContainer
            private set
    }
}
