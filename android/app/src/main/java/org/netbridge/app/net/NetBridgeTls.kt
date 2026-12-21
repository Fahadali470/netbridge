package org.netbridge.app.net

import org.netbridge.app.security.AndroidIdentityKeyStore
import java.security.KeyStore
import java.security.KeyStoreException
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLServerSocket
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/** TLS contexts using the non-exportable Android Keystore identity and certificate pinning. */
object NetBridgeTls {
    fun pinned(peerCertificates: Collection<ByteArray>): SSLContext = context(PinnedTrustManager(peerCertificates))

    fun secureServer(peerCertificates: Collection<ByteArray>): SSLServerSocket =
        (pinned(peerCertificates).serverSocketFactory.createServerSocket() as SSLServerSocket).apply {
            enabledProtocols = arrayOf("TLSv1.3")
            needClientAuth = true
        }

    fun pairing(): SSLContext = context(object : X509TrustManager {
        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = Unit
        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
            if (chain.isNullOrEmpty()) throw CertificateException("pairing peer supplied no certificate")
        }
    })

    private fun context(trust: X509TrustManager): SSLContext {
        AndroidIdentityKeyStore.getOrCreate()
        val identityStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        if (identityStore.getCertificate(AndroidIdentityKeyStore.KEY_ALIAS) == null) {
            throw KeyStoreException("NetBridge identity certificate is missing")
        }
        val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).run {
            init(identityStore, null)
            keyManagers
        }
        return SSLContext.getInstance("TLSv1.3").apply {
            init(keyManagers, arrayOf<TrustManager>(trust), null)
        }
    }

    private class PinnedTrustManager(certificates: Collection<ByteArray>) : X509TrustManager {
        private val fingerprints = certificates.mapTo(mutableSetOf()) { fingerprint(it) }

        override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()

        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) = check(chain)

        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) = check(chain)

        private fun check(chain: Array<out X509Certificate>?) {
            val leaf = chain?.firstOrNull() ?: throw CertificateException("peer supplied no certificate")
            if (fingerprint(leaf.encoded) !in fingerprints) {
                throw CertificateException("peer certificate is not paired with this device")
            }
        }
    }

    fun fingerprint(der: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(der)
        .joinToString("") { "%02x".format(it) }
}
