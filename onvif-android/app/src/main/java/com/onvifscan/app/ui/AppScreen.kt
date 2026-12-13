package com.onvifscan.app.ui

import android.graphics.BitmapFactory
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.viewmodel.compose.viewModel
import com.onvifscan.app.MainViewModel
import com.onvifscan.app.UiState
import com.onvifscan.app.onvif.OnvifDevice
import kotlinx.coroutines.launch

private val KNOWN = listOf(
    "Hikvision (new)" to ("admin" to ""),
    "Hikvision (old)" to ("admin" to "12345"),
    "Dahua" to ("admin" to "admin"),
    "Axis" to ("root" to "pass"),
    "Reolink" to ("admin" to ""),
    "Uniview" to ("admin" to "123456"),
    "TP-Link / Tapo" to ("admin" to "admin"),
    "Hanwha / Wisenet" to ("admin" to "4321"),
    "ONVIF (common 1)" to ("admin" to "admin"),
    "ONVIF (common 2)" to ("admin" to "123456"),
)

@Composable
fun AppScreen(vm: MainViewModel = viewModel()) {
    val st by vm.state.collectAsState()
    if (st.selected == null) DeviceListScreen(vm, st)
    else DeviceDetailScreen(vm, st)
}

// ---------------------------------------------------------------- list screen --
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DeviceListScreen(vm: MainViewModel, st: UiState) {
    var showAdd by remember { mutableStateOf(false) }
    Scaffold(
        containerColor = Bg,
        topBar = {
            Row(
                Modifier.fillMaxWidth().background(Bg).padding(16.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("◈", color = Accent, fontSize = 22.sp, fontWeight = FontWeight.Bold)
                Spacer(Modifier.width(8.dp))
                Text("ONVIF Device Scan", color = TextC, fontWeight = FontWeight.Bold, fontSize = 20.sp)
                Spacer(Modifier.weight(1f))
                IconButton(onClick = { showAdd = true }) {
                    Icon(Icons.Default.Add, "Add by IP", tint = TextC)
                }
            }
        }
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Button(
                    onClick = { vm.scan() }, enabled = !st.scanning,
                    colors = ButtonDefaults.buttonColors(containerColor = Accent)
                ) {
                    Icon(Icons.Default.Search, null); Spacer(Modifier.width(6.dp))
                    Text(if (st.scanning) "Scanning…" else "Scan network")
                }
                Spacer(Modifier.width(12.dp))
                Text(st.status, color = Muted, fontSize = 13.sp)
            }
            Spacer(Modifier.height(8.dp))

            if (st.devices.isEmpty()) {
                EmptyState(
                    Modifier.weight(1f).fillMaxWidth(),
                    onScan = { vm.scan() }, onAdd = { showAdd = true }
                )
            } else {
                LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
                    items(st.devices, key = { it.key }) { dev ->
                        DeviceRow(dev) { vm.select(dev) }
                        HorizontalDivider(color = BorderC)
                    }
                }
            }
        }
    }
    if (showAdd) AddDialog(onAdd = { vm.addManual(it); showAdd = false }, onDismiss = { showAdd = false })
}

@Composable
private fun DeviceRow(dev: OnvifDevice, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clickable(onClick = onClick).padding(16.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Icon(Icons.Default.PhotoCamera, null, tint = Muted)
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Text(dev.displayName, color = TextC, fontWeight = FontWeight.Bold, fontSize = 16.sp)
            Text(dev.host, color = Muted, fontSize = 13.sp)
        }
        Icon(Icons.Default.ChevronRight, null, tint = Muted)
    }
}

@Composable
private fun EmptyState(modifier: Modifier, onScan: () -> Unit, onAdd: () -> Unit) {
    Column(
        modifier, horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center
    ) {
        Icon(Icons.Default.PhotoCamera, null, tint = Muted, modifier = Modifier.size(72.dp))
        Spacer(Modifier.height(10.dp))
        Text("Connect a camera", color = TextC, fontSize = 20.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(4.dp))
        Text("Scan the network or add a device by IP.", color = Muted)
        Spacer(Modifier.height(16.dp))
        Row {
            Button(onClick = onScan, colors = ButtonDefaults.buttonColors(containerColor = Accent)) {
                Icon(Icons.Default.Search, null); Spacer(Modifier.width(6.dp)); Text("Scan network")
            }
            Spacer(Modifier.width(10.dp))
            OutlinedButton(onClick = onAdd) {
                Icon(Icons.Default.Add, null); Spacer(Modifier.width(6.dp)); Text("Add by IP")
            }
        }
    }
}

