package com.redzone.agent

import android.content.Context
import java.net.HttpURLConnection
import java.net.Inet4Address
import java.net.InetSocketAddress
import java.net.NetworkInterface
import java.net.Socket
import java.net.URL
import java.security.SecureRandom
import java.util.concurrent.Callable
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * The pairing code the brain must send (X-RZ-Token). Shown big on the TV ("ABCD-EFGH"); the phone sends it
 * to Pulse on the computer, which finds this stick on the Wi-Fi and tries the code. New one on request.
 */
object Pairing {
    private const val PREFS = "rz"
    private const val KEY = "token"
    private const val ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"   // no 0/O, 1/I: easy to read off a TV
    const val PORT = 8779

    fun token(ctx: Context): String {
        val p = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        return p.getString(KEY, null) ?: renew(ctx)
    }

    fun renew(ctx: Context): String {
        val t = newToken()
        ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, t).apply()
        return t
    }

    /** "ABCDEFGH" -> "ABCD-EFGH": easier to read off a TV across the room. */
    fun pretty(token: String): String = if (token.length == 8) token.substring(0, 4) + "-" + token.substring(4) else token

    fun newToken(len: Int = 8): String {
        val r = SecureRandom()
        return (1..len).map { ALPHABET[r.nextInt(ALPHABET.length)] }.joinToString("")
    }

    /** The stick's address on your home Wi-Fi. */
    fun localIp(): String? = try {
        NetworkInterface.getNetworkInterfaces().toList().filter { it.isUp && !it.isLoopback }
            .flatMap { it.inetAddresses.toList() }
            .firstOrNull { it is Inet4Address && it.isSiteLocalAddress }?.hostAddress
    } catch (e: Exception) {
        null
    }
}

/**
 * Finds Pulse (the brain on the computer) on the home Wi-Fi, so the TV can show the phone address and a QR
 * code for it. Pulse answers GET /api/hello with {"app":"pulse"} on port 8777. Blocking: call off the main thread.
 */
object BrainFinder {
    private const val PREFS = "rz"
    private const val KEY = "brain"
    const val PORT = 8777

    fun last(ctx: Context): String? = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY, null)

    /** The phone address of Pulse ("http://10.0.0.5:8777"), or null if it isn't running on this Wi-Fi. */
    fun find(ctx: Context): String? {
        last(ctx)?.let { if (isPulse(it)) return it }
        val ip = Pairing.localIp() ?: return null
        val prefix = ip.substringBeforeLast('.')
        val pool = Executors.newFixedThreadPool(32)
        try {
            val jobs = (1..254).map { "$prefix.$it" }.filter { it != ip }.map { h ->
                pool.submit(Callable { if (portOpen(h) && isPulse("http://$h:$PORT")) "http://$h:$PORT" else null })
            }
            for (j in jobs) {
                val url = try { j.get(4, TimeUnit.SECONDS) } catch (e: Exception) { null }
                if (url != null) {
                    ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY, url).apply()
                    return url
                }
            }
            return null
        } finally {
            pool.shutdownNow()
        }
    }

    private fun portOpen(host: String): Boolean = try {
        Socket().use { it.connect(InetSocketAddress(host, PORT), 350); true }
    } catch (e: Exception) {
        false
    }

    fun isPulse(base: String): Boolean = try {
        val c = URL("$base/api/hello").openConnection() as HttpURLConnection
        c.connectTimeout = 800
        c.readTimeout = 1500
        try {
            c.responseCode == 200 && c.inputStream.bufferedReader().readText().contains("\"pulse\"")
        } finally {
            c.disconnect()
        }
    } catch (e: Exception) {
        false
    }
}
