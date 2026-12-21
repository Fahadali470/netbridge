package org.netbridge.app.protocol

import com.google.gson.Gson
import com.google.gson.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class ProtocolVectorTest {
    private val gson = Gson()
    private val vectors: JsonObject by lazy {
        val text = javaClass.classLoader!!.getResource("protocol_v1.json")!!.readText()
        gson.fromJson(text, JsonObject::class.java)
    }

    @Test
    fun sharedValidFramesDecodeAndControlFramesReencodeExactly() {
        for (vector in vectors.getAsJsonArray("valid")) {
            val item = vector.asJsonObject
            val expected = item.getAsJsonObject("expect")
            val wire = item.get("frame_hex").asString.hexBytes()
            val frames = FrameReader().feed(wire)
            assertEquals(item.get("name").asString, 1, frames.size)
            assertEquals(expected.get("kind").asInt, frames.single().kind)
            if (frames.single().kind == KIND_DATA) {
                assertEquals(expected.get("payload_hex").asString, frames.single().payload.toHex())
            } else {
                val decoded = Protocol.decodeControl(frames.single().payload)
                assertEquals(expected.get("type").asString, decoded.type)
                assertEquals(expected.get("id").asString, decoded.id)
                assertEquals(expected.get("ts").asLong, decoded.ts)
                assertEquals(expected.get("seq").asLong, decoded.seq)
                assertEquals(expected.getAsJsonObject("body"), decoded.body)
                assertEquals(item.get("frame_hex").asString, Protocol.encodeMessage(decoded).toHex())
            }
        }
    }

    @Test
    fun sharedInvalidFramesAreRejected() {
        for (vector in vectors.getAsJsonArray("invalid")) {
            val item = vector.asJsonObject
            assertThrows(item.get("name").asString, ProtocolException::class.java) {
                val frames = FrameReader().feed(item.get("frame_hex").asString.hexBytes())
                if (frames.isEmpty()) throw ProtocolException("invalid frame")
                val frame = frames.single()
                if (frame.kind == KIND_CONTROL) Protocol.decodeControl(frame.payload)
            }
        }
    }

    @Test
    fun framesCanArriveInPiecesAndTogether() {
        val vector = vectors.getAsJsonArray("valid")[0].asJsonObject
        val wire = vector.get("frame_hex").asString.hexBytes()
        val reader = FrameReader()
        assertEquals(emptyList<ProtocolFrame>(), reader.feed(wire.copyOfRange(0, 3)))
        val rest = reader.feed(wire.copyOfRange(3, wire.size))
        assertEquals(1, rest.size)
        val combined = wire + wire
        assertEquals(2, FrameReader().feed(combined).size)
    }

    @Test
    fun unknownOutboundTypesAreRejected() {
        assertThrows(ProtocolException::class.java) {
            Protocol.encodeMessage(ProtocolMessage("evil", id = "x", ts = 1))
        }
    }

    private fun String.hexBytes(): ByteArray {
        require(length % 2 == 0)
        return chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    }

    private fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it.toInt() and 0xff) }
}
