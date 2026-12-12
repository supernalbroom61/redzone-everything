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
        p.apply(g(held))                    // while the cover is up the card has the score: the strip steps aside
        assertNull(p.frame().scorebug)
        p.apply(g("""{"kind":"live"}"""))
        assertNotNull(p.frame().scorebug)   // ...and is back the moment the game plays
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

    @Test fun theCoverWipesWhenTheGamePlaysAndTheLowerThirdStaysABeat() {
        p.apply(g("""{"kind":"bumper","title":"RED ZONE","line":"WSH 1st & Goal at PHI 4","seconds":3,"hold":true,"hold_s":45,"dim":true}"""))
        assertTrue(p.frame().dim)            // covered from before the switch
        now += 2_300                         // the app loads behind the cover
        assertTrue(p.frame().dim)
        p.apply(g("""{"kind":"live"}"""))
        val f = p.frame()
        assertFalse(f.dim)                   // cover gone at once (TvGraphics wipes it since the card is still up)
        assertNotNull(f.bumper)              // the "next game" lower third
        now += 2_999
        assertNotNull(p.frame().bumper)
        now += 2
        assertTrue(p.frame().empty)          // nothing lingers
    }

    @Test fun teamsAndColorsComeThroughForTheScoreChips() {
        val b = g("""{"kind":"bumper","line":"x","away":"WSH","home":"PHI","away_score":24,"home_score":"27",
            "away_color":"#5A1414","home_color":"004c54","poss":"WSH"}""")
        assertTrue(b.hasTeams)
        assertEquals("24", b.awayScore)
        assertEquals("27", b.homeScore)
        assertEquals(0xFF5A1414.toInt(), b.awayColor)
        assertEquals(0xFF004C54.toInt(), b.homeColor)
        assertEquals("WSH", b.poss)
        val junk = g("""{"kind":"bumper","away":"WSH","away_color":"red","home_color":"#12345"}""")
        assertFalse(junk.hasTeams)           // no home team: the plain score line is drawn
        assertNull(junk.awayColor)
        assertNull(junk.homeColor)
    }

    @Test fun chipTextStaysReadableOnAnyTeamColor() {
        assertEquals(TeamColor.WHITE, TeamColor.textOn(0xFF004C54.toInt()))     // dark green: white text
        assertEquals(TeamColor.INK, TeamColor.textOn(0xFFFFB612.toInt()))       // gold: dark text
        assertEquals(TeamColor.INK, TeamColor.textOn(0xFFFFFFFF.toInt()))
        assertEquals(TeamColor.SLATE, TeamColor.chip(0xFF000000.toInt()))       // black would vanish on the card
        assertEquals(TeamColor.SLATE, TeamColor.chip(null))
        assertEquals(0xFF004C54.toInt(), TeamColor.chip(0xFF004C54.toInt()))
    }

    @Test fun theBrainWaitsForTheCoverOnlyOnAHeldCut() {
        assertTrue(Cut.waitsForCover(g(held)))
        assertFalse(Cut.waitsForCover(g("""{"kind":"bumper","seconds":1.5}""")))
        assertFalse(Cut.waitsForCover(g("""{"kind":"live"}""")))
        assertFalse(Cut.waitsForCover(g("""{"kind":"scorebug","score":"a"}""")))
    }

    @Test fun animationsAreBroadcastQuick() {
        for (ms in listOf(TvGraphics.IN_MS, TvGraphics.OUT_MS, TvGraphics.COVER_IN_MS, TvGraphics.WIPE_MS, TvGraphics.FADE_MS)) {
            assertTrue("$ms ms", ms in 250L..400L)
        }
    }

    @Test fun infoListsWhatThisAppDraws() {
        assertEquals(listOf("bumper", "live", "replay", "scorebug", "headsup", "multiview", "clear"), Graphic.KINDS)
    }

    private val mv = """{"kind":"multiview","boxes":[
        {"x":0,"y":0,"w":0.5,"h":0.5,"tag":"RED ZONE","line":"WSH 1st & Goal at PHI 4","away":"WSH","home":"PHI","away_score":24,"home_score":27,"audio":true},
        {"x":0.5,"y":0,"w":0.5,"h":0.5,"line":"BUF 2nd & 7","meta":"Q3 3:20"},
        {"x":2,"y":-1,"w":0.01,"h":0.5},{"x":0,"y":0.5,"w":0.5,"h":0.5},{"x":0.5,"y":0.5,"w":0.5,"h":0.5},{"x":0,"y":0,"w":1,"h":1}]}"""

    @Test fun multiviewLabelsParseClampedAndAtMostFour() {
        val m = g(mv)
        assertEquals(Kind.MULTIVIEW, m.kind)
        assertEquals(3, m.boxes.size)        // 4 read, the slivered one dropped
        assertTrue(m.boxes[0].audio && m.boxes[0].hasTeams)
        assertEquals("RED ZONE", m.boxes[0].tag)
        assertFalse(m.boxes[1].audio)
    }

    @Test fun multiviewLabelsStayUntilClearedOrTheNextCut() {
        p.apply(g(mv))
        p.apply(g("""{"kind":"scorebug","score":"A 1 · B 2"}"""))
        now += 600_000
        assertNotNull(p.frame().multiview)
        assertNull(p.frame().scorebug)      // each box has its score: the strip steps aside
        p.apply(g("""{"kind":"clear","what":"multiview"}"""))
        assertNull(p.frame().multiview)
        assertNotNull(p.frame().scorebug)
        p.apply(g(mv))
        p.apply(g(held))                    // a cut: leaving Multiview
        assertNull(p.frame().multiview)
    }

    @Test fun multiviewLabelSitsInsideItsBoxAndTheSafeArea() {
        val tl = MvBox(0.0, 0.0, 0.5, 0.5)
        assertEquals(listOf(96, 54), MvLayout.anchor(tl, 1920, 1080, 20).toList())   // pushed in to the safe area
        val br = MvBox(0.5, 0.5, 0.5, 0.5)
        assertEquals(listOf(980, 560), MvLayout.anchor(br, 1920, 1080, 20).toList())
        assertEquals(1920 - 96 - 980, MvLayout.maxWidth(br, 1920, 1080, 20))
        assertEquals(960 - 20 - 96, MvLayout.maxWidth(tl, 1920, 1080, 20))
    }

    @Test fun bannerIconsAreDrawnShapesInsideTheirGrid() {
        assertEquals(BannerIcon.PHONE, BannerIcon.parse(" Phone "))
        assertEquals(BannerIcon.AUTO, BannerIcon.parse("auto"))
        assertNull(BannerIcon.parse(""))
        assertNull(BannerIcon.parse(null))
        assertNull(BannerIcon.parse("\uD83D\uDCF1"))
        for (icon in BannerIcon.values()) {
            val shapes = icon.shapes()
            assertTrue(shapes.isNotEmpty())
            for (s in shapes) {
                val xs = when (s) {
                    is IconShape.Block -> listOf(s.l, s.t, s.r, s.b)
                    is IconShape.Outline -> listOf(s.l, s.t, s.r, s.b)
                    is IconShape.Dot -> listOf(s.cx - s.r, s.cy - s.r, s.cx + s.r, s.cy + s.r)
                    is IconShape.Triangle -> listOf(s.x1, s.y1, s.x2, s.y2, s.x3, s.y3)
                }
                assertTrue("$icon $s", xs.all { it in 0f..24f })
            }
        }
    }

    @Test fun theMultiviewCardIsAPictureNotWords() {
        val c = g("""{"kind":"bumper","icon":"grid","cells":3,"title":"","line":"WSH 24 · PHI 27","hold":true,"dim":true,
            "games":[{"away":"WSH","home":"PHI","away_score":24,"home_score":27,"away_color":"#5A1414","home_color":"#004C54"},
                     {"away":"BUF","home":"KC"},{"line":"no teams: dropped"},{"away":"A","home":"B"},{"away":"C","home":"D"}]}""")
        assertEquals("grid", c.icon)
        assertEquals(3, c.cells)
        assertEquals(listOf("WSH", "BUF", "A"), c.games.map { it.away })    // at most four read, the empty one dropped
        assertEquals(0xFF004C54.toInt(), c.games[0].homeColor)
        assertTrue(Cut.waitsForCover(c))                                   // still a real cover
        assertEquals("", g("""{"kind":"bumper","icon":"phone"}""").icon)   // only the grid is a card icon
        p.apply(g(mv))
        p.apply(c)
        assertNull(p.frame().multiview)                                    // the card drops the old labels
    }

    @Test fun multiviewIconsStayInsideTheirGrid() {
        for (shapes in listOf(MvIcon.grid(2), MvIcon.grid(3), MvIcon.grid(4), MvIcon.SPEAKER)) {
            for (s in shapes) {
                val xs = when (s) {
                    is IconShape.Block -> listOf(s.l, s.t, s.r, s.b)
                    is IconShape.Outline -> listOf(s.l, s.t, s.r, s.b)
                    is IconShape.Dot -> listOf(s.cx - s.r, s.cy - s.r, s.cx + s.r, s.cy + s.r)
                    is IconShape.Triangle -> listOf(s.x1, s.y1, s.x2, s.y2, s.x3, s.y3)
                }
                assertTrue("$s", xs.all { it in 0f..24f })
            }
        }
        assertEquals(2, MvIcon.grid(2).size)
        assertEquals(4, MvIcon.grid(4).size)
    }
}
