package com.redzone.agent

import org.json.JSONObject
import kotlin.math.ceil

/**
 * TV graphics the brain asks for (POST /overlay with a "kind"; the words come from redzone/production.py).
 * This file is the pure part: what each request means and what should be on screen when. TvGraphics.kt
 * draws it, in one overlay window over the streaming app (never a split screen, never a second app).
 *
 *   bumper   goes up BEFORE the switch. icon="grid" (+ cells, games): the Multiview card, no words: a small
 *            grid with as many cells as boxes and each game's score chips in team colors. hold=true keeps it up until "live" or "replay" says the new stream
 *            plays; with dim=true the picture is covered meanwhile (no black, no loading screen, no
 *            "Who's watching"). Then the cover wipes away and the card stays `seconds` more as the
 *            "next game" lower third (teams, score in team colors, down & distance), and slides out
 *   live     the stream is up: let the bumper go; also ends the REPLAY bug (back to live)
 *   replay   REPLAY bug in the corner for `seconds` while a rewound play is on
 *   scorebug small score strip + "next up" (seconds 0 = until cleared)
 *   headsup  "Up next" countdown card before Auto switches
 *   multiview small labels on each box of YouTube TV's Multiview (teams, score, situation, a RED ZONE tag) and
 *            which box you hear; `boxes` = [{x, y, w, h} as fractions of the screen + the words]. Stays until
 *            cleared or the next cut (a bumper means Pulse is leaving Multiview)
 *   clear    what = all | bumper | replay | scorebug | headsup | multiview
 */
enum class Kind { BUMPER, LIVE, REPLAY, SCOREBUG, HEADSUP, MULTIVIEW, CLEAR, BANNER }

/** One box of YouTube TV's Multiview and its label. x, y, w, h: fractions of the screen (0-1). */
data class MvBox(
    val x: Double, val y: Double, val w: Double, val h: Double,
    val line: String = "", val meta: String = "", val tag: String = "", val score: String = "",
    val away: String = "", val home: String = "", val awayScore: String = "", val homeScore: String = "",
    val awayColor: Int? = null, val homeColor: Int? = null, val poss: String = "",
    val audio: Boolean = false,
) {
    val hasTeams: Boolean get() = away.isNotEmpty() && home.isNotEmpty()
}

