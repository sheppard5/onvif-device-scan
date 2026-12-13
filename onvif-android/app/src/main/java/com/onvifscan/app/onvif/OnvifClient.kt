package com.onvifscan.app.onvif

import android.util.Base64
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * SOAP calls to a single device: Device / Media / PTZ services, with
 * WS-Security UsernameToken (PasswordDigest). Blocking — call off the main thread.
 */
class OnvifClient(
    val dev: OnvifDevice,
    private val user: String = "",
    private val pass: String = "",
    private val timeoutMs: Int = 8000,
) {
    // ---- WS-Security header -------------------------------------------------
    private fun securityHeader(): String {
        if (user.isBlank()) return ""
        val fmt = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.000'Z'", Locale.US)
        fmt.timeZone = TimeZone.getTimeZone("UTC")
        val created = fmt.format(Date(System.currentTimeMillis() + (dev.timeOffsetSec * 1000).toLong()))
        val nonce = ByteArray(16).also { SecureRandom().nextBytes(it) }
        val sha = MessageDigest.getInstance("SHA-1")
        sha.update(nonce); sha.update(created.toByteArray()); sha.update(pass.toByteArray())
        val digest = Base64.encodeToString(sha.digest(), Base64.NO_WRAP)
        val nonceB64 = Base64.encodeToString(nonce, Base64.NO_WRAP)
        return """<wsse:Security s:mustUnderstand="1" """ +
            """xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd" """ +
            """xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd">""" +
            """<wsse:UsernameToken><wsse:Username>${Soap.escape(user)}</wsse:Username>""" +
            """<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">$digest</wsse:Password>""" +
            """<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">$nonceB64</wsse:Nonce>""" +
            """<wsu:Created>$created</wsu:Created></wsse:UsernameToken></wsse:Security>"""
    }

    private fun envelope(body: String, auth: Boolean): ByteArray =
        ("""<?xml version="1.0" encoding="UTF-8"?>""" +
            """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" """ +
            """xmlns:tds="http://www.onvif.org/ver10/device/wsdl" """ +
            """xmlns:trt="http://www.onvif.org/ver10/media/wsdl" """ +
            """xmlns:tptz="http://www.onvif.org/ver20/ptz/wsdl" """ +
            """xmlns:tt="http://www.onvif.org/ver10/schema">""" +
            """<s:Header>${if (auth) securityHeader() else ""}</s:Header>""" +
            """<s:Body>$body</s:Body></s:Envelope>""").toByteArray(Charsets.UTF_8)

    private fun call(xaddr: String, body: String, auth: Boolean = true): String {
        val url = URL(xaddr)
        val conn = (url.openConnection() as HttpURLConnection).apply {
            if (this is HttpsURLConnection) {
                sslSocketFactory = insecureSsl().socketFactory
                setHostnameVerifier { _, _ -> true }  // cameras use self-signed certs
            }
            requestMethod = "POST"
            connectTimeout = timeoutMs
            readTimeout = timeoutMs
            doOutput = true
            setRequestProperty("Content-Type", "application/soap+xml; charset=utf-8")
        }
        try {
            conn.outputStream.use { it.write(envelope(body, auth)) }
            val status = conn.responseCode
            val stream = if (status in 200..299) conn.inputStream else (conn.errorStream ?: conn.inputStream)
            val resp = stream.bufferedReader(Charsets.UTF_8).use { it.readText() }
            // Match a real <Fault> element, NOT the substring "fault" (e.g. in "default"),
            // which appears in almost every ONVIF response and caused false errors.
            val hasFault = Regex("<(?:[\\w.-]+:)?Fault[\\s/>]", RegexOption.IGNORE_CASE)
                .containsMatchIn(resp)
            if (hasFault) {
                // SOAP 1.2: Reason/Text + Code/Subcode/Value ; SOAP 1.1: faultstring/faultcode
                val reason = Soap.text(resp, "Text")
                    .ifBlank { Soap.text(resp, "Reason") }
                    .ifBlank { Soap.text(resp, "faultstring") }
                val subVal = Soap.allBlocks(resp, "Subcode").firstOrNull()
                    ?.let { Soap.text(it, "Value") } ?: ""
                val codeVal = Soap.allBlocks(resp, "Code").firstOrNull()
                    ?.let { Soap.text(it, "Value") } ?: ""
                val faultcode = Soap.text(resp, "faultcode")
                val all = "$reason $subVal $codeVal $faultcode"
                if (status == 401 || all.contains("NotAuthorized", true) ||
                    all.contains("FailedAuthentication", true) || all.contains("auth", true)
                ) {
                    throw OnvifException("Access denied — wrong ONVIF login/password (or ONVIF user not set on the camera)")
                }
                val msg = reason.ifBlank { subVal.ifBlank { codeVal.ifBlank { faultcode } } }
                throw OnvifException("Device error: ${msg.ifBlank { "SOAP Fault (no reason text)" }}")
            }
            if (status == 401) throw OnvifException("Access denied (HTTP 401) — check login/password")
            return resp
        } catch (e: OnvifException) {
            throw e
        } catch (e: Exception) {
            throw OnvifException("No connection to ${dev.host}: ${e.message}")
        } finally {
            conn.disconnect()
        }
    }

    private fun insecureSsl(): SSLContext {
        val tm = arrayOf<TrustManager>(object : X509TrustManager {
            override fun checkClientTrusted(c: Array<out java.security.cert.X509Certificate>?, a: String?) {}
            override fun checkServerTrusted(c: Array<out java.security.cert.X509Certificate>?, a: String?) {}
            override fun getAcceptedIssuers(): Array<java.security.cert.X509Certificate> = arrayOf()
        })
        return SSLContext.getInstance("TLS").apply { init(null, tm, SecureRandom()) }
    }

    // ---- Device service -----------------------------------------------------
    fun syncTimeOffset() {
        try {
            val r = call(dev.xaddr, "<tds:GetSystemDateAndTime/>", auth = false)
            val utc = Soap.allBlocks(r, "UTCDateTime").firstOrNull() ?: return
            val t = Soap.allBlocks(utc, "Time").firstOrNull() ?: return
            val d = Soap.allBlocks(utc, "Date").firstOrNull() ?: return
            val cal = java.util.Calendar.getInstance(TimeZone.getTimeZone("UTC"))
            cal.set(
                Soap.text(d, "Year").toInt(), Soap.text(d, "Month").toInt() - 1,
                Soap.text(d, "Day").toInt(), Soap.text(t, "Hour").toInt(),
                Soap.text(t, "Minute").toInt(), Soap.text(t, "Second").toInt()
            )
            cal.set(java.util.Calendar.MILLISECOND, 0)
            dev.timeOffsetSec = (cal.timeInMillis - System.currentTimeMillis()) / 1000.0
        } catch (_: Exception) { /* leave offset at 0 */ }
    }

    fun getDeviceInformation(): LinkedHashMap<String, String> {
        val r = call(dev.xaddr, "<tds:GetDeviceInformation/>")
        dev.manufacturer = Soap.text(r, "Manufacturer")
        dev.model = Soap.text(r, "Model")
        dev.firmware = Soap.text(r, "FirmwareVersion")
        dev.serial = Soap.text(r, "SerialNumber")
        return linkedMapOf(
            "Manufacturer" to dev.manufacturer,
            "Model" to dev.model,
            "Firmware" to dev.firmware,
            "Serial number" to dev.serial,
            "HardwareId" to Soap.text(r, "HardwareId"),
        )
    }

    fun getCapabilities(): LinkedHashMap<String, String> {
        val r = call(dev.xaddr, """<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>""")
        val caps = LinkedHashMap<String, String>()
        for (cat in listOf("Media", "PTZ", "Imaging", "Events", "Analytics", "Device")) {
            val block = Soap.allBlocks(r, cat).firstOrNull() ?: continue
            caps[cat] = Soap.text(block, "XAddr")
        }
        dev.mediaXaddr = caps["Media"] ?: ""
        dev.ptzXaddr = caps["PTZ"] ?: ""
        return caps
    }

    fun getDeviceTimeUtc(): String {
        val r = call(dev.xaddr, "<tds:GetSystemDateAndTime/>", auth = false)
        val utc = Soap.allBlocks(r, "UTCDateTime").firstOrNull() ?: throw OnvifException("Device did not return time")
        val t = Soap.allBlocks(utc, "Time").first(); val d = Soap.allBlocks(utc, "Date").first()
        return "%04d-%02d-%02d %02d:%02d:%02d UTC".format(
            Soap.text(d, "Year").toInt(), Soap.text(d, "Month").toInt(), Soap.text(d, "Day").toInt(),
            Soap.text(t, "Hour").toInt(), Soap.text(t, "Minute").toInt(), Soap.text(t, "Second").toInt())
    }

    fun systemReboot(): String {
        val r = call(dev.xaddr, "<tds:SystemReboot/>")
        return Soap.text(r, "Message", "Device is rebooting")
    }

    // ---- Media service ------------------------------------------------------
    private fun media() = dev.mediaXaddr.ifBlank { dev.xaddr }

    fun getProfiles(): List<MediaProfile> {
        val r = call(media(), "<trt:GetProfiles/>")
        val out = ArrayList<MediaProfile>()
        for (p in Soap.allElements(r, "Profiles")) {
            val enc = Soap.allBlocks(p, "VideoEncoderConfiguration").firstOrNull() ?: ""
            val res = Soap.allBlocks(enc, "Resolution").firstOrNull() ?: ""
            out.add(
                MediaProfile(
                    token = Soap.attr(p, "Profiles", "token"),
                    name = Soap.text(p, "Name"),
                    codec = Soap.text(enc, "Encoding"),
                    resolution = if (res.isNotBlank())
                        "${Soap.text(res, "Width")}x${Soap.text(res, "Height")}" else "",
                    fps = Soap.text(enc, "FrameRateLimit"),
                )
            )
        }
        return out
    }

    fun getStreamUri(token: String): String {
        val body = "<trt:GetStreamUri><trt:StreamSetup>" +
            "<tt:Stream>RTP-Unicast</tt:Stream>" +
            "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>" +
            "</trt:StreamSetup><trt:ProfileToken>${Soap.escape(token)}</trt:ProfileToken></trt:GetStreamUri>"
        return Soap.text(call(media(), body), "Uri")
    }

    fun getSnapshotUri(token: String): String {
        val body = "<trt:GetSnapshotUri><trt:ProfileToken>${Soap.escape(token)}</trt:ProfileToken></trt:GetSnapshotUri>"
        return Soap.text(call(media(), body), "Uri")
    }

    /** RTSP url with user:pass@ injected, for the player. */
    fun rtspWithCredentials(uri: String): String {
        if (user.isBlank()) return uri
        val afterScheme = uri.substringAfter("//", "")
        if (afterScheme.substringBefore("/").contains("@")) return uri
        val u = java.net.URLEncoder.encode(user, "UTF-8")
        val p = java.net.URLEncoder.encode(pass, "UTF-8")
        return uri.replaceFirst("rtsp://", "rtsp://$u:$p@")
    }

    // ---- PTZ service --------------------------------------------------------
    private fun ptz(): String =
        dev.ptzXaddr.ifBlank { throw OnvifException("Device does not support PTZ") }

    fun ptzContinuousMove(token: String, pan: Double, tilt: Double, zoom: Double) {
        val body = "<tptz:ContinuousMove><tptz:ProfileToken>${Soap.escape(token)}</tptz:ProfileToken>" +
            "<tptz:Velocity><tt:PanTilt x=\"$pan\" y=\"$tilt\"/><tt:Zoom x=\"$zoom\"/></tptz:Velocity>" +
            "</tptz:ContinuousMove>"
        call(ptz(), body)
    }

    fun ptzStop(token: String) {
        val body = "<tptz:Stop><tptz:ProfileToken>${Soap.escape(token)}</tptz:ProfileToken>" +
            "<tptz:PanTilt>true</tptz:PanTilt><tptz:Zoom>true</tptz:Zoom></tptz:Stop>"
        call(ptz(), body)
    }

    // ---- HTTP snapshot (basic/digest) --------------------------------------
    fun fetchSnapshot(uri: String): ByteArray {
        val auth = DigestHttp.get(uri, user, pass, timeoutMs)
        return auth
    }

    companion object {
        fun xaddrFromHost(host: String): String {
            val h = host.trim()
            return if (h.startsWith("http://") || h.startsWith("https://")) h
            else "http://$h/onvif/device_service"
        }
    }
}
