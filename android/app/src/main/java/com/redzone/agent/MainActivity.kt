package com.redzone.agent

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * The first screen on the TV. One job: get this stick connected to Pulse with no typing on the TV.
 *
 *  Home (Pulse runs on a computer on the same Wi-Fi): a big pairing code, plus a QR code that opens Pulse on
 *  the phone with the code already filled in. The phone sends it to the computer, which finds this stick.
 *  Cloud (built with -PrzCloudUrl): a big sign-in code and a QR code for the account's Link page.
 *
 * Below that, the permissions Pulse needs on the TV, as big buttons that open the right settings screen.
 */
class MainActivity : Activity() {
    private lateinit var headline: TextView
    private lateinit var code: TextView
    private lateinit var how: TextView
    private lateinit var phone: TextView
    private lateinit var qr: ImageView
    private lateinit var qrCaption: TextView
    private lateinit var permTitle: TextView
    private lateinit var help: TextView
    private lateinit var newCode: Button
    private val permButtons = LinkedHashMap<String, Button>()
    private val device by lazy { AndroidDevice(applicationContext) }
    private val ui = Handler(Looper.getMainLooper())
    private var qrFor: String? = null

    @Volatile private var brainUrl: String? = null
    @Volatile private var finding = false
    @Volatile private var signingIn = false
    @Volatile private var cloudCode: CloudSignIn.Code? = null
    @Volatile private var cloudMsg = ""

