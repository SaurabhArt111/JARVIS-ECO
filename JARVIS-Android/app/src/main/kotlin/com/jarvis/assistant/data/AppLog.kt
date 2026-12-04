package com.jarvis.assistant.data

import android.content.Context
import android.util.Log
import com.jarvis.core.util.JarvisLog
import com.jarvis.core.util.LogRedactor
import kotlinx.coroutines.CoroutineExceptionHandler
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Logcat + a small rotating private log file (256 KB x 2), with every line passed through [LogRedactor] first. The file never leaves the device unless the
 * user chooses "Share diagnostics" (which shows exactly what will be shared). No crash-reporting service is used or configured: [CrashHandler] only writes
 * a local record.
 */
class AppLog(context: Context, private val debug: Boolean = false) : JarvisLog {
    private val appCtx = context.applicationContext
    private val reported = java.util.Collections.synchronizedSet(HashSet<String>())
    private val dir = File(context.applicationContext.filesDir, "logs").apply { mkdirs() }
    private val file = File(dir, "jarvis.log")
    private val old = File(dir, "jarvis.log.1")
    private val lock = Any()
    private val fmt = SimpleDateFormat("MM-dd HH:mm:ss.SSS", Locale.US)

    override fun d(tag: String, msg: String) { if (debug) write('D', tag, msg, null) }
    override fun i(tag: String, msg: String) = write('I', tag, msg, null)
    override fun w(tag: String, msg: String, t: Throwable?) = write('W', tag, msg, t)
    override fun e(tag: String, msg: String, t: Throwable?) {
        write('E', tag, msg, t)
        // v1.1: errors go to the JARVIS Server too (once per kind per run, at most 20 per run), not only crashes.
        val key = tag + "|" + msg.take(60) + "|" + (t?.javaClass?.name ?: "")
        if (reported.size < 20 && reported.add(key)) {
            val stack = t?.let { e -> (listOf(e.javaClass.name) + e.stackTrace.take(25).map { "    at $it" }).joinToString("\n") }.orEmpty()
            CrashReporter.queue(appCtx, "error", "$tag: ${LogRedactor.redact(msg).take(150)}", stack, LogRedactor.redact(readTail(8 * 1024), 8_000))
        }
    }

    private fun write(level: Char, tag: String, msg: String, t: Throwable?) {
        val clean = LogRedactor.redact(msg)
        val line = if (t == null) clean else clean + " [" + t.javaClass.simpleName + "]"   // exception MESSAGES can contain user text; the class name cannot
        when (level) {
            'D' -> Log.d(tag, line); 'I' -> Log.i(tag, line); 'W' -> Log.w(tag, line); else -> Log.e(tag, line)
        }
        try {
            synchronized(lock) {
                if (file.length() > MAX_BYTES) { old.delete(); file.renameTo(old) }
                file.appendText("${fmt.format(Date())} $level/$tag: $line\n")
            }
        } catch (_: Exception) { /* logging must never crash the app */ }
    }

    /** The last [maxBytes] of the log (older file first), for the diagnostics screen. */
    fun readTail(maxBytes: Int = 64 * 1024): String = synchronized(lock) {
        try {
            val all = (if (old.exists()) old.readText() else "") + (if (file.exists()) file.readText() else "")
            if (all.length > maxBytes) all.takeLast(maxBytes) else all
        } catch (e: Exception) { "" }
    }

    fun clear() = synchronized(lock) { file.delete(); old.delete() }

    /** Uncaught exceptions inside coroutines launched with this handler are logged instead of crashing the process. */
    val coroutineHandler = CoroutineExceptionHandler { _, e -> this.e("Coroutine", "uncaught ${e.javaClass.simpleName}", e) }

    private companion object { const val MAX_BYTES = 256 * 1024L }
}

/**
 * Crash safety net:
 *  1. writes `crash/last_crash.txt` (time, thread, exception classes, stack frames - never exception messages, which can contain user text) and a JSON report
 *     in `crash/reports/` for your JARVIS Server's admin panel (sent on the next start, see [CrashReporter]);
 *  2. arms an automatic restart of what was running (the wake-word listener, the PC link, the island) through the alarm service, which lives outside this
 *     process - unless JARVIS crashed 3 times within 10 minutes, then it stays down instead of looping;
 *  3. hands over to the previous handler, so Android still shows its normal behaviour.
 */
object CrashHandler {
    @Volatile var restartHook: ((Context) -> Unit)? = null

