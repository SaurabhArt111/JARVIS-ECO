package com.jarvis.assistant.di

import android.app.Application
import android.content.pm.ApplicationInfo
import com.jarvis.assistant.data.AndroidSettingsStore
import com.jarvis.assistant.data.AppLog
import com.jarvis.assistant.data.ChatRecorder
import com.jarvis.assistant.data.Db
import com.jarvis.assistant.data.FileIndex
import com.jarvis.assistant.data.SecretStore
import com.jarvis.assistant.data.SqlConversationMemory
import com.jarvis.assistant.data.SqlConversationRepository
import com.jarvis.assistant.data.SqlNoteStore
import com.jarvis.assistant.data.SqlReminderStore
import com.jarvis.assistant.data.TimerStore
import com.jarvis.assistant.platform.ActivityStarter
import com.jarvis.assistant.platform.AndroidAppLauncher
import com.jarvis.assistant.platform.AndroidCallGateway
import com.jarvis.assistant.platform.AndroidClockApp
import com.jarvis.assistant.platform.AndroidContactsGateway
import com.jarvis.assistant.platform.AndroidDeviceControl
import com.jarvis.assistant.platform.AndroidMediaGateway
import com.jarvis.assistant.platform.AndroidMessagingGateway
import com.jarvis.assistant.platform.AndroidReminderScheduler
import com.jarvis.assistant.platform.AndroidSpeaker
import com.jarvis.assistant.platform.AndroidTimerService
import com.jarvis.assistant.platform.AppAssistantControl
import com.jarvis.assistant.platform.DocumentStoreAndroid
import com.jarvis.assistant.platform.LockStateReader
import com.jarvis.assistant.platform.NotificationHelper
import com.jarvis.assistant.platform.PermissionHelper
import com.jarvis.assistant.platform.UnavailableNavigator
import com.jarvis.assistant.platform.UnavailableNotifications
import com.jarvis.core.ai.DefaultLlmGateway
import com.jarvis.core.engine.DefaultAssistantEngine
import com.jarvis.core.image.DefaultImageService
import com.jarvis.core.lock.LockPolicy
import com.jarvis.core.net.JdkHttpClient
import com.jarvis.core.organizer.NoteService
import com.jarvis.core.organizer.ReminderService
import com.jarvis.core.ports.ConversationRepository
import com.jarvis.core.ports.DocumentStore
import com.jarvis.core.ports.GlobalAction
import com.jarvis.core.ports.NotificationGateway
import com.jarvis.core.ports.Services
import com.jarvis.core.ports.SystemNavigator
import com.jarvis.core.routing.CapabilityRouter
import com.jarvis.core.search.DefaultWebSearch
import com.jarvis.core.settings.Settings
import com.jarvis.core.settings.SettingsStore
import com.jarvis.core.tools.impl.ToolRegistry
import com.jarvis.core.util.SystemClock
import com.jarvis.core.weather.OpenMeteoWeather
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/**
 * The object graph, built by hand (no DI framework), created once in JarvisApp.onCreate. Every member is lazy, so a broadcast that wakes the process only builds what
 * it touches. Ports are implemented by the adapters in `platform` and `data`; the platform-independent logic lives in :core.
 *
 * [notificationGateway] and [navigator] come from the services that exist only when the user enables them (notification listener, accessibility): they are
 * registered through [attachNotificationGateway] / [attachNavigator] by those services, and until then report honestly that they are unavailable.
 */
class AppContainer(val app: Application) {
    private val debuggable = (app.applicationInfo.flags and ApplicationInfo.FLAG_DEBUGGABLE) != 0
    private val clock = SystemClock

    // ---- logging, settings, secrets
    val appLog: AppLog by lazy { AppLog(app, debuggable) }
    val secretStore: SecretStore by lazy { SecretStore(app, appLog) }
    val androidSettings: AndroidSettingsStore by lazy { AndroidSettingsStore(app, secretStore) }
    val settingsStore: SettingsStore get() = androidSettings
    val settings: Settings by lazy { Settings(androidSettings) }

    /** App-wide scope: failures are logged (redacted), never crash the process, and one failing job does not cancel the others. */
    val scope: CoroutineScope by lazy { CoroutineScope(SupervisorJob() + Dispatchers.Default + appLog.coroutineHandler) }

    // ---- database & stores
    val db: Db by lazy { Db(app, appLog) }
    private val reminderStore by lazy { SqlReminderStore(db) }
    private val noteStore by lazy { SqlNoteStore(db) }
    val fileIndex: FileIndex by lazy { FileIndex(db) }
    private val timerStore by lazy { TimerStore(db) }

    val conversations: SqlConversationRepository by lazy { SqlConversationRepository(db, clock) { files } }
    private val memory by lazy { SqlConversationMemory(db, conversations) }

