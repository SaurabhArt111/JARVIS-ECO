package com.jarvis.core.util

import java.io.EOFException
import java.io.IOException
import java.io.InputStream

/**
 * A small, dependency-free bzip2 decompressor (the voice models are published as .tar.bz2 and Android has no bzip2 in the platform).
 * Follows the format as described in the bzip2 sources: stream header "BZh1".."BZh9", then blocks (Huffman + MTF + RLE2 coded, BWT-transformed,
 * RLE1 applied before the BWT), each with a CRC, then an end-of-stream marker with the combined CRC. Concatenated streams are read one after another.
 * Tested against the real voice packs and against Python's bz2 module (core tests).
 */
class BZip2InputStream(input: InputStream) : InputStream() {
    private val inp = input.buffered(1 shl 16)
    private var bitBuf = 0L
    private var bitCount = 0
    private var blockSize100k = 0
    private var streamCrc = 0
    private var streamDone = false

    // the current decoded block (after inverse BWT), consumed through the RLE1 stage
    private var tt = IntArray(0)
    private var tPos = 0
    private var blockLen = 0
    private var produced = 0
    private var blockCrc = 0
    private var computedCrc = -1
    private var lastByte = -1
    private var runCount = 0
    private var pendingRepeat = 0
    private var pendingByte = 0
    private var haveBlock = false

    init { readStreamHeader(first = true) }

    private fun bits(n: Int): Int {
        while (bitCount < n) {
            val b = inp.read()
            if (b < 0) throw EOFException("bzip2: unexpected end of data")
            bitBuf = (bitBuf shl 8) or b.toLong()
            bitCount += 8
        }
        bitCount -= n
        return ((bitBuf ushr bitCount) and ((1L shl n) - 1)).toInt()
    }

    private fun bit(): Int = bits(1)

    private fun readStreamHeader(first: Boolean): Boolean {
        val b = inp.read()
        if (b < 0) { if (first) throw IOException("bzip2: empty input"); return false }
        val z = inp.read(); val h = inp.read(); val lvl = inp.read()
        if (b != 'B'.code || z != 'Z'.code || h != 'h'.code || lvl < '1'.code || lvl > '9'.code) {
            if (first) throw IOException("bzip2: not a bzip2 stream")
            return false                                        // trailing garbage after a stream: stop
        }
        blockSize100k = lvl - '0'.code
        bitBuf = 0; bitCount = 0; streamCrc = 0
        if (tt.size < blockSize100k * 100_000) tt = IntArray(blockSize100k * 100_000)
        return true
    }

    /** Reads the next block into [tt]; false at the end of all streams. */
    private fun nextBlock(): Boolean {
        while (true) {
            if (streamDone) return false
            val m1 = bits(24); val m2 = bits(24)
            if (m1 == 0x314159 && m2 == 0x265359) { decodeBlock(); return true }
            if (m1 == 0x177245 && m2 == 0x385090) {
                val crc = bits(32)
                if (crc != streamCrc) throw IOException("bzip2: stream CRC mismatch")
                bitCount -= bitCount % 8                         // streams are byte aligned
                if (!readStreamHeader(first = false)) { streamDone = true; return false }
                continue
            }
            throw IOException("bzip2: bad block header")
        }
    }

