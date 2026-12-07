package com.jarvis.core.link

/**
 * Which device should do this? (docs/LINK_PROTOCOL.md §8). Same rules and test table (docs/tests/handoff_cases.json) as Desktop's
 * Backend/link/handoff.py.
 *
 *     route("snap chrome left", here = "android")      -> Route("pc", "snap chrome left", "capability")
 *     route("open vs code on my computer", "android")  -> Route("pc", "open vs code", "explicit")
 */
object Handoff {
    data class Route(val target: String, val text: String, val reason: String = "", val tool: String = "")

    private val I = setOf(RegexOption.IGNORE_CASE)
    private const val PHONE_WORDS = "(?:phone|mobile|android|cell ?phone|smartphone)"
    private const val PC_WORDS = "(?:pc|computer|laptop|desktop|windows)"
    private val ON_PHONE = Regex("(?:^|[\\s,])(?:on|from|using|via|in)\\s+(?:my\\s+|the\\s+)?$PHONE_WORDS\\b[\\s,]*", I)
    private val ON_PC = Regex("(?:^|[\\s,])(?:on|from|using|via|in)\\s+(?:my\\s+|the\\s+)?$PC_WORDS\\b[\\s,]*", I)
    // v1.4.1: the device as the one spoken to - "desktop jarvis off mic", "PC Jarvis, lock", "tell my phone to ring" (same as Desktop's handoff.py)
    private val TO_PHONE = Regex("^\\W*(?:(?:hey|ok|okay)\\s+)?(?:(?:tell|ask)\\s+(?:my\\s+|the\\s+)?$PHONE_WORDS(?:\\s+jarvis)?\\s+to\\s+|(?:my\\s+|the\\s+)?$PHONE_WORDS(?:'s)?\\s+jarvis[,:\\s]+)", I)
    private val TO_PC = Regex("^\\W*(?:(?:hey|ok|okay)\\s+)?(?:(?:tell|ask)\\s+(?:my\\s+|the\\s+)?$PC_WORDS(?:\\s+jarvis)?\\s+to\\s+|(?:my\\s+|the\\s+)?$PC_WORDS(?:'s)?\\s+jarvis[,:\\s]+)", I)
    private const val VIDEO = "(?:zoom|meet|google meet|teams|microsoft teams|skype|discord|whatsapp video)"

    private const val POLITE = "^(?:(?:please|can you|could you|would you|will you|jarvis|hey jarvis|ok|okay|now|just)[\\s,]+)*"
    private val PHONE_ONLY = listOf(
        POLITE + "(?:call|dial|ring up|phone)\\s+(?!me\\b)(?!.*\\b(?:on|via|using|with|in|through)\\s+$VIDEO\\b)\\S",
        POLITE + "(?:make|place|start|do|give)\\s+(?:a\\s+)?(?:phone\\s+|voice\\s+|quick\\s+)?call\\s+(?:to|with|for)\\s+(?!.*\\b$VIDEO\\b)\\S",
        POLITE + "give\\s+\\S+(?:\\s+\\S+)?\\s+a\\s+(?:call|ring)\\b",
        "\\bwhats ?app\\s+(?:voice\\s+|video\\s+|audio\\s+)?call",
        "\\b(?:video|voice|audio)\\s+call\\s+.*\\bon\\s+whats ?app\\b",
        "\\bcall\\s+.*\\bon\\s+whats ?app\\b",
        POLITE + "(?:send\\s+(?:an?\\s+)?)?(?:sms|text message|text)\\s+\\S",
        "\\bsms\\b",
        "^(?:please\\s+)?(?:answer|pick up|accept|reject|decline|end)\\s+(?:the\\s+|this\\s+)?(?:call|phone)\\b",
        "^(?:please\\s+)?hang up\\b",
        "\\b(?:flash ?light|torch)\\b",
        "\\bread\\s+(?:out\\s+)?(?:my\\s+)?(?:notifications|messages|texts)\\b",
        "\\b(?:phone|mobile)(?:'s)?\\s+(?:battery|notifications|volume|storage)\\b",
    ).map { Regex(it, I) }
    private val RING = Regex("\\b(?:find|ring|locate|where(?:'s| is)|lost)\\s+my\\s+(?:phone|mobile)\\b", I)
    private val PC_ONLY = listOf(
        "\\b(?:snap|side by side|next to each other|minimi[sz]e|maximi[sz]e)\\b",
        "\\b(?:second|other|external|main|primary|left|right)\\s+(?:display|monitor)\\b",
        "^(?:please\\s+)?(?:type|press|hit)\\s+\\S",
        "^(?:please\\s+)?(?:lock|sleep|shut ?down|turn off|restart|reboot|log ?off|log out of|sign out of|hibernate)\\s+(?:the\\s+|my\\s+)?$PC_WORDS\\b",
        "^(?:please\\s+)?(?:close|quit|exit|kill)\\s+\\S",
        "\\b$PC_WORDS(?:'s)?\\s+(?:volume|brightness|battery|screen|stats|specs|cpu|ram|memory|storage|disk|gpu)\\b",
        "\\b(?:cpu|gpu|ram)\\s+usage\\b",
    ).map { Regex(it, I) }

