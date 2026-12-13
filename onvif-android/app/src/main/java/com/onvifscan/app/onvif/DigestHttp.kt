package com.onvifscan.app.onvif

import android.util.Base64
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.security.SecureRandom
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Minimal HTTP GET with Basic + Digest auth, for camera JPEG snapshots.
 * Tries once anonymously; on 401 answers the WWW-Authenticate challenge.
 */
object DigestHttp {

    fun get(uri: String, user: String, pass: String, timeoutMs: Int): ByteArray {
        var conn = open(uri, timeoutMs)
        if (conn.responseCode != 401) return readBody(conn)
        val challenge = conn.getHeaderField("WWW-Authenticate") ?: ""
        conn.disconnect()
        val header = when {
            challenge.startsWith("Digest", true) -> digestHeader(challenge, user, pass, "GET", URL(uri).path)
            challenge.startsWith("Basic", true) ->
                "Basic " + Base64.encodeToString("$user:$pass".toByteArray(), Base64.NO_WRAP)
            else -> throw OnvifException("Failed to fetch snapshot: unsupported auth")
        }
        conn = open(uri, timeoutMs)
        conn.setRequestProperty("Authorization", header)
        if (conn.responseCode in 200..299) return readBody(conn)
        throw OnvifException("Failed to fetch snapshot: HTTP ${conn.responseCode}")
    }

    private fun open(uri: String, timeoutMs: Int): HttpURLConnection {
        val conn = URL(uri).openConnection() as HttpURLConnection
        if (conn is HttpsURLConnection) {
            conn.sslSocketFactory = insecure().socketFactory
            conn.setHostnameVerifier { _, _ -> true }
        }
        conn.connectTimeout = timeoutMs
        conn.readTimeout = timeoutMs
        return conn
    }

    private fun readBody(conn: HttpURLConnection): ByteArray {
        conn.inputStream.use { ins ->
            val out = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            while (true) {
                val n = ins.read(buf); if (n < 0) break; out.write(buf, 0, n)
            }
            return out.toByteArray()
        }
    }

    private fun md5(s: String): String {
        val d = MessageDigest.getInstance("MD5").digest(s.toByteArray())
        return d.joinToString("") { "%02x".format(it) }
    }

    private fun param(header: String, key: String): String =
        Regex("$key=\"?([^\",]+)\"?", RegexOption.IGNORE_CASE).find(header)?.groupValues?.get(1) ?: ""

    private fun digestHeader(challenge: String, user: String, pass: String, method: String, uri: String): String {
        val realm = param(challenge, "realm")
        val nonce = param(challenge, "nonce")
        val qop = param(challenge, "qop")
        val opaque = param(challenge, "opaque")
        val ha1 = md5("$user:$realm:$pass")
        val ha2 = md5("$method:$uri")
        val cnonce = Base64.encodeToString(ByteArray(8).also { SecureRandom().nextBytes(it) }, Base64.NO_WRAP)
        val nc = "00000001"
        val response = if (qop.isNotBlank())
            md5("$ha1:$nonce:$nc:$cnonce:$qop:$ha2") else md5("$ha1:$nonce:$ha2")
        val sb = StringBuilder("Digest username=\"$user\", realm=\"$realm\", nonce=\"$nonce\", uri=\"$uri\", response=\"$response\"")
        if (qop.isNotBlank()) sb.append(", qop=$qop, nc=$nc, cnonce=\"$cnonce\"")
        if (opaque.isNotBlank()) sb.append(", opaque=\"$opaque\"")
        return sb.toString()
    }

    private fun insecure(): SSLContext {
        val tm = arrayOf<TrustManager>(object : X509TrustManager {
            override fun checkClientTrusted(c: Array<out java.security.cert.X509Certificate>?, a: String?) {}
            override fun checkServerTrusted(c: Array<out java.security.cert.X509Certificate>?, a: String?) {}
            override fun getAcceptedIssuers() = arrayOf<java.security.cert.X509Certificate>()
        })
        return SSLContext.getInstance("TLS").apply { init(null, tm, SecureRandom()) }
    }
}
