package com.redzone.agent

import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit
import java.util.concurrent.locks.ReentrantLock
import kotlin.concurrent.withLock

/**
 * The Fire TV remote, as the brain sees it. ControlService hands every hardware key here.
 *
 *  - Hold Play/Pause (~0.7 s): "PLAY_PAUSE long" -> the brain pauses or resumes Auto. A short press still
 *    pauses the video, as always (we pass it on to the app when the key comes up).
 *  - Hold Fast-forward: "FAST_FORWARD long" -> the brain skips to the next game. A short press still seeks.
 *  - Back while a "Switching to ... press Back to stay" banner is up: kept from the app (so YouTube TV doesn't
 *    leave the player) and reported as captured, so the brain cancels that switch.
 *  - Other navigation (arrows, OK, Back, Menu, channel, guide): reported, never kept, so the brain can tell
 *    you're using the TV yourself.
 *  - The brain asks with a wait (GET /remote_events?wait_ms=...): the request is held until a key comes in, so
 *    a press shows on the phone at once instead of at the next poll.
 *
 * Plain Kotlin with key codes as ints so it runs in JVM unit tests.
 */
class RemoteKeys(
    private val clock: () -> Long = { System.currentTimeMillis() },
    private val passOn: (Int) -> Unit = {},
) {
    companion object {
        const val DOWN = 0
        const val UP = 1
        const val HOLD_MS = 700L
        const val BACK = 4
        const val PLAY_PAUSE = 85
        const val FAST_FORWARD = 90
        val HOLDABLE = mapOf(PLAY_PAUSE to "PLAY_PAUSE", FAST_FORWARD to "FAST_FORWARD")
        val NAV = mapOf(
            19 to "DPAD_UP", 20 to "DPAD_DOWN", 21 to "DPAD_LEFT", 22 to "DPAD_RIGHT", 23 to "DPAD_CENTER",
            66 to "ENTER", 82 to "MENU", 3 to "HOME", 166 to "CHANNEL_UP", 167 to "CHANNEL_DOWN", 172 to "GUIDE",
            89 to "REWIND", 126 to "PLAY", 127 to "PAUSE",
        )
        private const val KEEP = 60
        const val MAX_WAIT_MS = 3000L
    }

    /** Back is kept from the app until this time (ms, same clock), while a heads-up banner shows. */
    @Volatile var captureBackUntil = 0L

    private val downAt = HashMap<Int, Long>()
    private val fired = HashSet<Int>()
    private val events = ArrayDeque<JSONObject>()
    private val lock = ReentrantLock()
    private val pressed = lock.newCondition()

    /** Returns true when the key is kept from the app. */
    fun handle(action: Int, code: Int, repeat: Int): Boolean = lock.withLock {
        val now = clock()
        val hold = HOLDABLE[code]
        if (hold != null) {
            when (action) {
                DOWN -> {
                    if (repeat == 0) { downAt[code] = now; fired.remove(code) }
                    else if (code !in fired && now - (downAt[code] ?: now) >= HOLD_MS) { fired.add(code); add(hold, long = true) }
                }
                UP -> {
                    val held = now - (downAt.remove(code) ?: now)
                    when {
                        code in fired -> fired.remove(code)
                        held >= HOLD_MS -> add(hold, long = true)      // remotes that don't repeat
                        else -> { add(hold, long = false); passOn(code) }
                    }
                }
            }
            return true
        }
        if (code == BACK && now < captureBackUntil) {
            if (action == UP) { add("BACK", captured = true); captureBackUntil = 0L }
            return true
        }
        val name = if (code == BACK) "BACK" else NAV[code]
        if (name != null && action == UP) add(name)
        return false
    }

    private fun add(key: String, long: Boolean = false, captured: Boolean = false) {
        events.addLast(JSONObject().put("t", clock()).put("key", key).put("long", long).put("captured", captured))
        while (events.size > KEEP) events.removeFirst()
        pressed.signalAll()
    }

    /** Presses after `since` (ms since the epoch), oldest first. */
    fun since(since: Long): JSONArray = lock.withLock { collect(since) }

    /** Like since, but when nothing is new yet, waits up to waitMs (real time, at most MAX_WAIT_MS) for a press. */
    fun await(since: Long, waitMs: Long): JSONArray = lock.withLock {
        var left = TimeUnit.MILLISECONDS.toNanos(waitMs.coerceIn(0L, MAX_WAIT_MS))
        while (left > 0 && events.none { it.getLong("t") > since }) left = pressed.awaitNanos(left)
        collect(since)
    }

    private fun collect(since: Long) = JSONArray().also { a -> events.filter { it.getLong("t") > since }.forEach { a.put(it) } }
}
