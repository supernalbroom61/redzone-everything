package com.redzone.agent

import android.content.Intent
import org.json.JSONArray
import org.json.JSONObject

/** What the stick can do. AndroidDevice is the real one; tests use a fake. */
interface Device {
    fun info(): JSONObject
    fun view(url: String, pkg: String): Pair<Boolean, String>
    fun playback(pkg: String?): JSONObject      // {state, pkg, position, title, meta}
    fun foreground(): String
    fun screenText(): String
    fun keys(codes: List<String>): Boolean
    /** Rewind `seconds` before the live edge of pkg's stream (null = whatever plays): {ok, exact, moved_s}. */
    fun seekBack(seconds: Double, key: String, stepS: Double, pkg: String? = null): JSONObject
    /** Back to the live edge after a replay. false = can't here (the brain re-sends the channel instead). */
    fun seekLive(pkg: String?): Boolean
    fun overlay(text: String, seconds: Double, captureBack: Boolean = false): Boolean
    /** A TV graphic (bumper, REPLAY bug, score strip, countdown; see Graphics.kt). False = can't draw now. */
    fun graphic(g: Graphic): Boolean
    /** Remote presses after `since` (ms since the epoch): {t, key, long, captured}. waitMs > 0: when there are
     *  none yet, wait up to that long for one (so the brain hears a press the moment it happens). */
    fun remoteEvents(since: Long, waitMs: Long = 0L): JSONArray
}

object Apps {
    /** Same lists as redzone/tuners/adb.py. The agent opens only these apps. */
    val ROLES: Map<String, List<String>> = linkedMapOf(
        "youtubetv" to listOf("com.amazon.firetv.youtube.tv", "com.google.android.youtube.tvunplugged"),
        "prime" to listOf("com.amazon.firebat", "com.amazon.avod.thirdpartyclient",
            "com.amazon.amazonvideo.livingroom", "com.amazon.avod"),
        "youtube" to listOf("com.amazon.firetv.youtube", "com.google.android.youtube.tv"),
        "espn" to listOf("com.espn.gtv", "com.espn.score_center", "com.espn.androidtv", "com.espn.espnplus"),
        "peacock" to listOf("com.peacocktv.peacockandroid", "com.peacock.peacockfiretv"),
        "paramount" to listOf("com.cbs.ott", "com.cbs.app", "com.cbs.tve"),
        "appletv" to listOf("com.apple.atve.amazon.appletv", "com.apple.atve.androidtv.appletv"),
    )
    val ALLOWED: Set<String> = ROLES.values.flatten().toSet()

    /**
     * How a link is sent: to the app that's already running (single top, and anything it opened on top of the
     * player is cleared), so YouTube TV changes channel in place: no restart, no loading screen, no
     * "Who's watching". The app is never force-stopped first.
     */
    const val VIEW_FLAGS = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP or
        Intent.FLAG_ACTIVITY_CLEAR_TOP

    /** Only web links (the apps' own deep links are https://tv.youtube.com/..., https://app.primevideo.com/...). */
    fun allowedUrl(url: String): Boolean = url.startsWith("https://") && url.length < 2048 && !url.contains('\n')

    /** android.media.session.PlaybackState codes -> the names the brain uses (same as adb.py). */
    fun stateName(code: Int): String = when (code) {
        3 -> "playing"; 2 -> "paused"; 6 -> "buffering"; 8 -> "connecting"; 1 -> "stopped"; 0 -> "none"
        7 -> "error"; else -> "state$code"
    }
}

class Router(private val token: () -> String, private val device: Device) {

    fun handle(r: Request): Response {
        if (r.path == "/ping") return Response.json("{\"ok\":true,\"app\":\"redzone-agent\"}")
        val tok = token()
        if (tok.isEmpty() || r.headers["x-rz-token"] != tok) return Response.error(401, "wrong or missing pairing token")
        val body = if (r.body.isBlank()) JSONObject() else try { JSONObject(r.body) } catch (e: Exception) {
            return Response.error(400, "body must be JSON")
        }
        return when ("${r.method} ${r.path}") {
            "GET /info" -> Response.json(device.info().put("ok", true).toString())
            "POST /view" -> {
                val url = body.optString("url")
                val pkg = body.optString("package")
                when {
                    pkg !in Apps.ALLOWED -> Response.error(403, "not a streaming app this agent opens: $pkg")
                    !Apps.allowedUrl(url) -> Response.error(400, "bad link")
                    else -> device.view(url, pkg).let { (ok, out) -> ok(ok, out) }
                }
            }
            "GET /playback" -> Response.json(device.playback(r.query["package"]).toString())
            "GET /foreground" -> Response.json(JSONObject().put("activity", device.foreground()).toString())
            "GET /screen_text" -> Response.json(JSONObject().put("text", device.screenText()).toString())
            "POST /keys" -> {
                val arr = body.optJSONArray("codes") ?: JSONArray()
                val codes = (0 until minOf(arr.length(), 80)).map { arr.optString(it) }
                ok(device.keys(codes), "")
            }
            "POST /seek_back" -> seekPkg(body) { pkg ->
                Response.json(device.seekBack(body.optDouble("seconds", 0.0).coerceIn(0.0, 3600.0),
                    body.optString("key", "KEYCODE_MEDIA_REWIND"), body.optDouble("step_s", 10.0).coerceIn(1.0, 60.0),
                    pkg).put("out", "").toString())
            }
            "POST /seek_live" -> seekPkg(body) { pkg -> ok(device.seekLive(pkg), "") }
            "POST /overlay" -> overlay(body)
            "GET /remote_events" -> {
                val events = device.remoteEvents(r.query["since"]?.toLongOrNull() ?: 0L,
                    (r.query["wait_ms"]?.toLongOrNull() ?: 0L).coerceIn(0L, RemoteKeys.MAX_WAIT_MS))
                // "now" is read after the wait, so the brain can tell how long ago each press was
                Response.json(JSONObject().put("now", System.currentTimeMillis()).put("events", events).toString())
            }
            "POST /cec_wake" -> ok(false, "apps can't send HDMI-CEC; use the TV's network remote")
            else -> Response.error(404, "no such endpoint: ${r.method} ${r.path}")
        }
    }

    /** Seeking only ever touches one of the streaming apps (no package = whichever one is playing). */
    private fun seekPkg(body: JSONObject, go: (String?) -> Response): Response {
        val pkg = body.optString("package").ifEmpty { null }
        if (pkg != null && pkg !in Apps.ALLOWED) return Response.error(403, "not a streaming app this agent seeks: $pkg")
        return go(pkg)
    }

    /** No kind (or "banner"): the plain text banner, as always. Otherwise a TV graphic. */
    private fun overlay(body: JSONObject): Response {
        val kind = body.optString("kind")
        if (kind.isEmpty() || kind == "banner") {
            return ok(device.overlay(body.optString("text").take(140),
                body.optDouble("seconds", 8.0).coerceIn(1.0, 30.0), body.optBoolean("capture_back", false)), "")
        }
        val g = Graphic.parse(body) ?: return Response.error(400, "not a graphic this app draws: $kind")
        return ok(device.graphic(g), "")
    }

    private fun ok(ok: Boolean, out: String) =
        Response.json(JSONObject().put("ok", ok).put("out", out).toString())
}
