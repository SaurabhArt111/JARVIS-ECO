package com.jarvis.core.brain

import com.jarvis.core.brain.Vault.Companion.norm
import com.jarvis.core.json.Json
import java.time.LocalDateTime

/**
 * JARVIS's long-term memory (docs/BRAIN.md): capture, alias expansion, learned commands, the MEMORY block for AI prompts and the daily log.
 * Same behaviour as Desktop's Backend/brain package; the vault syncs with the PC through JARVIS Link.
 */
class Brain(val vault: Vault) {
    val capture = Capture(vault)

    fun capture(text: String): Capture.Captured? = try { capture.handle(text) } catch (e: Exception) { null }
    fun expand(text: String): String = try { capture.expand(text) } catch (e: Exception) { text }
    fun commandFor(text: String): Pair<Vault.Note, List<String>>? = try { capture.commandFor(text) } catch (e: Exception) { null }
    fun recall(text: String, maxChars: Int = 900): String = try { Recall.block(vault, text, maxChars) } catch (e: Exception) { "" }

    fun log(userText: String, reply: String, device: String = vault.device, private: Boolean = false, at: LocalDateTime = LocalDateTime.now()) {
        val u = if (private) "(private)" else userText.replace(Regex("\\s+"), " ").trim().take(120)
        val r = if (private) "" else reply.replace(Regex("\\s+"), " ").trim().take(140)
        if (u.isEmpty()) return
        try { vault.logLine("\"$u\"" + if (r.isNotEmpty()) " -> $r" else "", at, device) } catch (e: Exception) { }
    }

    /** Optional (BrainAutoLearn): [ask] sends the prompt to an AI and returns its text. Stores at most 3 durable facts. */
    suspend fun learn(userText: String, reply: String, ask: suspend (List<Map<String, Any?>>) -> String): Int {
        val prompt = "Extract at most 3 DURABLE facts about the user or the people, places and projects in their life from this exchange " +
            "(preferences, relationships, plans, important details). Skip small talk, one-off requests and anything secret. " +
            "Answer ONLY with JSON lines like {\"title\": \"Rahul\", \"type\": \"person\", \"fact\": \"Lives in Pune\"}. " +
            "type is one of person, place, project, preference, fact, topic. If there is nothing durable, answer NONE."
        val out = try {
            ask(listOf(mapOf("role" to "system", "content" to prompt), mapOf("role" to "user", "content" to "User: $userText\nAssistant: $reply")))
        } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (e: Exception) { return 0 }
        var n = 0
        for (line in out.lines()) {
            val l = line.trim().trimEnd(',')
            if (!l.startsWith("{")) continue
            val d = Json.parseObjectOrNull(l) ?: continue
            val title = Json.str(d["title"])?.trim().orEmpty()
            val fact = Json.str(d["fact"])?.trim().orEmpty()
            var typ = Json.str(d["type"])?.trim()?.lowercase() ?: "fact"
            if (title.isEmpty() || fact.isEmpty() || title.length > 60 || fact.length > 200 || Capture.SECRET.containsMatchIn(fact) || Capture.SECRET.containsMatchIn(title)) continue
            if (typ !in Vault.FOLDERS || typ in setOf("daily", "command", "device")) typ = "fact"
            if (vault.addFact(title, fact, typ).second) n++
            if (n >= 3) break
        }
        return n
    }

    companion object {
        fun seed(v: Vault) {
            if (v.all().isNotEmpty()) return
            v.create("Welcome to the Brain", "topic", listOf(
                "This is JARVIS's memory: plain Markdown notes linked with [[wikilinks]], shared with JARVIS on your PC",
                "Say \"Rahul is my brother\", \"my favourite colour is blue\" or \"when I say movie mode, set volume to 30 and open netflix\"",
                "Ask \"what do you know about Rahul\" - JARVIS answers from these notes, even offline",
                "Nothing here is deleted by voice: edit or remove notes on the Brain screen",
            ), tags = listOf("help"))
        }
    }
}

