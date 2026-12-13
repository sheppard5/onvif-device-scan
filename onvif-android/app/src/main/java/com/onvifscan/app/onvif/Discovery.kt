package com.onvifscan.app.onvif

import java.net.DatagramPacket
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.MulticastSocket
import java.net.NetworkInterface
import java.util.UUID

/**
 * WS-Discovery over UDP multicast. Finds ONVIF cameras on the local network.
 * Caller must hold a WifiManager.MulticastLock while this runs.
 */
object Discovery {
    private const val MULTICAST_ADDR = "239.255.255.250"
    private const val MULTICAST_PORT = 3702

    private fun probeMessage(): ByteArray {
        val mid = UUID.randomUUID()
        return ("""<?xml version="1.0" encoding="UTF-8"?>""" +
            """<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" """ +
            """xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" """ +
            """xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery" """ +
            """xmlns:dn="http://www.onvif.org/ver10/network/wsdl">""" +
            """<s:Header>""" +
            """<a:Action s:mustUnderstand="1">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>""" +
            """<a:MessageID>urn:uuid:$mid</a:MessageID>""" +
            """<a:To s:mustUnderstand="1">urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>""" +
            """</s:Header>""" +
            """<s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></s:Body>""" +
            """</s:Envelope>""").toByteArray(Charsets.UTF_8)
    }

    /**
     * Probe for cameras. [onFound] is called on a background thread for each new
     * device. Blocks for about [timeoutMs] ms. Returns all unique devices.
     */
    fun discover(timeoutMs: Int = 4000, onFound: (OnvifDevice) -> Unit): List<OnvifDevice> {
        val found = LinkedHashMap<String, OnvifDevice>()
        val socket = MulticastSocket()
        socket.soTimeout = 400
        socket.timeToLive = 2
        try {
            val probe = probeMessage()
            val group = InetAddress.getByName(MULTICAST_ADDR)
            val dest = InetSocketAddress(group, MULTICAST_PORT)
            // send from every usable interface
            for (nif in usableInterfaces()) {
                runCatching {
                    socket.networkInterface = nif
                    socket.send(DatagramPacket(probe, probe.size, dest))
                }
            }
            val buf = ByteArray(65535)
            val deadline = System.currentTimeMillis() + timeoutMs
            while (System.currentTimeMillis() < deadline) {
                val pkt = DatagramPacket(buf, buf.size)
                try {
                    socket.receive(pkt)
                } catch (e: java.net.SocketTimeoutException) {
                    continue
                }
                val data = String(pkt.data, 0, pkt.length, Charsets.UTF_8)
                for (dev in parseProbeMatches(data)) {
                    if (!found.containsKey(dev.key)) {
                        found[dev.key] = dev
                        onFound(dev)
                    }
                }
            }
        } finally {
            socket.close()
        }
        return found.values.toList()
    }

    private fun usableInterfaces(): List<NetworkInterface> =
        runCatching {
            NetworkInterface.getNetworkInterfaces().toList().filter {
                it.isUp && !it.isLoopback && it.supportsMulticast() &&
                    it.inetAddresses.toList().any { a -> a is java.net.Inet4Address }
            }
        }.getOrDefault(emptyList())

    private val IPV4 = Regex("//\\d+\\.\\d+\\.\\d+\\.\\d+")

    private fun parseProbeMatches(xml: String): List<OnvifDevice> {
        val out = ArrayList<OnvifDevice>()
        for (match in Soap.allBlocks(xml, "ProbeMatch")) {
            val xaddrs = Soap.text(match, "XAddrs").trim().split(Regex("\\s+")).filter { it.isNotBlank() }
            if (xaddrs.isEmpty()) continue
            val xaddr = xaddrs.firstOrNull { IPV4.containsMatchIn(it) } ?: xaddrs[0]
            val dev = OnvifDevice(xaddr = xaddr)
            dev.epr = Soap.text(match, "Address")
            val scopes = Soap.text(match, "Scopes").trim().split(Regex("\\s+"))
            for (sc in scopes) {
                val dec = java.net.URLDecoder.decode(sc, "UTF-8")
                when {
                    dec.contains("/name/") -> dev.name = dec.substringAfter("/name/").replace('_', ' ')
                    dec.contains("/hardware/") -> { /* ignored */ }
                    dec.contains("/location/") -> dev.location = dec.substringAfter("/location/")
                }
            }
            out.add(dev)
        }
        return out
    }
}
