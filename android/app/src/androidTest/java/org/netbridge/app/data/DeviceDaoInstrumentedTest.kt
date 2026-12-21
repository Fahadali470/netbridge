package org.netbridge.app.data

import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DeviceDaoInstrumentedTest {
    @Test
    fun upsertReadUpdateAndRemoveDevice() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val database = Room.inMemoryDatabaseBuilder(context, NetBridgeDatabase::class.java).build()
        try {
            val dao = database.devices()
            val original = PairedDeviceEntity(
                deviceId = "device-1",
                name = "Kali laptop",
                os = "Linux",
                address = "192.0.2.10",
                port = 45821,
            )
            dao.upsert(original)
            assertEquals(listOf(original), dao.observeAll().first())

            val updated = original.copy(name = "Kali workstation", blocked = true)
            dao.upsert(updated)
            assertEquals(listOf(updated), dao.observeAll().first())

            dao.remove(updated.deviceId)
            assertTrue(dao.observeAll().first().isEmpty())
        } finally {
            database.close()
        }
    }
}
