package com.onvifscan.app.onvif

/** A camera/device found on the network or added manually. */
data class OnvifDevice(
    val xaddr: String,                 // Device service address
    var epr: String = "",              // EndpointReference (uuid)
    var name: String = "",
    var location: String = "",
    var manufacturer: String = "",
    var model: String = "",
    var firmware: String = "",
    var serial: String = "",
    var mediaXaddr: String = "",
    var ptzXaddr: String = "",
    var timeOffsetSec: Double = 0.0,
) {
    val host: String
        get() = runCatching { java.net.URI(xaddr).host ?: "" }.getOrDefault("")

    val displayName: String
        get() = name.ifBlank { model.ifBlank { host.ifBlank { xaddr } } }

    val key: String
        get() = epr.ifBlank { xaddr }
}

data class MediaProfile(
    val token: String,
    val name: String,
    val codec: String = "",
    val resolution: String = "",
    val fps: String = "",
)

class OnvifException(message: String) : Exception(message)
