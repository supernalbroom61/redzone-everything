package com.redzone.agent

import android.content.Context
import android.graphics.Matrix
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Handler
import android.os.SystemClock
import android.util.TypedValue
import android.view.Gravity
import android.view.TextureView
import android.view.View
import android.view.ViewGroup
import android.view.animation.PathInterpolator
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MimeTypes
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.exoplayer.ExoPlayer

/**
 * Draws and plays the clip box (ClipBox.kt) in the graphics window's bottom layer: the bumper cover, the
 * cards and the Multiview labels all sit above it. The window is never focusable, the player has no media
 * session and never asks for audio focus, so the remote and the sound stay with YouTube TV.
 *
 * The look: a thin team-color frame, the video, and a slim strip under it with a team-color chip, one
 * short word (TD, GOAL), the score, a small HIGHLIGHT / REPLAY tag and a progress line. Few words: the
 * picture tells the story.
 *
 * The motion: the box slides in (or scales, or fades) over 350 ms, ease-out, showing a team-color card while
 * the player loads; the card fades to video only once the first frame is really on screen. At the end the
 * last frame holds half a second and the box goes. A new clip while one plays loads behind it and
 * crossfades in. Everything runs on the main thread.
 */
class TvClip(
    private val ctx: Context,
    private val main: Handler,
    private val layer: FrameLayout,
    private val machine: ClipMachine,
    private val screen: () -> IntArray,            // width, height
    private val unit: () -> Float,                 // px per 1080p pixel
    private val onArea: (DoubleArray?) -> Unit,    // where the box is now (null = gone): the others steer round it
) {
    companion object {
        const val ENTER_MS = 350L
        const val EXIT_MS = 300L
        const val FADE_MS = 250L          // loading card -> video
        const val CROSS_MS = 320L         // one clip -> the next
        const val TICK_MS = 100L
        private val EASE_OUT = PathInterpolator(0.16f, 1f, 0.3f, 1f)
        private val EASE_IN = PathInterpolator(0.7f, 0f, 0.84f, 0f)
        private val EASE = PathInterpolator(0.4f, 0f, 0.2f, 1f)
        private const val INK = 0xF20B0B0D.toInt()
        private const val GOLD = 0xFFFFC400.toInt()
        private const val RED = 0xFFE10600.toInt()
    }

    private val bold: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD)
    private val boldItalic: Typeface = Typeface.create("sans-serif-condensed", Typeface.BOLD_ITALIC)

    private var box: FrameLayout? = null
    private var faces = mutableListOf<Face>()       // the last one is the current clip
    private var leaving = false

    val showing: Boolean get() = box != null

    private val tick = object : Runnable {
        override fun run() {
            machine.tick()?.let { id -> fail(id) }
            val f = faces.lastOrNull()
            if (f != null) {
                val p = f.player
                val dur = if (f.c.durS > 0) f.c.durS else p.duration.takeIf { it > 0 }?.let { it / 1000.0 } ?: 0.0
                val pos = (p.currentPosition / 1000.0)
                machine.progress(f.c.id, pos, dur)
                if (dur > 0) f.progress.scaleX = (pos / dur).toFloat().coerceIn(0f, 1f)
            }
            if (box != null) main.postDelayed(this, TICK_MS)
        }
    }

    private fun px(v: Float) = (v * unit()).toInt().coerceAtLeast(1)

    // --- what the brain asks for ----------------------------------------------------------------

    fun play(c: ClipSpec) {
        machine.start(c)
        // A box still up (playing, or holding its last frame): crossfade. Otherwise in from the edge.
        if (box != null && !leaving) replace(c) else enter(c)
    }

    fun stop(id: String, exit: String) {
        if (machine.stop(id) == ClipMachine.Go.EXIT) leave(ClipSpec.motion(exit))
    }

    // --- in, across, out -------------------------------------------------------------------------

    private fun enter(c: ClipSpec) {
        removeNow()
        val (w, h) = screen().let { it[0] to it[1] }
        val at = ClipLayout.place(c, w, h)
        val b = FrameLayout(ctx).apply { clipChildren = true }
        layer.addView(b, FrameLayout.LayoutParams(at[2], at[3], Gravity.TOP or Gravity.START).apply {
            leftMargin = at[0]; topMargin = at[1]
        })
        box = b
        leaving = false
        val f = Face(c, at[3])
        faces += f
        b.addView(f.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        onArea(ClipLayout.area(c, w, h))
        animateIn(b, c, at, w)
        f.start()
        main.removeCallbacks(tick)
        main.post(tick)
    }

    /** The new clip loads behind the one on screen; it crossfades in once its first frame is up. */
    private fun replace(c: ClipSpec) {
        val b = box ?: return enter(c)
        val f = Face(c, b.layoutParams.height).apply { view.alpha = 0f; card.alpha = 0f; video.alpha = 1f }
        // drop anything still waiting behind (a clip replaced before it ever showed)
        while (faces.size > 1) faces.removeAt(faces.size - 1).release(b)
        faces += f
        b.addView(f.view, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        f.start()
    }

    private fun shown(f: Face) {
        if (!machine.firstFrame(f.c.id)) return
        val b = box ?: return
        val old = faces.filter { it !== f }
        if (old.isEmpty()) {
            // The card fades to video.
            f.video.animate().alpha(1f).setDuration(FADE_MS).setInterpolator(EASE).start()
            f.card.animate().alpha(0f).setDuration(FADE_MS).setInterpolator(EASE).start()
            return
        }
        // Crossfade: the new face over the old; the box takes the new place if it moved.
        val (w, h) = screen().let { it[0] to it[1] }
        val at = ClipLayout.place(f.c, w, h)
        (b.layoutParams as FrameLayout.LayoutParams).let { lp ->
            if (lp.leftMargin != at[0] || lp.topMargin != at[1] || lp.width != at[2] || lp.height != at[3]) {
                lp.leftMargin = at[0]; lp.topMargin = at[1]; lp.width = at[2]; lp.height = at[3]
                b.layoutParams = lp
                onArea(ClipLayout.area(f.c, w, h))
            }
        }
        f.view.animate().alpha(1f).setDuration(CROSS_MS).setInterpolator(EASE).withEndAction {
            old.forEach { it.release(b) }
            faces.removeAll(old)
        }.start()
    }

    private fun ended(f: Face) {
        if (!machine.ended(f.c.id)) return
        f.progress.scaleX = 1f
        main.postDelayed({ if (faces.lastOrNull() === f && !leaving) leave(f.c.exit) }, ClipMachine.HOLD_MS)
    }

    private fun fail(id: String, why: String = "") {
        val f = faces.lastOrNull() ?: return
        if (f.c.id != id) return
        if (why.isNotEmpty() && !machine.failed(id, why)) return
        leave("fade")    // quietly
    }

    private fun animateIn(b: View, c: ClipSpec, at: IntArray, w: Int) {
        b.animate().cancel()
        when (c.enter) {
            "slide" -> {
                val side = ClipLayout.slideSide(c)
                b.translationX = if (side > 0) (w - at[0]).toFloat() else -(at[0] + at[2]).toFloat()
                b.animate().translationX(0f).setDuration(ENTER_MS).setInterpolator(EASE_OUT).start()
            }
            "scale" -> {
                b.pivotX = if (ClipLayout.slideSide(c) > 0) at[2].toFloat() else 0f
                b.pivotY = if (c.y + c.h / 2 > 0.5) at[3].toFloat() else 0f
                b.scaleX = 0.82f; b.scaleY = 0.82f; b.alpha = 0f
                b.animate().scaleX(1f).scaleY(1f).alpha(1f).setDuration(ENTER_MS).setInterpolator(EASE_OUT).start()
            }
            "fade" -> {
                b.alpha = 0f
                b.animate().alpha(1f).setDuration(ENTER_MS).setInterpolator(EASE_OUT).start()
            }
            else -> Unit   // cut
        }
    }

    private fun leave(motion: String) {
        val b = box ?: return
        if (leaving) return
        leaving = true
        val c = faces.lastOrNull()?.c
        val lp = b.layoutParams as FrameLayout.LayoutParams
        val w = screen()[0]
        val done = Runnable { if (box === b && leaving) removeNow() }
        b.animate().cancel()
        when (motion) {
            "slide" -> {
                val side = if (c != null) ClipLayout.slideSide(c) else 1
                val to = if (side > 0) (w - lp.leftMargin).toFloat() else -(lp.leftMargin + lp.width).toFloat()
                b.animate().translationX(to).setDuration(EXIT_MS).setInterpolator(EASE_IN).withEndAction(done).start()
            }
            "scale" -> b.animate().scaleX(0.88f).scaleY(0.88f).alpha(0f).setDuration(EXIT_MS)
                .setInterpolator(EASE_IN).withEndAction(done).start()
            "cut" -> done.run()
            else -> b.animate().alpha(0f).setDuration(EXIT_MS).setInterpolator(EASE_IN).withEndAction(done).start()
        }
    }

    /** Everything off, players released, at once. */
    fun removeNow() {
        main.removeCallbacks(tick)
        val b = box
        faces.forEach { it.release(b) }
        faces.clear()
        if (b != null) {
            b.animate().cancel()
            layer.removeView(b)
            box = null
            onArea(null)
        }
        leaving = false
    }

    // --- one clip: its player, its picture, its strip --------------------------------------------

    private inner class Face(val c: ClipSpec, boxH: Int) {
        val team = TeamColor.chip(c.color)
        val view = FrameLayout(ctx)
        val video = TextureView(ctx).apply { alpha = 0f }
        val card = FrameLayout(ctx)
        val progress = View(ctx)
        lateinit var player: ExoPlayer
        private var timeout: Runnable? = null

        init {
            val edge = px(3f)
            view.background = GradientDrawable().apply { setColor(INK); setStroke(edge, team) }
            view.setPadding(edge, edge, edge, edge)
            val col = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
            val vh = ClipLayout.videoHeight(boxH - 2 * edge)
            val pic = FrameLayout(ctx).apply { setBackgroundColor(0xFF000000.toInt()) }
            pic.addView(video, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            buildCard()
            pic.addView(card, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            col.addView(pic, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, vh))
            col.addView(strip(), LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            view.addView(col, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        }

        /** While it loads: the team's color, its abbreviation big, the one word. No spinner. */
        private fun buildCard() {
            card.background = GradientDrawable(GradientDrawable.Orientation.TL_BR, intArrayOf(team, darker(team), INK))
            val mid = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER }
            if (c.team.isNotEmpty()) mid.addView(text(c.team, 64f, TeamColor.textOn(team), boldItalic, 0.06f))
            if (c.title.isNotEmpty()) mid.addView(text(c.title, 30f, GOLD, boldItalic, 0.14f))
            card.addView(mid, FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT, Gravity.CENTER))
        }

        /** [KC] TD ........ KC 21 – BUF 17 · Q3 [HIGHLIGHT], and the progress line along the bottom. */
        private fun strip(): View {
            val s = FrameLayout(ctx).apply { setBackgroundColor(INK) }
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, 0, px(10f), px(3f))
            }
            if (c.team.isNotEmpty()) row.addView(text(c.team, 22f, TeamColor.textOn(team), bold, 0.06f).apply {
                setBackgroundColor(team); gravity = Gravity.CENTER; setPadding(px(12f), 0, px(12f), 0)
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT))
            else row.addView(View(ctx).apply { setBackgroundColor(team) },
                LinearLayout.LayoutParams(px(8f), ViewGroup.LayoutParams.MATCH_PARENT))
            if (c.title.isNotEmpty()) row.addView(text(c.title, 24f, 0xFFFFFFFF.toInt(), boldItalic, 0.1f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    leftMargin = px(12f) })
            row.addView(View(ctx), LinearLayout.LayoutParams(0, 1, 1f))
            if (c.game.isNotEmpty()) row.addView(text(c.game, 18f, GOLD, bold, 0.04f),
                LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    leftMargin = px(10f) })
            row.addView(text(c.chip, 13f, 0xFFFFFFFF.toInt(), boldItalic, 0.12f).apply {
                background = GradientDrawable().apply { setColor(RED) }
                setPadding(px(7f), px(3f), px(7f), px(3f))
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                leftMargin = px(10f) })
            s.addView(row, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
            progress.setBackgroundColor(if (TeamColor.luminance(team) < 0.05) GOLD else team)
            progress.pivotX = 0f
            progress.scaleX = 0f
            s.addView(progress, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, px(3f), Gravity.BOTTOM))
            return s
        }

        fun start() {
            player = ExoPlayer.Builder(ctx).build().apply {
                // No audio focus is ever asked for (that would pause the game); sound off unless asked.
                volume = if (c.audio) 1f else 0f
                if (!c.audio) trackSelectionParameters = trackSelectionParameters.buildUpon()
                    .setTrackTypeDisabled(C.TRACK_TYPE_AUDIO, true).build()
                repeatMode = Player.REPEAT_MODE_OFF
                setVideoTextureView(video)
                addListener(object : Player.Listener {
                    override fun onRenderedFirstFrame() { cancelTimeout(); shown(this@Face) }
                    override fun onPlaybackStateChanged(state: Int) {
                        if (state == Player.STATE_ENDED) ended(this@Face)
                    }
                    override fun onPlayerError(error: PlaybackException) {
                        cancelTimeout(); fail(c.id, error.errorCodeName)
                    }
                    override fun onVideoSizeChanged(size: VideoSize) { fit(size) }
                })
                setMediaItem(item())
                playWhenReady = true
                prepare()
            }
            val t = Runnable { machine.tick()?.let { fail(it) } }
            timeout = t
            main.postAtTime(t, SystemClock.uptimeMillis() + ClipMachine.FIRST_FRAME_MS + 20)
        }

        private fun item(): MediaItem {
            val b = MediaItem.Builder().setUri(c.url)
            if (c.url.substringBefore('?').endsWith(".m3u8", ignoreCase = true)) b.setMimeType(MimeTypes.APPLICATION_M3U8)
            if (c.startS > 0 || c.durS > 0) {
                val clip = MediaItem.ClippingConfiguration.Builder()
                    .setStartPositionMs((c.startS * 1000).toLong())
                if (c.durS > 0) clip.setEndPositionMs(((c.startS + c.durS) * 1000).toLong())
                b.setClippingConfiguration(clip.build())
            }
            return b.build()
        }

        /** Keep the video's own shape inside the 16:9 area (a TextureView would stretch it). */
        private fun fit(size: VideoSize) {
            val vw = video.width.toFloat(); val vh = video.height.toFloat()
            if (size.width <= 0 || size.height <= 0 || vw <= 0 || vh <= 0) return
            val va = size.width * size.pixelWidthHeightRatio / size.height
            val m = Matrix()
            if (va > vw / vh) m.setScale(1f, (vw / va) / vh, vw / 2, vh / 2)
            else m.setScale((vh * va) / vw, 1f, vw / 2, vh / 2)
            video.setTransform(m)
        }

        private fun cancelTimeout() { timeout?.let { main.removeCallbacks(it) }; timeout = null }

        fun release(parent: ViewGroup?) {
            cancelTimeout()
            view.animate().cancel()
            if (this::player.isInitialized) {
                player.clearVideoTextureView(video)
                player.release()
            }
            parent?.removeView(view)
        }
    }

    private fun text(s: String, size: Float, color: Int, font: Typeface, spacing: Float) = TextView(ctx).apply {
        text = s
        setTextColor(color)
        setTextSize(TypedValue.COMPLEX_UNIT_PX, size * unit())
        typeface = font
        letterSpacing = spacing
        maxLines = 1
        ellipsize = android.text.TextUtils.TruncateAt.END
        includeFontPadding = false
    }

    private fun darker(c: Int): Int {
        fun ch(v: Int) = (v * 0.45).toInt()
        return (0xFF shl 24) or (ch((c shr 16) and 0xFF) shl 16) or (ch((c shr 8) and 0xFF) shl 8) or ch(c and 0xFF)
    }
}
