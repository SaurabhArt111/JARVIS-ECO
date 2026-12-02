package com.jarvis.core.ports

import com.jarvis.core.settings.Settings
import com.jarvis.core.util.JarvisClock
import com.jarvis.core.util.JarvisLog
import com.jarvis.core.util.SystemClock

// ---- network-backed services. Implemented in core (over HttpClient); declared here so tools can be tested with fakes.
data class SearchHit(val title: String, val snippet: String, val url: String)

interface WebSearch {
    /** Empty list = offline / blocked / nothing found. */
    suspend fun search(query: String, n: Int = 5): List<SearchHit>
}

data class WeatherInfo(val city: String, val tempC: Double, val feelsC: Double, val description: String, val humidity: Int, val windKmh: Double)
data class WeatherResult(val info: WeatherInfo?, val error: String? = null)

interface WeatherProvider {
    suspend fun current(city: String?): WeatherResult
}

enum class ImageEventType { START, STAGE, DONE, ERROR }

data class ImageEvent(
    val type: ImageEventType,
    val jobId: String,
    val prompt: String = "",
    val message: String = "",
    /** Saved files for DONE. */
    val files: List<StoredFile> = emptyList(),
)

interface ImageService {
    /** (available, why-not). Unavailable e.g. when no provider key is configured and the free fallback is unreachable. */
    fun available(): Pair<Boolean, String>
    /** Starts a background job and returns its id immediately; progress and results arrive through [events]. */
    fun start(prompt: String, count: Int?, style: String, aspect: String): String
    val events: kotlinx.coroutines.flow.SharedFlow<ImageEvent>
}

/**
 * Everything the core can reach. The app builds one of these in its AppContainer; tests build one from fakes.
 * Optional capabilities are nullable only where Android may genuinely not offer them; most are always present and
 * report `missing` requirements through [ActionResult].
 */
class Services(
    val settings: Settings,
    val clock: JarvisClock = SystemClock,
    val log: JarvisLog = JarvisLog.None,
    val permissions: PermissionChecker,
    val reminders: ReminderStore,
    val reminderScheduler: ReminderScheduler,
    val notes: NoteStore,
    val timers: TimerService,
    val clockApp: ClockApp,
    val apps: AppLauncher,
    val contacts: ContactsGateway,
    val calls: CallGateway,
    val messaging: MessagingGateway,
    val notifications: NotificationGateway,
    val device: DeviceControl,
    val navigator: SystemNavigator,
    val media: MediaGateway,
    val speaker: Speaker,
    val documents: DocumentStore,
    val memory: ConversationMemory,
    val web: WebSearch,
    val weather: WeatherProvider,
    val images: ImageService,
    val control: AssistantControl = AssistantControl.Unavailable,
    /** Optional AI second opinion for misheard contact names (see [ContactNameChecker]); null = not available. */
    val contactChecker: ContactNameChecker? = null,
    /** Location, Walls with Ear, split screen, live location groups and HTTP for nearby search (implemented by the app). */
    val extras: PhoneExtras = PhoneExtras.None,
)

data class GeoFix(val lat: Double, val lon: Double, val accM: Double = 0.0, val atMs: Long = 0L, val src: String = "phone")

/** Phone features that need Android (or the PC link). Every call is honest: it says what happened, or why not. */
interface PhoneExtras {
    /** This phone's position, or (null, reason): location off (the settings screen is opened for the user), permission missing, no fix. */
    suspend fun location(fresh: Boolean = true): Pair<GeoFix?, String>
    /** The paired PC's position (Windows location or by IP), or (null, reason). */
    suspend fun pcLocation(): Pair<GeoFix?, String>
    /** Walls with Ear on this phone: "listen" (hear the PC's microphone here) or "stop". */
    suspend fun ear(action: String): ActionResult
    /** Opens an app next to the current one (split screen) or in a floating window where the phone supports it. */
    suspend fun openSplit(appQuery: String, floating: Boolean): ActionResult
    suspend fun shareLocation(minutes: Int, code: String): ActionResult
    suspend fun stopSharing(): ActionResult
    /** (members: name, lat, lon, at, me) or (empty, reason). */
    suspend fun groupMembers(code: String): Pair<List<Map<String, Any?>>, String>
    val http: com.jarvis.core.net.HttpClient?

    object None : PhoneExtras {
        override suspend fun location(fresh: Boolean) = null to "Location isn't available here."
        override suspend fun pcLocation() = null to "The PC isn't linked."
        override suspend fun ear(action: String) = ActionResult.fail("Walls with Ear isn't available here.")
        override suspend fun openSplit(appQuery: String, floating: Boolean) = ActionResult.fail("Split screen isn't available here.")
        override suspend fun shareLocation(minutes: Int, code: String) = ActionResult.fail("Live location isn't available here.")
        override suspend fun stopSharing() = ActionResult.fail("Live location isn't available here.")
        override suspend fun groupMembers(code: String) = emptyList<Map<String, Any?>>() to "Live location isn't available here."
        override val http: com.jarvis.core.net.HttpClient? = null
    }
}
