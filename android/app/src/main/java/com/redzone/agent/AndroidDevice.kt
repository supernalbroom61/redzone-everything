package com.redzone.agent

import android.accessibilityservice.AccessibilityService
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.media.AudioManager
import android.media.session.MediaController
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.KeyEvent
import android.view.WindowManager
import android.widget.TextView
import org.json.JSONObject

/** The real stick: intents, media sessions, accessibility, and an overlay window. */
class AndroidDevice(private val ctx: Context) : Device {
    private val main = Handler(Looper.getMainLooper())
    private var banner: TextView? = null
    private val graphics by lazy { TvGraphics(ctx, main) }
    private var hideAt = 0L

    // --- status ----------------------------------------------------------------------

    override fun info(): JSONObject {
        val pk = JSONObject()
        for ((role, pkg) in Apps.resolve(installedApps())) pk.put(role, pkg)
        return JSONObject()
            .put("model", Build.MODEL)
            .put("name", Settings.Global.getString(ctx.contentResolver, "device_name") ?: Build.MODEL)
            .put("os", fireOs())
            .put("android", Build.VERSION.RELEASE)
            .put("agent", BuildConfigVersion.NAME)
            .put("packages", pk)
            .put("perms", perms())
            .put("graphics", org.json.JSONArray(Graphic.KINDS))
            .put("features", org.json.JSONArray(listOf("ui", "clip")))
    }

    fun perms(): JSONObject = JSONObject()
        .put("accessibility", ControlService.instance != null)
        .put("notifications", notificationsOn())
        .put("overlay", overlayOn())

    fun notificationsOn(): Boolean =
        (Settings.Secure.getString(ctx.contentResolver, "enabled_notification_listeners") ?: "")
            .contains(ctx.packageName)

    fun overlayOn(): Boolean = Settings.canDrawOverlays(ctx)

    private fun installed(pkg: String): Boolean = try {
        ctx.packageManager.getPackageInfo(pkg, 0); true
    } catch (e: Exception) { false }

