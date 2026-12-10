package com.redzone.agent

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request as HttpRequest
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response as HttpResponse
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** Where this TV signs in, and its token once linked to your account. */
object CloudPrefs {
    private const val P = "rz_cloud"
    fun url(ctx: Context): String =
        ctx.getSharedPreferences(P, Context.MODE_PRIVATE).getString("url", null) ?: BuildConfig.CLOUD_URL.trimEnd('/')
    fun token(ctx: Context): String? = ctx.getSharedPreferences(P, Context.MODE_PRIVATE).getString("token", null)
    fun save(ctx: Context, deviceId: String, token: String) = ctx.getSharedPreferences(P, Context.MODE_PRIVATE).edit()
        .putString("device", deviceId).putString("token", token).apply()
    fun clear(ctx: Context) = ctx.getSharedPreferences(P, Context.MODE_PRIVATE).edit().remove("token").remove("device").apply()
    fun enabled(ctx: Context) = url(ctx).startsWith("https://") || url(ctx).startsWith("http://")
}

/**
 * The relay protocol (see redzone/cloud/relay.py): the server sends a request, we run it through the same
 * Router the LAN agent uses, and send back the answer. The socket is already authenticated with this TV's
 * token, so requests are given the local pairing token Router checks.
 */
object RelayProtocol {
    fun hello(info: JSONObject): String = JSONObject(info.toString()).put("type", "hello").toString()

    fun answer(text: String, router: Router, localToken: String): String? {
        val m = try { JSONObject(text) } catch (e: Exception) { return null }
        if (!m.has("id") || !m.has("path")) return null
        val q = HashMap<String, String>()
        m.optJSONObject("query")?.let { o -> o.keys().forEach { k -> q[k] = o.optString(k) } }
        val req = Request(m.optString("method", "GET").uppercase(), m.optString("path"), q,
            mapOf("x-rz-token" to localToken), m.optString("body", ""))
        val resp = try { router.handle(req) } catch (e: Exception) { Response.error(500, e.toString()) }
        return JSONObject().put("id", m.get("id")).put("status", resp.status).put("body", resp.body).toString()
    }
}

/** Keeps one WebSocket open to the cloud server, reconnecting with backoff. */
class RelayClient(
    private val ctx: Context,
    private val router: Router,
    private val info: () -> JSONObject,
) {
    @Volatile var connected = false
        private set
    @Volatile var lastError = ""
        private set
    private val http = OkHttpClient.Builder().pingInterval(20, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS).build()
    private val work = Executors.newFixedThreadPool(4)
    private val main = Handler(Looper.getMainLooper())
    private var ws: WebSocket? = null
    private var backoffMs = 2_000L
    @Volatile private var running = false

    fun start() {
        if (running) return
        running = true
        open()
    }

    fun stop() {
        running = false
        ws?.close(1000, "bye")
        ws = null
        connected = false
    }

    private fun open() {
        val token = CloudPrefs.token(ctx) ?: run { running = false; return }
        val url = CloudPrefs.url(ctx).replaceFirst("https://", "wss://").replaceFirst("http://", "ws://") + "/ws/device"
        val req = HttpRequest.Builder().url(url).header("Authorization", "Bearer $token").build()
        ws = http.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: HttpResponse) {
                connected = true
                lastError = ""
                backoffMs = 2_000L
                webSocket.send(RelayProtocol.hello(info()))
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                work.execute {
                    RelayProtocol.answer(text, router, Pairing.token(ctx))?.let { webSocket.send(it) }
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = dropped(code, reason)

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: HttpResponse?) {
                dropped(response?.code ?: 0, t.message ?: "connection failed")
            }
        })
    }

    private fun dropped(code: Int, reason: String) {
        connected = false
        lastError = reason
        if (code == 4401 || code == 401 || code == 403) {
            // This TV was removed from the account (or its token is bad): sign in again.
            CloudPrefs.clear(ctx)
            running = false
            return
        }
        if (!running) return
        val wait = backoffMs
        backoffMs = minOf(60_000L, backoffMs * 2)
        main.postDelayed({ if (running) open() }, wait)
    }
}

/** TV sign-in: get a code, show it, poll until you've typed it on your phone. */
class CloudSignIn(private val ctx: Context) {
    private val http = OkHttpClient.Builder().callTimeout(15, TimeUnit.SECONDS).build()
    private val json = "application/json".toMediaType()

    data class Code(val deviceCode: String, val userCode: String, val verifyUrl: String, val intervalS: Int)

    private fun post(path: String, body: JSONObject): JSONObject {
        val req = HttpRequest.Builder().url(CloudPrefs.url(ctx) + path)
            .post(body.toString().toRequestBody(json)).build()
        http.newCall(req).execute().use { r ->
            val d = JSONObject(r.body?.string() ?: "{}")
            if (!r.isSuccessful || !d.optBoolean("ok", true)) throw IllegalStateException(d.optString("message", "HTTP ${r.code}"))
            return d
        }
    }

    /** Blocking: call off the main thread. */
    fun start(name: String): Code {
        val d = post("/api/device/start", JSONObject().put("name", name))
        return Code(d.getString("device_code"), d.getString("user_code"), d.getString("verify_url"), d.optInt("interval", 3))
    }

    /** Blocking. True once linked (token saved), false while still waiting. */
    fun poll(code: Code): Boolean {
        val d = post("/api/device/poll", JSONObject().put("device_code", code.deviceCode))
        if (d.optBoolean("pending", true)) return false
        CloudPrefs.save(ctx, d.getString("device_id"), d.getString("token"))
        Log.i("RedZone", "linked to the cloud as ${d.getString("device_id")}")
        return true
    }
}
