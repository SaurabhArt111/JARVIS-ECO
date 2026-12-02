package com.jarvis.core.engine

/**
 * Follow-ups: what "him", "her", "it" and "the 4th one" mean, multi-step requests, WhatsApp-call confirmations and requests that map straight onto one
 * tool. Deterministic (works with any AI or none). The Python twin is JARVIS-Desktop/Backend/core/Followups.py; both are checked against
 * docs/tests/followup_cases.json.
 */
class Followups(private val now: () -> Long = { System.currentTimeMillis() }) {
    data class Item(val title: String, val query: String = title, val url: String = "")

    private var person = "" to 0L
    private var content = "" to 0L
    private var items: Triple<String, List<Item>, Long> = Triple("", emptyList(), 0L)
    private var pending: Triple<String, String, Long> = Triple("", "", 0L)

    private fun fresh(t: Long) = now() - t < TTL_MS

    fun rememberPerson(name: String) {
        val n = name.trim(' ', '.', ',', '!', '?', '"', '\'')
        if (n.isNotEmpty() && n.lowercase() !in setOf("me", "myself", "him", "her", "them", "it", "someone", "everyone")) person = n to now()
    }
    fun rememberContent(text: String) { val t = text.trim(); if (t.length in 2..1500) content = t to now() }
    fun rememberList(kind: String, list: List<Item>) { if (list.isNotEmpty()) items = Triple(kind, list.take(20), now()) }

    fun rememberReply(reply: String) {
        var t = reply.trim()
        if (t.isEmpty() || t.endsWith("?") || t.length < 12) return
        val lines = t.lines()
        if (lines.size > 1 && lines[0].trimEnd().endsWith(":")) t = lines.drop(1).joinToString("\n").trim()
        rememberContent(t.trim().trim('"', '“', '”').trim())
    }

    fun person(): String = if (fresh(person.second)) person.first else ""
    fun content(): String = if (fresh(content.second)) content.first else ""
    fun items(): Pair<String, List<Item>> = if (fresh(items.third)) items.first to items.second else "" to emptyList()

    fun pick(n: Int): Item? {
        val lst = items().second
        if (lst.isEmpty() || n == 0) return null
        val i = if (n < 0) lst.size else n
        return lst.getOrNull(i - 1)
    }

    /** Rewrites references to earlier things into plain requests; unchanged when nothing applies. */
    fun resolve(text: String): String {
        var t = text.trim()
        if (t.isEmpty()) return t
        val who = person()
        SEND_IT.matchEntire(t)?.let { m ->
            if (content().isNotEmpty()) {
                var to = m.groups["to"]?.value?.trim().orEmpty().ifEmpty { who }
                if (to.lowercase() in setOf("him", "her", "them")) to = who
                if (to.isNotEmpty()) {
                    var app = (m.groups["app"]?.value ?: "whatsapp").lowercase().replace(" ", "")
                    if (app == "text" || app == "sms") app = "sms"
                    rememberPerson(to)
                    return "send a $app message to $to saying ${content()}"
                }
            }
        }
        PLAY_NTH.matchEntire(t)?.let { m ->
            val it = pick(ordinal(m.groups["n"]!!.value))
            if (it != null) {
                return when {
                    items().first == "music" -> "play ${it.query.ifEmpty { it.title }}"
                    it.url.isNotEmpty() -> "open ${it.url}"
                    else -> "open ${it.title}"
                }
            }
        }
        if (who.isNotEmpty()) t = PRONOUN.replace(t) { mm -> "${mm.groupValues[1]} $who" }
        return t
    }

    /** "find the best songs of X and play the 4th" -> [("find_songs", "x best songs"), ("pick", "4")], else null. */
    fun split(text: String): List<Pair<String, String>>? {
        val m = FIND_THEN_PLAY.matchEntire(text.trim()) ?: return null
        var q = m.groups["q"]!!.value.trim()
        if (!MUSICY.containsMatchIn(q)) return null
        q = Regex("\\b(?:the\\s+)?(?:best|top|most popular|popular|greatest)\\s+(songs?|tracks?|hits?)\\s+(?:of|by|from)\\s+(.+)", RegexOption.IGNORE_CASE).replace(q) { "${it.groupValues[2]} best ${it.groupValues[1]}" }
        q = Regex("\\b(songs?|tracks?)\\s+(?:of|by|from)\\s+(.+)", RegexOption.IGNORE_CASE).replace(q) { "${it.groupValues[2]} ${it.groupValues[1]}" }
        return listOf("find_songs" to q.trim(), "pick" to ordinal(m.groups["n"]!!.value).toString())
    }