/** The MEMORY block (same scoring as Desktop's Backend/brain/recall.py). */
object Recall {
    val STOP = ("a an the and or but if then so to of in on at by for with from up down out over under again is are was were be been being am do does did " +
        "doing have has had having i me my mine you your yours he him his she her it its we us our they them their what which who whom this that these those " +
        "can could would should will shall may might must please jarvis hey ok okay just also about tell know remember want like get got make give show find " +
        "let lets how when where why there here some any all more most much many very really now today tomorrow yesterday time").split(" ").toSet()
    const val HEADER = "MEMORY (what you know about the user from earlier - use it when it helps, never invent more):"
    private val PINNED = listOf("About me", "Preferences")

    fun terms(text: String): List<String> = Regex("[a-z0-9']+").findAll(text.lowercase()).map { it.value }.filter { it.length >= 2 && it !in STOP }.toList()

    fun noteLine(n: Vault.Note, maxLen: Int = 220): String {
        val line = if (n.type == "command") {
            val trig = n.body.split("\n").firstOrNull { it.lowercase().startsWith("when i say:") }?.substringAfter(":")?.trim() ?: n.title.lowercase()
            "- ${n.title} [command]: when the user says \"$trig\" -> " + Capture.commandSteps(n).joinToString("; ")
        } else {
            val facts = n.facts.map { Capture.stripLinks(it) }.take(4)
            var l = "- ${n.title} [${n.type}]: " + if (facts.isNotEmpty()) facts.joinToString("; ") else "(no details yet)"
            val links = n.links.take(4)
            if (links.isNotEmpty()) l += ". Links: " + links.joinToString(", ")
            l
        }
        return if (line.length <= maxLen) line else line.take(maxLen - 1).trimEnd() + "…"
    }

    fun score(vault: Vault, text: String): List<Pair<Int, Vault.Note>> {
        val low = " " + norm(text) + " "
        val qt = terms(text).toSet()
        val scored = LinkedHashMap<String, Pair<Int, Vault.Note>>()
        val all = vault.all()
        for (n in all) {
            if (n.type == "daily") continue
            var s = 0
            if (n.names().any { norm(it).length >= 2 && " ${norm(it)} " in low }) s += 6
            s += 3 * n.tags.count { norm(it) in qt }
            if (qt.isNotEmpty()) s += (qt intersect terms(n.facts.joinToString(" ")).toSet()).size
            if (s > 0) scored[n.id] = s to n
        }
        val names = HashMap<String, Vault.Note>()
        for (n in all) for (x in n.names()) names.putIfAbsent(norm(x), n)
        val linked = HashSet<String>()
        for ((_, pair) in scored.toList()) {
            val (s, n) = pair
            if (s < 2) continue
            for (l in n.links) {
                val t = names[norm(l)] ?: continue
                if (t.type == "daily") continue
                val cur = scored[t.id]
                scored[t.id] = ((cur?.first ?: 0) + 1) to t
                linked += t.id
            }
        }
        return scored.values.sortedWith(compareBy({ -it.first }, { it.second.title.lowercase() })).filter { it.first >= 2 || it.second.id in linked }
    }

    fun block(vault: Vault, text: String, maxChars: Int = 900, maxNotes: Int = 5): String {
        val lines = ArrayList<String>()
        val used = HashSet<String>()
        var budget = maxChars - HEADER.length - 1
        for (title in PINNED) {
            val n = vault.find(title) ?: continue
            if (n.facts.isEmpty()) continue
            val ln = noteLine(n, 180)
            if (ln.length + 1 <= budget) { lines += ln; used += n.id; budget -= ln.length + 1 }
        }
        var count = 0
        for ((_, n) in score(vault, text)) {
            if (n.id in used || count >= maxNotes) continue
            val ln = noteLine(n)
            if (ln.length + 1 > budget) continue
            lines += ln; used += n.id; budget -= ln.length + 1; count++
        }
        return if (lines.isEmpty()) "" else HEADER + "\n" + lines.joinToString("\n")
    }
}
