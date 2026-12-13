package com.jarvis.core.link

import org.junit.Assert.assertEquals
import org.junit.Test
import java.nio.ByteBuffer

/** v1.4.6: the Bluetooth "Nearby" code must be the same on the phone and the PC (Backend/link/nearby.py token()). */
class BleTokenVectorTest {
    @Test fun matchesThePc() {
        val key = ByteArray(32) { it.toByte() }
        val t = LinkCrypto.hmac(key, "JL1-BLE".toByteArray() + ByteBuffer.allocate(8).putLong(1L).array()).copyOf(8)
        assertEquals("351589e63d782633", LinkCrypto.hex(t))
    }
}
