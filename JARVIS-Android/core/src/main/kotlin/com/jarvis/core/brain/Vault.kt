package com.jarvis.core.brain

import com.jarvis.core.json.Json
import java.io.File
import java.security.MessageDigest
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.UUID

/**
 * The Brain vault: long-term memory as Obsidian-compatible Markdown notes (docs/BRAIN.md). Byte-for-byte the same format and hash as
 * JARVIS Desktop's Backend/brain/vault.py, so the two vaults sync.
 *
 * Plain files under [root] (app-private on Android) plus `.jarvis/index.json` with hashes, revisions and tombstones. Nothing is deleted by
 * voice: [delete] exists for the Brain screen's confirmed delete only.
 */
class Vault(val root: File, val device: String = "android", private val nowMs: () -> Long = { System.currentTimeMillis() }) {
    companion object {
        val FOLDERS = linkedMapOf(
            "person" to "People", "place" to "Places", "project" to "Projects", "fact" to "Facts", "preference" to "Facts", "command" to "Commands",
            "device" to "Devices", "topic" to "Topics", "event" to "Topics", "daily" to "Daily",
        )
        val CORE_KEYS = setOf("id", "type", "aliases", "tags", "created", "rev", "device")
        val LINK = Regex("\\[\\[([^\\]|#]+)(?:#[^\\]|]*)?(?:\\|([^\\]]*))?\\]\\]")
        private val BAD = Regex("[/\\\\:*?\"<>|\\x00-\\x1f]")
        private val HEX32 = Regex("[0-9a-f]{32}")
        const val TOMBSTONE_DAYS = 30

        fun safeName(title: String): String = BAD.replace(title.trim(), "-").trim(' ', '.').ifEmpty { "Untitled" }.take(80)

        private fun quote(item: String): String =
            if (item.isEmpty() || item.any { it in ",[]\"" } || item != item.trim()) "\"" + item.replace("\\", "\\\\").replace("\"", "\\\"") + "\"" else item

        fun fmtList(items: List<String>): String = "[" + items.joinToString(", ") { quote(it) } + "]"

        fun parseList(v0: String): List<String> {
            val v = v0.trim()
            if (!(v.startsWith("[") && v.endsWith("]"))) return if (v.isNotEmpty()) listOf(v) else emptyList()
            val s = v.substring(1, v.length - 1)
            val out = ArrayList<String>()
            val cur = StringBuilder()
            var q = false
            var started = false
            var i = 0
            while (i < s.length) {
                val c = s[i]
                if (q) {
                    if (c == '\\' && i + 1 < s.length) { cur.append(s[i + 1]); i += 2; continue }
                    if (c == '"') q = false else cur.append(c)
                } else if (c == '"') { q = true; started = true }
                else if (c == ',') { out += if (started) cur.toString() else cur.toString().trim(); cur.setLength(0); started = false }
                else if (!(c == ' ' && cur.isEmpty() && !started)) cur.append(c)
                i++
            }
            if (cur.toString().isNotBlank() || started) out += if (started) cur.toString() else cur.toString().trim()
            return out.filter { it.isNotEmpty() }
        }

        /** (front matter in order, body). */
        fun splitFrontmatter(text0: String): Pair<LinkedHashMap<String, String>, String> {
            val text = text0.replace("\r\n", "\n")
            val data = LinkedHashMap<String, String>()
            if (!text.startsWith("---\n")) return data to text
            var end = text.indexOf("\n---\n", 4)
            val body: String
            if (end < 0) {
                if (text.endsWith("\n---")) { end = text.length - 4; body = "" } else return data to text
            } else body = text.substring(end + 5)
            for (line in text.substring(4, end).split("\n")) {
                if (line.isBlank() || line.trimStart().startsWith("#")) continue
                val i = line.indexOf(':')
                if (i > 0 && line.substring(0, i).isNotBlank()) data[line.substring(0, i).trim()] = line.substring(i + 1).trim()
            }
            return data to body
        }

        fun contentHash(serialized: String): String {
            val kept = serialized.split("\n").filter { !(it.startsWith("rev: ") || it.startsWith("device: ")) }.joinToString("\n")
            return hex(MessageDigest.getInstance("SHA-256").digest(kept.toByteArray(Charsets.UTF_8))).take(16)
        }

        fun typeFromPath(path: String): String {
            val top = path.split("/").firstOrNull().orEmpty()
            return FOLDERS.entries.firstOrNull { it.value == top }?.key ?: "topic"
        }

        fun norm(s: String): String = s.lowercase().replace(Regex("[^\\p{L}\\p{N}_\\s']"), " ").replace(Regex("\\s+"), " ").trim()

        fun isoNow(): String = OffsetDateTime.now().truncatedTo(ChronoUnit.SECONDS).format(DateTimeFormatter.ISO_OFFSET_DATE_TIME)

        fun newId(): String = UUID.randomUUID().toString().replace("-", "")

        /** Python's uuid.uuid5(NAMESPACE_URL, name).hex, so a note without an id gets the same id on both devices. */
        fun uuid5Url(name: String): String {
            val ns = byteArrayOf(0x6b, 0xa7.toByte(), 0xb8.toByte(), 0x11, 0x9d.toByte(), 0xad.toByte(), 0x11, 0xd1.toByte(), 0x80.toByte(), 0xb4.toByte(), 0x00, 0xc0.toByte(), 0x4f, 0xd4.toByte(), 0x30, 0xc8.toByte())
            val h = MessageDigest.getInstance("SHA-1").digest(ns + name.toByteArray(Charsets.UTF_8)).copyOf(16)
            h[6] = ((h[6].toInt() and 0x0f) or 0x50).toByte()
            h[8] = ((h[8].toInt() and 0x3f) or 0x80).toByte()
            return hex(h)
        }

        fun hex(b: ByteArray): String = b.joinToString("") { String.format("%02x", it.toInt() and 0xff) }

        fun mergeDaily(a: String, b: String): String {
            val head = if (a.startsWith("# ")) a.substringBefore("\n") else "# Day"
            val seen = LinkedHashSet<String>()
            for (body in listOf(a, b)) for (ln in body.split("\n")) if (ln.startsWith("- ")) seen += ln
            val timed = Regex("- \\d\\d:\\d\\d")
            val lines = seen.toList().sortedBy { if (timed.containsMatchIn(it.take(7)) && timed.matches(it.take(7))) it.substring(2, 7) else "99:99" }
            return head + "\n" + lines.joinToString("\n") + "\n"
        }
    }

