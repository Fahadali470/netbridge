package org.netbridge.app.data

import android.content.Context
import androidx.room.Dao
import androidx.room.Database
import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.Upsert
import androidx.room.Query
import androidx.room.migration.Migration
import androidx.sqlite.db.SupportSQLiteDatabase
import kotlinx.coroutines.flow.Flow

@Entity(tableName = "devices")
data class PairedDeviceEntity(
    @PrimaryKey val deviceId: String,
    val name: String,
    val os: String,
    val address: String? = null,
    val port: Int? = null,
    val blocked: Boolean = false,
    val lastSeenEpochMs: Long = 0,
    val certificatePem: String = "",
    val filesAllowed: Boolean = true,
)

@Dao
interface DeviceDao {
    @Query("SELECT * FROM devices ORDER BY name COLLATE NOCASE")
    fun observeAll(): Flow<List<PairedDeviceEntity>>

    @Upsert
    suspend fun upsert(device: PairedDeviceEntity)

    @Query("DELETE FROM devices WHERE deviceId = :deviceId")
    suspend fun remove(deviceId: String)
}

@Database(entities = [PairedDeviceEntity::class], version = 2, exportSchema = false)
abstract class NetBridgeDatabase : RoomDatabase() {
    abstract fun devices(): DeviceDao

    companion object {
        @Volatile private var instance: NetBridgeDatabase? = null

        fun get(context: Context): NetBridgeDatabase = instance ?: synchronized(this) {
            instance ?: Room.databaseBuilder(
                context.applicationContext,
                NetBridgeDatabase::class.java,
                "netbridge.db",
            ).addMigrations(MIGRATION_1_2).build().also { instance = it }
        }

        private val MIGRATION_1_2 = object : Migration(1, 2) {
            override fun migrate(db: SupportSQLiteDatabase) {
                db.execSQL("ALTER TABLE devices ADD COLUMN certificatePem TEXT NOT NULL DEFAULT ''")
                db.execSQL("ALTER TABLE devices ADD COLUMN filesAllowed INTEGER NOT NULL DEFAULT 1")
            }
        }
    }
}
