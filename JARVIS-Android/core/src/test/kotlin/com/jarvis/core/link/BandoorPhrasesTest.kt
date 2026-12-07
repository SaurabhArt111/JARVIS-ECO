package com.jarvis.core.link

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class BandoorPhrasesTest {
    @Test fun phrasesMapToActions() {
        for (t in listOf("activate barndoor protocol", "start the barn door protocol", "activate bhandoor protocol", "Jarvis, start the bandoor protocol", "bhandoor protocol on", "lock my pc with bhandoor", "please engage bhandoor protocol."))
            assertEquals(t, "lock", Handoff.bandoorAction(t))
        for (t in listOf("deactivate bhandoor protocol", "unlock my pc", "turn off the bandoor", "bhandoor off", "unlock my laptop from bhandoor"))
            assertEquals(t, "unlock", Handoff.bandoorAction(t))
        for (t in listOf("is my pc locked", "is bhandoor active"))
            assertEquals(t, "status", Handoff.bandoorAction(t))
    }

    @Test fun ordinaryRequestsAreNotBandoor() {
        for (t in listOf("lock my pc", "lock the phone", "what is bhandoor", "open the door", "unlock my phone", "call bhandoor"))
            assertNull(t, Handoff.bandoorAction(t))
    }
}
