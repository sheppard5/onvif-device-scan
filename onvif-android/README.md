# ONVIF Device Scan — Android

Android version of the ONVIF camera finder: scan the local network for ONVIF
cameras, authenticate, view live RTSP video, take snapshots and control PTZ —
in the same dark theme as the desktop app. Written from scratch in Kotlin +
Jetpack Compose, Media3 (ExoPlayer) for RTSP playback.

## Features (v1)

- 🔍 **Scan network** — WS-Discovery (UDP multicast) with a multicast lock
- ➕ **Add by IP** — for cameras outside the multicast segment
- 🔑 **Credentials** right in the window + a **Known passwords** list of vendor defaults
- ℹ️ **Device info** — manufacturer, model, firmware, serial, ONVIF services
- ▶ **Live video** — RTSP via Media3 ExoPlayer (forced TCP for reliability)
- 📷 **Snapshot** — HTTP basic/digest JPEG
- 🕹 **PTZ** — arrows + zoom (hold to move, release to stop)
- 🔄 **Reboot device**
- WS-Security UsernameToken (PasswordDigest) with a clock-offset correction,
  the same trick the desktop app uses so digest auth survives a skewed camera clock

Network settings editing and ONVIF firmware update stay in the desktop version
for now (v2 candidates here).

## How to build (Android Studio)

1. Open **Android Studio** (Koala / 2024.1 or newer) → *Open* → select this folder.
2. Let Gradle sync. It pulls the Android Gradle Plugin 8.5, Kotlin 2.0, Compose
   BOM and Media3 1.4 — internet required on first sync.
3. Plug in an Android phone (USB debugging on) **on the same Wi-Fi as the cameras**,
   or use an emulator bridged to that network.
4. Press **Run ▶**. The APK installs and launches.

> There is no `gradlew` wrapper jar in the archive (it's a binary). Android
> Studio regenerates it automatically on first open. From a terminal you can also
> run `gradle wrapper` once if you have Gradle installed.

### Build an installable APK

In Android Studio: **Build → Build Bundle(s)/APK(s) → Build APK(s)**. The debug
APK lands in `app/build/outputs/apk/debug/`. For a shareable build, create a
signing key (Build → Generate Signed App Bundle / APK).

## Requirements & notes

- **minSdk 24** (Android 7.0), target 34.
- The phone must be on the **same L2 Wi-Fi network** as the cameras — multicast
  discovery does not cross routers/VLANs. Use *Add by IP* otherwise.
- Many phones drop multicast in battery-saver / doze; keep the screen on while scanning.
- `usesCleartextTraffic` is enabled because cameras serve plain HTTP/RTSP on the LAN.
- Default camera credentials are for **your own / client equipment only**; change
  the factory password after setup.

## Project layout

```
app/src/main/java/com/onvifscan/app/
  MainActivity.kt         Compose entry point
  MainViewModel.kt        state + coroutines (IO threads)
  onvif/
    Discovery.kt          WS-Discovery multicast
    OnvifClient.kt        SOAP + WS-Security digest (Device/Media/PTZ)
    DigestHttp.kt         HTTP basic/digest for JPEG snapshots
    Soap.kt               tiny prefix-agnostic XML reader
    Models.kt             OnvifDevice, MediaProfile
  ui/
    AppScreen.kt          whole UI (list, tabs, credentials, dialogs)
    RtspPlayer.kt         Media3 ExoPlayer RTSP view
    Theme.kt              dark Material3 palette
```
