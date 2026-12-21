package org.netbridge.app.protocol

import com.google.gson.Gson
import com.google.gson.JsonElement
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import java.io.ByteArrayOutputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder

const val PROTOCOL_VERSION = 1
const val MIN_SUPPORTED_VERSION = 1
const val MAX_CONTROL_FRAME = 1024 * 1024
const val MAX_DATA_FRAME = 8 * 1024 * 1024 + 1
const val KIND_CONTROL = 0
const val KIND_DATA = 1

val MESSAGE_TYPES = setOf(
    "hello", "hello_ack", "ping", "pong", "error", "pair_request", "pair_response",
    "file_offer", "file_accept", "file_reject", "file_chunk_ack", "file_complete",
    "file_cancel", "file_resume", "clipboard_push", "info_request", "info_response", "notify",
)

data class ProtocolMessage(
    val type: String,
    val body: JsonObject = JsonObject(),
    val id: String,
    val ts: Long,
    val seq: Long = 0,
    val version: Int = PROTOCOL_VERSION,
)

data class ProtocolFrame(val kind: Int, val payload: ByteArray)

class ProtocolException(message: String) : IllegalArgumentException(message)

object Protocol {
    private val gson = Gson()

    fun encodeMessage(message: ProtocolMessage): ByteArray {
        if (message.type !in MESSAGE_TYPES) throw ProtocolException("unknown message type: '${message.type}'")
        if (message.version !in MIN_SUPPORTED_VERSION..PROTOCOL_VERSION) {
            throw ProtocolException("unsupported protocol version: ${message.version}")
        }
        if (message.seq < 0) throw ProtocolException("seq must be >= 0")
        val envelope = JsonObject().apply {
            addProperty("v", message.version)
            addProperty("type", message.type)
            addProperty("id", message.id)
            addProperty("ts", message.ts)
            addProperty("seq", message.seq)
            add("body", message.body)
        }
        return frame(KIND_CONTROL, gson.toJson(envelope).toByteArray(Charsets.UTF_8), MAX_CONTROL_FRAME)
    }

    fun encodeData(data: ByteArray): ByteArray = frame(KIND_DATA, data, MAX_DATA_FRAME)

    fun decodeControl(payload: ByteArray): ProtocolMessage {
        val obj = try {
            JsonParser.parseString(payload.toString(Charsets.UTF_8))
        } catch (e: Exception) {
            throw ProtocolException("invalid JSON: ${e.message}")
        }
        if (!obj.isJsonObject) throw ProtocolException("message must be a JSON object")
        val root = obj.asJsonObject
        val version = integer(root, "v")
        val type = string(root, "type")
        val id = string(root, "id")
        val ts = longInteger(root, "ts")
        val seq = longInteger(root, "seq")
        val body = root.get("body")
        if (body == null || !body.isJsonObject) throw ProtocolException("missing or invalid field: body")
        if (version !in MIN_SUPPORTED_VERSION..PROTOCOL_VERSION) {
            throw ProtocolException("unsupported protocol version: $version")
        }
        if (type !in MESSAGE_TYPES) throw ProtocolException("unknown message type: '$type'")
        if (seq < 0) throw ProtocolException("seq must be >= 0")
        return ProtocolMessage(type, body.asJsonObject, id, ts, seq, version)
    }

    private fun integer(root: JsonObject, key: String): Int {
        val value = longInteger(root, key)
        if (value !in Int.MIN_VALUE..Int.MAX_VALUE) throw ProtocolException("missing or invalid field: $key")
        return value.toInt()
    }

    private fun longInteger(root: JsonObject, key: String): Long {
        val value = root.get(key)
        if (value == null || !value.isJsonPrimitive || !value.asJsonPrimitive.isNumber) {
            throw ProtocolException("missing or invalid field: $key")
        }
        return try {
            val number = value.asString.toLong()
            if (value.asString != number.toString()) throw NumberFormatException("not an integer")
            number
        } catch (_: NumberFormatException) {
            throw ProtocolException("missing or invalid field: $key")
        }
    }

    private fun string(root: JsonObject, key: String): String {
        val value: JsonElement? = root.get(key)
        if (value == null || !value.isJsonPrimitive || !value.asJsonPrimitive.isString) {
            throw ProtocolException("missing or invalid field: $key")
        }
        return value.asString
    }

    private fun frame(kind: Int, body: ByteArray, limit: Int): ByteArray {
        val length = body.size + 1
        if (length > limit) throw ProtocolException("frame exceeds size limit")
        return ByteBuffer.allocate(5 + body.size).order(ByteOrder.BIG_ENDIAN)
            .putInt(length).put(kind.toByte()).put(body).array()
    }
}

/** Incremental frame decoder; incomplete frames are retained until more bytes arrive. */
class FrameReader {
    private val pending = ByteArrayOutputStream()

    @Synchronized
    fun feed(bytes: ByteArray): List<ProtocolFrame> {
        pending.write(bytes)
        val buffer = pending.toByteArray()
        var offset = 0
        val frames = mutableListOf<ProtocolFrame>()
        while (buffer.size - offset >= 5) {
            val header = ByteBuffer.wrap(buffer, offset, 5).order(ByteOrder.BIG_ENDIAN)
            val length = header.int
            if (length < 1) throw ProtocolException("empty frame")
            val kind = header.get().toInt() and 0xff
            val limit = when (kind) {
                KIND_CONTROL -> MAX_CONTROL_FRAME
                KIND_DATA -> MAX_DATA_FRAME
                else -> throw ProtocolException("unknown frame kind: $kind")
            }
            if (length > limit) throw ProtocolException("frame exceeds size limit")
            if (buffer.size - offset < 4 + length) break
            frames += ProtocolFrame(kind, buffer.copyOfRange(offset + 5, offset + 4 + length))
            offset += 4 + length
        }
        pending.reset()
        if (offset < buffer.size) pending.write(buffer, offset, buffer.size - offset)
        return frames
    }
}
