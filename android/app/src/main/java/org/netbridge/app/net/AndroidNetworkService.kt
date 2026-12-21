package org.netbridge.app.net

import android.app.Notification
import android.app.Service
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.IBinder
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.netbridge.app.data.NetBridgeDatabase
import org.netbridge.app.data.PairedDeviceEntity
import org.netbridge.app.notifications.NetBridgeNotifications
import org.netbridge.app.transfer.AndroidTransferManager
import org.netbridge.app.transfer.TransferUiState
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import java.util.concurrent.Semaphore
import javax.net.ssl.SSLSocket

/** User-visible listener for paired devices; transfer acceptance remains an explicit UI decision. */
class AndroidNetworkService : Service() {
    private val stopping = AtomicBoolean(false)
    private val listenerGeneration = AtomicLong(0)
    private val clients = Executors.newFixedThreadPool(4)
    private val receiveSlot = Semaphore(1)
    @Volatile private var server: javax.net.ssl.SSLServerSocket? = null

    override fun onCreate() {
        super.onCreate()
        NetBridgeNotifications.ensureChannels(this)
        startForeground(NOTIFICATION_ID, foregroundNotification())
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        restartListener()
        return START_STICKY
    }

    @Synchronized
    private fun restartListener() {
        val generation = listenerGeneration.incrementAndGet()
        runCatching { server?.close() }
        Thread({ listen(generation) }, "netbridge-android-listener-$generation").apply { isDaemon = true; start() }
    }

    private fun foregroundNotification(): Notification {
        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, NetBridgeNotifications.CHANNEL_TRANSFERS)
        } else {
            @Suppress("DEPRECATION") Notification.Builder(this)
        }
        return builder
            .setSmallIcon(android.R.drawable.stat_sys_upload_done)
            .setContentTitle("NetBridge receiving is on")
            .setContentText("Paired devices can connect. Incoming files ask for your approval.")
            .setOngoing(true)
            .build()
    }

    private fun listen(generation: Long) {
        try {
            val paired = runBlocking(Dispatchers.IO) {
                NetBridgeDatabase.get(this@AndroidNetworkService).devices().observeAll().first()
                    .filter { it.certificatePem.isNotBlank() && !it.blocked }
            }
            val certs = paired.map { pem ->
                java.security.cert.CertificateFactory.getInstance("X.509")
                    .generateCertificate(pem.certificatePem.byteInputStream()).encoded
            }
            val tlsServer = NetBridgeTls.secureServer(certs).apply {
                reuseAddress = true
                receiveBufferSize = 1024 * 1024
                bind(InetSocketAddress("0.0.0.0", PORT), 32)
            }
            server = tlsServer
            TransferUiState.progress("Receiving service ready on port $PORT")
            while (!stopping.get() && generation == listenerGeneration.get()) {
                val client = tlsServer.accept() as SSLSocket
                clients.execute { handle(client, paired) }
            }
        } catch (error: Exception) {
            if (!stopping.get() && generation == listenerGeneration.get()) {
                TransferUiState.progress("Receiving listener stopped: ${error.message}")
            }
        }
    }

    private fun handle(socket: SSLSocket, paired: List<PairedDeviceEntity>) {
        var acquired = false
        try {
            socket.enabledProtocols = arrayOf("TLSv1.3")
            socket.receiveBufferSize = 1024 * 1024
            socket.sendBufferSize = 1024 * 1024
            socket.startHandshake()
            val peerId = NetBridgeTls.fingerprint(socket.session.peerCertificates.first().encoded)
            val peer = paired.firstOrNull { it.deviceId == peerId && it.filesAllowed && !it.blocked } ?: run {
                socket.close()
                return
            }
            receiveSlot.acquire()
            acquired = true
            val session = NetBridgeSession(socket)
            val greeting = (session.receive(10_000) as? SessionItem.Control)?.message
            if (greeting == null || greeting.type != "hello") error("first message must be hello")
            val info = session.validateHello(greeting)
            session.send("hello_ack", helloBody().apply { addProperty("version", 1) })
            val receiveTree = getSharedPreferences("storage", MODE_PRIVATE).getString("receive_tree", null)
                ?.let(Uri::parse)
            val manager = AndroidTransferManager(
                session = session,
                context = this,
                receiveTree = receiveTree,
                peerName = info.get("name").asString,
                approve = { offer -> TransferUiState.requestApproval(offer) },
                onProgress = { message ->
                    TransferUiState.progress(message)
                    if (message.startsWith("Received ")) {
                        NetBridgeNotifications.show(
                            this,
                            NetBridgeNotifications.CHANNEL_TRANSFERS,
                            TRANSFER_NOTIFICATION_ID,
                            "File received",
                            message,
                        )
                    }
                },
            )
            runBlocking(Dispatchers.IO) { manager.receiveLoop() }
        } catch (error: Exception) {
            TransferUiState.progress("Device connection ended: ${error.message ?: "connection closed"}")
            runCatching { socket.close() }
        } finally {
            if (acquired) receiveSlot.release()
        }
    }

    private fun helloBody() = com.google.gson.JsonObject().apply {
        addProperty("device_id", org.netbridge.app.security.AndroidIdentityKeyStore.deviceId())
        addProperty("name", Build.MODEL.take(128))
        addProperty("os", "android")
        addProperty("device_type", "mobile")
        addProperty("app_version", org.netbridge.app.BuildConfig.VERSION_NAME)
        add("versions", com.google.gson.JsonArray().apply { add(1) })
    }

    override fun onDestroy() {
        stopping.set(true)
        listenerGeneration.incrementAndGet()
        runCatching { server?.close() }
        clients.shutdownNow()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    companion object {
        const val PORT = 47831
        const val NOTIFICATION_ID = 9051
        const val TRANSFER_NOTIFICATION_ID = 9052
    }
}
