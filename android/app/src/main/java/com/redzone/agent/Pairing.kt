package com.redzone.agent

import android.content.Context
import java.net.Inet4Address
import java.net.NetworkInterface
import java.security.SecureRandom

/** The pairing token the brain must send (X-RZ-Token). Shown on the TV; new one on request. */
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
