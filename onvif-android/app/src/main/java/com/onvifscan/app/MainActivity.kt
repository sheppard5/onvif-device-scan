package com.onvifscan.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.onvifscan.app.ui.AppScreen
import com.onvifscan.app.ui.OnvifTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            OnvifTheme {
                AppScreen()
            }
        }
    }
}
