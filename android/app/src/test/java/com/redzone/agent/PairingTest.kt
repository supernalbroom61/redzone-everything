package com.redzone.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingTest {
    @Test
    fun codeIsEasyToReadOffATv() {
        repeat(200) {
            val t = Pairing.newToken()
            assertEquals(8, t.length)
            assertTrue(t, t.none { it in "01OI" })       // the phone (and redzone/tvsetup.py) rely on this
        }
        assertEquals("ABCD-EFGH", Pairing.pretty("ABCDEFGH"))
        assertEquals("ABC", Pairing.pretty("ABC"))
    }
}