    private val tick = object : Runnable {
        override fun run() {
            refresh()
            ui.postDelayed(this, 2_000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AgentService.start(this)
        brainUrl = BrainFinder.last(this)

        val left = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        left.addView(text("", 34f, WHITE, bold = true).apply { text = brand() })
        headline = text("", 30f, WHITE, bold = true)
        left.addView(headline)
        code = text("", 84f, GOLD, bold = true).apply {
            typeface = Typeface.create(Typeface.MONOSPACE, Typeface.BOLD)
            letterSpacing = 0.06f
        }
        left.addView(code)
        how = text("", 22f, WHITE)
        left.addView(how)
        phone = text("", 19f, MUTE)
        left.addView(phone)

        permTitle = text("", 22f, WHITE, bold = true).apply { setPadding(0, dp(18), 0, dp(4)) }
        left.addView(permTitle)
        val perms = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        for ((key, label) in PERMS) {
            val b = button(label) { openPermission(key) }
            permButtons[key] = b
            perms.addView(b)
        }
        left.addView(perms)

        val row = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(14), 0, 0) }
        newCode = button("New code") { newCodeClick() }
        row.addView(newCode)
        row.addView(button("Help") { help.visibility = if (help.visibility == View.VISIBLE) View.GONE else View.VISIBLE })
        left.addView(row)
        help = text(HELP.replace("PKG", packageName), 16f, MUTE).apply { visibility = View.GONE }
        left.addView(help)

        val right = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(40), dp(56), 0, 0)
        }
        qr = ImageView(this).apply {
            setBackgroundColor(Color.WHITE)
            setPadding(dp(10), dp(10), dp(10), dp(10))
            layoutParams = LinearLayout.LayoutParams(dp(260), dp(260))
        }
        right.addView(qr)
        qrCaption = text("", 18f, MUTE).apply { gravity = Gravity.CENTER_HORIZONTAL; maxWidth = dp(280) }
        right.addView(qrCaption)

        val root = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(56), dp(36), dp(56), dp(36))
            setBackgroundColor(BG)
        }
        root.addView(left, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        root.addView(right, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        setContentView(ScrollView(this).apply { setBackgroundColor(BG); addView(root) })
    }

    override fun onResume() {
        super.onResume()
        findBrain()
        if (CloudPrefs.enabled(this) && CloudPrefs.token(this) == null) startSignIn()
        ui.post(tick)
        // Remote focus: the first thing still to do, else New code.
        ui.post { (permButtons.entries.firstOrNull { !device.perms().optBoolean(it.key) }?.value ?: newCode).requestFocus() }
    }

    override fun onPause() {
        ui.removeCallbacks(tick)
        super.onPause()
    }

    // --- what the screen says ------------------------------------------------------------------

    private fun refresh() {
        val p = device.perms()
        if (CloudPrefs.enabled(this)) cloudScreen() else homeScreen()
        val missing = PERMS.keys.filter { !p.optBoolean(it) }
        permTitle.text = if (missing.isEmpty()) "✅  Pulse can work on this TV" else "Turn these on (one time, about a minute):"
        for ((key, label) in PERMS) permButtons[key]?.text = (if (p.optBoolean(key)) "✅ " else "○ ") + label
        if (AgentService.lastError.isNotEmpty()) phone.text = "⚠ " + AgentService.lastError
    }

    private fun homeScreen() {
        val token = Pairing.token(this)
        val connected = AgentService.lastBrainAt > System.currentTimeMillis() - CONNECTED_MS
        val url = brainUrl
        if (connected) {
            headline.text = "✅  Connected to Pulse"
            code.textSize = 34f
            code.text = Pairing.pretty(token)
            how.text = "All set. Press Home on the remote: Pulse runs in the background and changes the channel by itself."
        } else {
            headline.text = "Type this code on your phone"
            code.textSize = 84f
            code.text = Pairing.pretty(token)
            how.text = "In Pulse on your phone: Setup → Your TV → Fire TV or Google TV stick."
        }
        phone.text = when {
            url != null -> "Pulse on your phone: $url"
            finding -> "Looking for Pulse on your Wi-Fi…"
            else -> "Pulse isn't running on this Wi-Fi yet. Start it on the computer, then come back here."
        }
        when {
            url == null -> showQr(null, "")
            connected -> showQr(url, "Scan to open Pulse on your phone")
            // The phone opens Pulse with the code (and where this stick is) filled in, and connects by itself.
            else -> showQr("$url/?stick=$token" + (Pairing.localIp()?.let { "&at=$it" } ?: ""),
                "Or scan this with your phone's camera. It connects by itself.")
        }
        newCode.text = "New code"
    }

    private fun cloudScreen() {
        val signedIn = CloudPrefs.token(this) != null
        val r = AgentService.relay
        newCode.text = if (signedIn) "Sign out" else "New code"
        phone.text = cloudMsg
        when {
            signedIn && r?.connected == true -> {
                headline.text = "✅  Connected to your Pulse account"
                code.text = ""
                how.text = "All set. Press Home on the remote: Pulse changes the channel by itself."
                showQr(null, "")
            }
            signedIn -> {
                headline.text = "Connecting to Pulse…"
                code.text = ""
                how.text = r?.lastError?.takeIf { it.isNotEmpty() }?.let { "Still trying ($it). Check the TV's internet." } ?: ""
                showQr(null, "")
            }
            else -> {
                val c = cloudCode
                headline.text = "Link this TV to your Pulse account"
                code.textSize = 84f
                code.text = c?.userCode ?: "…"
                how.text = if (c != null) "On your phone, go to ${c.verifyUrl.removePrefix("https://")} and type this code." else "Getting a code…"
                if (c != null) showQr(c.verifyUrl + "?code=" + Uri.encode(c.userCode), "Or scan this with your phone's camera")
                else showQr(null, "")
            }
        }
    }

    private fun showQr(text: String?, caption: String) {
        qrCaption.text = caption
        if (text == null) {
            qr.visibility = View.GONE
            qrFor = null
            return
        }
        if (text != qrFor) {
            qr.setImageBitmap(Qr.bitmap(text, dp(240)))
            qrFor = text
        }
        qr.visibility = View.VISIBLE
    }

    // --- actions -------------------------------------------------------------------------------

    private fun findBrain() {
        if (CloudPrefs.enabled(this) || finding) return
        finding = true
        Thread {
            val found = try { BrainFinder.find(applicationContext) } catch (e: Exception) { null }
            brainUrl = found ?: brainUrl?.takeIf { BrainFinder.isPulse(it) }
            finding = false
            runOnUiThread { refresh() }
            if (brainUrl == null && !isFinishing) ui.postDelayed({ if (!isFinishing) findBrain() }, 20_000)
        }.start()
    }

    private fun newCodeClick() {
        if (!CloudPrefs.enabled(this)) {
            Pairing.renew(this)
            refresh()
            return
        }
        if (CloudPrefs.token(this) != null) {
            CloudPrefs.clear(this)
            AgentService.relay?.stop()
        }
        cloudCode = null
        startSignIn()
        refresh()
    }

    /** Cloud: get a code, show it, poll until it's typed on the phone. A code that runs out is replaced. */
    private fun startSignIn() {
        if (signingIn) return
        signingIn = true
        val signIn = CloudSignIn(applicationContext)
        Thread {
            try {
                while (!isFinishing && CloudPrefs.token(applicationContext) == null) {
                    val c = signIn.start(android.os.Build.MODEL ?: "TV")
                    cloudCode = c
                    cloudMsg = ""
                    runOnUiThread { refresh() }
                    val deadline = System.currentTimeMillis() + 14 * 60_000L
                    while (System.currentTimeMillis() < deadline && !isFinishing && cloudCode === c) {
                        Thread.sleep(c.intervalS * 1000L)
                        if (signIn.poll(c)) {
                            AgentService.start(applicationContext)   // picks up the token, opens the connection
                            runOnUiThread { refresh() }
                            return@Thread
                        }
                    }
                }
            } catch (e: Exception) {
                cloudMsg = "Can't reach Pulse right now. Check the TV's internet, then press New code."
                runOnUiThread { refresh() }
            } finally {
                signingIn = false
            }
        }.start()
    }

    private fun openPermission(key: String) {
        val intent = when (key) {
            "overlay" -> Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:$packageName"))
            "accessibility" -> Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)
            else -> Intent("android.settings.ACTION_NOTIFICATION_LISTENER_SETTINGS")
        }
        try {
            startActivity(intent)
        } catch (e: Exception) {
            phone.text = "This TV has no screen for that. In Pulse on your phone, press \"Let this computer turn them on\"."
        }
    }

    // --- little builders -----------------------------------------------------------------------

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun brand(): SpannableString = SpannableString("●  Pulse").apply {
        setSpan(ForegroundColorSpan(RED), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
    }

    private fun text(s: String, size: Float, color: Int, bold: Boolean = false) = TextView(this).apply {
        text = s
        textSize = size
        setTextColor(color)
        if (bold) setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dp(6), 0, dp(6))
    }

    private fun button(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        textSize = 17f
        isAllCaps = false
        isFocusable = true
        setOnClickListener { onClick() }
        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            .apply { marginEnd = dp(12) }
    }

    companion object {
        private const val CONNECTED_MS = 3 * 60_000L     // Pulse checks in about once a minute
        private val BG = Color.rgb(11, 7, 8)
        private val WHITE = Color.rgb(246, 239, 230)
        private val MUTE = Color.rgb(185, 171, 156)
        private val GOLD = Color.rgb(244, 182, 37)
        private val RED = Color.rgb(214, 32, 43)

        /** Plain-words names; the keys are AndroidDevice.perms(). */
        val PERMS = linkedMapOf(
            "overlay" to "Show over other apps",
            "accessibility" to "Press buttons",
            "notifications" to "See what's playing",
        )

        const val HELP = "\nFor testers. If a setting has no screen on this TV, a computer with adb can turn them on:\n" +
            "  adb shell cmd notification allow_listener PKG/PKG.MediaListener\n" +
            "  adb shell appops set PKG SYSTEM_ALERT_WINDOW allow\n" +
            "  adb shell settings put secure enabled_accessibility_services PKG/PKG.ControlService\n" +
            "  adb shell settings put secure accessibility_enabled 1\n" +
            "Pulse on the phone does the same with \"Let this computer turn them on\"."
    }
}
