package com.jarvis.assistant.platform

import android.content.Context
import android.provider.CallLog
import android.provider.ContactsContract
import android.provider.ContactsContract.CommonDataKinds.Phone
import com.jarvis.core.contacts.ContactMatcher
import com.jarvis.core.model.Requirement
import com.jarvis.core.ports.ContactMatch
import com.jarvis.core.ports.ContactNumber
import com.jarvis.core.ports.ContactSearch
import com.jarvis.core.ports.ContactsGateway
import com.jarvis.core.ports.PermissionChecker
import com.jarvis.core.util.JarvisLog
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Looks people up in the device address book (READ_CONTACTS). Matching rules (case, accents, nicknames, near-misses, "exact wins") live in core.contacts.ContactMatcher,
 * which is unit-tested; this class only reads the rows. Contacts are searched on the phone and are never uploaded; the log records counts, not names.
 */
class AndroidContactsGateway(context: Context, private val permissions: PermissionChecker, private val log: JarvisLog = JarvisLog.None) : ContactsGateway {
    private val resolver = context.applicationContext.contentResolver
    private val res = context.applicationContext.resources

    private class Person(val id: String, var name: String, val numbers: MutableList<ContactNumber> = ArrayList())

    private fun callLogAllowed() = context.applicationContext.checkSelfPermission(android.Manifest.permission.READ_CALL_LOG) == android.content.pm.PackageManager.PERMISSION_GRANTED
    private val context = context.applicationContext

    /** Calls per number (last 10 digits) over 90 days; empty without the call-log permission. Cached for 10 minutes. */
    @Volatile private var freqCache: Pair<Long, Map<String, Int>>? = null
    private fun frequencies(): Map<String, Int> {
        freqCache?.let { (at, m) -> if (System.currentTimeMillis() - at < 600_000) return m }
        if (!callLogAllowed()) return emptyMap()
        val out = HashMap<String, Int>()
        try {
            val since = System.currentTimeMillis() - 90L * 86_400_000
            resolver.query(android.provider.CallLog.Calls.CONTENT_URI, arrayOf(android.provider.CallLog.Calls.NUMBER),
                "${android.provider.CallLog.Calls.DATE} > ?", arrayOf(since.toString()), null)?.use { c ->
                var n = 0
                while (c.moveToNext() && n < 20_000) { n++; val k = c.getString(0)?.filter { it.isDigit() }?.takeLast(10) ?: continue; if (k.length >= 6) out[k] = (out[k] ?: 0) + 1 }
            }
        } catch (_: Exception) { }
        freqCache = System.currentTimeMillis() to out
        return out
    }

    override suspend fun callStats(days: Int): com.jarvis.core.ports.CallStats? = withContext(Dispatchers.IO) {
        if (!callLogAllowed()) return@withContext null
        data class Acc(var name: String, val number: String, var calls: Int = 0, var inc: Int = 0, var out: Int = 0, var missed: Int = 0, var sec: Long = 0, var last: Long = 0)
        val map = LinkedHashMap<String, Acc>()
        var total = 0; var missed = 0; var secs = 0L
        try {
            val since = System.currentTimeMillis() - days * 86_400_000L
            resolver.query(CallLog.Calls.CONTENT_URI, arrayOf(CallLog.Calls.NUMBER, CallLog.Calls.CACHED_NAME, CallLog.Calls.TYPE, CallLog.Calls.DURATION, CallLog.Calls.DATE),
                "${CallLog.Calls.DATE} > ?", arrayOf(since.toString()), "${CallLog.Calls.DATE} DESC")?.use { c ->
                while (c.moveToNext() && total < 20_000) {
                    val num = c.getString(0)?.trim().orEmpty(); val key = num.filter { it.isDigit() }.takeLast(10)
                    if (key.isEmpty()) continue
                    val a = map.getOrPut(key) { Acc(c.getString(1)?.takeIf { it.isNotBlank() } ?: num, num) }
                    val type = c.getInt(2); val d = c.getLong(3)
                    a.calls++; total++; a.sec += d; secs += d; if (a.last == 0L) a.last = c.getLong(4)
                    when (type) { CallLog.Calls.INCOMING_TYPE -> a.inc++; CallLog.Calls.OUTGOING_TYPE -> a.out++; CallLog.Calls.MISSED_TYPE, CallLog.Calls.REJECTED_TYPE -> { a.missed++; missed++ } }
                }
            }
        } catch (e: Exception) { return@withContext null }
        com.jarvis.core.ports.CallStats(days, map.values.sortedByDescending { it.calls }.take(15).map { com.jarvis.core.ports.CallStat(it.name, it.number, it.calls, it.inc, it.out, it.missed, it.sec, it.last) }, total, missed, secs)
    }

