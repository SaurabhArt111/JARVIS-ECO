package com.jarvis.core.util

import com.jarvis.core.json.Json
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest

class BZip2Test {
    private fun res(name: String) = BZip2Test::class.java.getResourceAsStream("/$name")!!

    @Test fun decodesPythonBz2MultiBlockAndConcatenatedStreams() {
        val want = Json.parseObjectOrNull(res("bz2-sample.json").bufferedReader().readText())!!
        val out = BZip2InputStream(res("bz2-sample.bin.bz2")).readBytes()
        assertEquals(Json.int(want["size"]), out.size)
        val sha = MessageDigest.getInstance("SHA-256").digest(out).joinToString("") { "%02x".format(it) }
        assertEquals(Json.str(want["sha256"]), sha)
    }

    @Test fun readsTarEntriesIncludingLongNames() {
        val files = linkedMapOf<String, ByteArray>()
        Tar.read(BZip2InputStream(res("pack-sample.tar.bz2"))) { e, s -> files[e.name] = s.readBytes() }
        assertEquals(listOf("pack/tokens.txt", "pack/model.int8.onnx", "pack/espeak-ng-data/" + "x".repeat(120) + "/long.txt"), files.keys.toList())
        assertEquals("a 0\nb 1\n", String(files["pack/tokens.txt"]!!))
        assertEquals(3000, files["pack/model.int8.onnx"]!!.size)
        assertEquals("long name", String(files.values.last()))
    }

    /** The real 17 MB keyword-spotter pack, when it is on this machine (JARVIS_BZ2_PACK=/path/x.tar.bz2). */
    @Test fun realVoicePackWhenAvailable() {
        val p = System.getenv("JARVIS_BZ2_PACK") ?: return
        var n = 0; var bytes = 0L
        Tar.read(BZip2InputStream(File(p).inputStream())) { _, s ->
            val buf = ByteArrayOutputStream(); s.copyTo(buf); n++; bytes += buf.size()
        }
        assertTrue("files: $n", n >= 5)
        println("real pack: $n files, $bytes bytes")
    }
}
