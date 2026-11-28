package com.jarvis.core.brain

import com.jarvis.core.brain.Vault.Companion.norm
import java.time.LocalDate

/**
 * Writing and reading memory with plain rules (docs/BRAIN.md §3-4): no AI needed, so it works offline. The same rules and test table
 * (docs/tests/brain_cases.json) as Desktop's Backend/brain/capture.py.
 */
class Capture(private val v: Vault, private val today: () -> LocalDate = { LocalDate.now() }) {

    data class Captured(val kind: String, val reply: String, val notes: List<String> = emptyList(), val actions: Map<String, String> = emptyMap())

    companion object {
        val RELATIONS: Map<String, List<String>> = linkedMapOf(
            "mom" to listOf("mom", "mother", "mum", "mummy", "mommy", "maa", "mama"),
            "dad" to listOf("dad", "father", "papa", "daddy", "pitaji"),
            "brother" to listOf("brother", "bro", "bhai"),
            "sister" to listOf("sister", "sis", "didi"),
            "wife" to listOf("wife"), "husband" to listOf("husband"), "son" to listOf("son"), "daughter" to listOf("daughter"),
            "girlfriend" to listOf("girlfriend"), "boyfriend" to listOf("boyfriend"), "partner" to listOf("partner"),
            "best friend" to listOf("best friend", "bestie"), "friend" to listOf("friend"),
            "boss" to listOf("boss"), "manager" to listOf("manager"), "colleague" to listOf("colleague", "coworker", "co-worker"),
            "uncle" to listOf("uncle"), "aunt" to listOf("aunt", "aunty", "auntie"), "cousin" to listOf("cousin"),
            "grandmother" to listOf("grandmother", "grandma", "granny", "nani", "dadi"), "grandfather" to listOf("grandfather", "grandpa", "nana", "dada"),
            "teacher" to listOf("teacher"), "doctor" to listOf("doctor"), "roommate" to listOf("roommate", "flatmate"), "neighbour" to listOf("neighbour", "neighbor"),
        )
        private val REL_WORDS = RELATIONS.values.flatten().toSet().sortedByDescending { it.length }
        val REL = "(" + REL_WORDS.joinToString("|") + ")"          // letters, spaces and one hyphen: nothing to escape
        private val CANON = RELATIONS.flatMap { (k, ws) -> ws.map { it to k } }.toMap()

        val NOT_NAME = ("a an the my your his her our their this that it its so very not really just also coming going here there busy sick home " +
            "ill fine good bad late early away out back at in on to from with for of and or but is was be been being hungry tired angry happy sad " +
            "calling waiting working sleeping online offline gone dead alive okay ok sure yes no maybe who what where when which how why whose whom").split(" ").toSet()
        val SECRET = Regex(
            "\\b(?:passwords?|passcodes?|passwd|pins?|pin codes?|otps?|one time passwords?|cvv|cvc|security codes?|card numbers?|credit cards?|" +
                "debit cards?|bank account(?: number)?|account numbers?|ifsc|aadhaa?r|ssn|social security)\\b", RegexOption.IGNORE_CASE,
        )
        private const val ATTRS = "favou?rite \\w+(?: \\w+)?|birthday|anniversary|nickname|email(?: address)?|blood (?:group|type)|job|profession|company|office|workplace|" +
            "home ?town|city|allerg(?:y|ies)|diet|shoe size"
        const val VERBS = "open|close|launch|start|stop|play|pause|resume|set|turn|switch|mute|unmute|lock|send|call|text|message|show|put|take|enable|disable|" +
            "remind|search|increase|decrease|raise|lower|minimi[sz]e|maximi[sz]e|snap|go|read|tell|dim|brighten"
        private const val NAME = "([a-z][a-z.'\\-]*(?:\\s+[a-z][a-z.'\\-]*){0,2})"
        private val I = setOf(RegexOption.IGNORE_CASE)

        private val RX_FORGET = Regex("^(?:please\\s+)?forget\\b", I)
        private val RX_REMEMBER = Regex("^(?:please\\s+)?(?:remember|keep in mind)\\s+(?:that\\s+)?(?!to\\s)(.+)$", I)
        private val RX_REL_A = Regex("^$NAME\\s+is\\s+my\\s+$REL$", I)
        private val RX_REL_B = Regex("^my\\s+$REL(?:'s|s)?(?:\\s+name)?\\s+is\\s+(?:called\\s+)?$NAME$", I)
        private val RX_ATTR = Regex("^my\\s+($ATTRS)\\s+(?:is|are)\\s+(.+)$", I)
        private val RX_CALL_ME = Regex("^(?:please\\s+)?(call me|my name is)\\s+(.+)$", I)
        private val RX_PERSON_FACT = Regex("^$NAME\\s+(lives in|lives at|works at|works in|works for|studies at|studies in|is from|was born in|was born on|likes|loves|hates)\\s+(.+)$", I)
        private val RX_CMD_A = Regex("^when(?:ever)?\\s+i\\s+say\\s+[\"“']?(.+?)[\"”']?\\s*(?:,|:|\\bthen\\b|\\byou should\\b|\\bplease\\b|\\bdo\\b)\\s*(.+)$", I)
        private val RX_CMD_B = Regex("^(?:create|make|add|save)\\s+(?:a\\s+|an\\s+)?(?:new\\s+)?(?:command|shortcut|routine|macro)\\s+(?:called\\s+|named\\s+)?[\"“']?(.+?)[\"”']?\\s+(?:that|which|to)\\s+(.+)$", I)
        private val RX_STEP_SPLIT = Regex("\\s*(?:;|,\\s*then\\s+|\\s+and then\\s+|\\s+then\\s+|,\\s*and\\s+|,\\s+(?=(?:$VERBS)\\b)|\\s+and\\s+(?=(?:$VERBS)\\b))\\s*", I)
        private val RX_RECALL = Regex("^(?:what do you|do you|what else do you)\\s+(?:know|remember)\\s+about\\s+(.+?)$|^tell me (?:what|everything) you (?:know|remember) about\\s+(.+?)$", I)
        private val RX_WHO_MY = Regex("^who(?:'s| is)\\s+my\\s+$REL$", I)
        private val RX_WHAT_MY = Regex("^what(?:'s| is| are)\\s+my\\s+(.+?)$", I)
        private val RX_DAILY = Regex("^what did i (?:do|ask you|ask|say)\\s+(yesterday|today|this morning|earlier today)$", I)
        private val RX_MY_REL = Regex("\\bmy\\s+$REL\\b(?!'s name| s name)", I)
        private val RX_RUN_PREFIX = Regex("^(?:run|start|activate|do|begin|launch|switch to|turn on)\\s+(?:the\\s+|my\\s+)?", I)
        private val RX_LINK = Regex("\\[\\[([^\\]|]+)(?:\\|([^\\]]+))?\\]\\]")

        fun tidy(text: String): String = text.trim().replace(Regex("\\s+"), " ").trimEnd(' ', '.', '!', '?').trim()
        fun titlecase(name: String): String = name.split(" ").filter { it.isNotEmpty() }.joinToString(" ") { it.substring(0, 1).uppercase() + it.substring(1) }
        fun canonRel(word: String): String = CANON[word.lowercase()] ?: word.lowercase()
        fun looksLikeName(name: String): Boolean {
            val words = name.lowercase().split(Regex("\\s+")).filter { it.isNotEmpty() }
            return words.size in 1..3 && words.none { it in NOT_NAME || it.endsWith("ing") } && words.none { it in CANON }
        }
        fun sentence(fact: String): String = fact.trim().let { if (it.isEmpty()) it else it.substring(0, 1).uppercase() + it.substring(1) }
        fun splitSteps(text: String): List<String> = RX_STEP_SPLIT.split(tidy(text)).map { tidy(it) }.filter { it.isNotEmpty() }.take(10)
        fun stripLinks(s: String): String = RX_LINK.replace(s) { m -> m.groupValues[2].ifEmpty { m.groupValues[1] } }

        fun commandSteps(note: Vault.Note): List<String> {
            val steps = ArrayList<String>()
            var afterDo = false
            val numbered = Regex("^\\d+[.)]\\s+(.+)$")
            for (ln in note.body.split("\n")) {
                val s = ln.trim()
                if (Regex("^do:?$", RegexOption.IGNORE_CASE).matches(s)) { afterDo = true; continue }
                val m = numbered.find(s)
                if (m != null) steps += m.groupValues[1].trim()
                else if (afterDo && s.startsWith("- ")) steps += s.substring(2).trim()
            }
            return steps.filter { it.isNotEmpty() }
        }
    }