    fun install(context: Context, log: AppLog) {
        val app = context.applicationContext
        val dir = File(app.filesDir, "crash").apply { mkdirs() }
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, t ->
            try {
                val sw = StringWriter()
                PrintWriter(sw).use { p ->
                    p.println("JARVIS crash record")
                    p.println("time: ${Date()}")
                    p.println("thread: ${thread.name}")
                    var c: Throwable? = t
                    var depth = 0
                    while (c != null && depth < 4) {
                        p.println((if (depth == 0) "exception: " else "caused by: ") + c.javaClass.name)
                        c.stackTrace.take(40).forEach { p.println("    at $it") }
                        c = c.cause; depth++
                    }
                }
                val text = LogRedactor.redact(sw.toString(), 12_000)
                File(dir, "last_crash.txt").writeText(text)
                log.e("Crash", "uncaught ${t.javaClass.simpleName} on ${thread.name} — record saved", t)
                CrashReporter.queue(app, "crash", "${t.javaClass.simpleName} on ${thread.name}", text, LogRedactor.redact(log.readTail(16 * 1024), 16_000))
                if (recentCrashes(dir) <= 3) restartHook?.invoke(app) else log.w("Crash", "3 crashes in 10 minutes - not restarting automatically")
            } catch (_: Throwable) { /* never mask the original crash */ }
            previous?.uncaughtException(thread, t)
        }
    }

    /** Records this crash's time and returns how many happened in the last 10 minutes. */
    private fun recentCrashes(dir: File): Int {
        val f = File(dir, "times.txt")
        val now = System.currentTimeMillis()
        val times = (try { f.readLines().mapNotNull { it.trim().toLongOrNull() } } catch (e: Exception) { emptyList() }).filter { now - it < 10 * 60_000L } + now
        try { f.writeText(times.joinToString("\n")) } catch (_: Exception) { }
        return times.size
    }

    private fun record(context: Context) = File(File(context.applicationContext.filesDir, "crash"), "last_crash.txt")

    /** The record of an unreported crash, or null. */
    fun pending(context: Context): String? = try { record(context).takeIf { it.exists() }?.readText() } catch (e: Exception) { null }

    fun dismiss(context: Context) { try { record(context).delete() } catch (_: Exception) { } }
}

/**
 * Reports for the JARVIS Server admin panel (`POST /api/report`): crashes (queued by [CrashHandler]), "Report a problem" from Settings, and restarts.
 * Queued as files and sent when the Link server address is set and "Send crash reports" is on. Only redacted text leaves the phone.
 */
object CrashReporter {
    private fun dir(ctx: Context) = File(ctx.applicationContext.filesDir, "crash/reports").apply { mkdirs() }

    fun queue(ctx: Context, kind: String, title: String, stack: String = "", logs: String = "", note: String = "") {
        try {
            val pkg = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
            val rec = mapOf(
                "app" to "android", "kind" to kind, "title" to title.take(200), "stack" to stack.take(16_000), "logs" to logs.take(20_000), "note" to note.take(2_000),
                "version" to (pkg.versionName ?: ""), "device" to "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}",
                "os" to "Android ${android.os.Build.VERSION.RELEASE} (API ${android.os.Build.VERSION.SDK_INT})", "at" to System.currentTimeMillis(),
            )
            File(dir(ctx), "${System.currentTimeMillis()}-$kind.json").writeText(com.jarvis.core.json.Json.stringify(rec))
            dir(ctx).listFiles()?.sortedBy { it.name }?.dropLast(30)?.forEach { it.delete() }
        } catch (_: Throwable) { }
    }

    fun pendingCount(ctx: Context): Int = dir(ctx).listFiles { f -> f.name.endsWith(".json") }?.size ?: 0

    /** Sends what is queued. Returns the number accepted (0: no server set, switched off, offline - the files stay queued). */
    suspend fun upload(ctx: Context, http: com.jarvis.core.net.HttpClient, serverUrl: String, token: String, enabled: Boolean): Int {
        if (!enabled) return 0
        val base = com.jarvis.core.link.LocationGroups.serverBase(serverUrl)
        if (base.isEmpty()) return 0
        val files = dir(ctx).listFiles { f -> f.name.endsWith(".json") }?.sortedBy { it.name }?.take(20).orEmpty()
        if (files.isEmpty()) return 0
        val reports = files.mapNotNull { com.jarvis.core.json.Json.parseObjectOrNull(it.readText()) }
        val headers = mutableMapOf("Content-Type" to "application/json")
        if (token.isNotEmpty()) headers["X-Jarvis-Token"] = token
        return try {
            val r = http.execute(com.jarvis.core.net.HttpRequest("$base/api/report", "POST", headers, com.jarvis.core.json.Json.stringify(mapOf("reports" to reports)), 15_000))
            if (r.ok) { files.forEach { it.delete() }; files.size } else 0
        } catch (e: Exception) { 0 }
    }
}