    // ---- Android adapters
    val permissions: PermissionHelper by lazy { PermissionHelper(app, settings) }
    val notificationHelper: NotificationHelper by lazy { NotificationHelper(app, settings, appLog) }
    val lockState: LockStateReader by lazy { LockStateReader(app) }
    val lockLauncher: com.jarvis.assistant.lock.LockScreenLauncher by lazy { com.jarvis.assistant.lock.LockScreenLauncher(app, notificationHelper, permissions, appLog) }
    val activityStarter: ActivityStarter by lazy { ActivityStarter(app, notificationHelper, appLog) }
    val timers: AndroidTimerService by lazy { AndroidTimerService(app, timerStore, clock, appLog) }
    val documents: DocumentStoreAndroid by lazy { DocumentStoreAndroid(app, settings, fileIndex, clock, appLog) }
    val files: DocumentStore get() = documents
    val speaker: AndroidSpeaker by lazy { AndroidSpeaker(app, settings, appLog) }
    val appLauncher: AndroidAppLauncher by lazy { AndroidAppLauncher(app, activityStarter, appLog) }
    val device: AndroidDeviceControl by lazy { AndroidDeviceControl(app, appLog) }
    val islandSwitch: com.jarvis.assistant.platform.IslandSwitch by lazy { com.jarvis.assistant.platform.IslandSwitch(app, settings, permissions, appLog) }
    val voicePacks: com.jarvis.assistant.voice.VoicePackStore by lazy { com.jarvis.assistant.voice.VoicePackStore(app, settings, appLog) }
    val voice: com.jarvis.assistant.voice.VoiceInput by lazy { com.jarvis.assistant.voice.VoiceInput(app, settings, appLog, voicePacks) }
    /** The voice the user hears: Piper "Alan" (like the PC) when downloaded, Android's TTS otherwise. */
    val jarvisSpeaker: com.jarvis.assistant.voice.JarvisSpeaker by lazy { com.jarvis.assistant.voice.JarvisSpeaker(app, settings, voicePacks, speaker, appLog) }
    val images: com.jarvis.assistant.ui.kit.ImageLoader by lazy { com.jarvis.assistant.ui.kit.ImageLoader(app, appLog) }

    @Volatile private var notifications: NotificationGateway? = null
    @Volatile private var navigatorImpl: SystemNavigator? = null
    private val notificationProxy: NotificationGateway by lazy { UnavailableNotifications(permissions) }
    private val navigatorFallback: SystemNavigator by lazy { UnavailableNavigator() }
    fun attachNotificationGateway(g: NotificationGateway?) { notifications = g }
    fun attachNavigator(n: SystemNavigator?) { navigatorImpl = n }
    val notificationGateway: NotificationGateway get() = notifications ?: notificationProxy
    val navigator: SystemNavigator get() = navigatorImpl ?: navigatorFallback

    // ---- network services (core)
    val http by lazy { JdkHttpClient() }
    val extras: com.jarvis.assistant.link.PhoneExtrasImpl by lazy { com.jarvis.assistant.link.PhoneExtrasImpl(app, this) }
    val llm: DefaultLlmGateway by lazy { DefaultLlmGateway(settings, http, clock, appLog) }

    // ---- the ports, assembled
    val services: Services by lazy {
        val control = AppAssistantControl(app, settings, permissions, activityStarter, notificationHelper, appLog)
        Services(
            settings = settings, clock = clock, log = appLog, permissions = permissions,
            reminders = reminderStore, reminderScheduler = AndroidReminderScheduler(app, clock, appLog),
            notes = noteStore, timers = timers, clockApp = AndroidClockApp(activityStarter),
            apps = appLauncher,
            contacts = AndroidContactsGateway(app, permissions, appLog),
            calls = AndroidCallGateway(app, permissions, activityStarter, appLog),
            messaging = AndroidMessagingGateway(app, activityStarter, appLog),
            // delegating wrappers: the real gateways attach later (when the user enables the listener / accessibility service)
            notifications = DelegatingNotifications { notificationGateway },
            device = device,
            navigator = object : SystemNavigator {
                override suspend fun perform(action: GlobalAction) = navigator.perform(action)
                override suspend fun clearRecents() = navigator.clearRecents()                 // v1.4.5: these two weren't passed on
                override suspend fun openWhatsAppChat(name: String) = navigator.openWhatsAppChat(name)
            },
            media = AndroidMediaGateway(app, activityStarter, appLauncher, appLog),
            speaker = jarvisSpeaker, documents = documents, memory = memory,
            web = DefaultWebSearch(http, settings, appLog), weather = OpenMeteoWeather(http, settings, appLog),
            images = DefaultImageService(http, settings, documents, scope, clock, appLog),
            control = control,
            contactChecker = com.jarvis.core.contacts.AiContactNameChecker(llm, appLog),
            extras = extras,
        )
    }

    val reminderService: ReminderService by lazy { ReminderService(services) }
    val noteService: NoteService by lazy { NoteService(services) }
    val lockPolicy: LockPolicy by lazy { LockPolicy(settings, clock) }
    private val registry: ToolRegistry by lazy { ToolRegistry.default(services, reminderService, noteService) }
    val capabilityRouter: CapabilityRouter by lazy { CapabilityRouter(services, registry) }

