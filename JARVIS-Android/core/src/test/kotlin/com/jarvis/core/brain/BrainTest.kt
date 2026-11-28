package com.jarvis.core.brain

import com.jarvis.core.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

private fun res(name: String): String = BrainCasesTest::class.java.getResourceAsStream("/$name")!!.bufferedReader().readText()
private fun tmp(): File = Files.createTempDirectory("brain").toFile()

/** The shared case table (docs/tests/brain_cases.json) that JARVIS Desktop runs too. */
class BrainCasesTest {
    private val cases = Json.parseObjectOrNull(res("brain_cases.json"))!!

    private fun fresh(setup: List<Any?>?): Brain {
        val b = Brain(Vault(tmp()))
        setup.orEmpty().forEach { assertNotNull("setup not captured: $it", b.capture(it.toString())) }
        return b
    }

    @Test fun capture() {
        for ((i, raw) in Json.list(cases["capture"])!!.withIndex()) {
            val c = Json.obj(raw)!!
            val b = fresh(Json.list(c["setup"]))
            val say = Json.str(c["say"])!!
            val got = b.capture(say)
            val where = "case $i: '$say' -> $got"
            if (c["kind"] == null) { assertNull(where, got); continue }
            assertNotNull(where, got)
            assertEquals(where, Json.str(c["kind"]), got!!.kind)
            Json.str(c["title"])?.let { title ->
                val n = b.vault.find(title)
                assertNotNull("$where (no note $title)", n)
                Json.str(c["fact"])?.let { assertTrue("$where facts=${n!!.facts}", it in n.facts) }
                Json.str(c["alias"])?.let { assertTrue("$where aliases=${n!!.aliases}", it in n.aliases) }
                Json.list(c["steps"])?.let { assertEquals(where, it, Capture.commandSteps(n!!)) }
            }
            Json.str(c["reply_contains"])?.let { assertTrue("$where reply=${got.reply}", it in got.reply) }
            Json.str(c["action"])?.let { assertTrue(where, it in got.actions) }
        }
    }

    @Test fun expandCommandsRecallSplit() {
        for (raw in Json.list(cases["expand"])!!) {
            val c = Json.obj(raw)!!
            assertEquals(c.toString(), Json.str(c["expect"]), fresh(Json.list(c["setup"])).expand(Json.str(c["text"])!!))
        }
        for (raw in Json.list(cases["commands"])!!) {
            val c = Json.obj(raw)!!
            assertEquals(c.toString(), Json.list(c["steps"]), fresh(Json.list(c["setup"])).commandFor(Json.str(c["text"])!!)?.second)
        }
        for (raw in Json.list(cases["recall"])!!) {
            val c = Json.obj(raw)!!
            val blk = fresh(Json.list(c["setup"])).recall(Json.str(c["text"])!!)
            Json.list(c["contains"])!!.forEach { assertTrue("$c -> $blk", it.toString() in blk) }
            Json.list(c["absent"])!!.forEach { assertTrue("$c -> $blk", it.toString() !in blk) }
            assertTrue(blk.length <= 900)
        }
        for (raw in Json.list(cases["split"])!!) {
            val c = Json.obj(raw)!!
            assertEquals(c.toString(), Json.list(c["steps"]), Capture.splitSteps(Json.str(c["text"])!!))
        }
    }
}