data class Graphic(
    val kind: Kind,
    val title: String = "",
    val line: String = "",
    val meta: String = "",
    val score: String = "",
    val sub: String = "",
    val seconds: Double = 0.0,
    val hold: Boolean = false,
    val holdS: Double = 45.0,
    val dim: Boolean = false,
    val what: String = "all",
    val captureBack: Boolean = false,
    // Both teams, for the score chips (empty = unknown: the plain `score` line is drawn instead)
    val away: String = "",
    val home: String = "",
    val awayScore: String = "",
    val homeScore: String = "",
    val awayColor: Int? = null,
    val homeColor: Int? = null,
    val poss: String = "",          // who has the ball: a gold dot by that team
    val boxes: List<MvBox> = emptyList(),   // multiview: one label per box
    val icon: String = "",                  // bumper: "grid" = the Multiview card (no words)
    val cells: Int = 0,                     // ... how many boxes the grid shows (2-4)
    val games: List<MvBox> = emptyList(),   // ... each game's score chips (no positions)
) {
    val hasTeams: Boolean get() = away.isNotEmpty() && home.isNotEmpty()

    companion object {
        /** What /info lists, so the brain knows this app can draw them (older apps list nothing). */
        val KINDS = listOf("bumper", "live", "replay", "scorebug", "headsup", "multiview", "clear")
        val CLEARS = setOf("all", "bumper", "replay", "scorebug", "headsup", "multiview")
        private const val MAX_TEXT = 90

        /** null = not a graphic this app knows. Text is trimmed and clipped; times are kept sane. */
        fun parse(o: JSONObject): Graphic? {
            val kind = when (o.optString("kind")) {
                "bumper" -> Kind.BUMPER; "live" -> Kind.LIVE; "replay" -> Kind.REPLAY
                "scorebug" -> Kind.SCOREBUG; "headsup" -> Kind.HEADSUP; "clear" -> Kind.CLEAR
                "multiview" -> Kind.MULTIVIEW
                "", "banner" -> Kind.BANNER
                else -> return null
            }
            fun s(k: String) = o.optString(k).replace(Regex("\\s+"), " ").trim().let {
                if (it.length > MAX_TEXT) it.take(MAX_TEXT - 1).trimEnd() + "…" else it
            }
            val what = o.optString("what", "all").ifEmpty { "all" }
            return Graphic(
                kind, s("title"), s("line"), s("meta"), s("score"), s("sub"),
                seconds = o.optDouble("seconds", 0.0).let { if (it.isNaN()) 0.0 else it }.coerceIn(0.0, 120.0),
                hold = o.optBoolean("hold", false),
                holdS = o.optDouble("hold_s", 45.0).let { if (it.isNaN()) 45.0 else it }.coerceIn(1.0, 60.0),
                dim = o.optBoolean("dim", false),
                what = if (what in CLEARS) what else "all",
                captureBack = o.optBoolean("capture_back", false),
                away = s("away").take(5), home = s("home").take(5),
                awayScore = s("away_score").take(4), homeScore = s("home_score").take(4),
                awayColor = TeamColor.parse(o.optString("away_color")),
                homeColor = TeamColor.parse(o.optString("home_color")),
                poss = s("poss").take(5),
                boxes = if (kind == Kind.MULTIVIEW) boxes(o) else emptyList(),
                icon = if (kind == Kind.BUMPER && o.optString("icon") == "grid") "grid" else "",
                cells = o.optInt("cells", 0).coerceIn(0, 4),
                games = if (kind == Kind.BUMPER) chips(o) else emptyList(),
            )
        }

        /** The Multiview card's games: score chips only, at most four. */
        private fun chips(o: JSONObject): List<MvBox> {
            val arr = o.optJSONArray("games") ?: return emptyList()
            return (0 until minOf(arr.length(), 4)).mapNotNull { arr.optJSONObject(it) }.map { b ->
                fun s(k: String, n: Int) = b.optString(k).replace(Regex("\\s+"), " ").trim().take(n)
                MvBox(0.0, 0.0, 0.0, 0.0, away = s("away", 5), home = s("home", 5), awayScore = s("away_score", 4),
                    homeScore = s("home_score", 4), awayColor = TeamColor.parse(b.optString("away_color")),
                    homeColor = TeamColor.parse(b.optString("home_color")), poss = s("poss", 5))
            }.filter { it.hasTeams }
        }

        private fun boxes(o: JSONObject): List<MvBox> {
            val arr = o.optJSONArray("boxes") ?: return emptyList()
            fun f(b: JSONObject, k: String) = b.optDouble(k, 0.0).let { if (it.isNaN()) 0.0 else it }.coerceIn(0.0, 1.0)
            return (0 until minOf(arr.length(), 4)).mapNotNull { arr.optJSONObject(it) }.map { b ->
                fun s(k: String, n: Int) = b.optString(k).replace(Regex("\\s+"), " ").trim().let {
                    if (it.length > n) it.take(n - 1).trimEnd() + "…" else it
                }
                MvBox(f(b, "x"), f(b, "y"), f(b, "w"), f(b, "h"), s("line", 40), s("meta", 16), s("tag", 16),
                    s("score", 24), s("away", 5), s("home", 5), s("away_score", 4), s("home_score", 4),
                    TeamColor.parse(b.optString("away_color")), TeamColor.parse(b.optString("home_color")),
                    s("poss", 5), b.optBoolean("audio", false))
            }.filter { it.w > 0.05 && it.h > 0.05 }
        }
    }
}

