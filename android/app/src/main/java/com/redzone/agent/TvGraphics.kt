package com.redzone.agent

import android.content.Context
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.SystemClock
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.animation.AccelerateInterpolator
import android.view.animation.DecelerateInterpolator
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * Draws the Program (Graphics.kt) like a broadcast package, in ONE full-screen overlay window above the
 * streaming app: Android TV lets an app with "Display over other apps" do this without the TV's split screen.
 * The window is not focusable or touchable, so the remote keeps going to YouTube TV; it is hidden from
 * accessibility so the brain's screen reading never sees our own words (a bumper saying LIVE must not
 * look like a "Watch live" button). Everything runs on the main thread.
 */
class TvGraphics(private val ctx: Context, private val main: Handler) {
    companion object {
        const val RED = 0xFFE10600.toInt()
        const val GOLD = 0xFFFFC400.toInt()
        const val INK = 0xF20B0B0D.toInt()
        const val WHITE = 0xFFFFFFFF.toInt()
        const val GREY = 0xFFBDBDBD.toInt()
        const val IN_MS = 260L
        const val OUT_MS = 220L
        const val DIM_ALPHA = 0.85f
    }

    val program = Program { SystemClock.uptimeMillis() }
    private val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var root: FrameLayout? = null
    private lateinit var dim: View
    private lateinit var bumper: Card
    private lateinit var replay: Card
    private lateinit var scorebug: Card
    private lateinit var headsup: Card
    private var unit = 1f            // px per 1080p pixel
    private var shown = Frame()
    private val tick = Runnable { render() }