    private fun decodeBlock() {
        blockCrc = bits(32)
        if (bit() != 0) throw IOException("bzip2: randomised blocks are not supported")
        val origPtr = bits(24)
        // symbol map
        val inUse16 = bits(16)
        val seqToUnseq = ByteArray(256)
        var nInUse = 0
        for (i in 0 until 16) if (inUse16 and (0x8000 ushr i) != 0) {
            val w = bits(16)
            for (j in 0 until 16) if (w and (0x8000 ushr j) != 0) seqToUnseq[nInUse++] = (i * 16 + j).toByte()
        }
        if (nInUse == 0) throw IOException("bzip2: no symbols")
        val alphaSize = nInUse + 2
        val nGroups = bits(3)
        if (nGroups !in 2..6) throw IOException("bzip2: bad group count")
        val nSelectors = bits(15)
        if (nSelectors < 1) throw IOException("bzip2: bad selector count")
        val selectorMtf = ByteArray(nSelectors)
        for (i in 0 until nSelectors) {
            var j = 0
            while (bit() == 1) { j++; if (j >= nGroups) throw IOException("bzip2: bad selector") }
            selectorMtf[i] = j.toByte()
        }
        val pos = ByteArray(nGroups) { it.toByte() }
        val selectors = ByteArray(nSelectors)
        for (i in 0 until nSelectors) {
            var v = selectorMtf[i].toInt()
            val tmp = pos[v]
            while (v > 0) { pos[v] = pos[v - 1]; v-- }
            pos[0] = tmp
            selectors[i] = tmp
        }
        // code lengths and decoding tables per group
        val limit = Array(nGroups) { IntArray(21) }
        val base = Array(nGroups) { IntArray(22) }
        val perm = Array(nGroups) { IntArray(alphaSize) }
        val minLens = IntArray(nGroups)
        val len = IntArray(alphaSize)
        for (t in 0 until nGroups) {
            var curr = bits(5)
            for (i in 0 until alphaSize) {
                while (true) {
                    if (curr < 1 || curr > 20) throw IOException("bzip2: bad code length")
                    if (bit() == 0) break
                    curr += if (bit() == 0) 1 else -1
                }
                len[i] = curr
            }
            var minLen = 32; var maxLen = 0
            for (i in 0 until alphaSize) { if (len[i] > maxLen) maxLen = len[i]; if (len[i] < minLen) minLen = len[i] }
            createTables(limit[t], base[t], perm[t], len, minLen, maxLen, alphaSize)
            minLens[t] = minLen
        }
        // MTF + RLE2 decode into tt (as byte values), counting byte frequencies
        val maxBlock = blockSize100k * 100_000
        val unzftab = IntArray(256)
        val mtf = ByteArray(256) { it.toByte() }
        val eob = nInUse + 1
        var groupNo = -1; var groupPos = 0
        var count = 0
        var runLen = 0; var runBit = 1
        fun sym(): Int {
            if (groupPos == 0) {
                groupNo++
                if (groupNo >= nSelectors) throw IOException("bzip2: selector overflow")
                groupPos = 50
            }
            groupPos--
            val g = selectors[groupNo].toInt()
            var n = minLens[g]
            var v = bits(n)
            val lim = limit[g]
            while (n <= 20 && v > lim[n]) { n++; v = (v shl 1) or bit() }
            if (n > 20) throw IOException("bzip2: bad Huffman code")
            val idx = v - base[g][n]
            if (idx < 0 || idx >= alphaSize) throw IOException("bzip2: bad Huffman symbol")
            return perm[g][idx]
        }
        fun flushRun() {
            if (runLen > 0) {
                val b = seqToUnseq[mtf[0].toInt() and 0xFF].toInt() and 0xFF
                if (count + runLen > maxBlock) throw IOException("bzip2: block overflow")
                unzftab[b] += runLen
                repeat(runLen) { tt[count++] = b }
                runLen = 0; runBit = 1
            }
        }
        while (true) {
            val s = sym()
            if (s == 0 || s == 1) {                     // RUNA / RUNB
                runLen += (s + 1) * runBit
                runBit = runBit shl 1
                if (runLen > maxBlock) throw IOException("bzip2: run too long")
                continue
            }
            flushRun()
            if (s == eob) break
            val idx = s - 1
            val v = mtf[idx]
            System.arraycopy(mtf, 0, mtf, 1, idx)
            mtf[0] = v
            val b = seqToUnseq[v.toInt() and 0xFF].toInt() and 0xFF
            if (count >= maxBlock) throw IOException("bzip2: block overflow")
            unzftab[b]++
            tt[count++] = b
        }
        if (origPtr < 0 || origPtr >= count) throw IOException("bzip2: bad origin pointer")
        // inverse BWT: tt[i] low 8 bits = byte, high bits = next index
        val cftab = IntArray(257)
        for (i in 0 until 256) cftab[i + 1] = cftab[i] + unzftab[i]
        for (i in 0 until count) {
            val b = tt[i] and 0xFF
            tt[cftab[b]] = tt[cftab[b]] or (i shl 8)
            cftab[b]++
        }
        tPos = tt[origPtr] ushr 8
        blockLen = count
        produced = 0
        computedCrc = -1
        lastByte = -1; runCount = 0; pendingRepeat = 0
        haveBlock = true
    }

    private fun createTables(limit: IntArray, base: IntArray, perm: IntArray, length: IntArray, minLen: Int, maxLen: Int, alphaSize: Int) {
        var pp = 0
        for (i in minLen..maxLen) for (j in 0 until alphaSize) if (length[j] == i) perm[pp++] = j
        java.util.Arrays.fill(base, 0)
        for (i in 0 until alphaSize) base[length[i] + 1]++
        for (i in 1 until base.size) base[i] += base[i - 1]
        java.util.Arrays.fill(limit, 0)
        var vec = 0
        for (i in minLen..maxLen) {
            vec += base[i + 1] - base[i]
            limit[i] = vec - 1
            vec = vec shl 1
        }
        for (i in minLen + 1..maxLen) base[i] = ((limit[i - 1] + 1) shl 1) - base[i]
    }

    private fun nextBwtByte(): Int {
        val e = tt[tPos]
        tPos = e ushr 8
        produced++
        return e and 0xFF
    }

    private fun crcUpdate(b: Int) {
        computedCrc = (computedCrc shl 8) xor CRC[((computedCrc ushr 24) xor b) and 0xFF]
    }

    private fun finishBlock() {
        val crc = computedCrc.inv()
        if (crc != blockCrc) throw IOException("bzip2: block CRC mismatch")
        streamCrc = ((streamCrc shl 1) or (streamCrc ushr 31)) xor blockCrc
        haveBlock = false
    }