/** What's on screen right now. dim = the cover over the picture while the next stream loads. */
data class Frame(
    val bumper: Graphic? = null,
    val dim: Boolean = false,
    val replay: Graphic? = null,
    val scorebug: Graphic? = null,
    val headsup: Graphic? = null,
    val headsupLeft: Int = 0,      // whole seconds left on the countdown
    val multiview: Graphic? = null,
    val headsupMoved: Boolean = false,  // the clip box is in the heads-up's corner: it sits bottom left instead
) {
    val empty: Boolean get() = bumper == null && !dim && replay == null && scorebug == null && headsup == null &&
        multiview == null
}

/** The rundown: every request changes what's up and until when. Clock = ms (SystemClock.uptimeMillis). */
class Program(private val clock: () -> Long) {
    private class Slot(val g: Graphic, var until: Long)

    private var bumper: Slot? = null
    private var held = false
    private var dimUntil = 0L
    private var replay: Slot? = null
    private var scorebug: Slot? = null
    private var headsup: Slot? = null
    private var multiview: Slot? = null

    /** Where the clip box is (fractions x, y, w, h; ClipLayout.area), or null: the corner graphics steer around it. */
    @Volatile var clipArea: DoubleArray? = null

    private fun ms(s: Double) = (s * 1000).toLong()

    fun apply(g: Graphic) {
        val now = clock()
        when (g.kind) {
            Kind.BUMPER -> {
                headsup = null              // the countdown ran out: this is the cut
                replay = null               // leaving whatever was on, replay included
                multiview = null            // ... and Multiview's labels
                held = g.hold
                bumper = Slot(g, now + if (g.hold) ms(g.holdS) else ms(g.seconds.coerceAtLeast(0.5)))
                dimUntil = if (g.dim && g.hold) bumper!!.until else 0L
            }
            Kind.LIVE -> {
                release(now)
                replay = null
            }
            Kind.REPLAY -> {
                release(now)
                replay = Slot(g, now + ms(if (g.seconds > 0) g.seconds else 30.0))
            }
            Kind.SCOREBUG -> scorebug = Slot(g, if (g.seconds > 0) now + ms(g.seconds) else Long.MAX_VALUE)
            Kind.HEADSUP -> headsup = Slot(g, now + ms(g.seconds.coerceAtLeast(1.0)))
            Kind.MULTIVIEW -> multiview = if (g.boxes.isEmpty()) null
                else Slot(g, if (g.seconds > 0) now + ms(g.seconds) else Long.MAX_VALUE)
            Kind.BANNER -> headsup = null   // "Staying on ..." replaces the countdown
            Kind.CLEAR -> {
                val w = g.what
                if (w == "all" || w == "bumper") { bumper = null; held = false; dimUntil = 0L }
                if (w == "all" || w == "replay") replay = null
                if (w == "all" || w == "scorebug") scorebug = null
                if (w == "all" || w == "headsup") headsup = null
                if (w == "all" || w == "multiview") multiview = null
            }
        }
    }

    /** The stream plays: the bumper hangs on for its `seconds`, the dimming lifts now. */
    private fun release(now: Long) {
        val b = bumper ?: return
        if (held) {
            held = false
            b.until = now + ms(b.g.seconds.coerceAtLeast(0.3))
        }
        dimUntil = 0L
    }

    fun frame(): Frame {
        val now = clock()
        if (bumper?.let { now >= it.until } == true) { bumper = null; held = false }
        if (replay?.let { now >= it.until } == true) replay = null
        if (scorebug?.let { now >= it.until } == true) scorebug = null
        if (headsup?.let { now >= it.until } == true) headsup = null
        if (multiview?.let { now >= it.until } == true) multiview = null
        val h = headsup
        val cover = now < dimUntil
        // While the cover is up the bumper card has the score: the strip steps aside and comes back after.
        // In Multiview each box has its own score: the strip steps aside then too.
        val mv = if (cover) null else multiview?.g
        // A clip box in a corner: the score bug steps aside, the heads-up card moves to the other side.
        val clip = clipArea
        val bug = if (cover || mv != null || ClipLayout.hidesScorebug(clip)) null else scorebug?.g
        return Frame(bumper?.g, cover, replay?.g, bug, h?.g,
            if (h != null) ceil((h.until - now) / 1000.0).toInt() else 0, mv,
            headsupMoved = h != null && ClipLayout.movesHeadsup(clip))
    }

