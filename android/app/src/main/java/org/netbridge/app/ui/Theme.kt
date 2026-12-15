package org.netbridge.app.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

// Design tokens from the specification. Light theme and system-theme switching arrive in roadmap Phase 19.
private val NetBridgeDark = darkColorScheme(
    primary = Color(0xFF38BDF8),
    secondary = Color(0xFFBAE6FD),
    background = Color(0xFF0B1120),
    surface = Color(0xFF111827),
    onBackground = Color(0xFFF8FAFC),
    onSurface = Color(0xFFF8FAFC),
    onSurfaceVariant = Color(0xFF94A3B8),
)

@Composable
fun NetBridgeTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = NetBridgeDark, content = content)
}