    override fun read(): Int {
        while (true) {
            if (!haveBlock) { if (!nextBlock()) return -1 }
            if (pendingRepeat > 0) { pendingRepeat--; crcUpdate(pendingByte); return pendingByte }
            if (produced >= blockLen) { finishBlock(); continue }
            val b = nextBwtByte()
            if (runCount == 4) {                       // RLE1: after 4 equal bytes comes a repeat count (0..251)
                runCount = 0
                lastByte = -1
                if (b > 0) { pendingRepeat = b - 1; pendingByte = lastRun; crcUpdate(lastRun); return lastRun }
                continue
            }
            if (b == lastByte) runCount++ else { runCount = 1; lastByte = b }
            lastRun = b
            crcUpdate(b)
            return b
        }
    }

    private var lastRun = 0

    override fun read(b: ByteArray, off: Int, len: Int): Int {
        if (len == 0) return 0
        var n = 0
        while (n < len) {
            val c = read()
            if (c < 0) return if (n == 0) -1 else n
            b[off + n++] = c.toByte()
        }
        return n
    }

    override fun close() = inp.close()

    companion object {
        private val CRC = IntArray(256).also { t ->
            for (i in 0 until 256) {
                var c = i shl 24
                repeat(8) { c = if (c and 0x80000000.toInt() != 0) (c shl 1) xor 0x04C11DB7 else c shl 1 }
                t[i] = c
            }
        }
    }
}

/** Minimal tar reader (ustar / GNU long names), enough for the voice packs. Entries are read in order; links are skipped. */
object Tar {
    data class Entry(val name: String, val size: Long, val isFile: Boolean)

    /** Calls [onFile] for each regular file with a stream limited to that file's bytes. */
    fun read(input: InputStream, onFile: (Entry, InputStream) -> Unit) {
        val header = ByteArray(512)
        var longName: String? = null
        while (true) {
            if (!readFully(input, header)) return
            if (header.all { it.toInt() == 0 }) return
            val name0 = cString(header, 0, 100)
            val prefix = cString(header, 345, 155)
            val size = octal(header, 124, 12)
            val type = header[156].toInt().toChar()
            val name = longName ?: if (prefix.isNotEmpty() && header[257] == 'u'.code.toByte()) "$prefix/$name0" else name0
            longName = null
            val padded = (size + 511) / 512 * 512
            when (type) {
                'L' -> { val b = ByteArray(size.toInt()); readFully(input, b); skip(input, padded - size); longName = String(b, Charsets.UTF_8).trimEnd('\u0000'); continue }
                'x' -> {                                          // PAX extended header: "<len> path=<name>\n" records
                    val b = ByteArray(size.toInt()); readFully(input, b); skip(input, padded - size)
                    longName = paxPath(String(b, Charsets.UTF_8)); continue
                }
                'g' -> { skip(input, padded); continue }
                '0', '\u0000' -> {
                    val limited = Limited(input, size)
                    onFile(Entry(name, size, true), limited)
                    skip(input, limited.remaining + (padded - size))
                }
                else -> skip(input, padded)
            }
        }
    }

    private fun paxPath(text: String): String? {
        var i = 0
        while (i < text.length) {
            val sp = text.indexOf(' ', i); if (sp < 0) break
            val len = text.substring(i, sp).toIntOrNull() ?: break
            val rec = text.substring(sp + 1, minOf(text.length, i + len)).trimEnd('\n')
            if (rec.startsWith("path=")) return rec.removePrefix("path=")
            i += len
        }
        return null
    }

    private class Limited(val inp: InputStream, var remaining: Long) : InputStream() {
        override fun read(): Int { if (remaining <= 0) return -1; val b = inp.read(); if (b >= 0) remaining--; return b }
        override fun read(b: ByteArray, off: Int, len: Int): Int {
            if (remaining <= 0) return -1
            val n = inp.read(b, off, minOf(len.toLong(), remaining).toInt())
            if (n > 0) remaining -= n
            return n
        }
        override fun close() {}
    }

    private fun readFully(i: InputStream, b: ByteArray): Boolean {
        var off = 0
        while (off < b.size) { val n = i.read(b, off, b.size - off); if (n < 0) return off != 0 && throw EOFException("tar: truncated"); off += n }
        return true
    }

    private fun skip(i: InputStream, n0: Long) {
        var n = n0
        val buf = ByteArray(8192)
        while (n > 0) { val r = i.read(buf, 0, minOf(n, buf.size.toLong()).toInt()); if (r < 0) throw EOFException("tar: truncated"); n -= r }
    }

    private fun cString(b: ByteArray, off: Int, len: Int): String {
        var end = off
        while (end < off + len && b[end].toInt() != 0) end++
        return String(b, off, end - off, Charsets.UTF_8)
    }

    private fun octal(b: ByteArray, off: Int, len: Int): Long {
        if (b[off].toInt() and 0x80 != 0) {                    // GNU base-256 for big files
            var v = 0L
            for (i in off + 1 until off + len) v = (v shl 8) or (b[i].toLong() and 0xFF)
            return v
        }
        val s = cString(b, off, len).trim()
        return if (s.isEmpty()) 0 else s.toLong(8)
    }
}