    /** A question to ask before a WhatsApp voice / video call, or "". */
    fun needsConfirmation(text: String): String {
        val t = text.trim()
        if (!CONFIRM.containsMatchIn(t)) return ""
        val video = t.lowercase().contains("video")
        var name = Regex("(?i)\\b(?:please|jarvis|make|place|start|do|a|an|the|whats ?app|wa|video|voice|audio|call|calling|on|with|to|my|phone|now)\\b").replace(t, " ")
        name = Regex("\\s+").replace(name, " ").trim(' ', ',', '.', '!', '?')
        return "Start a WhatsApp ${if (video) "video" else "voice"} call${if (name.isNotEmpty()) " with $name" else ""}? Say yes to call."
    }

    fun ask(question: String, command: String) { pending = Triple(question, command, now()) }

    /** ("yes", command) | ("no", "") | (null, "") = not an answer (the pending question is dropped either way). */
    fun answer(text: String): Pair<String?, String> {
        val (_, cmd, t) = pending
        if (cmd.isEmpty() || now() - t > 60_000) return null to ""
        pending = Triple("", "", 0L)
        val s = text.trim().lowercase()
        if (YES.containsMatchIn(s)) return "yes" to cmd
        if (NO.containsMatchIn(s)) return "no" to ""
        return null to ""
    }

    /** Remembers the person a request is about ("call Rahul") for a later "him" / "her". Returns the name or "". */
    fun noteRequest(text: String): String {
        var pos = 0
        while (true) {
            val m = WHO.find(text, pos) ?: return ""
            val g = m.groups["n"]!!
            val words = g.value.split(Regex("\\s+")).filter { it.isNotEmpty() }
            if (words.first().lowercase() !in NOT_NAME) {
                val n = words.filter { it.lowercase() !in NOT_NAME }.joinToString(" ").ifEmpty { words.first() }
                rememberPerson(n)
                return n
            }
            pos = g.range.first
        }
    }

    /** Requests that map straight onto one tool (no AI needed): (tool, args) or null. Same rules as the desktop. */
    fun direct(text: String): Pair<String, Map<String, Any>>? {
        val t = text.trim()
        if (EAR_OFF.containsMatchIn(t)) return "ear" to mapOf("action" to "stop")
        if (EAR_ON.containsMatchIn(t) && !Regex("\\b(?:music|song|podcast|radio)\\b", RegexOption.IGNORE_CASE).containsMatchIn(t)) return "ear" to mapOf("action" to "listen")
        if (STOP_LOC.containsMatchIn(t)) return "location" to mapOf("action" to "stop_sharing")
        SHARE_LOC.find(t)?.let { m ->
            var n = m.groups["n"]?.value?.toIntOrNull() ?: 60
            if (m.groups["u"]?.value?.lowercase()?.startsWith("h") == true) n *= 60
            return "location" to mapOf("action" to "start_sharing", "minutes" to n)
        }
        if (WHERE_PHONE.containsMatchIn(t)) return "location" to mapOf("action" to "where_is_phone")
        if (WHERE_ME.containsMatchIn(t) && !NEAR.containsMatchIn(t)) return "location" to mapOf("action" to "where_am_i")
        val nearPlace = NEAR_PLACE.find(t)
        val startsFind = Regex("^(?:find|search|show|best|good|cheap|nearest|recommend|suggest|look for)\\b", RegexOption.IGNORE_CASE).containsMatchIn(t)
        if (NEAR.containsMatchIn(t) || (nearPlace != null && startsFind)) {
            val r = RADIUS.find(t)
            val radius = if (r != null) r.groupValues[1].toDouble() * (if (r.groupValues[2].lowercase().startsWith("mile")) 1.609 else 1.0) else 5.0
            var what = FIND.matchEntire(t)?.groups?.get("what")?.value ?: t
            what = NEAR.replace(what, " ")
            what = RADIUS.replace(what, " ")
            if (nearPlace != null) what = what.replace(nearPlace.value.trimEnd(',').trim(), " ")
            what = Regex("\\b(?:from my location|to|of|radius|range|with(?:in)?|in|around|me|my|location|area|a|an|the|good|best|top|nice|price|prices|" +
                "cheap|cheapest|affordable|budget|and|quality|reviews?|rating|ratings)\\b", RegexOption.IGNORE_CASE).replace(what, " ")
            what = Regex("\\s+").replace(what, " ").trim(' ', ',', '.', '?', '!')
            if (what.isEmpty()) return null
            val args = linkedMapOf<String, Any>("what" to what, "radius_km" to Math.round(radius * 10) / 10.0)
            if (Regex("\\b(?:cheap|cheapest|affordable|budget|good price|low price|reasonable)\\b", RegexOption.IGNORE_CASE).containsMatchIn(t)) args["price"] = "cheap"
            if (Regex("\\b(?:nearest|closest)\\b", RegexOption.IGNORE_CASE).containsMatchIn(t)) args["sort"] = "near"
            if (nearPlace != null && !NEAR.containsMatchIn(t)) args["near"] = nearPlace.groups["p"]!!.value.trim()
            return "places" to args
        }
        return null
    }