    class Note(
        var id: String,
        var title: String,
        var type: String = "topic",
        var aliases: MutableList<String> = ArrayList(),
        var tags: MutableList<String> = ArrayList(),
        var created: String = "",
        var rev: Long = 0,
        var device: String = "",
        var body: String = "",
        var extra: LinkedHashMap<String, String> = LinkedHashMap(),
        var path: String = "",
    ) {
        val links: List<String>
            get() {
                val seen = HashSet<String>()
                val out = ArrayList<String>()
                for (m in LINK.findAll(body)) {
                    val t = m.groupValues[1].trim()
                    if (t.isNotEmpty() && seen.add(t.lowercase())) out += t
                }
                return out
            }
        val facts: List<String> get() = body.split("\n").filter { it.startsWith("- ") && it.substring(2).isNotBlank() }.map { it.substring(2).trim() }
        fun names(): List<String> = listOf(title) + aliases.filter { it.isNotEmpty() }

        fun serialize(): String {
            val lines = arrayListOf("---", "id: $id", "type: $type")
            if (aliases.isNotEmpty()) lines += "aliases: ${fmtList(aliases)}"
            if (tags.isNotEmpty()) lines += "tags: ${fmtList(tags)}"
            lines += listOf("created: $created", "rev: $rev", "device: $device")
            for ((k, v) in extra) lines += "$k: $v"
            lines += "---"
            return lines.joinToString("\n") + "\n" + (if (body.endsWith("\n")) body else body + "\n")
        }

        fun contentHash(): String = contentHash(serialize())

        companion object {
            fun parse(text: String, path: String = "", fallbackRev: Long = 0): Note {
                val (fm, body0) = splitFrontmatter(text)
                var body = body0
                var title = ""
                for (ln in body.split("\n")) {
                    if (ln.startsWith("# ")) { title = ln.substring(2).trim(); break }
                    if (ln.isNotBlank()) break
                }
                if (title.isEmpty()) {
                    title = if (path.isNotEmpty()) File(path).nameWithoutExtension else "Untitled"
                    body = "# $title\n" + body.trimStart('\n')
                }
                var nid = fm["id"].orEmpty().trim().lowercase()
                if (!HEX32.matches(nid)) nid = uuid5Url("jarvis-brain:" + path.ifEmpty { title })
                var typ = fm["type"].orEmpty().trim().lowercase()
                if (typ !in FOLDERS) typ = typeFromPath(path)
                val rev = fm["rev"]?.trim()?.toLongOrNull() ?: 0L
                val extra = LinkedHashMap<String, String>()
                for ((k, v) in fm) if (k !in CORE_KEYS) extra[k] = v
                return Note(
                    nid, title, typ, parseList(fm["aliases"].orEmpty()).toMutableList(), parseList(fm["tags"].orEmpty()).toMutableList(),
                    fm["created"].orEmpty(), if (rev != 0L) rev else fallbackRev, fm["device"].orEmpty(), if (body.endsWith("\n")) body else body + "\n", extra, path,
                )
            }
        }
    }