// -------------------------------------------------------------- detail screen --
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun DeviceDetailScreen(vm: MainViewModel, st: UiState) {
    val dev = st.selected ?: return
    val scope = rememberCoroutineScope()
    var login by remember { mutableStateOf(vm.user) }
    var password by remember { mutableStateOf(vm.pass) }
    var showPass by remember { mutableStateOf(false) }
    var showKnown by remember { mutableStateOf(false) }
    var tab by remember { mutableStateOf(0) }
    val snackbar = remember { SnackbarHostState() }

    BackHandler { vm.clearSelection() }

    Scaffold(
        containerColor = Bg,
        snackbarHost = { SnackbarHost(snackbar) },
        topBar = {
            Row(
                Modifier.fillMaxWidth().background(Panel).padding(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                IconButton(onClick = { vm.clearSelection() }) {
                    Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back", tint = TextC)
                }
                Column(Modifier.weight(1f)) {
                    Text(dev.displayName, color = TextC, fontWeight = FontWeight.Bold, fontSize = 18.sp)
                    Text(dev.host, color = Muted, fontSize = 12.sp)
                }
                if (st.loading) CircularProgressIndicator(Modifier.size(22.dp), color = Accent, strokeWidth = 2.dp)
            }
        }
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            // credentials
            Column(Modifier.background(Panel).padding(horizontal = 12.dp, vertical = 6.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(
                        value = login, onValueChange = { login = it }, label = { Text("Login") },
                        singleLine = true, modifier = Modifier.weight(1f)
                    )
                    Spacer(Modifier.width(6.dp))
                    OutlinedTextField(
                        value = password, onValueChange = { password = it }, label = { Text("Password") },
                        singleLine = true, modifier = Modifier.weight(1f),
                        visualTransformation = if (showPass) VisualTransformation.None else PasswordVisualTransformation(),
                        trailingIcon = {
                            IconButton(onClick = { showPass = !showPass }) {
                                Icon(if (showPass) Icons.Default.VisibilityOff else Icons.Default.Visibility, null, tint = Muted)
                            }
                        }
                    )
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Button(
                        onClick = { vm.user = login; vm.pass = password; vm.select(dev) },
                        colors = ButtonDefaults.buttonColors(containerColor = Accent)
                    ) { Text("Connect") }
                    Spacer(Modifier.width(8.dp))
                    TextButton(onClick = { showKnown = true }) { Text("Known passwords", color = Muted) }
                }
            }

            // visible status / error line so connection problems are not silent
            val isErr = st.status.contains("denied", true) || st.status.contains("connection", true) ||
                st.status.contains("error", true) || st.status.contains("Fault", true) ||
                st.status.contains("not support", true)
            if (st.status.isNotBlank() && st.status != "Ready")
                Text(
                    st.status,
                    color = if (isErr) Color(0xFFEF5350) else Muted,
                    fontSize = 12.sp,
                    modifier = Modifier.fillMaxWidth().background(Panel)
                        .padding(horizontal = 12.dp, vertical = 4.dp)
                )

            ScrollableTabRow(
                selectedTabIndex = tab, containerColor = Panel, contentColor = TextC, edgePadding = 0.dp
            ) {
                listOf("Video", "Info", "PTZ", "Maintenance").forEachIndexed { i, t ->
                    Tab(selected = tab == i, onClick = { tab = i }, text = { Text(t) })
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth().padding(12.dp)) {
                when (tab) {
                    0 -> VideoTab(vm, st) {
                        scope.launch {
                            val url = vm.copyRtsp()
                            snackbar.showSnackbar(url?.let { "RTSP: $it" } ?: "No RTSP")
                        }
                    }
                    1 -> InfoTab(st)
                    2 -> PtzTab(vm)
                    3 -> MaintenanceTab(vm, st)
                }
            }
        }
    }

    if (showKnown) KnownDialog(onPick = { u, p ->
        login = u; password = p; vm.user = u; vm.pass = p; showKnown = false
    }, onDismiss = { showKnown = false })
}

@Composable
private fun VideoTab(vm: MainViewModel, st: UiState, onCopyRtsp: () -> Unit) {
    Column(Modifier.fillMaxSize()) {
        if (st.profiles.isNotEmpty()) {
            val p = st.profiles.getOrNull(st.selectedProfile)
            Text(
                listOfNotNull(
                    p?.name?.takeIf { it.isNotBlank() }, p?.codec?.takeIf { it.isNotBlank() },
                    p?.resolution?.takeIf { it.isNotBlank() },
                    p?.fps?.takeIf { it.isNotBlank() }?.let { "$it fps" }
                ).joinToString("  ·  "),
                color = Muted, fontSize = 13.sp
            )
        }
        Box(
            Modifier.fillMaxWidth().weight(1f).padding(vertical = 6.dp)
                .background(Color.Black, RoundedCornerShape(8.dp)),
            contentAlignment = Alignment.Center
        ) {
            when {
                st.rtspUrl != null -> RtspPlayer(st.rtspUrl!!, Modifier.fillMaxSize())
                st.snapshotJpeg != null -> {
                    val bmp = remember(st.snapshotJpeg) {
                        BitmapFactory.decodeByteArray(st.snapshotJpeg, 0, st.snapshotJpeg!!.size)
                    }
                    if (bmp != null) androidx.compose.foundation.Image(bmp.asImageBitmap(), null, Modifier.fillMaxSize())
                    else Text("Snapshot decode failed", color = Muted)
                }
                st.loading -> Text("Loading…", color = Muted)
                st.profiles.isEmpty() -> Text("Enter credentials and tap Connect", color = Muted)
                else -> Text("Press Snapshot or Live", color = Muted)
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Button(onClick = { vm.snapshot() }) { Text("Snapshot") }
            if (st.rtspUrl == null)
                Button(onClick = { vm.playLive() }, colors = ButtonDefaults.buttonColors(containerColor = Accent)) { Text("● Live") }
            else
                Button(onClick = { vm.stopLive() }) { Text("■ Stop") }
            OutlinedButton(onClick = onCopyRtsp) { Text("Copy RTSP") }
        }
    }
}

@Composable
private fun InfoTab(st: UiState) {
    Column(Modifier.fillMaxSize()) {
        if (st.info.isEmpty()) {
            Text("Enter credentials and tap Connect to load device info.", color = Muted)
            return@Column
        }
        st.info.filter { it.value.isNotBlank() }.forEach { (k, v) ->
            Text("$k: $v", color = TextC, fontSize = 14.sp)
        }
        Spacer(Modifier.height(10.dp))
        Text("ONVIF services:", color = Muted)
        st.caps.forEach { (k, v) -> Text("• $k — ${v.ifBlank { "—" }}", color = TextC, fontSize = 13.sp) }
    }
}

@Composable
private fun PtzTab(vm: MainViewModel) {
    val s = 0.5
    @Composable
    fun pad(label: String, pan: Double, tilt: Double, zoom: Double = 0.0) {
        Button(
            onClick = {},
            modifier = Modifier.size(60.dp).pointerInput(Unit) {
                awaitPointerEventScope {
                    while (true) {
                        val e = awaitPointerEvent()
                        if (e.changes.any { it.pressed }) vm.ptz(pan, tilt, zoom) else vm.ptzStop()
                    }
                }
            }
        ) { Text(label, fontSize = 18.sp) }
    }
    Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally) {
        Text("PTZ control", color = TextC, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(12.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { pad("↖", -s, s); pad("↑", 0.0, s); pad("↗", s, s) }
        Spacer(Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            pad("←", -s, 0.0)
            Button(onClick = { vm.ptzStop() }, modifier = Modifier.size(60.dp)) { Text("■") }
            pad("→", s, 0.0)
        }
        Spacer(Modifier.height(8.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) { pad("↙", -s, -s); pad("↓", 0.0, -s); pad("↘", s, -s) }
        Spacer(Modifier.height(16.dp))
        Text("Zoom", color = Muted)
        Spacer(Modifier.height(6.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) { pad("−", 0.0, 0.0, -s); pad("＋", 0.0, 0.0, s) }
        Spacer(Modifier.height(12.dp))
        Text("Hold a button to move, release to stop.", color = Muted, fontSize = 12.sp)
    }
}

@Composable
private fun MaintenanceTab(vm: MainViewModel, st: UiState) {
    Column(Modifier.fillMaxSize()) {
        Text("Firmware: ${st.info["Firmware"] ?: "—"}", color = TextC)
        Spacer(Modifier.height(12.dp))
        Button(onClick = { vm.reboot() }) { Text("🔄 Reboot device") }
        Spacer(Modifier.height(12.dp))
        Text(
            "Network settings and firmware update over ONVIF\nare available in the desktop version.",
            color = Muted, fontSize = 13.sp
        )
    }
}

@Composable
private fun AddDialog(onAdd: (String) -> Unit, onDismiss: () -> Unit) {
    var host by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Panel,
        title = { Text("Add device", color = TextC) },
        text = {
            OutlinedTextField(host, { host = it }, singleLine = true,
                label = { Text("IP address or ONVIF service URL") })
        },
        confirmButton = { TextButton(onClick = { onAdd(host) }) { Text("Add") } },
        dismissButton = { TextButton(onClick = onDismiss) { Text("Cancel") } }
    )
}

@Composable
private fun KnownDialog(onPick: (String, String) -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss, containerColor = Panel,
        title = { Text("Known passwords", color = TextC) },
        text = {
            LazyColumn {
                items(KNOWN) { (name, cred) ->
                    Text(
                        "$name  —  ${cred.first} / ${cred.second.ifBlank { "(empty)" }}",
                        color = TextC, fontSize = 14.sp,
                        modifier = Modifier.fillMaxWidth()
                            .clickable { onPick(cred.first, cred.second) }
                            .padding(vertical = 10.dp)
                    )
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text("Close") } }
    )
}