    /** When the picture next changes on its own (ms, same clock), or null if nothing is timed. */
    fun nextChange(): Long? {
        val now = clock()
        val ts = listOfNotNull(bumper?.until, replay?.until, scorebug?.until?.takeIf { it != Long.MAX_VALUE },
            multiview?.until?.takeIf { it != Long.MAX_VALUE },
            dimUntil.takeIf { it > now },
            // the countdown ticks every whole second
            headsup?.let { h -> h.until - ((h.until - now - 1) / 1000) * 1000 })
        return ts.filter { it > now }.minOrNull() ?: ts.minOrNull()
    }
}

/** Team colors from the brain ("#004C54"), and what reads well on them. */
object TeamColor {
    private val HEX = Regex("[0-9a-fA-F]{6}")
    const val WHITE = 0xFFFFFFFF.toInt()
    const val INK = 0xFF0B0B0D.toInt()
    const val SLATE = 0xFF2C2C33.toInt()

    fun parse(s: String?): Int? {
        val c = s?.trim()?.removePrefix("#") ?: return null
        return if (HEX.matches(c)) (0xFF000000L or c.toLong(16)).toInt() else null
    }

    /** Relative luminance, 0 (black) to 1 (white). */
    fun luminance(c: Int): Double {
        fun ch(v: Int): Double { val x = v / 255.0; return if (x <= 0.03928) x / 12.92 else Math.pow((x + 0.055) / 1.055, 2.4) }
        return 0.2126 * ch((c shr 16) and 0xFF) + 0.7152 * ch((c shr 8) and 0xFF) + 0.0722 * ch(c and 0xFF)
    }

    /** Dark text on light team colors, white on the rest. */
    fun textOn(bg: Int): Int = if (luminance(bg) > 0.4) INK else WHITE

    /** The chip's color: the team's, unless it would vanish into the black card (then slate). */
    fun chip(c: Int?): Int = if (c == null || luminance(c) < 0.012) SLATE else c
}

/** TV-safe margins: keep graphics 5% in from every edge (overscan on older TVs). */
object SafeArea {
    const val FRACTION = 0.05
    fun insets(width: Int, height: Int): IntArray {
        val x = (width * FRACTION).toInt()
        val y = (height * FRACTION).toInt()
        return intArrayOf(x, y, x, y)
    }

    /** Pixel size for a size designed at 1080p, so the graphics look the same at 720p and 4K. */
    fun px(height: Int, at1080: Float): Float = at1080 * height / 1080f
}

/** Where each Multiview label goes: inside its box's top-left corner, kept in the TV-safe area. */
object MvLayout {
    /** Pixel left/top of the label for this box on a width x height screen; pad = gap from the box's edge. */
    fun anchor(b: MvBox, width: Int, height: Int, pad: Int): IntArray {
        val ins = SafeArea.insets(width, height)
        val x = maxOf((b.x * width).toInt() + pad, ins[0])
        val y = maxOf((b.y * height).toInt() + pad, ins[1])
        return intArrayOf(x, y)
    }

    /** The widest a label may be: its box less the padding, never past the safe area on the right. */
    fun maxWidth(b: MvBox, width: Int, height: Int, pad: Int): Int {
        val ins = SafeArea.insets(width, height)
        val left = anchor(b, width, height, pad)[0]
        val right = minOf(((b.x + b.w) * width).toInt() - pad, width - ins[2])
        return maxOf(0, right - left)
    }
}