    // Barndoor protocol (the phone seals / opens the PC). Same phrases as Desktop's FastBrain.
    private const val BAND = "(?:barn\\s?doo?r|bhan?doo?r|bandoo?r|bhandor|bandor)(?:\\s+protocol)?"
    private val BAND_ON = Regex("^\\W*(?:(?:hey|ok|okay)\\s+)?(?:jarvis[,\\s]+)?(?:please\\s+)?(?:(?:activate|start|enable|engage|initiate|run|turn on|trigger)\\s+(?:the\\s+)?$BAND" +
        "|$BAND\\s+(?:on|now|activate)|lock\\s+(?:my\\s+|the\\s+)?$PC_WORDS\\s+(?:with|using|by)\\s+(?:the\\s+)?$BAND)\\W*$", I)
    private val BAND_OFF = Regex("^\\W*(?:(?:hey|ok|okay)\\s+)?(?:jarvis[,\\s]+)?(?:please\\s+)?(?:(?:deactivate|stop|disable|end|cancel|turn off|release|lift)\\s+(?:the\\s+)?$BAND" +
        "|$BAND\\s+off|unlock\\s+(?:my\\s+|the\\s+)?$PC_WORDS(?:\\s+(?:from|with)\\s+(?:the\\s+)?$BAND)?)\\W*$", I)
    private val BAND_ASK = Regex("^\\W*(?:is|has)\\s+(?:my\\s+|the\\s+)?(?:$PC_WORDS|$BAND)\\s+(?:still\\s+)?(?:locked|sealed|active|on)\\W*$", I)

    /** "lock" / "unlock" / "status" for a Barndoor phrase, else null. */
    fun bandoorAction(text: String): String? = when {
        BAND_ON.matches(text.trim()) -> "lock"
        BAND_OFF.matches(text.trim()) -> "unlock"
        BAND_ASK.matches(text.trim()) -> "status"
        else -> null
    }

    private fun strip(rx: Regex, text: String): String {
        val out = rx.replaceFirst(text, " ").replace(Regex("\\s{2,}"), " ").trim(' ', ',')
        return out.ifEmpty { text }
    }

    /** [here] = "android" or "desktop". */
    fun route(text: String, here: String): Route {
        val t = text.trim()
        val other = if (here == "desktop") "phone" else "pc"
        val me = if (here == "desktop") "pc" else "phone"
        if (here == "desktop" && RING.containsMatchIn(t)) return Route("phone", t, "capability", "ring")
        for ((rx, target) in listOf(TO_PHONE to "phone", TO_PC to "pc")) {
            val m = rx.find(t) ?: continue
            val out = t.removeRange(m.range).trim(' ', ',').ifEmpty { t }
            return Route(if (target == me) "local" else target, out, "explicit")
        }
        if (ON_PHONE.containsMatchIn(t)) return Route(if (me == "phone") "local" else "phone", strip(ON_PHONE, t), "explicit")
        if (ON_PC.containsMatchIn(t)) return Route(if (me == "pc") "local" else "pc", strip(ON_PC, t), "explicit")
        val rules = if (here == "desktop") PHONE_ONLY else PC_ONLY
        if (rules.any { it.containsMatchIn(t) }) return Route(other, t, "capability")
        return Route("local", t)
    }
}
