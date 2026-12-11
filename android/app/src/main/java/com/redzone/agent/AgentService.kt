package com.redzone.agent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import android.util.Log

/** Keeps the agent's little web server running in the background (and after reboots). */
class AgentService : Service() {
    private var server: HttpServer? = null

    companion object {
        @Volatile var running = false
            private set
        @Volatile var relay: RelayClient? = null
            private set
        @Volatile var lastError = ""
            private set
        /** When Pulse on the computer last talked to us with the right code (ms since the epoch; 0 = never). */
        @Volatile var lastBrainAt = 0L
            private set

        fun start(ctx: Context) {
            val i = Intent(ctx, AgentService::class.java)
            if (Build.VERSION.SDK_INT >= 26) ctx.startForegroundService(i) else ctx.startService(i)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForeground(1, notification())
        if (server?.running != true) {
            val device = AndroidDevice(applicationContext)
            val router = Router({ Pairing.token(applicationContext) }, device)
            val s = HttpServer(Pairing.PORT) { req ->
                router.handle(req).also { if (req.path != "/ping" && it.status != 401) lastBrainAt = System.currentTimeMillis() }
            }
            if (relay == null) relay = RelayClient(applicationContext, router, device::info)
            try {
                s.start()
                server = s
                running = true
                lastError = ""
            } catch (e: Exception) {
                lastError = "couldn't listen on port ${Pairing.PORT}: ${e.message}"
                Log.e("RedZone", lastError)
            }
        }
        // Signed in to a RedZone cloud account: keep the connection to it open.
        if (CloudPrefs.enabled(this) && CloudPrefs.token(this) != null) relay?.start()
        return START_STICKY
    }

    override fun onDestroy() {
        server?.stop()
        relay?.stop()
        running = false
        super.onDestroy()
    }

    @Suppress("DEPRECATION")
    private fun notification(): Notification {
        val b = if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel("rz", "Pulse", NotificationManager.IMPORTANCE_MIN))
            Notification.Builder(this, "rz")
        } else Notification.Builder(this)
        return b.setContentTitle("Pulse").setContentText("Ready for Pulse on your computer")
            .setSmallIcon(android.R.drawable.ic_media_play).build()
    }
}
