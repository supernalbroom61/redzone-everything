package com.redzone.agent

import java.io.BufferedInputStream
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.net.URLDecoder
import java.util.concurrent.Executors

/** Just enough HTTP/1.1 for the brain on your Mac to talk to the stick. No libraries, nothing exotic. */
data class Request(
    val method: String,
    val path: String,
    val query: Map<String, String>,
    val headers: Map<String, String>,   // lower-case names
    val body: String,
)

data class Response(val status: Int, val body: String, val type: String = "application/json") {
    companion object {
        fun json(body: String) = Response(200, body)
        fun error(status: Int, msg: String) =
            Response(status, "{\"ok\":false,\"out\":" + org.json.JSONObject.quote(msg) + "}")
    }
}

object Http {
    const val MAX_BODY = 64 * 1024
    private const val MAX_LINE = 8 * 1024

    /** Parse one request. Returns null on garbage or a closed connection. */
    fun parse(input: InputStream): Request? {
        val start = readLine(input) ?: return null
        val parts = start.split(" ")
        if (parts.size < 2) return null
        val headers = HashMap<String, String>()
        while (true) {
            val line = readLine(input) ?: return null
            if (line.isEmpty()) break
            val i = line.indexOf(':')
            if (i > 0) headers[line.substring(0, i).trim().lowercase()] = line.substring(i + 1).trim()
            if (headers.size > 64) return null
        }
        val len = headers["content-length"]?.toIntOrNull() ?: 0
        if (len < 0 || len > MAX_BODY) return null
        val buf = ByteArray(len)
        var got = 0
        while (got < len) {
            val n = input.read(buf, got, len - got)
            if (n < 0) return null
            got += n
        }
        val target = parts[1]
        val q = target.indexOf('?')
        val path = if (q >= 0) target.substring(0, q) else target
        val query = if (q >= 0) parseQuery(target.substring(q + 1)) else emptyMap()
        return Request(parts[0].uppercase(), path, query, headers, String(buf, Charsets.UTF_8))
    }

    fun parseQuery(s: String): Map<String, String> = s.split("&").filter { it.isNotEmpty() }.associate {
        val i = it.indexOf('=')
        if (i < 0) dec(it) to "" else dec(it.substring(0, i)) to dec(it.substring(i + 1))
    }

    private fun dec(s: String) = URLDecoder.decode(s, "UTF-8")

    private fun readLine(input: InputStream): String? {
        val sb = StringBuilder()
        while (true) {
            val c = input.read()
            if (c < 0) return if (sb.isEmpty()) null else sb.toString()
            if (c == '\n'.code) return sb.toString().trimEnd('\r')
            sb.append(c.toChar())
            if (sb.length > MAX_LINE) return null
        }
    }

    fun write(out: OutputStream, r: Response) {
        val body = r.body.toByteArray(Charsets.UTF_8)
        val reason = when (r.status) { 200 -> "OK"; 401 -> "Unauthorized"; 404 -> "Not Found"; else -> "Error" }
        val head = "HTTP/1.1 ${r.status} $reason\r\nContent-Type: ${r.type}; charset=utf-8\r\n" +
            "Content-Length: ${body.size}\r\nConnection: close\r\n\r\n"
        out.write(head.toByteArray(Charsets.US_ASCII))
        out.write(body)
        out.flush()
    }

    /** True for addresses on your home network (and the stick itself): the agent never answers the internet. */
    fun isLocal(a: InetAddress): Boolean =
        a.isLoopbackAddress || a.isSiteLocalAddress || a.isLinkLocalAddress ||
            // Tailscale / CGNAT 100.64.0.0/10
            (a.address.size == 4 && (a.address[0].toInt() and 0xff) == 100 && (a.address[1].toInt() and 0xc0) == 64)
}

class HttpServer(private val port: Int, private val handle: (Request) -> Response) {
    private var socket: ServerSocket? = null
    // One thread may sit in a held /remote_events request; the rest answer the brain's other calls.
    private val pool = Executors.newFixedThreadPool(6)
    @Volatile var running = false
        private set

    fun start() {
        if (running) return
        val s = ServerSocket(port)
        socket = s
        running = true
        Thread({
            while (running) {
                val c = try { s.accept() } catch (e: Exception) { break }
                pool.execute { serve(c) }
            }
            running = false
        }, "rz-http").start()
    }

    private fun serve(c: Socket) {
        c.use {
            try {
                it.soTimeout = 20_000
                if (!Http.isLocal(it.inetAddress)) return
                val req = Http.parse(BufferedInputStream(it.getInputStream())) ?: return
                val resp = try { handle(req) } catch (e: Exception) { Response.error(500, e.toString()) }
                Http.write(it.getOutputStream(), resp)
            } catch (_: Exception) {
            }
        }
    }

    fun stop() {
        running = false
        try { socket?.close() } catch (_: Exception) {}
    }
}
