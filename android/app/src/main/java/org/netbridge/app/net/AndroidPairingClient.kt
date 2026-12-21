package org.netbridge.app.net

import com.google.gson.JsonObject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.netbridge.app.BuildConfig
import org.netbridge.app.security.AndroidIdentityKeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateFactory
import java.util.Locale
import javax.net.ssl.SSLSocket

data class PairingPeer(
    val deviceId: String,
    val name: String,
    val os: String,
    val deviceType: String,
    val appVersion: String,
    val certificatePem: String,
)

/** Android initiator for the desktop v1 commit/reveal pairing listener. */
object AndroidPairingClient {
    suspend fun pairWith(
        host: String,
        port: Int,
        confirmCode: suspend (PairingPeer, String) -> Boolean,
    ): PairingPeer {
        val socket = withContext(Dispatchers.IO) {
            val tls = NetBridgeTls.pairing().socketFactory.createSocket(host, port) as SSLSocket
            tls.enabledProtocols = arrayOf("TLSv1.3")
            tls.soTimeout = 120_000
            tls.startHandshake()
            tls
        }
        NetBridgeSession(socket).use { session ->
            val localId = AndroidIdentityKeyStore.deviceId()
            val localNonce = nonce()
            val commit = sha256("nb-pair-commit|$localNonce|$localId")
            val localInfo = JsonObject().apply {
                addProperty("stage", "init")
                addProperty("commit", commit)
                addProperty("cert_pem", AndroidIdentityKeyStore.certificatePem())
                addProperty("name", android.os.Build.MODEL.take(64))
                addProperty("os", "android")
                addProperty("device_type", "mobile")
                addProperty("app_version", BuildConfig.VERSION_NAME)
            }
            withContext(Dispatchers.IO) { session.send("pair_request", localInfo) }
            val peerInfo = withContext(Dispatchers.IO) {
                val reply = (session.receive(10_000) as? SessionItem.Control)?.message
                    ?: error("unexpected binary data during pairing")
                check(reply.type == "pair_response" && reply.body.get("stage")?.asString == "offer") {
                    "peer did not offer pairing"
                }
                val peer = parsePeer(reply.body, session.peerCertificateDer)
                val peerNonce = reply.body.get("nonce")?.asString ?: error("pairing nonce missing")
                check(peerNonce.matches(Regex("[0-9a-f]{32}"))) { "pairing nonce invalid" }
                session.send("pair_request", JsonObject().apply {
                    addProperty("stage", "reveal")
                    addProperty("nonce", localNonce)
                })
                peer to peerNonce
            }
            val peer = peerInfo.first
            val peerNonce = peerInfo.second
            val code = sas(localId, localNonce, peer.deviceId, peerNonce)
            if (!confirmCode(peer, code)) {
                withContext(Dispatchers.IO) {
                    session.send("pair_request", JsonObject().apply { addProperty("stage", "reject") })
                }
                error("pairing was declined")
            }
            withContext(Dispatchers.IO) {
                session.send("pair_request", JsonObject().apply { addProperty("stage", "confirm") })
                val reply = (session.receive(120_000) as? SessionItem.Control)?.message
                    ?: error("unexpected binary data during pairing confirmation")
                check(reply.type == "pair_response" && reply.body.get("stage")?.asString == "confirm") {
                    "peer did not confirm pairing"
                }
            }
            return peer
        }
    }

    private fun parsePeer(body: JsonObject, tlsCertificate: ByteArray): PairingPeer {
        val pem = body.get("cert_pem")?.asString ?: error("peer certificate missing")
        require(pem.toByteArray().size <= 4096) { "peer certificate is too large" }
        val certificate = CertificateFactory.getInstance("X.509")
            .generateCertificate(pem.byteInputStream()) as java.security.cert.X509Certificate
        val id = NetBridgeTls.fingerprint(certificate.encoded)
        require(MessageDigest.isEqual(certificate.encoded, tlsCertificate)) { "pairing certificate does not match TLS peer" }
        val name = body.get("name")?.asString ?: error("peer name missing")
        val os = body.get("os")?.asString ?: error("peer OS missing")
        val type = body.get("device_type")?.asString ?: error("peer device type missing")
        val version = body.get("app_version")?.asString ?: error("peer app version missing")
        require(listOf(name, os, type, version).all { it.isNotBlank() && it.length <= 64 }) {
            "peer identity details are invalid"
        }
        return PairingPeer(id, name, os, type, version, pem)
    }

    private fun nonce(): String = ByteArray(16).also { SecureRandom().nextBytes(it) }
        .joinToString("") { "%02x".format(it) }

    private fun sha256(value: String): String = MessageDigest.getInstance("SHA-256")
        .digest(value.toByteArray(Charsets.UTF_8)).joinToString("") { "%02x".format(it) }

    private fun sas(localId: String, localNonce: String, peerId: String, peerNonce: String): String {
        val pairs = listOf(localId to localNonce, peerId to peerNonce).sortedBy { it.first }
        val digest = MessageDigest.getInstance("SHA-256")
            .digest("netbridge-sas-v1|${pairs.joinToString("|") { "${it.first}:${it.second}" }}".toByteArray())
        val value = ((digest[0].toLong() and 255) shl 24) or
            ((digest[1].toLong() and 255) shl 16) or
            ((digest[2].toLong() and 255) shl 8) or
            (digest[3].toLong() and 255)
        return String.format(Locale.ROOT, "%06d", value % 1_000_000)
    }
}
