package com.redzone.agent

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GraphicsTest {
    private var now = 10_000L
    private val p = Program { now }

    private fun g(json: String) = Graphic.parse(JSONObject(json))!!

    private val held = """{"kind":"bumper","title":"RED ZONE","line":"WSH 1st & Goal at PHI 4","seconds":1.5,"hold":true,"hold_s":45,"dim":true}"""

    @Test fun parsingClipsTextAndKeepsTimesSane() {
        val long = "x".repeat(300)
        val b = g("""{"kind":"bumper","line":"  WSH   1st &\n Goal ","title":"$long","seconds":999,"hold_s":-4}""")
        assertEquals("WSH 1st & Goal", b.line)
        assertEquals(90, b.title.length)
        assertTrue(b.title.endsWith("…"))
        assertEquals(120.0, b.seconds, 0.0)
        assertEquals(1.0, b.holdS, 0.0)
        assertEquals("all", g("""{"kind":"clear","what":"everything!"}""").what)
        assertNull(Graphic.parse(JSONObject("""{"kind":"fireworks"}""")))
        assertEquals(Kind.BANNER, Graphic.parse(JSONObject("""{"text":"hi"}"""))!!.kind)
    }

    @Test fun heldBumperCoversTheLoadThenHangsOnABeat() {
        p.apply(g(held))
        now += 8_000                       // the stream is still loading: card up, picture dimmed
        assertNotNull(p.frame().bumper)
        assertTrue(p.frame().dim)
        p.apply(g("""{"kind":"live"}"""))
        assertFalse(p.frame().dim)          // the dimming lifts the moment the game plays
        now += 1_400
        assertEquals("RED ZONE", p.frame().bumper!!.title)
        now += 200
        assertTrue(p.frame().empty)         // 1.5 s after live: gone
    }

    @Test fun aHeldBumperNeverSticksIfLiveNeverComes() {
        p.apply(g(held))
        now += 44_000
        assertNotNull(p.frame().bumper)
        now += 1_001
        assertTrue(p.frame().empty)
    }

    @Test fun unheldBumperIsAShortSting() {
        p.apply(g("""{"kind":"bumper","title":"LIVE","seconds":1.5,"dim":true}"""))
        assertFalse(p.frame().dim)          // dimming is only for covering a load
        now += 1_499
        assertNotNull(p.frame().bumper)
        now += 2
        assertNull(p.frame().bumper)
    }

    @Test fun replayBugStaysForTheReplayAndGoesWhenBackToLive() {
        p.apply(g(held))
        p.apply(g("""{"kind":"replay","title":"REPLAY","line":"Daniels 35-yd TD to McLaurin","seconds":40}"""))
        assertFalse(p.frame().dim)
        now += 1_600
        val f = p.frame()
        assertNull(f.bumper)                // the bumper let go...
        assertEquals("Daniels 35-yd TD to McLaurin", f.replay!!.line)   // ...the bug stays
        now += 20_000
        p.apply(g(held))                    // the next cut takes it down at once
        assertNull(p.frame().replay)
        p.apply(g("""{"kind":"replay","line":"again","seconds":40}"""))
        p.apply(g("""{"kind":"live"}"""))
        assertNull(p.frame().replay)
    }

    @Test fun replayBugTimesOutOnItsOwn() {
        p.apply(g("""{"kind":"replay","line":"x","seconds":30}"""))
        now += 30_000
        assertNull(p.frame().replay)
    }

    @Test fun scoreStripStaysUntilClearedOrItsTimeRunsOut() {
        p.apply(g("""{"kind":"scorebug","score":"WSH 24 · PHI 27","meta":"Q4 2:11","sub":"NEXT · KC @ BUF"}"""))
        now += 3_600_000
        assertEquals("NEXT · KC @ BUF", p.frame().scorebug!!.sub)
        p.apply(g(held))                    // cuts don't touch it
        assertNotNull(p.frame().scorebug)
        p.apply(g("""{"kind":"clear","what":"scorebug"}"""))
        assertNull(p.frame().scorebug)
        assertNotNull(p.frame().bumper)
        p.apply(g("""{"kind":"scorebug","score":"a","seconds":90}"""))
        now += 90_000
        assertNull(p.frame().scorebug)
    }

    @Test fun headsUpCountsDownAndTheCutOrStayReplacesIt() {
        p.apply(g("""{"kind":"headsup","title":"KC @ BUF","seconds":5}"""))
        assertEquals(5, p.frame().headsupLeft)
        assertEquals(now + 1_000, p.nextChange())
        now += 1_200
        assertEquals(4, p.frame().headsupLeft)
        assertEquals(now + 800, p.nextChange())
        p.apply(Graphic(Kind.BANNER))       // "Staying on ..." banner
        assertNull(p.frame().headsup)
        p.apply(g("""{"kind":"headsup","title":"KC @ BUF","seconds":5}"""))
        p.apply(g(held))
        assertNull(p.frame().headsup)
    }

    @Test fun clearAllEmptiesTheScreen() {
        p.apply(g(held))
        p.apply(g("""{"kind":"scorebug","score":"a"}"""))
        p.apply(g("""{"kind":"clear"}"""))
        assertTrue(p.frame().empty)
        assertNull(p.nextChange())
    }

    @Test fun nextChangeIsTheSoonestTimer() {
        p.apply(g(held))
        assertEquals(now + 45_000, p.nextChange())
        p.apply(g("""{"kind":"live"}"""))
        assertEquals(now + 1_500, p.nextChange())
    }

    @Test fun safeAreaIsFivePercentAndSizesScaleWithTheScreen() {
        val i = SafeArea.insets(1920, 1080)
        assertEquals(listOf(96, 54, 96, 54), i.toList())
        assertEquals(listOf(192, 108, 192, 108), SafeArea.insets(3840, 2160).toList())
        assertEquals(42f, SafeArea.px(1080, 42f), 0.001f)
        assertEquals(28f, SafeArea.px(720, 42f), 0.001f)
    }

    @Test fun infoListsWhatThisAppDraws() {
        assertEquals(listOf("bumper", "live", "replay", "scorebug", "headsup", "clear"), Graphic.KINDS)
    }
}