    private fun g(m: MatchResult, i: Int): String = m.groupValues.getOrElse(i) { "" }

    // ============================================================================================ write
    fun handle(raw: String): Captured? {
        val text = tidy(raw)
        if (text.isEmpty()) return null
        val low = text.lowercase()
        if (RX_FORGET.containsMatchIn(low)) return Captured("refused", "I can't delete memories by voice. Open the Brain screen to remove or edit what I remember.")
        RX_REMEMBER.find(text)?.let { m ->
            val inner = tidy(g(m, 1))
            if (SECRET.containsMatchIn(inner)) return Captured("refused", "I won't keep passwords, PINs or card numbers in my memory.")
            return statement(inner, explicit = true) ?: plainFact(inner)
        }
        if (SECRET.containsMatchIn(text) && Regex("^my\\s").containsMatchIn(low)) return null
        statement(text, explicit = false)?.let { return it }
        return question(text)
    }

    private fun statement(text: String, explicit: Boolean): Captured? {
        RX_REL_A.find(text)?.let { m -> if (looksLikeName(g(m, 1))) return relation(titlecase(g(m, 1)), g(m, 2)) }
        RX_REL_B.find(text)?.let { m -> if (looksLikeName(g(m, 2))) return relation(titlecase(g(m, 2)), g(m, 1)) }
        RX_CALL_ME.find(text)?.let { m ->
            val v2 = g(m, 2)
            if (v2.split(Regex("\\s+")).size <= 3 && !SECRET.containsMatchIn(v2)) {
                val name = titlecase(tidy(v2))
                return if (g(m, 1).lowercase() == "call me") {
                    v.addFact("About me", "Call the user: $name", "fact", tags = listOf("me"))
                    Captured("stored", "Okay, I'll call you $name.", listOf("About me"), mapOf("set_username" to name))
                } else {
                    v.addFact("About me", "Name: $name", "fact", tags = listOf("me"))
                    Captured("stored", "Nice to meet you, $name. I'll remember that.", listOf("About me"))
                }
            }
        }
        RX_ATTR.find(text)?.let { m ->
            val attr = g(m, 1).lowercase().replace("favorite", "favourite")
            val value = tidy(g(m, 2))
            val title = if (attr.startsWith("favourite")) "Preferences" else "About me"
            v.addFact(title, "${sentence(attr)}: $value", if (title == "Preferences") "preference" else "fact", tags = listOf("me"))
            return Captured("stored", "Got it: your $attr is $value.", listOf(title))
        }
        RX_PERSON_FACT.find(text)?.let { m ->
            val who = titlecase(g(m, 1))
            val person = v.find(who, setOf("person")) ?: personByAlias(g(m, 1))
            if (person != null || (explicit && looksLikeName(g(m, 1)))) {
                val rel = g(m, 2).lowercase()
                val value = tidy(g(m, 3))
                val linked = if (rel in setOf("lives in", "is from", "was born in", "works at", "works for", "studies at") && value.split(" ").size <= 4) "[[${titlecase(value)}]]" else value
                val title = person?.title ?: who
                v.addFact(title, "${sentence(rel)} $linked", "person")
                return Captured("stored", "Noted: $title $rel $value.", listOf(title))
            }
        }
        (RX_CMD_A.find(text) ?: RX_CMD_B.find(text))?.let { m ->
            val trigger = tidy(g(m, 1)).trim('"', '\'', '“', '”')
            val steps = splitSteps(g(m, 2))
            if (trigger.isNotEmpty() && steps.isNotEmpty()) return command(trigger, steps)
        }
        return null
    }

