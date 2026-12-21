package org.netbridge.app.net

import com.google.gson.JsonArray
import com.google.gson.JsonObject
import org.netbridge.app.BuildConfig
import org.netbridge.app.Branding
import org.netbridge.app.protocol.KIND_CONTROL
import org.netbridge.app.protocol.KIND_DATA
import org.netbridge.app.protocol.MAX_CONTROL_FRAME
import org.netbridge.app.protocol.MAX_DATA_FRAME
import org.netbridge.app.protocol.Protocol
import org.netbridge.app.protocol.ProtocolMessage
import org.netbridge.app.security.AndroidIdentityKeyStore
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.Closeable
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.Socket
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.UUID
import java.util.concurrent.atomic.AtomicLong
import javax.net.ssl.SSLSocket

sealed interface SessionItem {
    data class Control(val message: ProtocolMessage) : SessionItem
    data class Data(val bytes: ByteArray) : SessionItem
}

/** Framed NetBridge v1 session. A single reader owns the input stream; writes are serialized. */
class NetBridgeSession(private val socket: SSLSocket) : Closeable {
    private val input = DataInputStream(BufferedInputStream(socket.inputStream, 256 * 1024))
    private val output = DataOutputStream(BufferedOutputStream(socket.outputStream, 256 * 1024))
    private val writeLock = Any()
    private val nextSequence = AtomicLong(0)
    private var lastReceivedSequence = -1L
    private val receivedIds = LinkedHashSet<String>()

    val peerCertificateDer: ByteArray
        get() = socket.session.peerCertificates.first().encoded

    fun send(type: String, body: JsonObject = JsonObject()) {
        val bytes = Protocol.encodeMessage(
            ProtocolMessage(type, body, UUID.randomUUID().toString(), System.currentTimeMillis(), nextSequence.getAndIncrement()),
        )
        synchronized(writeLock) {
            output.write(bytes)
            output.flush()
        }
    }

    fun sendData(bytes: ByteArray) {
        val frame = Protocol.encodeData(bytes)
        synchronized(writeLock) {
            output.write(frame)
            output.flush()
        }
    }

    @Throws(java.io.IOException::class)
    fun receive(timeoutMillis: Int = 30_000): SessionItem {
        socket.soTimeout = timeoutMillis
        val length = input.readInt()
        if (length < 1) throw java.io.IOException("empty frame")
        val kind = input.readUnsignedByte()
        val cap = when (kind) {
            KIND_CONTROL -> MAX_CONTROL_FRAME
            KIND_DATA -> MAX_DATA_FRAME
            else -> throw java.io.IOException("unknown frame kind: $kind")
        }
        if (length > cap) throw java.io.IOException("frame exceeds size limit")
        val payload = ByteArray(length - 1)
        input.readFully(payload)
        if (kind == KIND_DATA) return SessionItem.Data(payload)

        val message = Protocol.decodeControl(payload)
        if (message.seq <= lastReceivedSequence) throw java.io.IOException("replayed or out-of-order sequence")
        if (kotlin.math.abs(System.currentTimeMillis() - message.ts) > 60_000) throw java.io.IOException("stale message")
        if (!receivedIds.add(message.id)) throw java.io.IOException("replayed message id")
        if (receivedIds.size > 4096) receivedIds.remove(receivedIds.first())
        lastReceivedSequence = message.seq
        return SessionItem.Control(message)
    }

    fun sendHello() {
        val body = JsonObject().apply {
            addProperty("device_id", AndroidIdentityKeyStore.deviceId())
            addProperty("name", android.os.Build.MODEL.take(128))
            addProperty("os", "android")
            addProperty("device_type", "mobile")
            addProperty("app_version", BuildConfig.VERSION_NAME)
            add("versions", JsonArray().apply { add(1) })
        }
        send("hello", body)
    }

    fun validateHello(message: ProtocolMessage): JsonObject {
        if (message.type != "hello" && message.type != "hello_ack") throw java.io.IOException("expected hello")
        val body = message.body
        val fingerprint = NetBridgeTls.fingerprint(peerCertificateDer)
        if (body.get("device_id")?.asString != fingerprint) throw java.io.IOException("peer identity does not match its TLS certificate")
        val versions = body.getAsJsonArray("versions") ?: throw java.io.IOException("missing protocol versions")
        if (versions.none { it.asInt == 1 }) throw java.io.IOException("no compatible protocol version")
        listOf("name", "os", "device_type", "app_version").forEach {
            val value = body.get(it)?.asString ?: throw java.io.IOException("invalid hello field: $it")
            if (value.length > 128) throw java.io.IOException("oversized hello field: $it")
        }
        return body
    }

    override fun close() = socket.close()
}