    // ---- long-term memory (docs/BRAIN.md) and the PC link (docs/LINK_PROTOCOL.md)
    val brain: com.jarvis.core.brain.Brain by lazy {
        com.jarvis.core.brain.Brain(com.jarvis.core.brain.Vault(java.io.File(app.filesDir, "brain"), "android")).also { com.jarvis.core.brain.Brain.seed(it.vault) }
    }
    val linkStore: com.jarvis.assistant.link.AndroidLinkStore by lazy { com.jarvis.assistant.link.AndroidLinkStore(settings) }
    val link: com.jarvis.core.link.LinkClient by lazy {
        com.jarvis.core.link.LinkClient(
            linkStore, com.jarvis.assistant.link.AndroidLinkHost(app, this), { linkConfig() }, scope, appLog,
            com.jarvis.assistant.link.AndroidLanDiscovery(app) { linkStore.identity },
            onPcAddresses = { settings.set("LinkPcAnywhere", it.joinToString(",")) },      // v1.4.6: reach the PC away from home (Tailscale)
        )
    }

    /**
     * THE server URL (v1.3), any spelling: Settings › PC link › Server (also filled in by the PC over the encrypted link), else the build's
     * JARVIS_SERVER_URL from JARVIS-Android/.env. "localhost" means the phone itself, so it is used only on the emulator (as 10.0.2.2).
     */
    fun serverUrl(): String {
        val set = settings.get(com.jarvis.core.settings.Keys.LINK_RELAY_URL).trim().ifBlank { com.jarvis.assistant.BuildConfig.JARVIS_SERVER_URL.trim() }
        if (!com.jarvis.core.net.ServerUrl.isLoopback(set)) return set
        val emulator = android.os.Build.FINGERPRINT.contains("generic") || android.os.Build.HARDWARE.contains("ranchu") || android.os.Build.PRODUCT.contains("sdk")
        return if (emulator) com.jarvis.core.net.ServerUrl.forEmulator(set) else ""
    }

    fun reportToken(): String = settings.get("CrashReportToken").ifBlank { com.jarvis.assistant.BuildConfig.JARVIS_REPORT_TOKEN }
        .ifBlank { settings.get(com.jarvis.core.settings.Keys.LINK_RELAY_TOKEN) }.trim()

    fun linkConfig() = com.jarvis.core.link.LinkConfig(
        enabled = settings.flag(com.jarvis.core.settings.Keys.LINK_ENABLED, true),
        direct = settings.flag(com.jarvis.core.settings.Keys.LINK_DIRECT, true),
        relayUrl = com.jarvis.core.net.ServerUrl.wsUrl(serverUrl()),
        relayToken = settings.get(com.jarvis.core.settings.Keys.LINK_RELAY_TOKEN).trim(),
        manualAddress = settings.get(com.jarvis.core.settings.Keys.LINK_MANUAL_ADDRESS).trim(),
        autoAcceptFiles = settings.flag(com.jarvis.core.settings.Keys.LINK_ACCEPT_FILES, true),
        anywhere = if (settings.flag("LinkAnywhere", true)) settings.get("LinkPcAnywhere").split(',').map { it.trim() }.filter { it.isNotEmpty() } else emptyList(),
    )

    val engine: DefaultAssistantEngine by lazy {
        DefaultAssistantEngine(
            services, llm, scope, registry, lockPolicy, capabilityRouter,
            lockProvider = { lockState.read() }, onlineProvider = { permissions.isOnline() },
            brain = brain,
            pcProvider = { if (settings.flag(com.jarvis.core.settings.Keys.LINK_ENABLED, true)) link else null },
        )
    }

    private var started = false

    /** Starts the background collectors (chat history recorder). Called once from JarvisApp.onCreate. */
    @Synchronized fun start() {
        if (started) return
        started = true
        ChatRecorder(engine, conversations, scope, appLog).start()
        pruneConversations()
    }

    /** Applies the "keep conversations for N days" choice (0 = keep until I clear them). Runs at start and when the choice changes; never touches the current conversation. */
    fun pruneConversations() {
        val days = settings.int(com.jarvis.core.settings.Keys.KEEP_CONVERSATION_DAYS, 0)
        if (days < 1) return
        scope.launch {
            try {
                val n = conversations.pruneOlderThan(clock.nowMs() - days * 86_400_000L)
                if (n > 0) appLog.i("Chat", "removed $n old conversations (kept for $days days)")
            } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { appLog.w("Chat", "could not remove old conversations (${e.javaClass.simpleName})") }
        }
    }

    private class DelegatingNotifications(private val target: () -> NotificationGateway) : NotificationGateway {
        override fun isAccessGranted() = target().isAccessGranted()
        override fun active() = target().active()
        override suspend fun quickReply(key: String, text: String) = target().quickReply(key, text)
        override fun dismiss(key: String) = target().dismiss(key)
    }
}