    private fun plainFact(inner: String): Captured {
        val mentioned = mentions(inner)
        if (mentioned.isNotEmpty()) {
            val n = mentioned[0]
            v.addFact(n.title, sentence(inner), n.type)
            return Captured("stored", "Got it, I'll remember that.", listOf(n.title))
        }
        val m = Regex("^my\\s+([a-z]+(?:\\s+[a-z]+)?)\\s+(?:is|are|was|were|has|have)\\b", RegexOption.IGNORE_CASE).find(inner)
        val title = if (m != null && m.groupValues[1].lowercase() !in NOT_NAME) sentence(m.groupValues[1].lowercase()) else "Things to remember"
        v.addFact(title, sentence(inner), "fact")
        return Captured("stored", "Got it, I'll remember that.", listOf(title))
    }

    private fun relation(name: String, relWord: String): Captured {
        val rel = canonRel(relWord)
        val alias = "my $rel"
        val existing = personByAlias(relWord)
        if (existing != null && norm(existing.title) != norm(name)) {
            existing.aliases = existing.aliases.filter { norm(it) != norm(alias) }.toMutableList()
            v.save(existing)
        }
        v.addFact(name, "Relation: user's $rel", "person", aliases = listOf(alias), tags = listOf("people"))
        return Captured("stored", "Got it, $name is your $rel.", listOf(name))
    }

    private fun command(trigger: String, steps: List<String>): Captured {
        val title = sentence(trigger.lowercase())
        val body = "# $title\nWhen I say: ${trigger.lowercase()}\nDo:\n" + steps.mapIndexed { i, s -> "${i + 1}. $s\n" }.joinToString("")
        val n = v.find(title, setOf("command"))
            ?: v.create(title, "command", aliases = if (norm(trigger) != norm(title)) listOf(trigger.lowercase()) else emptyList(), tags = listOf("command"))
        n.body = body
        v.save(n)
        return Captured("command", "Done. When you say \"${trigger.lowercase()}\", I'll " + steps.joinToString("; then ") + ".", listOf(title))
    }

