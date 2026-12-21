package org.netbridge.app.security

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.MessageDigest
import java.security.cert.X509Certificate
import java.util.Base64

/** Persistent, non-exportable P-256 device key backed by Android Keystore. */
object AndroidIdentityKeyStore {
    // v2 adds DIGEST_NONE authorization required by Conscrypt for TLS ECDSA signing.
    // This rotates identities created by earlier app builds; existing peers must pair again.
    const val KEY_ALIAS = "netbridge.device.identity.v2"
    private const val ANDROID_KEY_STORE = "AndroidKeyStore"

    @Synchronized
    fun getOrCreate(): KeyPair {
        val store = KeyStore.getInstance(ANDROID_KEY_STORE).apply { load(null) }
        val existing = store.getEntry(KEY_ALIAS, null) as? KeyStore.PrivateKeyEntry
        if (existing != null) return KeyPair(existing.certificate.publicKey, existing.privateKey)

        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEY_STORE)
        generator.initialize(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY,
            )
                .setAlgorithmParameterSpec(java.security.spec.ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256, KeyProperties.DIGEST_NONE)
                .setUserAuthenticationRequired(false)
                .build(),
        )
        return generator.generateKeyPair()
    }

    fun certificate(): X509Certificate {
        getOrCreate()
        val store = KeyStore.getInstance(ANDROID_KEY_STORE).apply { load(null) }
        return store.getCertificate(KEY_ALIAS) as X509Certificate
    }

    fun certificateDer(): ByteArray = certificate().encoded

    fun certificatePem(): String {
        val encoded = Base64.getMimeEncoder(64, "\n".toByteArray()).encodeToString(certificateDer())
        return "-----BEGIN CERTIFICATE-----\n$encoded\n-----END CERTIFICATE-----\n"
    }

    fun deviceId(): String = MessageDigest.getInstance("SHA-256")
        .digest(certificateDer())
        .joinToString("") { "%02x".format(it) }

    /** Signs data without exporting the private key from Android Keystore. */
    fun sign(data: ByteArray): ByteArray {
        val keyPair = getOrCreate()
        return Signature.getInstance("SHA256withECDSA").run {
            initSign(keyPair.private)
            update(data)
            sign()
        }
    }

    fun verify(publicKey: java.security.PublicKey, data: ByteArray, signature: ByteArray): Boolean =
        Signature.getInstance("SHA256withECDSA").run {
            initVerify(publicKey)
            update(data)
            verify(signature)
        }
}
