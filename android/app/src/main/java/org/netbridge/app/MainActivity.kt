package org.netbridge.app

import android.content.Intent
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.navigation.NavGraph.Companion.findStartDestination
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.currentBackStackEntryAsState
import androidx.navigation.compose.rememberNavController
import kotlinx.coroutines.launch
import kotlinx.coroutines.CancellableContinuation
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume
import org.netbridge.app.net.AndroidPairingClient
import org.netbridge.app.net.PairingPeer
import org.netbridge.app.net.AndroidNetworkService
import org.netbridge.app.net.AndroidTransferClient
import org.netbridge.app.data.NetBridgeDatabase
import org.netbridge.app.data.DeviceDao
import org.netbridge.app.data.PairedDeviceEntity
import org.netbridge.app.notifications.NetBridgeNotifications
import org.netbridge.app.security.AndroidIdentityKeyStore
import org.netbridge.app.transfer.IncomingOffer
import org.netbridge.app.transfer.TransferUiState
import org.netbridge.app.ui.NetBridgeTheme

private data class Destination(val route: String, val label: String)
private data class PairingPrompt(val peer: PairingPeer, val code: String, val answer: CancellableContinuation<Boolean>)
private val destinations = listOf(
    Destination("home", "Home"),
    Destination("devices", "Devices"),
    Destination("transfers", "Transfers"),
    Destination("settings", "Settings"),
)

class MainActivity : ComponentActivity() {
    private var notificationPermissionGranted by mutableStateOf(false)
    private var selectedReceiveFolder by mutableStateOf<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AndroidIdentityKeyStore.getOrCreate()
        NetBridgeDatabase.get(this)
        NetBridgeNotifications.ensureChannels(this)
        enableEdgeToEdge()

        notificationPermissionGranted = NetBridgeNotifications.hasNotificationPermission(this)
        selectedReceiveFolder = getSharedPreferences("storage", MODE_PRIVATE).getString("receive_tree", null)
        val notificationPermission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            notificationPermissionGranted = granted
        }
        val folderPicker = registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri: Uri? ->
            uri?.let {
                contentResolver.takePersistableUriPermission(
                    it,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION,
                )
                getSharedPreferences("storage", MODE_PRIVATE).edit().putString("receive_tree", it.toString()).apply()
                selectedReceiveFolder = it.toString()
            }
        }
        setContent {
            NetBridgeTheme {
                NetBridgeApp(
                    versionName = BuildConfig.VERSION_NAME,
                    system = "Android ${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
                    deviceModel = "${Build.MANUFACTURER} ${Build.MODEL}",
                    deviceDao = NetBridgeDatabase.get(this).devices(),
                    notificationAllowed = notificationPermissionGranted,
                    requestNotifications = {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            notificationPermission.launch(android.Manifest.permission.POST_NOTIFICATIONS)
                        }
                    },
                    chooseFolder = { folderPicker.launch(null) },
                    selectedFolder = selectedReceiveFolder,
                )
            }
        }
    }
}

@Composable
fun NetBridgeApp(
    versionName: String,
    system: String,
    deviceModel: String,
    deviceDao: DeviceDao,
    notificationAllowed: Boolean,
    requestNotifications: () -> Unit,
    chooseFolder: () -> Unit,
    selectedFolder: String?,
) {
    val nav = rememberNavController()
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val devices by deviceDao.observeAll().collectAsState(initial = emptyList())
    val incoming by TransferUiState.incoming.collectAsState()
    val transferStatus by TransferUiState.status.collectAsState()
    var selectedPeer by remember { mutableStateOf<PairedDeviceEntity?>(null) }
    val filePicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val peer = selectedPeer
        if (uri != null && peer != null) {
            runCatching {
                context.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            scope.launch {
                runCatching { AndroidTransferClient.sendFile(context, peer, uri) }
                    .onFailure { TransferUiState.progress("Send failed: ${it.message ?: "transfer error"}") }
            }
        }
    }
    val backStack by nav.currentBackStackEntryAsState()
    var showBatteryHelp by remember { mutableStateOf(false) }
    Scaffold(
        modifier = Modifier.fillMaxSize().safeDrawingPadding(),
        bottomBar = {
            NavigationBar {
                destinations.forEach { destination ->
                    NavigationBarItem(
                        selected = backStack?.destination?.route == destination.route,
                        onClick = {
                            nav.navigate(destination.route) {
                                popUpTo(nav.graph.findStartDestination().id) { saveState = true }
                                launchSingleTop = true
                                restoreState = true
                            }
                        },
                        icon = { Text(destination.label.take(1)) },
                        label = { Text(destination.label) },
                    )
                }
            }
        },
    ) { insets ->
        NavHost(navController = nav, startDestination = "home", modifier = Modifier.padding(insets)) {
            composable("home") { HomeScreen(versionName, system, deviceModel) }
            composable("devices") { DevicesScreen(deviceDao) }
            composable("transfers") {
                TransfersScreen(devices, transferStatus) { peer ->
                    selectedPeer = peer
                    filePicker.launch(arrayOf("*/*"))
                }
            }
            composable("settings") {
                SettingsScreen(
                    notificationAllowed = notificationAllowed,
                    requestNotifications = requestNotifications,
                    chooseFolder = chooseFolder,
                    selectedFolder = selectedFolder,
                    showBatteryHelp = { showBatteryHelp = true },
                    startReceiver = { startReceiving(context) },
                    stopReceiver = { context.stopService(Intent(context, AndroidNetworkService::class.java)) },
                )
            }
        }
        if (showBatteryHelp) {
            AlertDialog(
                onDismissRequest = { showBatteryHelp = false },
                title = { Text("Battery and background access") },
                text = { Text("Android may pause network activity to save battery. NetBridge currently works while open. If a future enabled connection service is interrupted, review this app’s battery setting and allow background use where your device provides that option.") },
                confirmButton = { TextButton(onClick = { showBatteryHelp = false }) { Text("Got it") } },
            )
        }
        incoming?.let { offer -> IncomingOfferDialog(offer) }
    }
}