/** The switch, as the stick sees it. */
object Cut {
    /** A held, covering bumper: answer the brain only once the cover is up, so the cut happens behind it. */
    fun waitsForCover(g: Graphic): Boolean = g.kind == Kind.BUMPER && g.hold && g.dim
}

/**
 * The small picture drawn by a plain banner, so the room sees who did what: "phone" (done on the phone),
 * "remote" (done with the TV remote), "auto" (Auto did it). Drawn with lines and dots, not an emoji: the
 * stick's fonts may show an emoji as an empty box. Shapes are on a 24 x 24 grid; AndroidDevice scales them.
 */
enum class BannerIcon {
    PHONE, REMOTE, AUTO;

    fun shapes(): List<IconShape> = when (this) {
        // A phone: rounded outline, a home dot at the bottom.
        PHONE -> listOf(IconShape.Outline(6f, 2f, 18f, 22f, 3f), IconShape.Dot(12f, 18.5f, 1.4f))
        // A TV remote: a tall narrow outline, the big round button, two small buttons below it.
        REMOTE -> listOf(IconShape.Outline(8f, 1f, 16f, 23f, 4f), IconShape.Dot(12f, 7f, 2.2f),
            IconShape.Dot(12f, 13f, 1.2f), IconShape.Dot(12f, 17f, 1.2f))
        // Auto: two arrows forward, like a fast-forward button.
        AUTO -> listOf(IconShape.Triangle(3f, 6f, 12f, 12f, 3f, 18f), IconShape.Triangle(12f, 6f, 21f, 12f, 12f, 18f))
    }

    companion object {
        /** null = no picture (an empty or unknown name): the banner is just its text. */
        fun parse(s: String?): BannerIcon? = when (s?.trim()?.lowercase()) {
            "phone" -> PHONE
            "remote" -> REMOTE
            "auto" -> AUTO
            else -> null
        }
    }
}

/** Multiview's small pictures, on the same 24 x 24 grid as the banner icons. */
object MvIcon {
    /** The boxes as YouTube TV lays them out: 2 side by side, 3 = one big and two stacked, else a 2 x 2 grid. */
    fun grid(cells: Int): List<IconShape> = when (cells) {
        2 -> listOf(IconShape.Block(2f, 7f, 11f, 17f), IconShape.Block(13f, 7f, 22f, 17f))
        3 -> listOf(IconShape.Block(2f, 4f, 14f, 20f), IconShape.Block(16f, 4f, 22f, 11f),
            IconShape.Block(16f, 13f, 22f, 20f))
        else -> listOf(IconShape.Block(2f, 3f, 11f, 11f), IconShape.Block(13f, 3f, 22f, 11f),
            IconShape.Block(2f, 13f, 11f, 21f), IconShape.Block(13f, 13f, 22f, 21f))
    }

    /** The box you hear: a small speaker and two dots of sound. */
    val SPEAKER: List<IconShape> = listOf(IconShape.Block(3f, 9f, 8f, 15f), IconShape.Triangle(5f, 12f, 14f, 4f, 14f, 20f),
        IconShape.Dot(17.5f, 12f, 1.6f), IconShape.Dot(21f, 12f, 1.6f))
}

sealed class IconShape {
    /** A filled rectangle. */
    data class Block(val l: Float, val t: Float, val r: Float, val b: Float) : IconShape()
    /** A rounded rectangle drawn as a line (not filled). */
    data class Outline(val l: Float, val t: Float, val r: Float, val b: Float, val radius: Float) : IconShape()
    /** A filled circle. */
    data class Dot(val cx: Float, val cy: Float, val r: Float) : IconShape()
    /** A filled triangle. */
    data class Triangle(val x1: Float, val y1: Float, val x2: Float, val y2: Float, val x3: Float, val y3: Float) : IconShape()
}
