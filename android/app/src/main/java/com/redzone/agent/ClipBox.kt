package com.redzone.agent

import org.json.JSONObject

/**
 * The clip box (POST /clip, POST /clip/stop, GET /clip): a highlight clip played in Pulse's own overlay
 * window, on top of the full-screen game. This file is the pure part, like Graphics.kt: what a request
 * means, where the box goes, and what state the clip is in. TvClip.kt draws and plays it.
 *
 *   loading  the box is up with a styled card (team color, one word) while the player gets its first frame
 *   playing  the first frame is on screen: the card fades to video
 *   ended    the clip ran out: the last frame holds a beat, then the box exits (state stays "ended")
 *   error    no first frame in time, a 404, a decoder that won't start: the box exits quietly
 *   idle     nothing asked for, or stopped
 */
data class ClipSpec(
    val id: String,
    val url: String,
    val startS: Double = 0.0,
    val durS: Double = 0.0,              // 0 = play to the end of the file
    val title: String = "",             // one short word on the TV: TD, GOAL, HR
    val sub: String = "",               // kept for the brain's logs; the TV doesn't write it out (less text)
    val color: Int? = null,
    val team: String = "",
    val game: String = "",
    val chip: String = "HIGHLIGHT",      // the small tag: HIGHLIGHT or REPLAY
    val x: Double = 0.62, val y: Double = 0.06, val w: Double = 0.35, val h: Double = 0.35,
    val audio: Boolean = false,
    val enter: String = "slide",
    val exit: String = "slide",
) {
    companion object {
        val MOTIONS = setOf("slide", "scale", "fade", "cut")
        const val MAX_DUR_S = 180.0

        private fun s(o: JSONObject, k: String, n: Int) = o.optString(k).replace(Regex("\\s+"), " ").trim().let {
            if (it.length > n) it.take(n - 1).trimEnd() + "…" else it
        }

        private fun d(o: JSONObject, k: String, def: Double) = o.optDouble(k, def).let { if (it.isNaN()) def else it }

        fun motion(v: String?, def: String = "slide") = v?.trim()?.lowercase()?.takeIf { it in MOTIONS } ?: def

        /** A clip link the app will open: http(s) only (the brain may serve a cached file on the home network). */
        fun allowedUrl(url: String): Boolean =
            url.length < 2048 && !url.contains('\n') && !url.contains('\r') && !url.contains(' ') &&
                (url.startsWith("https://") || url.startsWith("http://")) && url.length > 10

        /** null = not a clip this app plays (no id, or a link it won't open). Text clipped, numbers kept sane. */
        fun parse(o: JSONObject): ClipSpec? {
            val id = o.optString("id").trim().take(64)
            val url = o.optString("url").trim()
            if (id.isEmpty() || !allowedUrl(url)) return null
            val box = o.optJSONObject("box") ?: JSONObject()
            val w = d(box, "w", 0.35).coerceIn(0.15, 0.9)
            val h = d(box, "h", 0.35).coerceIn(0.15, 0.9)
            val chip = s(o, "chip", 12).uppercase().ifEmpty { "HIGHLIGHT" }
            return ClipSpec(
                id, url,
                startS = d(o, "start_s", 0.0).coerceIn(0.0, 36000.0),
                durS = d(o, "dur_s", 0.0).coerceIn(0.0, MAX_DUR_S),
                title = s(o, "title", 12).uppercase(),
                sub = s(o, "sub", 70),
                color = TeamColor.parse(o.optString("color")),
                team = s(o, "team", 5).uppercase(),
                game = s(o, "game", 28),
                chip = chip,
                x = d(box, "x", 0.62).coerceIn(0.0, 1.0 - w),
                y = d(box, "y", 0.06).coerceIn(0.0, 1.0 - h),
                w = w, h = h,
                audio = o.optBoolean("audio", false),
                enter = motion(o.optString("enter")),
                exit = motion(o.optString("exit")),
            )
        }
    }
}

/** Where the box goes on a width x height screen. */
object ClipLayout {
    /** The slim strip under the video (team chip, one word, score, progress), as a share of the video's height. */
    const val STRIP = 0.20
    /** The whole box (video 16:9 + strip) is this wide for each unit of height. */
    const val ASPECT = 16.0 / (9.0 * (1.0 + STRIP))

    /**
     * Pixel left, top, width, height of the box: the asked-for box, kept inside the TV-safe area, then the
     * largest box of the right shape that fits in it, pushed towards the screen edge it is nearest (a box on
     * the right hugs the right edge, a box low down hugs the bottom).
     */
    fun place(c: ClipSpec, width: Int, height: Int): IntArray {
        val ins = SafeArea.insets(width, height)
        val l = maxOf((c.x * width).toInt(), ins[0])
        val t = maxOf((c.y * height).toInt(), ins[1])
        val r = minOf(((c.x + c.w) * width).toInt(), width - ins[2])
        val b = minOf(((c.y + c.h) * height).toInt(), height - ins[3])
        val aw = maxOf(0, r - l)
        val ah = maxOf(0, b - t)
        var bw = aw
        var bh = (bw / ASPECT).toInt()
        if (bh > ah) { bh = ah; bw = (bh * ASPECT).toInt() }
        val left = if (c.x + c.w / 2 > 0.5) r - bw else l
        val top = if (c.y + c.h / 2 > 0.5) b - bh else t
        return intArrayOf(left, top, bw, bh)
    }

    /** The video's height inside a box of this height (the rest is the strip). */
    fun videoHeight(boxH: Int): Int = (boxH / (1.0 + STRIP)).toInt()

