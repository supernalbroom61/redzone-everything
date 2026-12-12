package com.redzone.agent

import kotlin.math.ceil
import kotlin.math.max

/**
 * Replays: jumping back in the live stream to the start of a play, and back to live afterwards.
 *
 * Plain Kotlin (no Android types) so it runs in JVM unit tests. AndroidDevice feeds it what the streaming
 * app's media session says (position, when that was reported, speed, whether it can seek).
 *
 * The live edge is remembered the first time we rewind after a tune ([LiveMark]): from then on the player's
 * own position is old footage, so "10 s before live" and "back to live" are worked out from that mark plus
 * the time since, not from where the player happens to be.
 */
object Seek {
    /** The most rewind presses we ever send (60 x 10 s = 10 minutes), same as adb.py. */
    const val MAX_PRESSES = 60

    /** Where the player is right now: its last report moved on by the time since, at its speed. */
    fun position(reportedMs: Long, reportedAt: Long, speed: Float, now: Long): Long =
        reportedMs + ((now - reportedAt) * speed).toLong()

    /** A rewind: an exact seekTo (ms), or rewind-key presses when the app can't seek (each goes stepS back). */
    data class Plan(val seekToMs: Long?, val presses: Int, val movedS: Double) {
        val exact: Boolean get() = seekToMs != null
    }

    /**
     * How to land `seconds` before the live edge. liveMs = where live is now (null = the app won't say),
     * canSeek = the session takes seekTo. Key presses round UP, so they land at or before the target, never after.
     */
    fun back(seconds: Double, liveMs: Long?, canSeek: Boolean, stepS: Double): Plan {
        val back = max(0.0, seconds)
        if (canSeek && liveMs != null && liveMs > 0) {
            val to = max(0L, liveMs - (back * 1000).toLong())
            return Plan(to, 0, (liveMs - to) / 1000.0)
        }
        val step = if (stepS > 0) stepS else 10.0
        val presses = minOf(MAX_PRESSES, ceil(back / step).toInt())
        return Plan(null, presses, presses * step)
    }
}

/** Where live was (player position, ms) at `at` (elapsed-realtime ms), for one app. */
data class LiveMark(val pkg: String, val liveMs: Long, val at: Long) {
    /** The live edge now: it moves on in real time while we watch old footage. */
    fun liveNow(now: Long): Long = liveMs + max(0L, now - at)
}
