package com.onvifscan.app

import android.app.Application
import android.content.Context
import android.net.wifi.WifiManager
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.onvifscan.app.onvif.Discovery
import com.onvifscan.app.onvif.MediaProfile
import com.onvifscan.app.onvif.OnvifClient
import com.onvifscan.app.onvif.OnvifDevice
import com.onvifscan.app.onvif.OnvifException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class UiState(
    val devices: List<OnvifDevice> = emptyList(),
    val selected: OnvifDevice? = null,
    val scanning: Boolean = false,
    val loading: Boolean = false,
    val info: Map<String, String> = emptyMap(),
    val caps: Map<String, String> = emptyMap(),
    val profiles: List<MediaProfile> = emptyList(),
    val selectedProfile: Int = 0,
    val rtspUrl: String? = null,     // url with credentials, for the player
    val snapshotJpeg: ByteArray? = null,
    val status: String = "Ready",
)

class MainViewModel(app: Application) : AndroidViewModel(app) {

    private val _state = MutableStateFlow(UiState())
    val state: StateFlow<UiState> = _state.asStateFlow()

    var user: String = "admin"
    var pass: String = ""

    private fun set(block: UiState.() -> UiState) { _state.value = _state.value.block() }

    fun scan() {
        if (_state.value.scanning) return
        set { copy(scanning = true, status = "Scanning network (WS-Discovery)…") }
        viewModelScope.launch(Dispatchers.IO) {
            val wifi = getApplication<Application>()
                .getSystemService(Context.WIFI_SERVICE) as WifiManager
            val lock = wifi.createMulticastLock("onvif-discovery").apply {
                setReferenceCounted(true); acquire()
            }
            try {
                val found = Discovery.discover(4000) { dev ->
                    val cur = _state.value.devices
                    if (cur.none { it.key == dev.key }) {
                        set { copy(devices = cur + dev) }
                    }
                }
                set { copy(scanning = false, status = "Scan complete · Found ${found.size} devices") }
            } finally {
                runCatching { lock.release() }
            }
        }
    }

    fun addManual(host: String) {
        if (host.isBlank()) return
        val dev = OnvifDevice(xaddr = OnvifClient.xaddrFromHost(host), name = host)
        if (_state.value.devices.none { it.key == dev.key }) {
            set { copy(devices = devices + dev) }
        }
    }

    fun applyKnownCred(u: String, p: String) { user = u; pass = p }

    fun select(dev: OnvifDevice) {
        set {
            copy(selected = dev, info = emptyMap(), caps = emptyMap(),
                profiles = emptyList(), selectedProfile = 0,
                rtspUrl = null, snapshotJpeg = null)
        }
        load(dev)
    }

    private fun load(dev: OnvifDevice) {
        set { copy(loading = true, status = "Querying ${dev.host}…") }
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val cl = OnvifClient(dev, user, pass)
                cl.syncTimeOffset()
                val info = cl.getDeviceInformation()
                val caps = cl.getCapabilities()
                val profiles = cl.getProfiles()
                set {
                    copy(loading = false, info = info, caps = caps, profiles = profiles,
                        selectedProfile = 0, status = "Device ${dev.displayName} loaded")
                }
            } catch (e: OnvifException) {
                set { copy(loading = false, status = e.message ?: "Error") }
            }
        }
    }

    fun clearSelection() {
        set { copy(selected = null, info = emptyMap(), caps = emptyMap(),
            profiles = emptyList(), selectedProfile = 0, rtspUrl = null,
            snapshotJpeg = null, status = "Ready") }
    }

    fun selectProfile(i: Int) { set { copy(selectedProfile = i, rtspUrl = null) } }

    private fun currentProfile(): MediaProfile? =
        _state.value.profiles.getOrNull(_state.value.selectedProfile)

    fun playLive() {
        val dev = _state.value.selected ?: return
        val prof = currentProfile() ?: return
        set { copy(status = "Starting stream…") }
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val cl = OnvifClient(dev, user, pass)
                val uri = cl.rtspWithCredentials(cl.getStreamUri(prof.token))
                set { copy(rtspUrl = uri, status = "Live: ${dev.displayName}") }
            } catch (e: OnvifException) {
                set { copy(status = e.message ?: "Error") }
            }
        }
    }

    fun stopLive() { set { copy(rtspUrl = null) } }

    fun snapshot() {
        val dev = _state.value.selected ?: return
        val prof = currentProfile() ?: return
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val cl = OnvifClient(dev, user, pass)
                val data = cl.fetchSnapshot(cl.getSnapshotUri(prof.token))
                set { copy(snapshotJpeg = data, rtspUrl = null, status = "Snapshot received") }
            } catch (e: OnvifException) {
                set { copy(status = e.message ?: "Error") }
            }
        }
    }

    fun ptz(pan: Double, tilt: Double, zoom: Double) = ptzAction { cl, tok ->
        cl.ptzContinuousMove(tok, pan, tilt, zoom)
    }

    fun ptzStop() = ptzAction { cl, tok -> cl.ptzStop(tok) }

    private fun ptzAction(block: (OnvifClient, String) -> Unit) {
        val dev = _state.value.selected ?: return
        val prof = currentProfile() ?: return
        viewModelScope.launch(Dispatchers.IO) {
            try { block(OnvifClient(dev, user, pass), prof.token) }
            catch (e: OnvifException) { set { copy(status = e.message ?: "Error") } }
        }
    }

    fun reboot() {
        val dev = _state.value.selected ?: return
        viewModelScope.launch(Dispatchers.IO) {
            try {
                val msg = OnvifClient(dev, user, pass).systemReboot()
                set { copy(status = msg) }
            } catch (e: OnvifException) { set { copy(status = e.message ?: "Error") } }
        }
    }

    suspend fun copyRtsp(): String? = withContext(Dispatchers.IO) {
        val dev = _state.value.selected ?: return@withContext null
        val prof = currentProfile() ?: return@withContext null
        try { OnvifClient(dev, user, pass).let { it.rtspWithCredentials(it.getStreamUri(prof.token)) } }
        catch (e: OnvifException) { set { copy(status = e.message ?: "Error") }; null }
    }
}
