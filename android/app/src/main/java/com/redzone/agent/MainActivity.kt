package com.redzone.agent

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/** The setup screen on the TV: pairing address + token, and a checklist of the three permissions. */
class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var checks: TextView
    private lateinit var cloud: TextView
    private lateinit var cloudButton: Button
    @Volatile private var signingIn = false
    private val device by lazy { AndroidDevice(applicationContext) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AgentService.start(this)
        val col = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(96, 64, 96, 64)
            setBackgroundColor(0xFF120607.toInt())
        }
        col.addView(text("RedZone", 44f, 0xFFFFFFFF.toInt()))
        cloud = text("", 28f, 0xFFFFFFFF.toInt())
        cloudButton = button("Sign in") { cloudClick() }
        if (CloudPrefs.enabled(this)) {
            col.addView(cloud)
            col.addView(cloudButton)
        }
        status = text("", 30f, 0xFFFFD54F.toInt())
        col.addView(status)
        checks = text("", 22f, 0xFFE0E0E0.toInt())
        col.addView(checks)
        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.START }
        row.addView(button("Accessibility") { open(Settings.ACTION_ACCESSIBILITY_SETTINGS) })
        row.addView(button("Notification access") { open("android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS") })
        row.addView(button("Draw over apps") {
            open(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
        })
        row.addView(button("New token") { Pairing.renew(this); refresh() })
        col.addView(row)
        col.addView(text(ADB_HELP.replace("PKG", packageName), 18f, 0xFF9E9E9E.toInt()))
        setContentView(ScrollView(this).apply { addView(col) })
        row.getChildAt(0).requestFocus()
    }

    override fun onResume() {
        super.onResume()
        refresh()
    }

    private fun cloudClick() {
        if (CloudPrefs.token(this) != null) {
            CloudPrefs.clear(this)
            AgentService.relay?.stop()
            refresh()
            return
        }
        if (signingIn) return
        signingIn = true
        cloud.text = "Getting a code…"
        val signIn = CloudSignIn(applicationContext)
        Thread {
            try {
                val code = signIn.start(android.os.Build.MODEL ?: "Fire TV")
                runOnUiThread {
                    cloud.text = "On your phone, go to\n${code.verifyUrl}\nand enter   ${code.userCode}"
                }
                val deadline = System.currentTimeMillis() + 15 * 60_000L
                while (System.currentTimeMillis() < deadline && !isFinishing) {
                    Thread.sleep(code.intervalS * 1000L)
                    if (signIn.poll(code)) {
                        AgentService.start(applicationContext)   // picks up the token, opens the connection
                        runOnUiThread { refresh() }
                        return@Thread
                    }
                }
                runOnUiThread { cloud.text = "That code expired. Press Sign in for a new one." }
            } catch (e: Exception) {
                runOnUiThread { cloud.text = "Couldn't reach RedZone: ${e.message}" }
            } finally {
                signingIn = false
            }
        }.start()
    }

    private fun refresh() {
        if (CloudPrefs.enabled(this) && !signingIn) {
            val signedIn = CloudPrefs.token(this) != null
            val r = AgentService.relay
            cloud.text = when {
                !signedIn -> "Sign in to your RedZone account to start."
                r?.connected == true -> "✅ Connected to your RedZone account. Open the RedZone page on your phone."
                else -> "Connecting to RedZone…" + (r?.lastError?.takeIf { it.isNotEmpty() }?.let { " ($it)" } ?: "")
            }
            cloudButton.text = if (signedIn) "Sign out" else "Sign in"
        }
        val ip = Pairing.localIp() ?: "(not on Wi-Fi?)"
        status.text = "On your Mac:  scripts/doctor.py --agent $ip ${Pairing.token(this)}\n" +
            (if (AgentService.lastError.isNotEmpty()) "⚠ ${AgentService.lastError}\n" else "")
        val p = device.perms()
        fun mark(k: String) = if (p.optBoolean(k)) "✅" else "❌"
        checks.text = "${mark("accessibility")}  Accessibility (press through prompts, read the screen)\n" +
            "${mark("notifications")}  Notification access (see what's playing)\n" +
            "${mark("overlay")}  Draw over other apps (game graphics and banners, open games from the background)\n"
    }

    private fun open(action: String, data: Uri? = null) {
        try {
            startActivity(Intent(action).apply { if (data != null) this.data = data })
        } catch (e: Exception) {
            status.text = "This Fire TV has no screen for that setting. Use the adb commands below once."
        }
    }

    private fun text(s: String, size: Float, color: Int) = TextView(this).apply {
        text = s; textSize = size; setTextColor(color); setPadding(0, 12, 0, 12)
    }

    private fun button(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isFocusable = true
        setOnClickListener { onClick() }
        (layoutParams as? LinearLayout.LayoutParams)?.marginEnd = 24
        visibility = View.VISIBLE
    }

    companion object {
        const val ADB_HELP = "\nIf a setting has no screen on your Fire TV, run these once from your Mac (adb):\n" +
            "  adb shell cmd notification allow_listener PKG/PKG.MediaListener\n" +
            "  adb shell appops set PKG SYSTEM_ALERT_WINDOW allow\n" +
            "  adb shell settings put secure enabled_accessibility_services PKG/PKG.ControlService\n" +
            "  adb shell settings put secure accessibility_enabled 1\n" +
            "(scripts/doctor.py --agent-install does all of this for you.)"
    }
}