    override suspend fun search(name: String, limit: Int): ContactSearch = withContext(Dispatchers.IO) {
        if (!permissions.isGranted(Requirement.CONTACTS)) return@withContext ContactSearch(emptyList(), listOf(Requirement.CONTACTS))
        if (name.isBlank()) return@withContext ContactSearch(emptyList())
        try {
            val people = LinkedHashMap<String, Person>()
            val cols = arrayOf(Phone.CONTACT_ID, Phone.DISPLAY_NAME, Phone.NUMBER, Phone.TYPE, Phone.LABEL, ContactsContract.Data.IS_SUPER_PRIMARY, ContactsContract.Data.IS_PRIMARY)
            resolver.query(Phone.CONTENT_URI, cols, null, null, null)?.use { c ->
                var rows = 0
                while (c.moveToNext() && rows < 50_000) {
                    rows++
                    val id = c.getString(0) ?: continue
                    val display = c.getString(1) ?: continue
                    val number = c.getString(2)?.trim().orEmpty()
                    if (number.isEmpty()) continue
                    val label = try { Phone.getTypeLabel(res, c.getInt(3), c.getString(4)).toString() } catch (_: Exception) { "" }
                    val primary = c.getInt(5) != 0 || c.getInt(6) != 0
                    val p = people.getOrPut(id) { Person(id, display) }
                    val digits = number.filter { it.isDigit() }
                    if (p.numbers.none { it.number.filter { ch -> ch.isDigit() } == digits }) p.numbers.add(ContactNumber(number, label, primary))
                }
            }
            val all = people.values.map { it.id to it.name }
            // v1.4.2: how often each person is called (call log, if allowed) - close matches are ordered by it, and a misheard name goes to the
            // sound-alike you call far more than anyone else
            val freq = frequencies()
            fun callsOf(p: Person) = p.numbers.sumOf { n -> freq[n.number.filter { it.isDigit() }.takeLast(10)] ?: 0 }
            var ranked = ContactMatcher.rank(name, all, limit)
            if (freq.isNotEmpty() && ranked.size > 1) {
                val top = ranked.first().score
                val (close, rest) = ranked.partition { top - it.score < 0.12 }
                ranked = close.sortedByDescending { r -> people[r.id]?.let { callsOf(it) } ?: 0 } + rest
            }
            var matches = ranked.mapNotNull { r -> people[r.id]?.let { ContactMatch(it.id, it.name, it.numbers.toList()) } }
            var best = ranked.firstOrNull()?.score ?: 0.0
            // not sure yet: also hand back the contacts that merely sound like it, for the "did you mean" question / the AI's second opinion (names only)
            var suggestions = if (best >= 0.9) emptyList() else
                ContactMatcher.shortlist(name, all, 8).mapNotNull { r -> people[r.id]?.let { ContactMatch(it.id, it.name, it.numbers.toList()) } }
            if (best < 0.9 && suggestions.isNotEmpty() && freq.isNotEmpty()) {
                val byCalls = suggestions.map { s -> s to (people[s.id]?.let { callsOf(it) } ?: 0) }.sortedByDescending { it.second }
                val first = byCalls[0]; val second = byCalls.getOrNull(1)?.second ?: 0
                if (first.second >= 6 && first.second >= second * 3) {
                    log.i("Contacts", "misheard name resolved to the most-called sound-alike (${first.second} calls)")
                    matches = listOf(first.first) + matches.filter { it.id != first.first.id }
                    best = 0.9; suggestions = emptyList()
                }
            }
            log.i("Contacts", "searched ${people.size} contacts -> ${matches.size} match(es), ${suggestions.size} sound-alike(s)")
            ContactSearch(matches, bestScore = best, suggestions = suggestions)
        } catch (e: SecurityException) {
            ContactSearch(emptyList(), listOf(Requirement.CONTACTS))
        } catch (e: Exception) {
            log.w("Contacts", "lookup failed (${e.javaClass.simpleName})")
            ContactSearch(emptyList(), error = "I couldn't read your contacts just now.")
        }
    }
}
