package org.netbridge.app.transfer

import android.content.Context
import android.net.Uri
import androidx.documentfile.provider.DocumentFile
import com.google.gson.JsonObject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.netbridge.app.net.NetBridgeSession
import org.netbridge.app.net.SessionItem
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.InputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.security.MessageDigest
import java.util.UUID
import java.text.Normalizer
import kotlin.math.min

private const val TRANSFER_CHUNK = 1024 * 1024
private const val WINDOW_CHUNKS = 16
private const val DATA_HEADER = 24

/** NetBridge v1 single-file sender/receiver. File bytes remain in bounded 4 MiB buffers. */
class AndroidTransferManager(
    private val session: NetBridgeSession,
    private val context: Context,
    private val receiveTree: Uri?,
    private val peerName: String,
    private val approve: suspend (IncomingOffer) -> Boolean,
    private val onProgress: (String) -> Unit = {},
) {
    suspend fun send(uri: Uri, name: String, size: Long) = withContext(Dispatchers.IO) {
        require(size >= 0) { "file size is not available" }
        val id = UUID.randomUUID()
        val idText = id.toString()
        session.send("file_offer", JsonObject().apply {
            addProperty("transfer_id", idText)
            addProperty("name", name.take(1024))
            addProperty("size", size)
        })
        val accepted = receiveControl(120_000)
        if (accepted.type == "file_reject") error("receiver rejected the file: ${accepted.body.get("reason")?.asString ?: "rejected"}")
        check(accepted.type == "file_accept" && accepted.body.get("transfer_id")?.asString == idText) {
            "invalid file acceptance response"
        }
        var offset = accepted.body.get("offset")?.asLong ?: 0L
        require(offset == 0L) { "Android sender does not support resuming this transfer yet" }
        val digest = MessageDigest.getInstance("SHA-256")
        val pendingAcks = ArrayDeque<Long>(WINDOW_CHUNKS)
        val input = context.contentResolver.openInputStream(uri) ?: error("cannot read selected file")
        input.use { source ->
            val buffer = ByteArray(TRANSFER_CHUNK)
            while (offset < size) {
                val count = readChunk(source, buffer, min(buffer.size.toLong(), size - offset).toInt())
                check(count > 0) { "selected file ended before its declared size" }
                digest.update(buffer, 0, count)
                val data = ByteBuffer.allocate(DATA_HEADER + count).order(ByteOrder.BIG_ENDIAN)
                    .putLong(id.mostSignificantBits).putLong(id.leastSignificantBits).putLong(offset)
                    .put(buffer, 0, count).array()
                session.sendData(data)
                offset += count
                pendingAcks.addLast(offset)
                if (pendingAcks.size == WINDOW_CHUNKS || offset == size) {
                    while (pendingAcks.isNotEmpty()) {
                        val ack = receiveControl(120_000)
                        val expectedOffset = pendingAcks.removeFirst()
                        check(ack.type == "file_chunk_ack" && ack.body.get("transfer_id")?.asString == idText) {
                            "invalid chunk acknowledgement"
                        }
                        check(ack.body.get("offset")?.asLong == expectedOffset) {
                            "receiver acknowledged an unexpected offset"
                        }
                    }
                }
                onProgress("Sending $name · ${percent(offset, size)}%")
            }
            check(source.read() == -1) { "file changed while being sent" }
        }
        val sha = digest.digest().toHex()
        session.send("file_complete", JsonObject().apply {
            addProperty("transfer_id", idText)
            addProperty("size", size)
            addProperty("sha256", sha)
        })
        val result = receiveControl(120_000)
        check(result.type == "file_complete" && result.body.get("transfer_id")?.asString == idText) {
            "invalid transfer result"
        }
        check(result.body.get("ok")?.asBoolean == true) {
            "receiver could not finalize file: ${result.body.get("error")?.asString ?: "unknown error"}"
        }
        onProgress("Sent $name (${formatBytes(size)})")
    }

    /** Runs the receive loop for a single authenticated session. */
    suspend fun receiveLoop() = withContext(Dispatchers.IO) {
        while (true) {
            val item = session.receive()
            when (item) {
                is SessionItem.Data -> error("unsolicited binary data")
                is SessionItem.Control -> when (item.message.type) {
                    "ping" -> session.send("pong", JsonObject().apply { add("t", item.message.body.get("t")) })
                    "file_offer" -> receiveOffer(item.message.body)
                    "file_cancel" -> onProgress("Peer cancelled a transfer")
                    else -> Unit
                }
            }
        }
    }

    private suspend fun receiveOffer(body: JsonObject) {
        val idText = body.get("transfer_id")?.asString ?: return reject("invalid_offer")
        val id = runCatching { UUID.fromString(idText) }.getOrNull() ?: return reject("invalid_offer", idText)
        val rawName = body.get("name")?.asString ?: return reject("invalid_offer", idText)
        var name = Normalizer.normalize(rawName.substringAfterLast('/').substringAfterLast('\\'), Normalizer.Form.NFC)
            .filterNot { it.code < 32 || it == '/' || it == '\\' || it == ':' }
            .trim().trimEnd('.', ' ').take(240)
        if (name in setOf("", ".", "..")) return reject("invalid_offer", idText)
        if (name.substringBefore('.').uppercase() in setOf("CON", "PRN", "AUX", "NUL") ||
            Regex("(?i)^(COM|LPT)[1-9]$").matches(name.substringBefore('.'))
        ) name = "_$name"
        val size = body.get("size")?.asLong ?: return reject("invalid_offer", idText)
        if (size < 0 || size > 2L * 1024 * 1024 * 1024 * 1024) return reject("invalid_offer", idText)
        val tree = receiveTree ?: return reject("storage_error", idText)
        val accepted = approve(IncomingOffer(idText, peerName, name, size))
        if (!accepted) return reject("declined", idText)
        val tempDir = File(context.cacheDir, "netbridge-partial").apply { mkdirs() }
        val partial = File(tempDir, "$idText.part")
        val hasher = MessageDigest.getInstance("SHA-256")
        var offset = 0L
        session.send("file_accept", JsonObject().apply { addProperty("transfer_id", idText); addProperty("offset", 0) })
        try {
            FileOutputStream(partial).use { file ->
                while (offset < size) {
                    when (val item = session.receive(120_000)) {
                        is SessionItem.Control -> {
                            when (item.message.type) {
                                "ping" -> session.send("pong", JsonObject().apply { add("t", item.message.body.get("t")) })
                                "pong" -> Unit
                                "file_cancel" -> error("sender cancelled")
                                else -> error("unexpected control message during file data")
                            }
                        }
                        is SessionItem.Data -> {
                            require(item.bytes.size > DATA_HEADER) { "empty file chunk" }
                            val header = ByteBuffer.wrap(item.bytes, 0, DATA_HEADER).order(ByteOrder.BIG_ENDIAN)
                            require(header.long == id.mostSignificantBits && header.long == id.leastSignificantBits) {
                                "wrong transfer id in data frame"
                            }
                            val frameOffset = header.long
                            require(frameOffset == offset) { "non-sequential file data" }
                            val payloadSize = item.bytes.size - DATA_HEADER
                            require(payloadSize <= TRANSFER_CHUNK && offset + payloadSize <= size) { "file data exceeds offer" }
                            file.write(item.bytes, DATA_HEADER, payloadSize)
                            hasher.update(item.bytes, DATA_HEADER, payloadSize)
                            offset += payloadSize
                            session.send("file_chunk_ack", JsonObject().apply {
                                addProperty("transfer_id", idText)
                                addProperty("offset", offset)
                            })
                            onProgress("Receiving $name · ${percent(offset, size)}%")
                        }
                    }
                }
                file.fd.sync()
            }
            val completion = receiveControl(120_000)
            require(completion.type == "file_complete" && completion.body.get("transfer_id")?.asString == idText) {
                "invalid completion message"
            }
            require(completion.body.get("size")?.asLong == size) { "size_mismatch" }
            require(completion.body.get("sha256")?.asString == hasher.digest().toHex()) { "hash_mismatch" }
            val saved = copyToTree(tree, name, partial)
            session.send("file_complete", JsonObject().apply {
                addProperty("transfer_id", idText)
                addProperty("ok", true)
            })
            onProgress("Received ${saved.name} (${formatBytes(size)})")
        } catch (failure: Exception) {
            runCatching {
                session.send("file_complete", JsonObject().apply {
                    addProperty("transfer_id", idText)
                    addProperty("ok", false)
                    addProperty("error", failure.message?.take(128) ?: "storage_error")
                })
            }
            onProgress("Receive failed: ${failure.message ?: "transfer error"}")
        } finally {
            partial.delete()
        }
    }

    private fun reject(reason: String, id: String = "") {
        session.send("file_reject", JsonObject().apply {
            if (id.isNotBlank()) addProperty("transfer_id", id)
            addProperty("reason", reason)
        })
    }

    private fun receiveControl(timeoutMillis: Int): org.netbridge.app.protocol.ProtocolMessage {
        while (true) {
            val item = session.receive(timeoutMillis)
            if (item !is SessionItem.Control) error("unexpected binary data while waiting for control message")
            when (item.message.type) {
                "ping" -> session.send("pong", JsonObject().apply { add("t", item.message.body.get("t")) })
                "pong" -> Unit
                else -> return item.message
            }
        }
    }

    private fun copyToTree(treeUri: Uri, requestedName: String, partial: File): DocumentFile {
        val root = DocumentFile.fromTreeUri(context, treeUri)
            ?: error("receive folder is unavailable")
        val name = uniqueName(root, requestedName)
        val type = android.webkit.MimeTypeMap.getSingleton()
            .getMimeTypeFromExtension(name.substringAfterLast('.', "").lowercase()) ?: "application/octet-stream"
        val destination = root.createFile(type, name) ?: error("cannot create file in receive folder")
        try {
            context.contentResolver.openOutputStream(destination.uri, "w")?.use { output ->
                FileInputStream(partial).use { input -> input.copyTo(output, TRANSFER_CHUNK) }
            } ?: error("cannot write file in receive folder")
            return destination
        } catch (error: Exception) {
            destination.delete()
            throw error
        }
    }

    private fun uniqueName(root: DocumentFile, name: String): String {
        if (root.findFile(name) == null) return name
        val dot = name.lastIndexOf('.')
        val stem = if (dot > 0) name.substring(0, dot) else name
        val ext = if (dot > 0) name.substring(dot) else ""
        for (i in 1..9999) {
            val candidate = "$stem ($i)$ext"
            if (root.findFile(candidate) == null) return candidate
        }
        error("too many files with this name")
    }

    private fun readChunk(input: InputStream, buffer: ByteArray, max: Int): Int {
        var total = 0
        while (total < max) {
            val count = input.read(buffer, total, max - total)
            if (count < 0) break
            total += count
        }
        return total
    }

    private fun percent(done: Long, total: Long) = if (total == 0L) 100 else (done * 100 / total).toInt()
    private fun formatBytes(value: Long): String = when {
        value >= 1024L * 1024 * 1024 -> "%.1f GiB".format(value / (1024.0 * 1024 * 1024))
        value >= 1024L * 1024 -> "%.1f MiB".format(value / (1024.0 * 1024))
        value >= 1024 -> "%.1f KiB".format(value / 1024.0)
        else -> "$value B"
    }
}

private fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it) }
