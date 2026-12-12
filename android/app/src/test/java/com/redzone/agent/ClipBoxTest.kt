package com.redzone.agent

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ClipBoxTest {
    private fun spec(extra: String = "") = ClipSpec.parse(JSONObject(
        """{"id":"c-123","url":"https://cdn.example/td.m3u8","start_s":2,"dur_s":18.0,"title":"Touchdown",
            "sub":"KC · Mahomes 12-yd pass to Kelce","color":"#E31837","team":"kc","game":"KC 21 – BUF 17 · Q3",
            "box":{"x":0.62,"y":0.06,"w":0.35,"h":0.35},"audio":false,"enter":"slide","exit":"scale"$extra}"""))!!

    // --- parsing --------------------------------------------------------------------------------

    @Test fun parsesTheSharedSpec() {
        val c = spec()
        assertEquals("c-123", c.id)
        assertEquals(2.0, c.startS, 0.0)
        assertEquals(18.0, c.durS, 0.0)
        assertEquals("TOUCHDOWN", c.title)
        assertEquals("KC", c.team)
        assertEquals(0xFFE31837.toInt(), c.color)
        assertEquals(0.62, c.x, 1e-9)
        assertEquals("scale", c.exit)
        assertFalse(c.audio)
        assertEquals("HIGHLIGHT", c.chip)
    }

    @Test fun defaultsAreQuietAndSane() {
        val c = ClipSpec.parse(JSONObject("""{"id":"a","url":"http://192.168.1.5:8000/c.mp4"}"""))!!
        assertFalse(c.audio)                       // sound off unless asked
        assertEquals(0.0, c.durS, 0.0)
        assertEquals("slide", c.enter)
        assertEquals(0.35, c.w, 1e-9)
        assertNull(c.color)
    }

    @Test fun clampsAndClips() {
        val c = ClipSpec.parse(JSONObject("""{"id":"a","url":"https://x.example/a.mp4","dur_s":9999,"start_s":-4,
            "title":"an extremely long title for a tv","enter":"spin","chip":"replay",
            "box":{"x":0.95,"y":-1,"w":3,"h":0.01}}"""))!!
        assertEquals(ClipSpec.MAX_DUR_S, c.durS, 0.0)
        assertEquals(0.0, c.startS, 0.0)
        assertTrue(c.title.length <= 12)
        assertEquals("slide", c.enter)
        assertEquals("REPLAY", c.chip)
        assertEquals(0.9, c.w, 1e-9)
        assertEquals(0.15, c.h, 1e-9)
        assertTrue(c.x + c.w <= 1.0 + 1e-9)
        assertEquals(0.0, c.y, 0.0)
    }

    @Test fun refusesNoIdOrOddLinks() {
        assertNull(ClipSpec.parse(JSONObject("""{"url":"https://x.example/a.mp4"}""")))
        assertNull(ClipSpec.parse(JSONObject("""{"id":"a"}""")))
        assertNull(ClipSpec.parse(JSONObject("""{"id":"a","url":"file:///a.mp4"}""")))
        assertNull(ClipSpec.parse(JSONObject("""{"id":"a","url":"javascript:alert(1)"}""")))
        assertNull(ClipSpec.parse(JSONObject("""{"id":"a","url":"https://x.example/a b.mp4"}""")))
    }

    // --- geometry -------------------------------------------------------------------------------

    private fun inside(p: IntArray, w: Int, h: Int) {
        val ins = SafeArea.insets(w, h)
        assertTrue("left ${p[0]}", p[0] >= ins[0])
        assertTrue("top ${p[1]}", p[1] >= ins[1])
        assertTrue("right ${p[0] + p[2]}", p[0] + p[2] <= w - ins[2])
        assertTrue("bottom ${p[1] + p[3]}", p[1] + p[3] <= h - ins[3])
    }

    @Test fun boxStaysInsideTheSafeAreaAndKeepsItsShape() {
        for ((w, h) in listOf(1920 to 1080, 1280 to 720, 3840 to 2160)) {
            val p = ClipLayout.place(spec(), w, h)
            inside(p, w, h)
            assertEquals(ClipLayout.ASPECT, p[2].toDouble() / p[3], 0.02)
            // the video part is 16:9
            assertEquals(16.0 / 9.0, p[2].toDouble() / ClipLayout.videoHeight(p[3]), 0.03)
        }
    }

    @Test fun rightBoxHugsTheRightEdgeLowBoxHugsTheBottom() {
        val p = ClipLayout.place(spec(), 1920, 1080)
        assertEquals(1920 - SafeArea.insets(1920, 1080)[2], p[0] + p[2])
        val low = ClipSpec.parse(JSONObject("""{"id":"a","url":"https://x.example/a.mp4","box":{"x":0.02,"y":0.6,"w":0.3,"h":0.38}}"""))!!
        val q = ClipLayout.place(low, 1920, 1080)
        inside(q, 1920, 1080)
        assertEquals(SafeArea.insets(1920, 1080)[0], q[0])
        assertEquals(1080 - SafeArea.insets(1920, 1080)[3], q[1] + q[3])
        assertEquals(-1, ClipLayout.slideSide(low))
        assertEquals(1, ClipLayout.slideSide(spec()))
    }

    @Test fun cornerGraphicsSteerAround() {
        val topRight = ClipLayout.area(spec(), 1920, 1080)
        assertTrue(ClipLayout.hidesScorebug(topRight))
        assertFalse(ClipLayout.movesHeadsup(topRight))
        val low = ClipSpec.parse(JSONObject("""{"id":"a","url":"https://x.example/a.mp4","box":{"x":0.6,"y":0.6,"w":0.38,"h":0.38}}"""))!!
        val bottomRight = ClipLayout.area(low, 1920, 1080)
        assertTrue(ClipLayout.movesHeadsup(bottomRight))
        assertFalse(ClipLayout.hidesScorebug(bottomRight))
        assertFalse(ClipLayout.hidesScorebug(null))
    }

    @Test fun programHidesTheScoreBugAndMovesTheHeadsUp() {
        val p = Program { 0L }
        p.apply(Graphic(Kind.SCOREBUG, score = "KC 21 BUF 17"))
        p.apply(Graphic(Kind.HEADSUP, title = "KC @ BUF", seconds = 5.0))
        assertNotNull(p.frame().scorebug)
        assertFalse(p.frame().headsupMoved)
        p.clipArea = ClipLayout.area(spec(), 1920, 1080)
        assertNull(p.frame().scorebug)
        assertNotNull(p.frame().headsup)                  // the countdown never hides
        p.clipArea = doubleArrayOf(0.6, 0.6, 0.35, 0.35)
        assertTrue(p.frame().headsupMoved)
        assertNotNull(p.frame().scorebug)
        p.clipArea = null
        assertNotNull(p.frame().scorebug)
        assertFalse(p.frame().headsupMoved)
    }

    // --- state ----------------------------------------------------------------------------------

    @Test fun loadingPlayingEnded() {
        var now = 0L
        val m = ClipMachine { now }
        assertEquals(ClipStatus.IDLE, m.status())
        assertEquals(ClipMachine.Go.ENTER, m.start(spec()))
        assertEquals("loading", m.status().json().getString("state"))
        now = 900
        assertTrue(m.firstFrame("c-123"))
        assertFalse(m.firstFrame("c-123"))         // only once
        m.progress("c-123", 3.24, 18.0)
        assertEquals(3.2, m.status().json().getDouble("pos_s"), 0.0)
        assertTrue(m.ended("c-123"))
        val s = m.status()
        assertEquals(ClipState.ENDED, s.state)
        assertEquals("c-123", s.id)
        assertEquals(18.0, s.posS, 0.0)
        assertNull(m.tick())
        // a stop after it ended changes nothing
        assertEquals(ClipMachine.Go.NOTHING, m.stop("c-123"))
    }

    @Test fun replaceCrossfadesAndIgnoresTheOldClip() {
        val m = ClipMachine { 0L }
        m.start(spec())
        m.firstFrame("c-123")
        val next = spec().copy(id = "c-124")
        assertEquals(ClipMachine.Go.REPLACE, m.start(next))
        assertEquals("loading", m.status().state.wire)
        assertFalse(m.ended("c-123"))              // the old one running out doesn't end the new
        assertFalse(m.failed("c-123", "x"))
        assertTrue(m.firstFrame("c-124"))
        assertEquals("c-124", m.status().id)
        assertEquals(ClipState.PLAYING, m.status().state)
    }

    @Test fun stopOnlyStopsThatClip() {
        val m = ClipMachine { 0L }
        assertEquals(ClipMachine.Go.NOTHING, m.stop("c-123"))
        m.start(spec())
        assertEquals(ClipMachine.Go.NOTHING, m.stop("someone-else"))
        assertEquals(ClipMachine.Go.EXIT, m.stop("c-123"))
        assertEquals(ClipStatus.IDLE, m.status())
        m.start(spec())
        assertEquals(ClipMachine.Go.EXIT, m.stop(""))   // blank = whatever plays
    }

    @Test fun noPictureInSixSecondsIsAnError() {
        var now = 1000L
        val m = ClipMachine { now }
        m.start(spec())
        assertEquals(1000L + ClipMachine.FIRST_FRAME_MS, m.deadline())
        now += ClipMachine.FIRST_FRAME_MS - 1
        assertNull(m.tick())
        now += 1
        assertEquals("c-123", m.tick())
        val s = m.status()
        assertEquals(ClipState.ERROR, s.state)
        assertTrue(s.err.isNotEmpty())
        assertFalse(m.firstFrame("c-123"))         // a late frame doesn't bring it back
        assertNull(m.tick())
        assertNull(m.deadline())
    }

    @Test fun playerErrorIsReported() {
        val m = ClipMachine { 0L }
        m.start(spec())
        assertTrue(m.failed("c-123", "ERROR_CODE_IO_BAD_HTTP_STATUS"))
        val j = m.status().json()
        assertEquals("error", j.getString("state"))
        assertEquals("ERROR_CODE_IO_BAD_HTTP_STATUS", j.getString("err"))
        // after an error a new clip comes in fresh, not as a crossfade
        assertEquals(ClipMachine.Go.ENTER, m.start(spec().copy(id = "c-2")))
    }
}
