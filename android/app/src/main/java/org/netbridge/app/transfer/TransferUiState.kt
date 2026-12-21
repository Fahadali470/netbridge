package org.netbridge.app.transfer

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow

data class IncomingOffer(val transferId: String, val peerName: String, val name: String, val size: Long)

/** In-process handoff between the network service and foreground Compose UI. */
object TransferUiState {
    private val _incoming = MutableStateFlow<IncomingOffer?>(null)
    val incoming = _incoming.asStateFlow()
    private val _status = MutableStateFlow("Transfers are ready when a paired device connects.")
    val status = _status.asStateFlow()
    private val decisions = mutableMapOf<String, CompletableDeferred<Boolean>>()

    suspend fun requestApproval(offer: IncomingOffer): Boolean {
        val result = CompletableDeferred<Boolean>()
        synchronized(this) {
            decisions[offer.transferId] = result
            _incoming.value = offer
            _status.value = "Incoming file: ${offer.name}"
        }
        return try {
            result.await()
        } finally {
            synchronized(this) {
                decisions.remove(offer.transferId)
                if (_incoming.value?.transferId == offer.transferId) _incoming.value = null
            }
        }
    }

    @Synchronized
    fun respond(transferId: String, accept: Boolean) {
        decisions[transferId]?.complete(accept)
    }

    fun progress(message: String) { _status.value = message }
}