@Composable
private fun TransfersScreen(devices: List<PairedDeviceEntity>, status: String, sendTo: (PairedDeviceEntity) -> Unit) {
    Column(modifier = Modifier.padding(24.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Transfers", fontSize = 28.sp, color = MaterialTheme.colorScheme.primary)
        Text(status, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text("Send a file to a paired desktop")
        val usable = devices.filter { it.filesAllowed && !it.blocked }
        if (usable.isEmpty()) Text("Pair with a desktop first.")
        usable.forEach { peer ->
            Button(enabled = peer.port != null && !peer.address.isNullOrBlank(), onClick = { sendTo(peer) }) {
                Text("Choose file for ${peer.name}")
            }
            if (peer.port == null || peer.address.isNullOrBlank()) {
                Text("Set this peer’s IP and file port under Devices before sending.")
            }
        }
    }
}

@Composable
private fun IncomingOfferDialog(offer: IncomingOffer) {
    AlertDialog(
        onDismissRequest = { TransferUiState.respond(offer.transferId, false) },
        title = { Text("Receive file?") },
        text = { Text("${offer.peerName} wants to send ${offer.name} (${offer.size} bytes).") },
        confirmButton = {
            TextButton(onClick = { TransferUiState.respond(offer.transferId, true) }) { Text("Receive") }
        },
        dismissButton = {
            TextButton(onClick = { TransferUiState.respond(offer.transferId, false) }) { Text("Decline") }
        },
    )
}

@Composable
fun HomeScreen(versionName: String, system: String, deviceModel: String) {
    Surface(modifier = Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(modifier = Modifier.padding(24.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("NetBridge", fontSize = 32.sp, color = MaterialTheme.colorScheme.primary)
            Text(Branding.TAGLINE, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Surface(shape = RoundedCornerShape(14.dp), color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxWidth()) {
                Column(modifier = Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    InfoRow("This device", deviceModel)
                    InfoRow("System", system)
                    InfoRow("Version", versionName)
                }
            }
        }
    }
}

@Composable
private fun SettingsScreen(
    notificationAllowed: Boolean,
    requestNotifications: () -> Unit,
    chooseFolder: () -> Unit,
    selectedFolder: String?,
    showBatteryHelp: () -> Unit,
    startReceiver: () -> Unit,
    stopReceiver: () -> Unit,
) {
    Column(modifier = Modifier.padding(24.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Settings", fontSize = 28.sp, color = MaterialTheme.colorScheme.primary)
        Text("Notifications: ${if (notificationAllowed) "allowed" else "not allowed"}")
        if (!notificationAllowed) Button(onClick = requestNotifications) { Text("Allow notifications") }
        Spacer(Modifier.height(4.dp))
        Text("Receive folder: ${selectedFolder ?: "not selected"}")
        Button(onClick = chooseFolder) { Text("Choose receive folder") }
        Button(onClick = startReceiver) { Text("Start receiving in background") }
        TextButton(onClick = stopReceiver) { Text("Stop receiving") }
        TextButton(onClick = showBatteryHelp) { Text("Battery and background guidance") }
    }
}

@Composable
private fun PlaceholderScreen(title: String, message: String) {
    Column(modifier = Modifier.padding(24.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(title, fontSize = 28.sp, color = MaterialTheme.colorScheme.primary)
        Text(message, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
private fun DevicesScreen(deviceDao: DeviceDao) {
    val context = LocalContext.current
    val devices by deviceDao.observeAll().collectAsState(initial = emptyList())
    val scope = rememberCoroutineScope()
    var host by remember { mutableStateOf("") }
    var port by remember { mutableStateOf("47832") }
    var desktopPort by remember { mutableStateOf("") }
    var status by remember { mutableStateOf("") }
    var pairingPrompt by remember { mutableStateOf<PairingPrompt?>(null) }
    Column(modifier = Modifier.padding(24.dp).verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Devices", fontSize = 28.sp, color = MaterialTheme.colorScheme.primary)
        if (devices.isEmpty()) {
            Text("No paired devices yet.", color = MaterialTheme.colorScheme.onSurfaceVariant)
        } else {
            devices.forEach { device -> PairedDeviceRow(device, deviceDao) }
        }
        Text("Pair with a desktop that is showing its pairing listener address and port.")
        OutlinedTextField(value = host, onValueChange = { host = it }, label = { Text("Desktop IP address") }, singleLine = true)
        OutlinedTextField(value = port, onValueChange = { port = it.filter(Char::isDigit).take(5) }, label = { Text("Pairing port") }, singleLine = true)
        OutlinedTextField(value = desktopPort, onValueChange = { desktopPort = it.filter(Char::isDigit).take(5) }, label = { Text("Desktop file port (optional)") }, singleLine = true)
        Button(onClick = {
            val selectedPort = port.toIntOrNull()
            if (host.isBlank() || selectedPort == null || selectedPort !in 1..65535) {
                status = "Enter a valid desktop address and pairing port."
            } else {
                status = "Connecting to the desktop pairing listener…"
                scope.launch {
                    runCatching {
                        val peer = AndroidPairingClient.pairWith(host.trim(), selectedPort) { peer, code ->
                            suspendCancellableCoroutine { continuation ->
                                pairingPrompt = PairingPrompt(peer, code, continuation)
                            }
                        }
                        deviceDao.upsert(
                            PairedDeviceEntity(
                                deviceId = peer.deviceId,
                                name = peer.name,
                                os = peer.os,
                                address = host.trim(),
                                port = desktopPort.toIntOrNull()?.takeIf { it in 1..65535 },
                                certificatePem = peer.certificatePem,
                                filesAllowed = true,
                                lastSeenEpochMs = System.currentTimeMillis(),
                            ),
                        )
                        startReceiving(context)
                        peer
                    }.onSuccess { peer ->
                        status = "Paired with ${peer.name}. Receiving listener starting on port 47831."
                    }.onFailure { error ->
                        status = error.message ?: "Pairing or local device save failed."
                    }
                }
            }
        }) { Text("Pair with desktop") }
        if (status.isNotBlank()) Text(status, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
    pairingPrompt?.let { prompt ->
        AlertDialog(
            onDismissRequest = {
                if (prompt.answer.isActive) prompt.answer.resume(false)
                pairingPrompt = null
            },
            title = { Text("Verify pairing code") },
            text = { Text("Pair with ${prompt.peer.name}? Compare this code with the desktop: ${prompt.code}") },
            confirmButton = {
                TextButton(onClick = {
                    if (prompt.answer.isActive) prompt.answer.resume(true)
                    pairingPrompt = null
                }) { Text("Codes match") }
            },
            dismissButton = {
                TextButton(onClick = {
                    if (prompt.answer.isActive) prompt.answer.resume(false)
                    pairingPrompt = null
                }) { Text("Decline") }
            },
        )
    }
}

private fun startReceiving(context: Context) {
    val intent = Intent(context, AndroidNetworkService::class.java)
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(intent)
    else context.startService(intent)
}

@Composable
private fun PairedDeviceRow(device: PairedDeviceEntity, deviceDao: DeviceDao) {
    val scope = rememberCoroutineScope()
    val context = LocalContext.current
    var address by remember(device.deviceId, device.address) { mutableStateOf(device.address.orEmpty()) }
    var port by remember(device.deviceId, device.port) { mutableStateOf(device.port?.toString().orEmpty()) }
    Column(modifier = Modifier.fillMaxWidth().padding(vertical = 4.dp)) {
        Text(device.name, color = MaterialTheme.colorScheme.onSurface)
        Text("${device.os} · ${device.deviceId}", color = MaterialTheme.colorScheme.onSurfaceVariant)
        OutlinedTextField(value = address, onValueChange = { address = it }, label = { Text("Device IP / host") }, singleLine = true)
        OutlinedTextField(value = port, onValueChange = { port = it.filter(Char::isDigit).take(5) }, label = { Text("Device file port") }, singleLine = true)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton(onClick = {
                scope.launch {
                    deviceDao.upsert(device.copy(address = address.trim().ifBlank { null }, port = port.toIntOrNull()?.takeIf { it in 1..65535 }))
                }
            }) { Text("Save connection") }
            TextButton(onClick = {
                scope.launch {
                    deviceDao.remove(device.deviceId)
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) context.startForegroundService(Intent(context, AndroidNetworkService::class.java))
                    else context.startService(Intent(context, AndroidNetworkService::class.java))
                }
            }) { Text("Remove") }
        }
    }
}

@Composable
private fun InfoRow(label: String, value: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(16.dp)) {
        Text(label, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(end = 4.dp))
        Text(value, color = MaterialTheme.colorScheme.onSurface)
    }
}
