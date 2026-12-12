package com.redzone.agent

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.media.AudioManager
import android.os.Build
import android.view.KeyEvent
import android.view.View
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo

/**
 * Accessibility: the stand-in for `uiautomator dump` and `input keyevent` that adb used.
 * Reads on-screen text (prompts like "Are you still watching?") and presses the focused button.
 */
class ControlService : AccessibilityService() {

    companion object {
        @Volatile var instance: ControlService? = null
            private set
        @Volatile var foreground: String = ""
            private set
        /** Remote presses for the brain (GET /remote_events). Lives here so it survives service restarts. */
        @Volatile var remote: RemoteKeys = RemoteKeys()
    }

    override fun onServiceConnected() {
        instance = this
        val am = getSystemService(Context.AUDIO_SERVICE) as AudioManager
        // A short Play/Pause or Fast-forward was held back to see if it was a long press: hand it to the app now.
        remote = RemoteKeys(passOn = { code ->
            am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
            am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
        }).also { it.captureBackUntil = remote.captureBackUntil }
    }

    /** Needs flagRequestFilterKeyEvents (res/xml/accessibility.xml). Returning true keeps the key from the app. */
    override fun onKeyEvent(event: KeyEvent?): Boolean {
        val e = event ?: return false
        return remote.handle(e.action, e.keyCode, e.repeatCount)
    }

    override fun onDestroy() {
        instance = null
        super.onDestroy()
    }

    override fun onAccessibilityEvent(e: AccessibilityEvent?) {
        if (e?.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED && e.packageName != null) {
            foreground = "${e.packageName}/${e.className ?: ""}"
        }
    }

    override fun onInterrupt() {}

    fun screenText(): String {
        val out = ArrayList<String>()
        // Our own graphics over the video are not the streaming app's screen: never read them back.
        val roots = try { windows.mapNotNull { it.root }.filter { it.packageName != packageName } }
            catch (e: Exception) { emptyList() }
        (roots.ifEmpty { listOfNotNull(rootInActiveWindow) }).forEach { collect(it, out, 0) }
        return out.filter { it.isNotBlank() }.joinToString(" | ")
    }

    /** Every view of the streaming app with its text, position and focus, in uiautomator's shape. */
    fun uiXml(): String {
        val roots = try { windows.mapNotNull { it.root }.filter { it.packageName != packageName } }
            catch (e: Exception) { emptyList() }
        val sb = StringBuilder(UiXml.HEAD)
        var count = 0
        val r = android.graphics.Rect()
        fun walk(n: AccessibilityNodeInfo, depth: Int) {
            if (count++ > 3000 || depth > 40) return
            n.getBoundsInScreen(r)
            sb.append(UiXml.open(n.text?.toString(), n.contentDescription?.toString(), n.viewIdResourceName,
                n.className?.toString(), r.left, r.top, r.right, r.bottom,
                focused = n.isFocused || n.isAccessibilityFocused, focusable = n.isFocusable,
                clickable = n.isClickable, selected = n.isSelected))
            for (i in 0 until n.childCount) n.getChild(i)?.let { walk(it, depth + 1) }
            sb.append(UiXml.CLOSE)
        }
        (roots.ifEmpty { listOfNotNull(rootInActiveWindow) }).forEach { walk(it, 0) }
        return if (count == 0) "" else sb.append(UiXml.TAIL).toString()
    }

    private fun collect(n: AccessibilityNodeInfo, out: MutableList<String>, depth: Int) {
        if (out.size > 2000 || depth > 40) return
        n.text?.let { out.add(it.toString()) }
        n.contentDescription?.let { out.add(it.toString()) }
        for (i in 0 until n.childCount) n.getChild(i)?.let { collect(it, out, depth + 1) }
    }

    private fun focused(): AccessibilityNodeInfo? =
        rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            ?: rootInActiveWindow?.findFocus(AccessibilityNodeInfo.FOCUS_ACCESSIBILITY)

    fun clickFocused(): Boolean {
        var n = focused() ?: return false
        // The focused view is often a child of the clickable button.
        repeat(4) {
            if (n.isClickable) return n.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            n = n.parent ?: return false
        }
        return false
    }

    fun move(dir: String): Boolean {
        if (Build.VERSION.SDK_INT >= 33) {
            val a = when (dir) {
                "UP" -> GLOBAL_ACTION_DPAD_UP; "DOWN" -> GLOBAL_ACTION_DPAD_DOWN
                "LEFT" -> GLOBAL_ACTION_DPAD_LEFT; else -> GLOBAL_ACTION_DPAD_RIGHT
            }
            return performGlobalAction(a)
        }
        val d = when (dir) { "UP" -> View.FOCUS_UP; "DOWN" -> View.FOCUS_DOWN; "LEFT" -> View.FOCUS_LEFT; else -> View.FOCUS_RIGHT }
        val next = focused()?.focusSearch(d) ?: return false
        return next.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
    }

    fun global(action: Int): Boolean = performGlobalAction(action)
}

/** uiautomator's dump format, so the brain reads the Pulse app's screen exactly as it reads adb's. */
object UiXml {
    const val HEAD = "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?><hierarchy rotation=\"0\">"
    const val TAIL = "</hierarchy>"
    const val CLOSE = "</node>"

    fun esc(s: String?): String {
        if (s.isNullOrEmpty()) return ""
        val b = StringBuilder(s.length)
        for (c in s) when {
            c == '&' -> b.append("&amp;"); c == '<' -> b.append("&lt;"); c == '>' -> b.append("&gt;")
            c == '"' -> b.append("&quot;")
            c == '\n' || c == '\t' -> b.append(' ')
            c < ' ' -> {}            // control characters aren't allowed in XML
            else -> b.append(c)
        }
        return b.toString()
    }

    fun open(text: String?, desc: String?, id: String?, cls: String?, l: Int, t: Int, r: Int, b: Int,
             focused: Boolean, focusable: Boolean, clickable: Boolean, selected: Boolean): String =
        "<node text=\"${esc(text)}\" resource-id=\"${esc(id)}\" class=\"${esc(cls)}\" " +
            "content-desc=\"${esc(desc)}\" focusable=\"$focusable\" focused=\"$focused\" " +
            "clickable=\"$clickable\" selected=\"$selected\" bounds=\"[$l,$t][$r,$b]\">"
}