    // ============================================================================================ read
    private fun question(text: String): Captured? {
        RX_RECALL.find(text)?.let { m ->
            val subject = tidy(g(m, 1).ifEmpty { g(m, 2) })
            val notes = about(subject)
            if (notes.isEmpty()) return Captured("answer", "I don't have anything about $subject in my memory yet.")
            val parts = notes.take(2).map { n ->
                val facts = n.facts.map { stripLinks(it) }.take(6)
                "${n.title}: " + (if (facts.isNotEmpty()) facts.joinToString("; ") else "I only know the name.")
            }
            return Captured("answer", "Here's what I remember. " + parts.joinToString(" ") { it.trimEnd('.') + "." }, notes.take(2).map { it.title })
        }
        RX_WHO_MY.find(text)?.let { m ->
            val p = personByAlias(g(m, 1)) ?: return null
            val extra = p.facts.filter { !it.lowercase().startsWith("relation:") }.map { stripLinks(it) }.take(3)
            return Captured("answer", "Your ${canonRel(g(m, 1))} is ${p.title}." + if (extra.isNotEmpty()) " " + extra.joinToString("; ") + "." else "", listOf(p.title))
        }
        RX_WHAT_MY.find(text)?.let { m ->
            val key = norm(g(m, 1)).replace("favorite", "favourite")
            Regex("^${REL.lowercase()}(?:'s| s)? name$").find(key)?.let { rm ->
                val p = personByAlias(rm.groupValues[1]) ?: return null
                return Captured("answer", "Your ${canonRel(rm.groupValues[1])}'s name is ${p.title}.", listOf(p.title))
            }
            for (title in listOf("About me", "Preferences")) {
                val n = v.find(title) ?: continue
                for (f in n.facts) {
                    val i = f.indexOf(':')
                    if (i > 0 && norm(f.substring(0, i)) == key) return Captured("answer", "Your $key is ${f.substring(i + 1).trim()}.", listOf(title))
                }
            }
            return null
        }
        RX_DAILY.find(text)?.let { m ->
            val word = g(m, 1).lowercase()
            val day = if (word == "yesterday") today().minusDays(1) else today()
            val n = v.find(day.toString(), setOf("daily"))
            val lines = n?.facts.orEmpty()
            if (lines.isEmpty()) return Captured("answer", "I have nothing logged for $word.")
            return Captured("answer", "Here's $word (${lines.size} requests): " + lines.takeLast(8).joinToString(" | ") { it.split(" · ", limit = 3).last() }, listOf(n!!.title))
        }
        return null
    }

    // ============================================================================================ helpers used by the engine
    fun personByAlias(relWord: String): Vault.Note? {
        val want = "my ${canonRel(relWord)}"
        return v.all().firstOrNull { it.type == "person" && it.aliases.any { a -> norm(a) == want } }
    }

    fun about(subject0: String): List<Vault.Note> {
        val s = tidy(subject0).replace(Regex("^(?:the|a|an)\\s+", RegexOption.IGNORE_CASE), "")
        Regex("^my\\s+$REL$", RegexOption.IGNORE_CASE).find(s)?.let { rm -> return listOfNotNull(personByAlias(rm.groupValues[1])) }
        if (s.lowercase() in setOf("me", "myself", "the user", "user")) return listOfNotNull(v.find("About me"), v.find("Preferences"))
        v.find(s)?.let { return listOf(it) }
        return mentions(s).take(2)
    }

    fun mentions(text: String): List<Vault.Note> {
        val low = " " + norm(text).replace(Regex("'s\\b"), "") + " "
        val hits = ArrayList<Pair<Int, Vault.Note>>()
        for (n in v.all()) {
            if (n.type == "daily") continue
            for (name in n.names()) {
                val k = norm(name)
                if (k.length >= 3 && " $k " in low) { hits += k.length to n; break }
            }
        }
        return hits.sortedByDescending { it.first }.map { it.second }
    }

    fun expand(text: String): String = RX_MY_REL.replace(text) { m -> personByAlias(m.groupValues[1])?.title ?: m.value }

    fun commandFor(text: String): Pair<Vault.Note, List<String>>? {
        val t = norm(tidy(text))
        if (t.isEmpty()) return null
        val cands = setOf(t, norm(RX_RUN_PREFIX.replace(t, "")))
        for (n in v.all()) {
            if (n.type == "command" && n.names().any { norm(it) in cands }) {
                val steps = commandSteps(n)
                if (steps.isNotEmpty()) return n to steps
            }
        }
        return null
    }
}