    private val bold: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)
    private val boldItalic: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD_ITALIC)

    /** Must be called on the main thread. */
    fun show(g: Graphic) {
        program.apply(g)
        render()
    }

    private fun render() {
        main.removeCallbacks(tick)
        val f = program.frame()
        if (f.empty && shown.empty) { removeSoon(); return }
        if (!ensureWindow()) return
        fade(dim, shown.dim, f.dim, IN_MS, 320L, DIM_ALPHA)
        bumper.update(shown.bumper, f.bumper) { b, g -> b.bumper(g) }
        replay.update(shown.replay, f.replay) { b, g -> b.replayBug(g) }
        scorebug.update(shown.scorebug, f.scorebug) { b, g -> b.scorebug(g) }
        headsup.update(shown.headsup, f.headsup) { b, g -> b.headsup(g, f.headsupLeft) }
        if (f.headsup != null && f.headsupLeft != shown.headsupLeft) headsup.headsup(f.headsup, f.headsupLeft)
        shown = f
        program.nextChange()?.let { main.postAtTime(tick, it + 5) }
        if (f.empty) removeSoon()
    }

    // --- the window -----------------------------------------------------------------------

    @Suppress("DEPRECATION")
    private fun ensureWindow(): Boolean {
        if (root != null) return true
        val metrics = ctx.resources.displayMetrics
        val w = metrics.widthPixels
        val h = metrics.heightPixels
        unit = SafeArea.px(h, 1f)
        val type = if (Build.VERSION.SDK_INT >= 26) WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
        else WindowManager.LayoutParams.TYPE_PHONE
        val lp = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT, WindowManager.LayoutParams.MATCH_PARENT, type,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or WindowManager.LayoutParams.FLAG_HARDWARE_ACCELERATED,
            PixelFormat.TRANSLUCENT)
        lp.gravity = Gravity.TOP or Gravity.START
        lp.title = "Pulse graphics"
        val r = FrameLayout(ctx).apply { importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS }
        dim = View(ctx).apply { setBackgroundColor(0xFF000000.toInt()); alpha = 0f; visibility = View.GONE }
        r.addView(dim, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        val safe = FrameLayout(ctx)
        val ins = SafeArea.insets(w, h)
        safe.setPadding(ins[0], ins[1], ins[2], ins[3])
        r.addView(safe, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        bumper = Card(Gravity.BOTTOM or Gravity.START, fromX = -60f, fullWidth = true).also { safe.addView(it.view, it.lp) }
        replay = Card(Gravity.TOP or Gravity.START, fromY = -30f).also { safe.addView(it.view, it.lp) }
        scorebug = Card(Gravity.TOP or Gravity.END, fromY = -30f).also { safe.addView(it.view, it.lp) }
        headsup = Card(Gravity.BOTTOM or Gravity.END, fromX = 60f).also { safe.addView(it.view, it.lp) }
        return try {
            wm.addView(r, lp)
            root = r
            true
        } catch (e: Exception) {
            false   // "Display over other apps" is off
        }
    }

    private val remover = Runnable {
        if (program.frame().empty) {
            root?.let { try { wm.removeView(it) } catch (_: Exception) {} }
            root = null
            shown = Frame()
        }
    }

    /** Take the window away once the out-animations have run, so nothing sits over the video for nothing. */
    private fun removeSoon() {
        main.removeCallbacks(remover)
        if (root != null) main.postDelayed(remover, OUT_MS + 400)
    }

    private fun fade(v: View, was: Boolean, now: Boolean, inMs: Long, outMs: Long, to: Float) {
        if (was == now) return
        v.animate().cancel()
        if (now) {
            v.visibility = View.VISIBLE
            v.animate().alpha(to).setDuration(inMs).setInterpolator(DecelerateInterpolator()).start()
        } else {
            v.animate().alpha(0f).setDuration(outMs).setInterpolator(AccelerateInterpolator())
                .withEndAction { v.visibility = View.GONE }.start()
        }
    }

    // --- one graphic on screen --------------------------------------------------------------

    private inner class Card(gravity: Int, val fromX: Float = 0f, val fromY: Float = 0f, fullWidth: Boolean = false) {
        val view = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            this.gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            alpha = 0f
        }
        val lp = FrameLayout.LayoutParams(
            if (fullWidth) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT, gravity)

        fun <T> update(was: T?, now: T?, draw: (Card, T) -> Unit) {
            if (now != null && now != was) draw(this, now)
            when {
                now != null && was == null -> animateIn()
                now == null && was != null -> animateOut()
            }
        }

        private fun animateIn() {
            view.animate().cancel()
            view.visibility = View.VISIBLE
            view.translationX = fromX * unit
            view.translationY = fromY * unit
            view.alpha = 0f
            view.animate().alpha(1f).translationX(0f).translationY(0f).setDuration(IN_MS)
                .setInterpolator(DecelerateInterpolator(1.6f)).start()
            // The red tag wipes in a beat after the card, like a broadcast package.
            (view.getChildAt(0) as? TextView)?.let { tag ->
                tag.pivotX = 0f
                tag.scaleX = 0f
                tag.animate().scaleX(1f).setStartDelay(60).setDuration(IN_MS).setInterpolator(DecelerateInterpolator()).start()
            }
        }

        private fun animateOut() {
            view.animate().cancel()
            view.animate().alpha(0f).translationX(fromX * unit * 0.6f).translationY(fromY * unit * 0.6f)
                .setDuration(OUT_MS).setInterpolator(AccelerateInterpolator())
                .withEndAction { view.visibility = View.GONE }.start()
        }

        private fun reset() = view.removeAllViews()

        /** RED ZONE | WSH 1st & Goal at PHI 4 / Q4 2:11 · WSH 24 · PHI 27 — full-width lower third. */
        fun bumper(g: Graphic) {
            reset()
            view.addView(tag(g.title.ifEmpty { "LIVE" }, 34f, RED, WHITE, padX = 30f, padY = 26f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val body = column(INK, padX = 30f, padY = 14f, gold = true)
            body.addView(text(g.line, 42f, WHITE, bold))
            val meta = listOf(g.meta, g.score).filter { it.isNotEmpty() }.joinToString("   ·   ")
            if (meta.isNotEmpty()) body.addView(text(meta, 26f, GOLD, bold, spacing = 0.04f))
            view.addView(body, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        }

        /** REPLAY | Daniels 35-yd TD to McLaurin / WSH @ PHI — corner bug. */
        fun replayBug(g: Graphic) {
            reset()
            view.addView(tag("● " + g.title.ifEmpty { "REPLAY" }, 26f, RED, WHITE, padX = 20f, padY = 16f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val body = column(INK, padX = 20f, padY = 8f)
            body.addView(text(g.line, 26f, WHITE, bold).apply { maxWidth = (760 * unit).toInt() })
            val meta = listOf(g.meta, g.sub).filter { it.isNotEmpty() }.joinToString(" · ")
            if (meta.isNotEmpty()) body.addView(text(meta, 20f, GOLD, bold))
            view.addView(body)
        }

        /** WSH 24 · PHI 27 | Q4 2:11 / NEXT · KC @ BUF — small, top right. */
        fun scorebug(g: Graphic) {
            reset()
            view.addView(tag(g.score, 28f, INK, WHITE, padX = 20f, padY = 12f, font = bold, edge = GOLD))
            val body = column(0xE6000000.toInt(), padX = 16f, padY = 6f)
            if (g.meta.isNotEmpty()) body.addView(text(g.meta, 22f, GOLD, bold))
            if (g.sub.isNotEmpty()) body.addView(text(g.sub, 18f, GREY, bold, spacing = 0.05f))
            view.addView(body, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        /** UP NEXT / KC @ BUF / Press BACK to stay | 5 — the countdown before Auto switches. */
        fun headsup(g: Graphic, left: Int) {
            reset()
            val body = column(INK, padX = 26f, padY = 14f, gold = true)
            body.addView(text("UP NEXT", 20f, GOLD, boldItalic, spacing = 0.12f))
            body.addView(text(g.title.ifEmpty { g.line }, 34f, WHITE, bold))
            if (g.sub.isNotEmpty()) body.addView(text(g.sub, 20f, GREY, bold))
            view.addView(body)
            view.addView(tag(left.coerceAtLeast(0).toString(), 56f, RED, WHITE, padX = 30f, padY = 10f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        private fun tag(s: String, size: Float, bg: Int, fg: Int, padX: Float, padY: Float,
                        font: Typeface = boldItalic, edge: Int? = null) = TextView(ctx).apply {
            text = s.uppercase()
            setTextColor(fg)
            setTextSize(TypedValue.COMPLEX_UNIT_PX, size * unit)
            typeface = font
            letterSpacing = 0.08f
            gravity = Gravity.CENTER
            includeFontPadding = false
            setPadding(px(padX), px(padY), px(padX), px(padY))
            background = GradientDrawable().apply {
                setColor(bg)
                if (edge != null) setStroke(px(3f), edge)
            }
            setShadowLayer(2f * unit, 0f, unit, 0x80000000.toInt())
        }

        private fun column(bg: Int, padX: Float, padY: Float, gold: Boolean = false) = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(px(padX), px(padY), px(padX), px(padY))
            background = GradientDrawable().apply { setColor(bg) }
            if (gold) foreground = GoldRule(px(4f))
        }

        private fun text(s: String, size: Float, color: Int, font: Typeface, spacing: Float = 0.02f) = TextView(ctx).apply {
            text = s
            setTextColor(color)
            setTextSize(TypedValue.COMPLEX_UNIT_PX, size * unit)
            typeface = font
            letterSpacing = spacing
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            includeFontPadding = false
            setPadding(0, px(3f), 0, px(3f))
        }

        private fun px(v: Float) = (v * unit).toInt().coerceAtLeast(1)
    }

    /** A thin gold rule across the top of a card. */
    private class GoldRule(private val h: Int) : android.graphics.drawable.Drawable() {
        private val paint = android.graphics.Paint().apply { color = GOLD }
        override fun draw(c: android.graphics.Canvas) {
            c.drawRect(bounds.left.toFloat(), bounds.top.toFloat(), bounds.right.toFloat(), (bounds.top + h).toFloat(), paint)
        }
        override fun setAlpha(alpha: Int) { paint.alpha = alpha }
        override fun setColorFilter(cf: android.graphics.ColorFilter?) { paint.colorFilter = cf }
        @Deprecated("Deprecated in Java")
        override fun getOpacity() = PixelFormat.TRANSLUCENT
    }
}
