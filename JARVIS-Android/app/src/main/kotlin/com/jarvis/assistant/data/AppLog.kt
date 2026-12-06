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
        if (tag != "Crash" && reported.size < 20 && reported.add(key)) {           // a crash is queued once, by CrashHandler, as kind "crash"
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
    private const val BATCH_BYTES = 80_000            // per request: also fits a JARVIS Server 2.x (96 KB); v3 takes 4 MB
    @Volatile var lastResult: String = ""
        private set

    fun queue(ctx: Context, kind: String, title: String, stack: String = "", logs: String = "", note: String = "") {
        try {
            val pkg = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
            val install = try { ctx.getSharedPreferences("jarvis_install", Context.MODE_PRIVATE).getString("id", "") ?: "" } catch (_: Exception) { "" }
            val rec = mapOf(
                "app" to "android", "kind" to kind, "title" to title.take(200), "stack" to stack.take(16_000), "logs" to logs.take(20_000), "note" to note.take(2_000),
                "version" to (pkg.versionName ?: ""), "device" to "${android.os.Build.MANUFACTURER} ${android.os.Build.MODEL}",
                "os" to "Android ${android.os.Build.VERSION.RELEASE} (API ${android.os.Build.VERSION.SDK_INT})", "at" to System.currentTimeMillis(),
                "install" to install,
            )
            File(dir(ctx), "${System.currentTimeMillis()}-$kind.json").writeText(com.jarvis.core.json.Json.stringify(rec))
            dir(ctx).listFiles()?.sortedBy { it.name }?.dropLast(40)?.forEach { it.delete() }
        } catch (_: Throwable) { }
    }

    fun pendingCount(ctx: Context): Int = dir(ctx).listFiles { f -> f.name.endsWith(".json") }?.size ?: 0

    /** A report trimmed to fit [limit] bytes of JSON: logs and stack lose their OLDEST part first (the end is what matters). */
    private fun shrink(r: Map<String, Any?>, limit: Int): Map<String, Any?> {
        val m = r.toMutableMap()
        for ((key, keep) in listOf("logs" to 8_000, "stack" to 8_000, "logs" to 2_000, "stack" to 3_000, "logs" to 0)) {
            if (com.jarvis.core.json.Json.stringify(m).length <= limit) break
            val v = m[key]?.toString().orEmpty()
            m[key] = if (keep == 0) "" else if (v.length > keep) "…" + v.takeLast(keep) else v
        }
        return m
    }

    /**
     * Sends what is queued, in batches of at most [BATCH_BYTES]. Returns the number accepted (0: no server set, switched off, offline - the files stay queued).
     * v1.2 sent up to 20 reports with logs in ONE request (~700 KB): JARVIS Server 2.x refused anything over 96 KB by cutting the connection,
     * so nothing was ever delivered. A batch answered with 413 is split, and a single report that is still too big is trimmed.
     */
    suspend fun upload(ctx: Context, http: com.jarvis.core.net.HttpClient, serverUrl: String, token: String, enabled: Boolean): Int {
        if (!enabled) return 0
        val base = com.jarvis.core.link.LocationGroups.serverBase(serverUrl)
        if (base.isEmpty()) return 0
        val files = dir(ctx).listFiles { f -> f.name.endsWith(".json") }?.sortedBy { it.name }?.take(40).orEmpty()
        if (files.isEmpty()) { lastResult = "nothing queued"; return 0 }
        val items = files.mapNotNull { f -> com.jarvis.core.json.Json.parseObjectOrNull(f.readText())?.let { f to shrink(it, BATCH_BYTES - 200) } ?: run { f.delete(); null } }
        val headers = mutableMapOf("Content-Type" to "application/json")
        if (token.isNotEmpty()) headers["X-Jarvis-Token"] = token
        val queue = ArrayDeque<List<Pair<File, Map<String, Any?>>>>()
        var cur = ArrayList<Pair<File, Map<String, Any?>>>(); var size = 0
        for (it in items) {
            val n = com.jarvis.core.json.Json.stringify(it.second).length
            if (cur.isNotEmpty() && (size + n > BATCH_BYTES || cur.size >= 8)) { queue.add(cur); cur = ArrayList(); size = 0 }
            cur.add(it); size += n
        }
        if (cur.isNotEmpty()) queue.add(cur)
        var sent = 0
        while (queue.isNotEmpty()) {
            val batch = queue.removeFirst()
            val r = try {
                http.execute(com.jarvis.core.net.HttpRequest("$base/api/report", "POST", headers, com.jarvis.core.json.Json.stringify(mapOf("reports" to batch.map { it.second })), 20_000))
            } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) {
                lastResult = "not reachable (${e.message ?: e.javaClass.simpleName})"; break
            }
            when {
                r.ok -> { batch.forEach { it.first.delete() }; sent += batch.size }
                r.status == 413 && batch.size > 1 -> { val h = batch.size / 2; queue.addFirst(batch.subList(h, batch.size)); queue.addFirst(batch.subList(0, h)) }
                r.status == 413 -> { val small = shrink(batch[0].second, 20_000); if (small != batch[0].second) queue.addFirst(listOf(batch[0].first to small)) else batch[0].first.delete() }
                else -> { lastResult = when (r.status) { 401 -> "the server wants a report token"; 403 -> "this phone is blocked on the server"; 429 -> "the server asked to slow down"; else -> "HTTP ${r.status}" }; break }
            }
        }
        if (queue.isEmpty()) lastResult = "sent $sent"
        return sent
    }

    /**
     * Crashes the Java handler never sees - native crashes (sherpa-onnx, audio drivers), ANRs and the system killing JARVIS for memory - are read from
     * Android's own exit history (API 30+) at the next start and queued as reports, with the tombstone / ANR trace when Android provides one.
     */
    fun collectExitReasons(ctx: Context) {
        if (android.os.Build.VERSION.SDK_INT < 30) return
        try {
            val am = ctx.getSystemService(android.app.ActivityManager::class.java) ?: return
            val prefs = ctx.getSharedPreferences("jarvis_crash", Context.MODE_PRIVATE)
            val seen = prefs.getLong("exit_seen", 0L)
            var newest = seen
            for (e in am.getHistoricalProcessExitReasons(ctx.packageName, 0, 10)) {
                if (e.timestamp <= seen) continue
                newest = maxOf(newest, e.timestamp)
                val kind = when (e.reason) {
                    android.app.ApplicationExitInfo.REASON_CRASH_NATIVE -> "crash"
                    android.app.ApplicationExitInfo.REASON_ANR -> "anr"
                    android.app.ApplicationExitInfo.REASON_LOW_MEMORY -> "restart"
                    else -> null
                } ?: continue
                val title = when (e.reason) {
                    android.app.ApplicationExitInfo.REASON_CRASH_NATIVE -> "Native crash in ${e.processName}"
                    android.app.ApplicationExitInfo.REASON_ANR -> "Not responding (ANR) in ${e.processName}"
                    else -> "Stopped by Android for memory (${e.processName})"
                }
                val trace = try {
                    e.traceInputStream?.use { s -> s.readBytes().let { b -> if (e.reason == android.app.ApplicationExitInfo.REASON_ANR) String(b).take(16_000) else "tombstone: ${b.size} bytes (protobuf)" } }
                } catch (_: Exception) { null }.orEmpty()
                queue(ctx, kind, title, "${e.description ?: ""}\nstatus ${e.status}, importance ${e.importance}, pss ${e.pss / 1024} MB, rss ${e.rss / 1024} MB\n$trace".trim())
            }
            if (newest > seen) prefs.edit().putLong("exit_seen", newest).apply()
        } catch (_: Throwable) { }
    }
}
