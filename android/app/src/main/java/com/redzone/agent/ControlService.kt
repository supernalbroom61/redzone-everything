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
