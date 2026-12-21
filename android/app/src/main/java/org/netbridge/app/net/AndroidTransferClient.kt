package org.netbridge.app.net

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.netbridge.app.data.PairedDeviceEntity
import org.netbridge.app.transfer.AndroidTransferManager
import org.netbridge.app.transfer.TransferUiState
import javax.net.ssl.SSLSocket

object AndroidTransferClient {
    suspend fun sendFile(context: Context, peer: PairedDeviceEntity, uri: Uri) = withContext(Dispatchers.IO) {
        val host = peer.address?.takeIf(String::isNotBlank) ?: error("this paired device has no network address saved")
        val port = peer.port ?: error("enter the peer's file service port to send to it")
        val cert = java.security.cert.CertificateFactory.getInstance("X.509")
            .generateCertificate(peer.certificatePem.byteInputStream()).encoded
        val name = fileName(context, uri)
        val size = fileSize(context, uri)
        val socket = NetBridgeTls.pinned(listOf(cert)).socketFactory
            .createSocket(host, port) as SSLSocket
        try {
            socket.enabledProtocols = arrayOf("TLSv1.3")
            socket.sendBufferSize = 1024 * 1024
            socket.receiveBufferSize = 1024 * 1024
            socket.startHandshake()
            val session = NetBridgeSession(socket)
            session.sendHello()
            val response = (session.receive(10_000) as? SessionItem.Control)?.message
                ?: error("peer returned data during hello")
            if (response.type == "error") error(response.body.get("message")?.asString ?: "peer refused connection")
            session.validateHello(response)
            AndroidTransferManager(
                session = session,
                context = context,
                receiveTree = null,
                peerName = peer.name,
                approve = { false },
                onProgress = TransferUiState::progress,
            ).send(uri, name, size)
        } finally {
            runCatching { socket.close() }
        }
    }

    private fun fileName(context: Context, uri: Uri): String =
        context.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst()) cursor.getString(0) else null
        } ?: uri.lastPathSegment?.substringAfterLast('/') ?: "file"

    private fun fileSize(context: Context, uri: Uri): Long =
        context.contentResolver.query(uri, arrayOf(OpenableColumns.SIZE), null, null, null)?.use { cursor ->
            if (cursor.moveToFirst() && !cursor.isNull(0)) cursor.getLong(0) else -1L
        } ?: -1L
}
