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
 *
 * A cut looks like this: the cover fades up over the old game with the card for the next one (before the
 * channel changes), holds while the app loads, then wipes off sideways the moment the new stream plays.
 * The card stays a beat as the lower third and slides out.
 */
class TvGraphics(private val ctx: Context, private val main: Handler) {
    companion object {
        const val RED = 0xFFE10600.toInt()
        const val GOLD = 0xFFFFC400.toInt()
        const val INK = 0xF20B0B0D.toInt()
        const val CELL = 0xFF141418.toInt()
        const val WHITE = 0xFFFFFFFF.toInt()
        const val GREY = 0xFFBDBDBD.toInt()
        const val IN_MS = 300L          // cards in
        const val OUT_MS = 250L         // cards out
        const val COVER_IN_MS = 250L    // the cover fades up before the switch
        const val WIPE_MS = 320L        // ... and wipes away when the new stream plays
        const val FADE_MS = 300L        // the cover fades instead when it times out (nothing landed)
    }

    val program = Program { SystemClock.uptimeMillis() }
    val clips = ClipMachine { SystemClock.uptimeMillis() }
    private var clip: TvClip? = null              // the clip box (TvClip.kt), in the bottom layer
    private val clipShowing: Boolean get() = clip?.showing == true
    private val wm = ctx.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var root: FrameLayout? = null
    private lateinit var cover: FrameLayout
    private lateinit var bumper: Card
    private lateinit var replay: Card
    private lateinit var scorebug: Card
    private lateinit var headsup: Card
    private lateinit var mvLayer: FrameLayout     // Multiview's box labels, placed by the boxes, not the corners
    private lateinit var kit: Card                // never shown: lends its tags, chips and text to the labels
    private var height = 1080
    private var unit = 1f            // px per 1080p pixel
    private var width = 1920
    private var shown = Frame()
    private val tick = Runnable { render() }