class VaultTest {
    @Test fun serialisationMatchesDesktopByteForByte() {
        val v = Json.parseObjectOrNull(res("brain-vectors.json"))!!
        val n0 = Json.obj(v["note"])!!
        val extra = LinkedHashMap<String, String>().apply { Json.obj(n0["extra"])!!.forEach { (k, x) -> put(k, x.toString()) } }
        val n = Vault.Note(
            Json.str(n0["id"])!!, Json.str(n0["title"])!!, Json.str(n0["type"])!!, Json.list(n0["aliases"])!!.map { it.toString() }.toMutableList(),
            Json.list(n0["tags"])!!.map { it.toString() }.toMutableList(), Json.str(n0["created"])!!, (n0["rev"] as Number).toLong(), Json.str(n0["device"])!!,
            Json.str(n0["body"])!!, extra,
        )
        assertEquals(Json.str(v["text"]), n.serialize())
        assertEquals(Json.str(v["hash"]), n.contentHash())
        val back = Vault.Note.parse(n.serialize(), "People/Rahul Sharma.md")
        assertEquals(n.serialize(), back.serialize())
        assertEquals(listOf("my brother", "Rahul, Jr", "the \"boss\""), back.aliases)
        assertEquals(listOf("Pune", "Cricket"), back.links)
        val p = Vault.Note.parse(Json.str(v["parse_only"])!!, Json.str(v["parse_path"])!!)
        val want = Json.obj(v["parse_expect"])!!
        assertEquals(Json.str(want["id"]), p.id)
        assertEquals(Json.str(want["type"]), p.type)
        assertEquals(Json.str(want["title"]), p.title)
        assertEquals(Json.str(want["serialized"]), p.serialize())
    }

    @Test fun filesGraphTombstonesAndSync() {
        val a = Vault(tmp(), "desktop")
        val b = Vault(tmp(), "android")
        val rahul = a.create("Rahul", "person", listOf("Lives in [[Pune]]"), aliases = listOf("my brother"))
        a.create("Pune", "place", listOf("City in Maharashtra"))
        assertTrue(File(a.root, "People/Rahul.md").readText().contains("id: ${rahul.id}"))
        val (nodes, edges) = a.graph()
        assertEquals(2, nodes.size)
        assertEquals(1, edges.size)
        assertEquals(listOf("Rahul"), a.backlinks(a.find("Pune")!!).map { it.title })
        val groceries = b.create("Groceries", "topic", listOf("Milk"))
        a.wantedBy(b.manifest()).forEach { assertEquals("stored", b.applyRemote(a.export(it))) }
        b.wantedBy(a.manifest()).forEach { assertEquals("stored", a.applyRemote(b.export(it))) }
        assertEquals(rahul.serialize(), b.get(rahul.id)!!.serialize())
        assertEquals(listOf("Milk"), a.get(groceries.id)!!.facts)
        assertTrue(a.wantedBy(b.manifest()).isEmpty() && b.wantedBy(a.manifest()).isEmpty())
        Thread.sleep(3)
        b.addFact("Rahul", "Plays guitar")
        assertEquals("stored", a.applyRemote(b.export(rahul.id)))
        assertEquals("kept", b.applyRemote(a.export(rahul.id)))
        a.delete(groceries.id)
        a.wantedBy(b.manifest()).forEach { b.applyRemote(a.export(it)) }
        assertNull(b.get(groceries.id))
        // a vault reopened from disk is the same
        val again = Vault(a.root, "desktop")
        assertEquals(a.get(rahul.id)!!.serialize(), again.get(rahul.id)!!.serialize())
        // both log today: merged line by line
        a.logLine("one", device = "desktop")
        b.logLine("two", device = "android")
        b.wantedBy(a.manifest()).forEach { val r = a.applyRemote(b.export(it)); assertTrue(r in setOf("stored", "merged", "deleted", "kept")) }
        val days = a.all().filter { it.type == "daily" }
        assertEquals(1, days.size)
        assertEquals(2, days[0].facts.size)
    }

    @Test fun mergeDailySortsByTime() {
        val a = "# 2026-11-28\n- 09:00 · desktop · a\n- 11:00 · desktop · c\n"
        val b = "# 2026-11-28\n- 10:00 · android · b\n- 09:00 · desktop · a\n"
        assertEquals("# 2026-11-28\n- 09:00 · desktop · a\n- 10:00 · android · b\n- 11:00 · desktop · c\n", Vault.mergeDaily(a, b))
    }
}
