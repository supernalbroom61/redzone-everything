package com.redzone.agent

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SeekTest {
    @Test fun positionMovesOnSinceTheLastReport() {
        assertEquals(12_000L, Seek.position(10_000, 1_000, 1f, 3_000))
        assertEquals(10_000L, Seek.position(10_000, 1_000, 0f, 3_000))   // paused: stays put
    }

    @Test fun anAppThatSeeksJumpsExactlyToThePlay() {
        val p = Seek.back(37.5, liveMs = 600_000, canSeek = true, stepS = 10.0)
        assertTrue(p.exact)
        assertEquals(562_500L, p.seekToMs)
        assertEquals(0, p.presses)
        assertEquals(37.5, p.movedS, 0.001)
    }

    @Test fun neverSeeksBeforeTheStartOfTheStream() {
        val p = Seek.back(120.0, liveMs = 30_000, canSeek = true, stepS = 10.0)
        assertEquals(0L, p.seekToMs)
        assertEquals(30.0, p.movedS, 0.001)
    }

    @Test fun otherwiseRewindPressesRoundUpSoItLandsBeforeThePlay() {
        val p = Seek.back(37.5, liveMs = null, canSeek = false, stepS = 10.0)
        assertFalse(p.exact)
        assertNull(p.seekToMs)
        assertEquals(4, p.presses)
        assertEquals(40.0, p.movedS, 0.001)
        // An app that says it seeks but gives no position: presses too.
        assertEquals(4, Seek.back(37.5, liveMs = 0, canSeek = true, stepS = 10.0).presses)
    }

    @Test fun pressesAreCapped() {
        assertEquals(Seek.MAX_PRESSES, Seek.back(3600.0, null, false, 10.0).presses)
        assertEquals(0, Seek.back(-5.0, null, false, 10.0).presses)
    }

    @Test fun theLiveEdgeKeepsMovingWhileTheReplayPlays() {
        val mark = LiveMark("com.amazon.firetv.youtube.tv", liveMs = 600_000, at = 50_000)
        assertEquals(615_000L, mark.liveNow(65_000))
        assertEquals(600_000L, mark.liveNow(40_000))   // a clock that went backwards never moves live back
        // A second replay in the same stream lands relative to live, not to the old footage on screen.
        val p = Seek.back(20.0, mark.liveNow(65_000), canSeek = true, stepS = 10.0)
        assertEquals(595_000L, p.seekToMs)
    }
}