    /** The placed box as fractions of the screen (x, y, w, h): what the other graphics steer around. */
    fun area(c: ClipSpec, width: Int, height: Int): DoubleArray {
        val p = place(c, width, height)
        return doubleArrayOf(p[0].toDouble() / width, p[1].toDouble() / height,
            p[2].toDouble() / width, p[3].toDouble() / height)
    }

    // Where the corner graphics sit (fractions of the screen), generously: the score bug top right, the
    // heads-up card bottom right.
    private val SCOREBUG = doubleArrayOf(0.55, 0.0, 0.45, 0.22)
    private val HEADSUP = doubleArrayOf(0.55, 0.68, 0.45, 0.32)

    private fun overlaps(a: DoubleArray, b: DoubleArray) =
        a[0] < b[0] + b[2] && b[0] < a[0] + a[2] && a[1] < b[1] + b[3] && b[1] < a[1] + a[3]

    /** The score bug steps aside while the clip box is in its corner. */
    fun hidesScorebug(area: DoubleArray?) = area != null && overlaps(area, SCOREBUG)

    /** The heads-up card moves to the bottom left while the clip box is in its corner. */
    fun movesHeadsup(area: DoubleArray?) = area != null && overlaps(area, HEADSUP)

    /** Where a slide comes from: +1 = off the right edge, -1 = off the left. */
    fun slideSide(c: ClipSpec): Int = if (c.x + c.w / 2 > 0.5) 1 else -1
}

enum class ClipState(val wire: String) { IDLE("idle"), LOADING("loading"), PLAYING("playing"), ENDED("ended"), ERROR("error") }

data class ClipStatus(val id: String?, val state: ClipState, val posS: Double = 0.0, val durS: Double = 0.0,
                      val err: String = "") {
    fun json(): JSONObject = JSONObject().put("id", id ?: JSONObject.NULL).put("state", state.wire)
        .put("pos_s", Math.round(posS * 10) / 10.0).put("dur_s", Math.round(durS * 10) / 10.0).put("err", err)

    companion object {
        val IDLE = ClipStatus(null, ClipState.IDLE)
    }
}

/**
 * The clip's state, from what the player reports. Clock = ms. Only the newest clip counts: events from a
 * clip that was replaced are ignored. Thread-safe (the HTTP thread reads it, the main thread drives it).
 */
class ClipMachine(private val clock: () -> Long) {
    companion object {
        const val FIRST_FRAME_MS = 6000L   // no picture by then: give up quietly
        const val HOLD_MS = 500L           // the last frame holds this long before the box exits
    }

    /** What the drawing should do. */
    enum class Go { ENTER, REPLACE, NOTHING, EXIT }

    private var spec: ClipSpec? = null
    private var state = ClipState.IDLE
    private var since = 0L
    private var pos = 0.0
    private var dur = 0.0
    private var err = ""

    val current: ClipSpec? @Synchronized get() = spec

    /** A new clip: ENTER when no box is up, REPLACE (crossfade) when one is loading or playing. */
    @Synchronized
    fun start(c: ClipSpec): Go {
        val replacing = state == ClipState.LOADING || state == ClipState.PLAYING
        spec = c
        state = ClipState.LOADING
        since = clock()
        pos = 0.0
        dur = c.durS
        err = ""
        return if (replacing) Go.REPLACE else Go.ENTER
    }

    /** The first frame of `id` is on screen. true = fade to video (it was loading and is the current clip). */
    @Synchronized
    fun firstFrame(id: String): Boolean {
        if (spec?.id != id || state != ClipState.LOADING) return false
        state = ClipState.PLAYING
        since = clock()
        return true
    }

    @Synchronized
    fun progress(id: String, posS: Double, durS: Double) {
        if (spec?.id != id || state != ClipState.PLAYING) return
        pos = posS.coerceAtLeast(0.0)
        if (durS > 0) dur = durS
    }

    /** `id` ran out. true = hold the last frame, then exit. */
    @Synchronized
    fun ended(id: String): Boolean {
        if (spec?.id != id || state != ClipState.PLAYING) return false
        state = ClipState.ENDED
        if (dur > 0) pos = dur
        since = clock()
        return true
    }

    /** `id` failed (404, decoder, timeout). true = exit quietly. */
    @Synchronized
    fun failed(id: String, why: String): Boolean {
        if (spec?.id != id || (state != ClipState.LOADING && state != ClipState.PLAYING)) return false
        state = ClipState.ERROR
        err = why.take(120)
        since = clock()
        return true
    }

    /** Stop `id` (a blank id stops whatever plays). EXIT = take the box away; NOTHING = it isn't playing. */
    @Synchronized
    fun stop(id: String): Go {
        val c = spec ?: return Go.NOTHING
        if (id.isNotEmpty() && id != c.id) return Go.NOTHING
        if (state != ClipState.LOADING && state != ClipState.PLAYING) return Go.NOTHING
        spec = null
        state = ClipState.IDLE
        pos = 0.0; dur = 0.0; err = ""
        return Go.EXIT
    }

    /** Call now and then: a clip still loading after FIRST_FRAME_MS fails. Returns its id when it does. */
    @Synchronized
    fun tick(): String? {
        val c = spec ?: return null
        if (state == ClipState.LOADING && clock() - since >= FIRST_FRAME_MS) {
            state = ClipState.ERROR
            err = "no picture in ${FIRST_FRAME_MS / 1000} s"
            since = clock()
            return c.id
        }
        return null
    }

    /** When the loading clip times out (ms, same clock), or null. */
    @Synchronized
    fun deadline(): Long? = if (state == ClipState.LOADING) since + FIRST_FRAME_MS else null

    @Synchronized
    fun status(): ClipStatus = ClipStatus(spec?.id, state, pos, dur, err)
}
