package org.netbridge.app.net

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.netbridge.app.security.AndroidIdentityKeyStore
import java.net.InetAddress
import java.util.concurrent.Executors
import javax.net.ssl.SSLSocket

@RunWith(AndroidJUnit4::class)
class NetBridgeTlsInstrumentedTest {
    @Test
    fun keystoreIdentityCompletesPinnedMutualTls13Handshake() {
        val certificate = AndroidIdentityKeyStore.certificateDer()
        assertEquals(AndroidIdentityKeyStore.deviceId(), NetBridgeTls.fingerprint(certificate))

        val server = NetBridgeTls.secureServer(listOf(certificate))
        val executor = Executors.newSingleThreadExecutor()
        try {
            server.bind(java.net.InetSocketAddress(InetAddress.getLoopbackAddress(), 0))
            val serverExchange = executor.submit<String> {
                (server.accept() as SSLSocket).use { socket ->
                    socket.startHandshake()
                    val request = socket.inputStream.read()
                    socket.outputStream.write(request + 1)
                    "TLSv1.3:${socket.session.protocol}"
                }
            }
            val client = NetBridgeTls.pinned(listOf(certificate)).socketFactory
                .createSocket(InetAddress.getLoopbackAddress(), server.localPort) as javax.net.ssl.SSLSocket
            client.use {
                it.enabledProtocols = arrayOf("TLSv1.3")
                it.startHandshake()
                it.outputStream.write(41)
                assertEquals(42, it.inputStream.read())
            }
            assertEquals("TLSv1.3:TLSv1.3", serverExchange.get())
        } finally {
            server.close()
            executor.shutdownNow()
        }
    }
}
