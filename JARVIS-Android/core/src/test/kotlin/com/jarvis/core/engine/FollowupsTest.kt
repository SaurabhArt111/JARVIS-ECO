package com.jarvis.core.engine

import com.jarvis.core.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** Same table as the desktop (docs/tests/followup_cases.json). */
class FollowupsTest {
    private val cases = Json.parseObjectOrNull(FollowupsTest::class.java.getResourceAsStream("/followup_cases.json")!!.bufferedReader().readText())!!
    private fun list(k: String) = Json.list(cases[k])!!.map { Json.obj(it)!! }

    @Test fun resolve() {
        for (c in list("resolve")) {
            val f = Followups()
            Json.str(c["person"])?.takeIf { it.isNotEmpty() }?.let { f.rememberPerson(it) }
            Json.str(c["content"])?.takeIf { it.isNotEmpty() }?.let { f.rememberContent(it) }
            Json.list(c["items"])?.let { kv ->
                f.rememberList(Json.str(kv[0])!!, Json.list(kv[1])!!.map { Followups.Item(Json.str(it)!!) })
            }
            assertEquals("resolve: ${c["in"]}", Json.str(c["out"]), f.resolve(Json.str(c["in"])!!))
        }
    }

    @Test fun split() {
        for (c in list("split")) {
            val got = Followups().split(Json.str(c["in"])!!)
            val want = Json.list(c["out"])?.map { p -> Json.list(p)!!.let { Json.str(it[0])!! to Json.str(it[1])!!.removeSuffix(".0") } }
            assertEquals("split: ${c["in"]}", want, got)
        }
    }

    @Test fun confirmAndNote() {
        for (c in list("confirm")) assertEquals("confirm: ${c["in"]}", Json.bool(c["ask"]), Followups().needsConfirmation(Json.str(c["in"])!!).isNotEmpty())
        for (c in list("note")) assertEquals("note: ${c["in"]}", Json.str(c["who"]), Followups().noteRequest(Json.str(c["in"])!!))
        val f = Followups()
        f.ask("q", "whatsapp video call Rahul")
        assertEquals("yes" to "whatsapp video call Rahul", f.answer("yes please"))
        assertEquals(null to "", f.answer("yes"))
    }

    @Test fun direct() {
        for (c in list("direct")) {
            val got = Followups().direct(Json.str(c["in"])!!)
            assertEquals("direct tool: ${c["in"]}", Json.str(c["tool"]), got?.first)
            val want = Json.obj(c["args"])
            if (got != null) {
                assertEquals("direct args keys: ${c["in"]}", want!!.keys, got.second.keys)
                for ((k, v) in want) {
                    val g = got.second[k]
                    if (v is Number) assertTrue("$k: $v vs $g", Math.abs(v.toDouble() - (g as Number).toDouble()) < 1e-9) else assertEquals("${c["in"]} $k", v, g)
                }
            }
        }
    }
}