    /** The known streaming apps that are installed, plus every app on the TV launcher (how Fox One, whose
     *  package name isn't known yet, is found by its name). */
    private fun installedApps(): Set<String> {
        val out = Apps.ALLOWED.filter { installed(it) }.toMutableSet()
        try {
            val i = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LEANBACK_LAUNCHER)
            ctx.packageManager.queryIntentActivities(i, 0).forEach { out += it.activityInfo.packageName }
        } catch (e: Exception) { /* the known ones will do */ }
        return out
    }

    @android.annotation.SuppressLint("PrivateApi")   // Fire OS's version name only lives in a system property
    private fun fireOs(): String {
        val name = try {
            Class.forName("android.os.SystemProperties").getMethod("get", String::class.java)
                .invoke(null, "ro.build.version.name") as String
        } catch (e: Exception) { "" }
        return if (name.contains("Fire")) name.substringBefore("(").trim() else "Fire OS (Android ${Build.VERSION.RELEASE})"
    }

    // --- tuning ----------------------------------------------------------------------

    override fun view(url: String, pkg: String): Pair<Boolean, String> = try {
        wake()
        live = null      // a fresh tune starts at live: forget where live was in the old stream
        val i = Intent(Intent.ACTION_VIEW, Uri.parse(url)).setPackage(pkg).addFlags(Apps.VIEW_FLAGS)
        ctx.startActivity(i)
        true to "opened $pkg"
    } catch (e: Exception) {
        false to "couldn't open $pkg: ${e.message}"
    }

    // --- playback ground truth -------------------------------------------------------

    private fun controllers(): List<MediaController> = try {
        val msm = ctx.getSystemService(Context.MEDIA_SESSION_SERVICE) as MediaSessionManager
        msm.getActiveSessions(ComponentName(ctx, MediaListener::class.java))
    } catch (e: SecurityException) {
        emptyList()   // notification access is off
    }

    private fun pick(pkg: String?): MediaController? {
        val cs = controllers().filter { pkg.isNullOrEmpty() || it.packageName == pkg }
        return cs.firstOrNull { it.playbackState?.state == PlaybackState.STATE_PLAYING } ?: cs.firstOrNull()
    }

    override fun playback(pkg: String?): JSONObject {
        val c = pick(pkg) ?: return JSONObject().put("state", if (notificationsOn()) "none" else "unknown")
            .put("pkg", JSONObject.NULL).put("position", JSONObject.NULL)
            .put("note", if (notificationsOn()) "" else "notification access is off")
        val st = c.playbackState
        val title = c.metadata?.getString(android.media.MediaMetadata.METADATA_KEY_TITLE)
        // Every text field the app publishes (artist, subtitle, media id...): the brain reads the channel and
        // its watch code from these to learn YouTube TV channels (redzone/yttv_learn.py).
        val meta = JSONObject()
        try {
            c.metadata?.let { md -> for (k in md.keySet()) md.getText(k)?.let { meta.put(k, it.toString().take(300)) } }
        } catch (e: Exception) { /* a field that isn't text */ }
        val out = JSONObject().put("state", Apps.stateName(st?.state ?: 0)).put("pkg", c.packageName)
            .put("position", st?.position ?: JSONObject.NULL).put("title", title ?: JSONObject.NULL)
            .put("meta", meta)
        // How long ago the app last set its playback state: a fresh one after a link means the new stream.
        if (st != null && st.lastPositionUpdateTime > 0) {
            out.put("age_ms", (SystemClock.elapsedRealtime() - st.lastPositionUpdateTime).coerceAtLeast(0L))
        }
        return out
    }

    override fun foreground(): String = ControlService.foreground

    override fun screenText(): String = ControlService.instance?.screenText() ?: ""

    override fun uiXml(): String = ControlService.instance?.uiXml() ?: ""

    // --- remote control --------------------------------------------------------------

    override fun keys(codes: List<String>): Boolean {
        var ok = true
        for (c in codes) {
            ok = key(c) && ok
            SystemClock.sleep(120)
        }
        return ok
    }

    private fun key(name: String): Boolean {
        val svc = ControlService.instance
        return when (name) {
            "KEYCODE_WAKEUP" -> { wake(); true }
            "KEYCODE_DPAD_CENTER", "KEYCODE_ENTER" -> svc?.clickFocused() ?: false
            "KEYCODE_DPAD_UP" -> svc?.move("UP") ?: false
            "KEYCODE_DPAD_DOWN" -> svc?.move("DOWN") ?: false
            "KEYCODE_DPAD_LEFT" -> svc?.move("LEFT") ?: false
            "KEYCODE_DPAD_RIGHT" -> svc?.move("RIGHT") ?: false
            "KEYCODE_BACK" -> svc?.global(AccessibilityService.GLOBAL_ACTION_BACK) ?: false
            "KEYCODE_HOME" -> svc?.global(AccessibilityService.GLOBAL_ACTION_HOME) ?: false
            else -> media(name)
        }
    }

    /** Media keys go to the app that's playing, no special permission needed. */
    private fun media(name: String): Boolean {
        val code = KeyEvent.keyCodeFromString(name)
        if (code == KeyEvent.KEYCODE_UNKNOWN || !name.startsWith("KEYCODE_MEDIA_")) return false
        val am = ctx.getSystemService(Context.AUDIO_SERVICE) as AudioManager
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
        return true
    }

    /** Where live was in each app's stream, from the first rewind after a tune (see Seek.kt). */
    @Volatile private var live: LiveMark? = null

    override fun seekBack(seconds: Double, key: String, stepS: Double, pkg: String?): JSONObject {
        val c = pick(pkg)
        val st = c?.playbackState
        val now = SystemClock.elapsedRealtime()
        val canSeek = st != null && st.actions and PlaybackState.ACTION_SEEK_TO != 0L && st.position > 0
        var liveMs: Long? = null
        if (c != null && st != null && canSeek) {
            // Just tuned, the player sits at live. Already rewound (a second replay), the mark knows where live is.
            val mark = live?.takeIf { it.pkg == c.packageName }
            liveMs = mark?.liveNow(now) ?: Seek.position(st.position, st.lastPositionUpdateTime, st.playbackSpeed, now)
            if (mark == null) live = LiveMark(c.packageName, liveMs, now)
        }
        val plan = Seek.back(seconds, liveMs, canSeek, stepS)
        val ok = if (plan.seekToMs != null && c != null) {
            // Exact: the app's own player jumps straight to the play.
            c.transportControls.seekTo(plan.seekToMs)
            c.transportControls.play()
            true
        } else {
            repeat(plan.presses) { media(key); SystemClock.sleep(150) }
            media("KEYCODE_MEDIA_PLAY")
        }
        return JSONObject().put("ok", ok).put("exact", plan.exact).put("moved_s", plan.movedS)
    }

    override fun seekLive(pkg: String?): Boolean {
        val c = pick(pkg)
        val st = c?.playbackState
        val mark = live
        if (c == null || st == null || mark == null || mark.pkg != c.packageName ||
            st.actions and PlaybackState.ACTION_SEEK_TO == 0L) return false
        c.transportControls.seekTo(mark.liveNow(SystemClock.elapsedRealtime()))
        c.transportControls.play()
        live = null
        return true
    }

    @Suppress("DEPRECATION")
    private fun wake() {
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
        if (pm.isInteractive) return
        val wl = pm.newWakeLock(PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP, "rz:wake")
        wl.acquire(1500)
    }

    // --- banner over the video -------------------------------------------------------

    override fun remoteEvents(since: Long, waitMs: Long) =
        if (waitMs > 0) ControlService.remote.await(since, waitMs) else ControlService.remote.since(since)

    override fun overlay(text: String, seconds: Double, captureBack: Boolean, icon: BannerIcon?): Boolean {
        if (captureBack) ControlService.remote.captureBackUntil = System.currentTimeMillis() + (seconds * 1000).toLong()
        if (!overlayOn()) return false
        main.post {
            graphics.show(Graphic(Kind.BANNER))    // "Staying on ..." takes the countdown card down
            showBanner(text, (seconds * 1000).toLong(), icon)
        }
        return true
    }

    override fun graphic(g: Graphic): Boolean {
        if (g.captureBack) ControlService.remote.captureBackUntil = System.currentTimeMillis() + (g.seconds * 1000).toLong()
        if (!overlayOn()) return false
        val drawn = java.util.concurrent.CountDownLatch(1)
        main.post { graphics.show(g); drawn.countDown() }
        if (Cut.waitsForCover(g)) {
            // Answer only once the cover is up, so the brain's channel change happens behind it.
            drawn.await(500, java.util.concurrent.TimeUnit.MILLISECONDS)
            SystemClock.sleep(TvGraphics.COVER_IN_MS)
        }
        return true
    }

    // --- the clip box ----------------------------------------------------------------------

    override fun clip(c: ClipSpec): Boolean {
        if (!overlayOn()) return false
        graphics.clips.start(c)     // GET /clip says "loading" at once; the box itself goes up on the main thread
        main.post { if (!graphics.playClip(c)) graphics.clips.failed(c.id, "can't draw over the video") }
        return true
    }

    override fun clipStop(id: String, exit: String): Boolean {
        main.post { graphics.stopClip(id, exit) }
        return true
    }

    override fun clipState(): JSONObject = graphics.clips.status().json()

    @Suppress("DEPRECATION")
    private fun showBanner(text: String, ms: Long, icon: BannerIcon? = null) {
        val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
        val tv = banner ?: TextView(ctx).apply {
            setTextColor(0xFFFFFFFF.toInt())
            textSize = 22f
            setPadding(36, 20, 36, 20)
            background = GradientDrawable().apply { setColor(0xE6B3121B.toInt()); cornerRadius = 18f }
            val type = if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
            else WindowManager.LayoutParams.TYPE_PHONE
            val lp = WindowManager.LayoutParams(
                WindowManager.LayoutParams.WRAP_CONTENT, WindowManager.LayoutParams.WRAP_CONTENT, type,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE,
                PixelFormat.TRANSLUCENT)
            // Top centre, inside the 5% TV-safe margin: the corners belong to the REPLAY bug and the score strip.
            lp.gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            lp.y = SafeArea.insets(0, ctx.resources.displayMetrics.heightPixels)[1]
            wm.addView(this, lp)
            banner = this
        }
        tv.text = text
        // The small picture left of the text (phone / remote / auto), as tall as the text.
        if (icon != null) {
            val px = (tv.textSize * 1.15f).toInt()
            tv.setCompoundDrawables(BannerIconDrawable(icon, px, 0xFFFFFFFF.toInt()), null, null, null)
            tv.compoundDrawablePadding = (tv.textSize * 0.5f).toInt()
        } else {
            tv.setCompoundDrawables(null, null, null, null)
        }
        hideAt = SystemClock.uptimeMillis() + ms
        main.postAtTime({
            if (SystemClock.uptimeMillis() >= hideAt) {
                banner?.let { try { wm.removeView(it) } catch (_: Exception) {} }
                banner = null
            }
        }, hideAt + 10)
    }
}

