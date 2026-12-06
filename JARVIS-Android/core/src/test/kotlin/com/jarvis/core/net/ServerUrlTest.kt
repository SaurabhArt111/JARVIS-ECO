package com.jarvis.core.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerUrlTest {
    @Test fun anySpellingGivesTheSameApiBaseAndRelay() {
        val cases = mapOf(
            "192.168.1.50:8787" to ("http://192.168.1.50:8787" to "ws://192.168.1.50:8787/ws"),
            "http://192.168.1.50:8787/" to ("http://192.168.1.50:8787" to "ws://192.168.1.50:8787/ws"),
            "ws://10.0.0.5:8787/ws" to ("http://10.0.0.5:8787" to "ws://10.0.0.5:8787/ws"),
            "https://jarvis.example.com" to ("https://jarvis.example.com" to "wss://jarvis.example.com/ws"),
            "wss://jarvis.example.com/ws" to ("https://jarvis.example.com" to "wss://jarvis.example.com/ws"),
            "https://example.com/jarvis/api/report" to ("https://example.com/jarvis" to "wss://example.com/jarvis/ws"),
        )
        for ((raw, want) in cases) {
            assertEquals(raw, want.first, ServerUrl.httpBase(raw))
            assertEquals(raw, want.second, ServerUrl.wsUrl(raw))
        }
        assertEquals("", ServerUrl.httpBase("ftp://x"))
    }

    @Test fun localhostIsLoopbackAndMapsToTheEmulatorHost() {
        assertTrue(ServerUrl.isLoopback("http://localhost:8787"))
        assertEquals("http://10.0.2.2:8787", ServerUrl.forEmulator("localhost:8787"))
    }
}