    companion object {
        const val TTL_MS = 15 * 60_000L
        private val I = RegexOption.IGNORE_CASE
        val ORD = mapOf("first" to 1, "1st" to 1, "one" to 1, "second" to 2, "2nd" to 2, "two" to 2, "third" to 3, "3rd" to 3, "three" to 3, "fourth" to 4, "4th" to 4,
            "four" to 4, "fifth" to 5, "5th" to 5, "five" to 5, "sixth" to 6, "6th" to 6, "six" to 6, "seventh" to 7, "7th" to 7, "seven" to 7, "eighth" to 8,
            "8th" to 8, "eight" to 8, "ninth" to 9, "9th" to 9, "nine" to 9, "tenth" to 10, "10th" to 10, "ten" to 10, "last" to -1)
        private const val ORDW = "(?:\\d{1,2}(?:st|nd|rd|th)?|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|one|two|three|four|five|six|seven|eight|nine|ten|last)"

        fun ordinal(w: String): Int {
            val s = w.lowercase().trim()
            ORD[s]?.let { return it }
            return Regex("^(\\d{1,2})").find(s)?.groupValues?.get(1)?.toInt() ?: 0
        }

        private val PRONOUN = Regex("\\b(call|ring|phone|dial|message|text|sms|whats ?app|ping|tell|inform|remind|email|mail|video call|voice call|send (?:it|this|that) to|forward (?:it|this|that) to)\\s+(him|her|them)\\b", I)
        private val SEND_IT = Regex("^(?:(?:please|now|ok|okay|and|also)\\s+)*(?:send|forward|share)\\s+(?:it|this|that|the (?:message|text|note|answer|reply))" +
            "(?:\\s+to\\s+(?<to>[\\w .'-]+?))?(?:\\s+(?:on|via|over|through|in)\\s+(?<app>whats ?app|telegram|sms|text))?\\s*[.!?]*$", I)
        private val PLAY_NTH = Regex("^(?:(?:please|now|ok|okay|and|then|just)\\s+)*(?:play|open|start|put on|show)\\s+(?:the\\s+)?(?:number\\s+|no\\.?\\s*|#)?(?<n>$ORDW)" +
            "(?:\\s+(?:number|no\\.?))?(?:\\s+(?:one|song|track|video|result|option|place|link))?\\s*[.!?]*$", I)
        private val FIND_THEN_PLAY = Regex("^(?:(?:please|can you|could you|jarvis)\\s+)*(?:find|search(?: for)?|look up|show(?: me)?|get(?: me)?|list)\\s+(?:me\\s+)?(?:the\\s+)?" +
            "(?<q>.+?)\\s*(?:,|\\band\\b|\\bthen\\b|\\band then\\b)+\\s*(?:play|open|start|put on)\\s+(?:the\\s+)?(?:number\\s+|no\\.?\\s*|#)?(?<n>$ORDW)" +
            "(?:\\s+(?:number|no\\.?))?(?:\\s+(?:one|song|track|video|result))?\\s*[.!?]*$", I)
        private val MUSICY = Regex("\\b(songs?|tracks?|music|albums?|hits?|remix(?:es)?|videos?|playlist)\\b", I)
        private val CONFIRM = Regex("\\b(?:whats ?app|wa)\\s+(?:(?:video|voice|audio)\\s+)?call\\b|\\b(?:video|voice|audio)\\s+call\\b.*\\bwhats ?app\\b|\\bcall\\b.*\\bon whats ?app\\b", I)
        private val YES = Regex("^(?:yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|please do|call|start|haan|ha|ji)\\b", I)
        private val NO = Regex("^(?:no|nope|nah|cancel|stop|don't|do not|never mind|nevermind|wait)\\b", I)
        private val WHO = Regex("\\b(?:call|ring|dial|phone|message|text|sms|whats ?app|ping|tell|inform|email|mail|video call|voice call)\\s+(?:to\\s+|with\\s+)?" +
            "(?<n>(?!him\\b|her\\b|them\\b|me\\b|it\\b|my\\b|the\\b|a\\b|an\\b|on\\b|back\\b|someone\\b|everyone\\b)[A-Za-z][\\w'-]*(?:\\s+(?!on\\b|that\\b|saying\\b|and\\b|to\\b|about\\b|at\\b|in\\b|now\\b|please\\b|via\\b)[A-Z][\\w'-]*)?)", I)
        private val NOT_NAME = setOf("whatsapp", "telegram", "video", "voice", "audio", "phone", "mobile", "number", "please", "now", "up", "jarvis", "sms", "message", "call")

        private val EAR_ON = Regex("\\bwalls? with ears?\\b|\\b(?:turn on|switch on|open|start|enable|activate|use)\\b.*\\b(?:phone|mobile|pc|computer|laptop|desktop)(?:'?s)?\\s+(?:mic|microphone)\\b|" +
            "\\b(?:listen|hear)\\s+(?:to\\s+|through\\s+|via\\s+)?(?:my\\s+|the\\s+)?(?:phone|mobile|pc|computer|laptop|desktop)(?:'?s)?(?:\\s+(?:mic|microphone))?\\b", I)
        private val EAR_OFF = Regex("\\b(?:stop|end|turn off|switch off|close|disable)\\s+(?:the\\s+)?(?:listening|walls? with ears?|ear|live (?:mic|audio)|(?:phone|pc|computer|laptop)(?:'?s)?\\s+(?:mic|microphone))\\b", I)
        private val WHERE_PHONE = Regex("\\b(?:locate|track)\\s+(?:my\\s+|the\\s+)?(?:phone|mobile)\\b(?!\\s+(?:number|app|case|charger))|" +
            "\\bwhere(?:'s| is)\\s+(?:my\\s+|the\\s+)?(?:phone|mobile)\\s+(?:located|right now|now)\\b|" +
            "\\b(?:my\\s+|the\\s+)?(?:phone|mobile)(?:'s)?\\s+(?:location|gps|position)\\b|\\blocation of (?:my|the) (?:phone|mobile)\\b", I)
        private val WHERE_ME = Regex("\\b(?:where am i|my (?:current )?location|what(?:'s| is) my location)\\b", I)
        private val SHARE_LOC = Regex("\\b(?:share|send|start sharing)\\s+(?:my\\s+)?(?:live\\s+)?location\\b(?:.*?\\bfor\\s+(?<n>\\d+)\\s*(?<u>min|minutes?|hours?|hrs?|h)\\b)?", I)
        private val STOP_LOC = Regex("\\bstop\\s+(?:sharing\\s+)?(?:my\\s+)?(?:live\\s+)?location\\b", I)
        private val NEAR = Regex("\\b(?:near\\s*(?:by|me)|nearby|around (?:me|here)|close to me|within\\s+\\d+(?:\\.\\d+)?\\s*(?:km|kms|kilomet(?:er|re)s?|miles?)|from my location|in my area)\\b", I)
        private val RADIUS = Regex("(\\d+(?:\\.\\d+)?)\\s*(km|kms|kilomet(?:er|re)s?|miles?)\\b", I)
        private val NEAR_PLACE = Regex("\\bnear\\s+(?!me\\b|by\\b)(?<p>[A-Za-z][\\w .'-]{2,40}?)\\s*(?:$|,|\\bwith\\b|\\bwithin\\b|\\bfor\\b)", I)
        private val FIND = Regex("^(?:(?:please|can you|could you|jarvis|hey jarvis|ok)\\s*,?\\s*)*(?:find|search(?: for)?|look for|show(?: me)?|get(?: me)?|suggest|recommend|which is the|what is the|what's the|list)?\\s*" +
            "(?:me\\s+)?(?:a|an|the|some)?\\s*(?<adj>(?:best|good|top|cheap|cheapest|nearest|closest|affordable|nice)\\s+)*(?<what>.+)$", I)
    }
}