    private val lock = Any()
    private val notes = LinkedHashMap<String, Note>()
    private var idxNotes = LinkedHashMap<String, MutableMap<String, Any?>>()
    private var idxDeleted = LinkedHashMap<String, Long>()
    val listeners = java.util.concurrent.CopyOnWriteArrayList<(String, String) -> Unit>()

    init { scan() }

    private val indexFile get() = File(root, ".jarvis/index.json")

    private fun loadIndex() {
        idxNotes = LinkedHashMap(); idxDeleted = LinkedHashMap()
        val d = try { Json.parseObjectOrNull(indexFile.readText()) } catch (e: Exception) { null } ?: return
        Json.obj(d["notes"])?.forEach { (k, v) -> Json.obj(v)?.let { idxNotes[k] = LinkedHashMap(it) } }
        Json.obj(d["deleted"])?.forEach { (k, v) -> (v as? Number)?.let { idxDeleted[k] = it.toLong() } }
    }

    private fun saveIndex() {
        try {
            indexFile.parentFile?.mkdirs()
            val tmp = File(indexFile.path + ".tmp")
            tmp.writeText(Json.stringify(mapOf("notes" to idxNotes.toSortedMap(), "deleted" to idxDeleted.toSortedMap()), pretty = true))
            if (!tmp.renameTo(indexFile)) { indexFile.delete(); tmp.renameTo(indexFile) }
        } catch (e: Exception) { }
    }

    fun scan() = synchronized(lock) {
        root.mkdirs()
        loadIndex()
        val found = LinkedHashMap<String, Note>()
        root.walkTopDown().filter { it.isFile && it.name.endsWith(".md") }.sortedBy { it.path }.forEach { f ->
            val rel = f.relativeTo(root).invariantSeparatorsPath
            if (rel.startsWith(".jarvis/") || rel.startsWith(".obsidian/") || rel.startsWith(".trash/") || rel == "_Index.md") return@forEach
            val text = try { f.readText() } catch (e: Exception) { return@forEach }
            val mtime = f.lastModified()
            val n = Note.parse(text, rel, mtime)
            val known = idxNotes[n.id]
            val h = contentHash(text.replace("\r\n", "\n"))
            val knownRev = (known?.get("rev") as? Number)?.toLong() ?: 0L
            if (known != null && known["hash"] != h && n.rev <= knownRev) n.rev = maxOf(mtime, knownRev + 1)
            if (n.id in found) n.id = newId()
            found[n.id] = n
            idxNotes[n.id] = linkedMapOf("hash" to n.contentHash(), "path" to rel, "rev" to n.rev)
        }
        idxNotes.keys.retainAll(found.keys)
        val cutoff = nowMs() - TOMBSTONE_DAYS * 86_400_000L
        idxDeleted.entries.removeIf { it.value <= cutoff }
        notes.clear(); notes.putAll(found)
        saveIndex()
    }

    private fun pathFor(note: Note): String {
        val folder = FOLDERS[note.type] ?: "Topics"
        val base = safeName(note.title)
        var rel = "$folder/$base.md"
        var i = 2
        while (notes.values.any { it.path.equals(rel, true) && it.id != note.id }) { rel = "$folder/$base ($i).md"; i++ }
        return rel
    }

    private fun write(note: Note, touch: Boolean = true) {
        if (touch) { note.rev = maxOf(nowMs(), note.rev + 1); note.device = device }
        if (note.created.isEmpty()) note.created = isoNow()
        val old = notes[note.id]
        val newRel = if (note.path.isNotEmpty() && old != null && old.title == note.title && old.type == note.type) note.path else pathFor(note)
        if (old != null && old.path.isNotEmpty() && old.path != newRel) File(root, old.path).delete()
        note.path = newRel
        val f = File(root, newRel)
        f.parentFile?.mkdirs()
        val tmp = File(f.path + ".tmp")
        tmp.writeText(note.serialize())
        if (!tmp.renameTo(f)) { f.delete(); tmp.renameTo(f) }
        notes[note.id] = note
        idxNotes[note.id] = linkedMapOf("hash" to note.contentHash(), "path" to newRel, "rev" to note.rev)
        idxDeleted.remove(note.id)
        saveIndex()
    }

