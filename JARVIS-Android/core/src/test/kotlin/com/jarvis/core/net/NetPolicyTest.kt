package com.jarvis.core.net

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class NetPolicyTest {
    @Test fun homeServersArePrivateTheInternetIsNot() {
        for (h in listOf("192.168.1.20", "10.77.108.28", "172.20.0.5", "100.64.3.9", "localhost", "jarvis.local", "[fd00::1]", "127.0.0.1"))
            assertTrue(h, NetPolicy.isPrivateHost(h))
        for (h in listOf("8.8.8.8", "172.32.0.1", "jarvis.example.com", "100.128.0.1", "", "192.169.0.1"))
            assertFalse(h, NetPolicy.isPrivateHost(h))
    }

    @Test fun plainHttpIsRefusedOnlyForTheInternet() = runBlocking {
        val c = JdkHttpClient()
        val e = try { c.execute(HttpRequest("http://example.com/api/hello")); null } catch (x: NetworkException) { x }
        assertTrue(e!!.message!!.contains("Only HTTPS"))
        // a LAN address passes the policy (the connection itself fails here: nothing listens)
        val lan = try { c.execute(HttpRequest("http://192.168.255.254:9/api/hello", timeoutMs = 300)); "answered" } catch (x: NetworkException) { x.message ?: "" }
        assertFalse(lan.contains("Only HTTPS"))
        assertEquals(true, true)
    }
}