/** Draws a BannerIcon or any icon's shapes (Graphics.kt) at `px` square, in one colour. */
class BannerIconDrawable(private val shapes: List<IconShape>, private val px: Int, color: Int) :
    android.graphics.drawable.Drawable() {
    constructor(icon: BannerIcon, px: Int, color: Int) : this(icon.shapes(), px, color)
    private val fill = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        this.color = color; style = android.graphics.Paint.Style.FILL
    }
    private val line = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        this.color = color; style = android.graphics.Paint.Style.STROKE
    }

    init { setBounds(0, 0, px, px) }

    override fun draw(canvas: android.graphics.Canvas) {
        val k = bounds.width() / 24f
        line.strokeWidth = 2f * k
        canvas.save()
        canvas.translate(bounds.left.toFloat(), bounds.top.toFloat())
        for (s in shapes) when (s) {
            is IconShape.Block -> canvas.drawRect(s.l * k, s.t * k, s.r * k, s.b * k, fill)
            is IconShape.Outline -> canvas.drawRoundRect(s.l * k, s.t * k, s.r * k, s.b * k, s.radius * k, s.radius * k, line)
            is IconShape.Dot -> canvas.drawCircle(s.cx * k, s.cy * k, s.r * k, fill)
            is IconShape.Triangle -> canvas.drawPath(android.graphics.Path().apply {
                moveTo(s.x1 * k, s.y1 * k); lineTo(s.x2 * k, s.y2 * k); lineTo(s.x3 * k, s.y3 * k); close()
            }, fill)
        }
        canvas.restore()
    }

    override fun getIntrinsicWidth() = px
    override fun getIntrinsicHeight() = px
    override fun setAlpha(alpha: Int) { fill.alpha = alpha; line.alpha = alpha }
    override fun setColorFilter(cf: android.graphics.ColorFilter?) { fill.colorFilter = cf; line.colorFilter = cf }
    @Deprecated("Deprecated in Java")
    override fun getOpacity() = android.graphics.PixelFormat.TRANSLUCENT
}

object BuildConfigVersion {
    const val NAME = "0.7.0"
}