    private fun emit(ev: String, id: String) { for (cb in listeners) try { cb(ev, id) } catch (e: Exception) { } }

    // ------------------------------------------------------------------------------------------- queries
    fun all(): List<Note> = synchronized(lock) { notes.values.toList() }
    fun get(id: String): Note? = synchronized(lock) { notes[id] }

    fun find(name: String, types: Set<String>? = null): Note? {
        val k = norm(name)
        if (k.isEmpty()) return null
        return synchronized(lock) { notes.values.firstOrNull { (types == null || it.type in types) && it.names().any { x -> norm(x) == k } } }
    }

    fun backlinks(note: Note): List<Note> {
        val names = note.names().map { norm(it) }.toSet()
        return all().filter { it.id != note.id && it.links.any { l -> norm(l) in names } }
    }

    data class GraphNode(val id: String, val title: String, val type: String, val degree: Int)

    fun graph(): Pair<List<GraphNode>, List<Pair<String, String>>> = synchronized(lock) {
        val byName = HashMap<String, String>()
        for (n in notes.values) for (x in n.names()) byName.putIfAbsent(norm(x), n.id)
        val edges = LinkedHashSet<Pair<String, String>>()
        val deg = HashMap<String, Int>()
        for (n in notes.values) for (l in n.links) {
            val t = byName[norm(l)] ?: continue
            if (t == n.id) continue
            val e = if (n.id < t) n.id to t else t to n.id
            if (edges.add(e)) { deg[e.first] = (deg[e.first] ?: 0) + 1; deg[e.second] = (deg[e.second] ?: 0) + 1 }
        }
        notes.values.map { GraphNode(it.id, it.title, it.type, deg[it.id] ?: 0) } to edges.sortedWith(compareBy({ it.first }, { it.second }))
    }

    // ------------------------------------------------------------------------------------------- changes
    fun create(title: String, type: String = "topic", facts: List<String> = emptyList(), aliases: List<String> = emptyList(), tags: List<String> = emptyList()): Note {
        val n = synchronized(lock) {
            val body = "# ${title.trim()}\n" + facts.filter { it.isNotBlank() }.joinToString("") { "- ${it.trim()}\n" }
            Note(newId(), title.trim(), if (type in FOLDERS) type else "topic", uniq(aliases), uniq(tags), body = body).also { write(it) }
        }
        emit("changed", n.id)
        return n
    }

    fun save(note: Note): Note {
        synchronized(lock) {
            note.title = Note.parse(note.serialize(), note.path).title
            write(note)
        }
        emit("changed", note.id)
        return note
    }

    /** The Brain screen's editor: the whole file as typed (front matter optional). */
    fun saveText(id: String, text: String): Note {
        val n = synchronized(lock) {
            val old = notes[id]
            val n = Note.parse(text, old?.path.orEmpty())
            if (old != null) {
                n.id = old.id
                if (n.created.isEmpty()) n.created = old.created
                val (fm, _) = splitFrontmatter(text)
                if ("type" !in fm) n.type = old.type
                if (fm.isEmpty()) { n.aliases = old.aliases; n.tags = old.tags }
            }
            write(n)
            n
        }
        emit("changed", n.id)
        return n
    }

    /** Appends "- fact" to the note called [title] (created when missing). Returns (note, added). */
    fun addFact(title: String, fact0: String, type: String = "topic", aliases: List<String> = emptyList(), tags: List<String> = emptyList()): Pair<Note, Boolean> {
        val fact = fact0.trim().replace(Regex("\\s+"), " ").trimEnd('.')
        var changed = false
        var added = false
        val n = synchronized(lock) {
            val existing = find(title)
            if (existing == null) {
                return create(title, type, if (fact.isNotEmpty()) listOf(fact) else emptyList(), aliases, tags) to fact.isNotEmpty()
            }
            for (a in aliases) if (a.isNotEmpty() && norm(a) !in existing.names().map { norm(it) }) { existing.aliases.add(a); changed = true }
            for (t in tags) if (t.isNotEmpty() && t !in existing.tags) { existing.tags.add(t); changed = true }
            if (fact.isNotEmpty() && norm(fact) !in existing.facts.map { norm(it) }) {
                existing.body = existing.body.trimEnd('\n') + "\n- $fact\n"
                added = true; changed = true
            }
            if (changed) write(existing)
            existing
        }
        if (changed) emit("changed", n.id)
        return n to added
    }

