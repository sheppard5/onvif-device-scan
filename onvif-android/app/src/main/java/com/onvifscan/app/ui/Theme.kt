package com.onvifscan.app.ui

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

val Bg = Color(0xFF14171B)
val Panel = Color(0xFF1D2127)
val Panel2 = Color(0xFF262B32)
val BorderC = Color(0xFF313843)
val Accent = Color(0xFF2F7DF6)
val TextC = Color(0xFFE8EAED)
val Muted = Color(0xFF98A0AB)
val OkC = Color(0xFF34C76F)

private val DarkScheme = darkColorScheme(
    primary = Accent,
    onPrimary = Color.White,
    background = Bg,
    onBackground = TextC,
    surface = Panel,
    onSurface = TextC,
    surfaceVariant = Panel2,
    onSurfaceVariant = Muted,
    outline = BorderC,
)

@Composable
fun OnvifTheme(content: @Composable () -> Unit) {
    MaterialTheme(colorScheme = DarkScheme, content = content)
}
