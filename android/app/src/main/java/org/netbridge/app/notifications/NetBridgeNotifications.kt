package org.netbridge.app.notifications

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import org.netbridge.app.R

/**
 * Android notification channels & POST_NOTIFICATIONS runtime permission helper (API 33+).
 * Channels mirror the desktop per-event categories: devices, transfers, clipboard, security.
 */
object NetBridgeNotifications {
    const val CHANNEL_DEVICES = "netbridge_devices"
    const val CHANNEL_TRANSFERS = "netbridge_transfers"
    const val CHANNEL_CLIPBOARD = "netbridge_clipboard"
    const val CHANNEL_SECURITY = "netbridge_security"

    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        val channels = listOf(
            NotificationChannel(CHANNEL_DEVICES, "Device Events", NotificationManager.IMPORTANCE_DEFAULT),
            NotificationChannel(CHANNEL_TRANSFERS, "File Transfers", NotificationManager.IMPORTANCE_DEFAULT),
            NotificationChannel(CHANNEL_CLIPBOARD, "Clipboard Sync", NotificationManager.IMPORTANCE_LOW),
            NotificationChannel(CHANNEL_SECURITY, "Security & Pairing Alerts", NotificationManager.IMPORTANCE_HIGH),
        )
        nm.createNotificationChannels(channels)
    }

    fun hasNotificationPermission(context: Context): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.POST_NOTIFICATIONS,
        ) == PackageManager.PERMISSION_GRANTED
    }

    fun show(
        context: Context,
        channelId: String,
        notificationId: Int,
        title: String,
        body: String,
    ): Boolean {
        ensureChannels(context)
        if (!hasNotificationPermission(context)) return false
        val notif = NotificationCompat.Builder(context, channelId)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setAutoCancel(true)
            .build()
        NotificationManagerCompat.from(context).notify(notificationId, notif)
        return true
    }
}