    fun delete(id: String): Boolean {
        synchronized(lock) {
            val n = notes.remove(id) ?: return false
            File(root, n.path).delete()
            idxNotes.remove(id)
            idxDeleted[id] = nowMs()
            saveIndex()
        }
        emit("deleted", id)
        return true
    }

    fun logLine(text: String, at: LocalDateTime = LocalDateTime.now(), device: String = this.device): Note {
        val title = at.toLocalDate().toString()
        val line = "${at.format(DateTimeFormatter.ofPattern("HH:mm"))} · $device · ${text.replace(Regex("\\s+"), " ").trim().take(240)}"
        val n = synchronized(lock) {
            val existing = find(title, setOf("daily"))
            val n = existing?.also { it.body = it.body.trimEnd('\n') + "\n- $line\n" } ?: Note(newId(), title, "daily", body = "# $title\n- $line\n")
            write(n)
            n
        }
        return n
    }

    // ------------------------------------------------------------------------------------------- sync (docs/BRAIN.md §5)
    fun manifest(): Map<String, List<Any>> = synchronized(lock) {
        val m = LinkedHashMap<String, List<Any>>()
        for (n in notes.values) m[n.id] = listOf(n.rev, n.contentHash())
        for ((id, ts) in idxDeleted) m[id] = listOf(ts, "")
        m
    }

    fun export(id: String): Map<String, Any?> = synchronized(lock) {
        val n = notes[id] ?: return mapOf("id" to id, "deleted" to true, "rev" to (idxDeleted[id] ?: 0L), "hash" to "", "path" to "", "content" to "")
        linkedMapOf("id" to n.id, "path" to n.path, "rev" to n.rev, "hash" to n.contentHash(), "deleted" to false, "content" to n.serialize())
    }

    fun wantedBy(peer: Map<String, Any?>): List<String> {
        val out = ArrayList<String>()
        for ((id, mine) in manifest()) {
            val rev = (mine[0] as Number).toLong()
            val h = mine[1] as String
            val theirs = Json.list(peer[id])
            if (theirs == null) { if (h.isNotEmpty()) out += id; continue }
            val trev = (theirs.getOrNull(0) as? Number)?.toLong() ?: 0L
            val th = theirs.getOrNull(1)?.toString().orEmpty()
            if (rev > trev || (rev == trev && h != th && h > th)) out += id
        }
        return out
    }

    /** "stored" | "deleted" | "merged" | "kept" | "bad". */
    fun applyRemote(item: Map<String, Any?>): String {
        val id = Json.str(item["id"])?.lowercase().orEmpty()
        if (!HEX32.matches(id)) return "bad"
        val rev = (item["rev"] as? Number)?.toLong() ?: 0L
        var event = "changed"
        var eventId = id
        val result = synchronized(lock) {
            val mine = notes[id]
            if (Json.bool(item["deleted"]) == true) {
                if (mine != null && mine.rev > rev) return "kept"
                if (mine != null) { File(root, mine.path).delete(); notes.remove(id); idxNotes.remove(id) }
                idxDeleted[id] = maxOf(rev, idxDeleted[id] ?: 0L)
                saveIndex()
                event = "deleted"
                return@synchronized "deleted"
            }
            val text = Json.str(item["content"]).orEmpty()
            if (!text.startsWith("---\n")) return "bad"
            val n = Note.parse(text, "")
            n.id = id
            if (rev != 0L) n.rev = rev
            if (mine != null && mine.type == "daily" && n.type == "daily") {
                n.body = mergeDaily(mine.body, n.body); n.path = mine.path; n.rev = maxOf(mine.rev, n.rev)
                write(n, touch = false)
                return@synchronized "merged"
            }
            if (mine != null && (mine.rev > n.rev || (mine.rev == n.rev && mine.contentHash() >= n.contentHash()))) return "kept"
            if (mine != null) n.path = mine.path
            val sameDaily = if (n.type == "daily") find(n.title, setOf("daily")) else null
            if (sameDaily != null && sameDaily.id != id) {
                sameDaily.body = mergeDaily(sameDaily.body, n.body)
                write(sameDaily, touch = true)
                eventId = sameDaily.id
                return@synchronized "merged"
            }
            write(n, touch = false)
            "stored"
        }
        emit(event, eventId)
        return result
    }

    private fun uniq(items: List<String>): MutableList<String> {
        val seen = HashSet<String>()
        return items.filter { it.isNotEmpty() && seen.add(norm(it)) }.toMutableList()
    }
}