    private val bold: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)
    private val boldItalic: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD_ITALIC)
    private val medium: Typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)

    /** Must be called on the main thread. */
    fun show(g: Graphic) {
        program.apply(g)
        render()
    }

    /** A highlight in the clip box (main thread). False = the window can't be drawn. */
    fun playClip(c: ClipSpec): Boolean {
        if (!ensureWindow()) return false
        main.removeCallbacks(remover)
        clip?.play(c)
        return true
    }

    /** Main thread. A no-op when that clip isn't up. */
    fun stopClip(id: String, exit: String) {
        clip?.stop(id, exit)
    }

    private fun clipMoved(area: DoubleArray?) {
        program.clipArea = area
        render()
    }

    private fun render() {
        main.removeCallbacks(tick)
        val f = program.frame()
        if (f.empty && shown.empty) { if (!clipShowing) removeSoon(); return }
        if (!ensureWindow()) return
        if (f.dim != shown.dim) {
            // Lifting while the card is still up = the new stream plays: wipe. Otherwise it timed out: fade.
            if (f.dim) coverIn() else coverOut(wipe = f.bumper != null)
        }
        bumper.update(shown.bumper, f.bumper) { b, g -> b.bumper(g) }
        replay.update(shown.replay, f.replay) { b, g -> b.replayBug(g) }
        scorebug.update(shown.scorebug, f.scorebug) { b, g -> b.scorebug(g) }
        if (f.headsupMoved != shown.headsupMoved) headsup.side(if (f.headsupMoved) Gravity.START else Gravity.END)
        headsup.update(shown.headsup, f.headsup) { b, g -> b.headsup(g, f.headsupLeft) }
        if (f.headsup != null && f.headsupLeft != shown.headsupLeft) headsup.headsup(f.headsup, f.headsupLeft)
        if (f.multiview != shown.multiview) multiview(shown.multiview, f.multiview)
        shown = f
        program.nextChange()?.let { main.postAtTime(tick, it + 5) }
        if (f.empty && !clipShowing) removeSoon()
    }

    // --- the window -----------------------------------------------------------------------

    @Suppress("DEPRECATION")
    private fun ensureWindow(): Boolean {
        if (root != null) return true
        val metrics = ctx.resources.displayMetrics
        val w = metrics.widthPixels
        val h = metrics.heightPixels
        width = w
        height = h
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
        // The clip box goes in first, so the cover, the cards and the labels are all drawn above it.
        val clipLayer = FrameLayout(ctx)
        r.addView(clipLayer, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        clip = TvClip(ctx, main, clipLayer, clips, { intArrayOf(width, height) }, { unit }, ::clipMoved)
        cover = buildCover()
        r.addView(cover, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        mvLayer = FrameLayout(ctx).apply { visibility = View.GONE; alpha = 0f }
        r.addView(mvLayer, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        kit = Card(Gravity.TOP)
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
            clip = null
            false   // "Display over other apps" is off
        }
    }

    /** Solid, so nothing of the app shows through while it loads: Pulse black, a red edge, a small mark. */
    private fun buildCover() = FrameLayout(ctx).apply {
        background = GradientDrawable(GradientDrawable.Orientation.TL_BR,
            intArrayOf(0xFF0B0B0D.toInt(), 0xFF121216.toInt(), 0xFF1E0608.toInt()))
        alpha = 0f
        visibility = View.GONE
        // The red leading edge that sweeps across on the wipe.
        addView(View(ctx).apply { setBackgroundColor(RED) },
            FrameLayout.LayoutParams(px(12f), ViewGroup.LayoutParams.MATCH_PARENT, Gravity.END))
        addView(TextView(ctx).apply {
            text = "PULSE"
            setTextColor(GOLD)
            alpha = 0.5f
            setTextSize(TypedValue.COMPLEX_UNIT_PX, 30f * unit)
            typeface = boldItalic
            letterSpacing = 0.5f
            includeFontPadding = false
        }, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
    }

    private fun coverIn() {
        cover.animate().cancel()
        cover.visibility = View.VISIBLE
        cover.translationX = 0f
        cover.animate().alpha(1f).setDuration(COVER_IN_MS).setInterpolator(DecelerateInterpolator()).start()
    }

    private fun coverOut(wipe: Boolean) {
        cover.animate().cancel()
        val done = Runnable { cover.visibility = View.GONE; cover.alpha = 0f; cover.translationX = 0f }
        if (wipe) {
            cover.animate().translationX(-(width + px(12f)).toFloat()).setDuration(WIPE_MS)
                .setInterpolator(AccelerateInterpolator(1.4f)).withEndAction(done).start()
        } else {
            cover.animate().alpha(0f).setDuration(FADE_MS).setInterpolator(AccelerateInterpolator())
                .withEndAction(done).start()
        }
    }

    // --- Multiview: a small label in the corner of each box -----------------------------------

    /** [WSH 24][PHI 27] [RED ZONE] / Q4 2:11, and a gold edge + small gold speaker on the box you hear (no
     *  sentences: the brain no longer sends the down-and-distance line). Redrawn whole when anything changes (scores, the box you hear); fades in and out. */
    private fun multiview(was: Graphic?, now: Graphic?) {
        mvLayer.animate().cancel()
        if (now == null) {
            mvLayer.animate().alpha(0f).setDuration(OUT_MS).setInterpolator(AccelerateInterpolator())
                .withEndAction { mvLayer.removeAllViews(); mvLayer.visibility = View.GONE }.start()
            return
        }
        mvLayer.removeAllViews()
        val pad = px(14f)
        for (b in now.boxes) {
            val label = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                background = GradientDrawable().apply {
                    setColor(0xD90B0B0D.toInt())
                    if (b.audio) setStroke(px(3f), GOLD)
                }
                setPadding(px(10f), px(6f), px(10f), px(6f))
            }
            val top = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            if (b.hasTeams) {
                val g = Graphic(Kind.MULTIVIEW, away = b.away, home = b.home, awayScore = b.awayScore,
                    homeScore = b.homeScore, awayColor = b.awayColor, homeColor = b.homeColor, poss = b.poss)
                top.addView(kit.chips(g, 22f, 10f),
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, px(34f)))
            } else if (b.score.isNotEmpty()) {
                top.addView(kit.text(b.score, 22f, WHITE, bold))
            }
            if (b.tag.isNotEmpty()) top.addView(kit.tag(b.tag, 18f, RED, WHITE, padX = 10f, padY = 6f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    leftMargin = px(8f) })
            // The box you hear: a gold edge and a small gold speaker, no word.
            if (b.audio) top.addView(kit.icon(MvIcon.SPEAKER, 22f, GOLD, 0xFF0B0B0D.toInt(), pad = 6f),
                LinearLayout.LayoutParams(px(34f), px(34f)).apply { leftMargin = px(8f) })
            label.addView(top)
            val sub = listOf(b.line, b.meta).filter { it.isNotEmpty() }.joinToString("  ·  ")
            if (sub.isNotEmpty()) label.addView(kit.text(sub, 18f, if (b.line.isEmpty()) GOLD else GREY, medium))
            val at = MvLayout.anchor(b, width, height, pad)
            val maxW = MvLayout.maxWidth(b, width, height, pad)
            if (maxW <= 0) continue
            mvLayer.addView(label, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.TOP or Gravity.START).apply {
                leftMargin = at[0]; topMargin = at[1]
            })
            label.measure(View.MeasureSpec.makeMeasureSpec(maxW, View.MeasureSpec.AT_MOST),
                View.MeasureSpec.makeMeasureSpec(0, View.MeasureSpec.UNSPECIFIED))
            if (label.measuredWidth > maxW) label.layoutParams.width = maxW
        }
        if (was == null) {
            mvLayer.visibility = View.VISIBLE
            mvLayer.alpha = 0f
            mvLayer.animate().alpha(1f).setDuration(IN_MS).setInterpolator(DecelerateInterpolator()).start()
        } else {
            mvLayer.visibility = View.VISIBLE
            mvLayer.alpha = 1f
        }
    }

    private val remover = Runnable {
        if (program.frame().empty && !clipShowing) {
            val c = clip
            clip = null
            c?.removeNow()
            root?.let { try { wm.removeView(it) } catch (_: Exception) {} }
            root = null
            shown = Frame()
        }
    }

    /** Take the window away once the out-animations have run, so nothing sits over the video for nothing. */
    private fun removeSoon() {
        main.removeCallbacks(remover)
        if (root != null) main.postDelayed(remover, maxOf(OUT_MS, WIPE_MS) + 400)
    }

    private fun px(v: Float) = (v * unit).toInt().coerceAtLeast(1)

    // --- one graphic on screen --------------------------------------------------------------

    private inner class Card(gravity: Int, var fromX: Float = 0f, val fromY: Float = 0f, fullWidth: Boolean = false) {
        val view = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            this.gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            alpha = 0f
        }
        val lp = FrameLayout.LayoutParams(
            if (fullWidth) ViewGroup.LayoutParams.MATCH_PARENT else ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT, gravity)

        /** Move the card to the other side (START or END), sliding in from that side from now on. */
        fun side(horizontal: Int) {
            lp.gravity = (lp.gravity and Gravity.VERTICAL_GRAVITY_MASK) or horizontal
            fromX = if (horizontal == Gravity.START) -kotlin.math.abs(fromX) else kotlin.math.abs(fromX)
            view.layoutParams = lp
        }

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

        /** RED ZONE | WSH 1st & Goal at PHI 4 / Q4 2:11 | [WSH• 24][PHI 27] — full-width lower third. */
        fun bumper(g: Graphic) {
            reset()
            if (g.icon == "grid") { multiviewCard(g); return }
            view.addView(tag(g.title.ifEmpty { "LIVE" }, 34f, RED, WHITE, padX = 32f, padY = 26f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val body = column(INK, padX = 30f, padY = 16f, gold = true)
            body.addView(text(g.line, 42f, WHITE, bold))
            val meta = if (g.hasTeams) g.meta else listOf(g.meta, g.score).filter { it.isNotEmpty() }.joinToString("   ·   ")
            if (meta.isNotEmpty()) body.addView(text(meta.uppercase(), 24f, GOLD, bold, spacing = 0.08f))
            view.addView(body, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
            if (g.hasTeams) view.addView(chips(g, 34f, 22f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        /** [grid] | [WSH 24][PHI 27]  [BUF 14][KC 10] — going to several games: a picture, no words. */
        private fun multiviewCard(g: Graphic) {
            view.addView(icon(MvIcon.grid(g.cells.coerceAtLeast(g.games.size)), 56f, RED, WHITE, pad = 22f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(px(26f), px(18f), px(26f), px(18f))
                background = GradientDrawable().apply { setColor(INK) }
                foreground = GoldRule(px(4f))
            }
            for ((i, b) in g.games.withIndex()) {
                val c = Graphic(Kind.BUMPER, away = b.away, home = b.home, awayScore = b.awayScore,
                    homeScore = b.homeScore, awayColor = b.awayColor, homeColor = b.homeColor, poss = b.poss)
                row.addView(chips(c, 30f, 16f), LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, px(52f))
                    .apply { if (i > 0) leftMargin = px(28f) })
            }
            view.addView(row, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.MATCH_PARENT, 1f))
        }

        /** A small drawn picture on a colored square (no emoji: the stick's fonts may not have them). */
        fun icon(shapes: List<IconShape>, size: Float, bg: Int, fg: Int, pad: Float) =
            android.widget.ImageView(ctx).apply {
                setImageDrawable(BannerIconDrawable(shapes, px(size), fg))
                setPadding(px(pad), px(pad), px(pad), px(pad))
                scaleType = android.widget.ImageView.ScaleType.CENTER
                background = GradientDrawable().apply { setColor(bg) }
            }

        /** ● REPLAY | Daniels 35-yd TD to McLaurin / WSH @ PHI — corner bug. */
        fun replayBug(g: Graphic) {
            reset()
            view.addView(tag("● " + g.title.ifEmpty { "REPLAY" }, 26f, RED, WHITE, padX = 20f, padY = 16f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            val body = column(INK, padX = 20f, padY = 10f, gold = true)
            body.addView(text(g.line, 26f, WHITE, bold).apply { maxWidth = (760 * unit).toInt() })
            val meta = listOf(g.meta, g.sub).filter { it.isNotEmpty() }.joinToString("  ·  ")
            if (meta.isNotEmpty()) body.addView(text(meta.uppercase(), 18f, GOLD, bold, spacing = 0.08f))
            view.addView(body)
        }

        /** [WSH 24][PHI• 27] | Q4 2:11 / NEXT · KC @ BUF — small, top right. */
        fun scorebug(g: Graphic) {
            reset()
            if (g.hasTeams) {
                view.addView(chips(g, 26f, 14f),
                    LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            } else {
                view.addView(tag(g.score, 28f, INK, WHITE, padX = 20f, padY = 12f, font = bold, edge = GOLD))
            }
            val body = column(0xE6000000.toInt(), padX = 16f, padY = 6f)
            if (g.meta.isNotEmpty()) body.addView(text(g.meta, 22f, GOLD, bold))
            if (g.sub.isNotEmpty()) body.addView(text(g.sub, 16f, GREY, medium, spacing = 0.06f))
            view.addView(body, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        /** UP NEXT / KC @ BUF / Press BACK to stay | 5 — the countdown before Auto switches. */
        fun headsup(g: Graphic, left: Int) {
            reset()
            val body = column(INK, padX = 26f, padY = 14f, gold = true)
            body.addView(text("UP NEXT", 20f, GOLD, boldItalic, spacing = 0.14f))
            body.addView(text(g.title.ifEmpty { g.line }, 34f, WHITE, bold))
            if (g.sub.isNotEmpty()) body.addView(text(g.sub, 18f, GREY, medium, spacing = 0.04f))
            view.addView(body)
            view.addView(tag(left.coerceAtLeast(0).toString(), 56f, RED, WHITE, padX = 30f, padY = 10f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        /** Away and home side by side: team-colored abbreviation, score on dark, a gold dot for the ball. */
        fun chips(g: Graphic, size: Float, padX: Float) = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(CELL)
            addView(chip(g.away, g.awayScore, g.awayColor, g.poss == g.away, size, padX),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            addView(View(ctx).apply { setBackgroundColor(0xFF000000.toInt()) },
                LinearLayout.LayoutParams(px(2f), ViewGroup.LayoutParams.MATCH_PARENT))
            addView(chip(g.home, g.homeScore, g.homeColor, g.poss == g.home, size, padX),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        private fun chip(abbr: String, score: String, color: Int?, ball: Boolean, size: Float, padX: Float) =
            LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                val bg = TeamColor.chip(color)
                addView(TextView(ctx).apply {
                    text = abbr.uppercase()
                    setTextColor(TeamColor.textOn(bg))
                    setTextSize(TypedValue.COMPLEX_UNIT_PX, size * 0.8f * unit)
                    typeface = bold
                    letterSpacing = 0.06f
                    gravity = Gravity.CENTER
                    includeFontPadding = false
                    setPadding(px(padX), 0, px(padX), 0)
                    setBackgroundColor(bg)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
                addView(View(ctx).apply {
                    background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(GOLD) }
                    visibility = if (ball) View.VISIBLE else View.INVISIBLE
                }, LinearLayout.LayoutParams(px(size * 0.28f), px(size * 0.28f)).apply {
                    leftMargin = px(padX * 0.5f)
                })
                if (score.isNotEmpty()) addView(TextView(ctx).apply {
                    text = score
                    setTextColor(WHITE)
                    setTextSize(TypedValue.COMPLEX_UNIT_PX, size * unit)
                    typeface = bold
                    gravity = Gravity.CENTER
                    includeFontPadding = false
                    minWidth = px(size * 1.4f)
                    setPadding(px(padX * 0.5f), 0, px(padX), 0)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            }

        fun tag(s: String, size: Float, bg: Int, fg: Int, padX: Float, padY: Float,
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

        fun text(s: String, size: Float, color: Int, font: Typeface, spacing: Float = 0.02f) = TextView(ctx).apply {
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
