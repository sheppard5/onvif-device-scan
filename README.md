# ONVIF Device Scan

**English** · [Українська](README.uk.md)

A clean-room ONVIF application for discovering and managing IP surveillance
cameras on the local network. Written from scratch in Python — no code,
graphics or text from the original ONVIF Device Manager.

> **Download:** grab the ready-to-run Windows build on the
> [Releases page](https://github.com/sheppard5/onvif-device-scan/releases/latest).

## Features (v1)

- 🔍 **Camera discovery** on the LAN via WS-Discovery (multicast across all network interfaces)
- ➕ Manual add by IP (for other VLANs / subnets)
- 🔐 WS-Security UsernameToken (PasswordDigest) auth, with automatic correction for camera clock drift
- ℹ️ Device information: manufacturer, model, firmware, serial number, services
- 🎞 Media profiles: codec, resolution, frame rate
- 📋 One-click RTSP stream URL to the clipboard (with login/password)
- ▶ Live video via an external player (ffplay or VLC, auto-detected)
- 📷 Snapshot from the camera (HTTP basic/digest), shown in a window
- 🕹 PTZ: arrows and zoom (hold a button to move, release to stop)
- 🕒 Check and sync the device time with the PC
- 🔄 Reboot the device with confirmation
- 💾 Export the camera list to CSV (`;` separator, opens in Excel)
- 📜 Log of all requests for diagnostics
- 🌐 **Subnet web-scan** — finds cameras that don't answer ONVIF discovery: scans .1–.254 on ports 80/443/554/8000/8080, with hints from HTTP headers (Hikvision, Dahua, etc.); opens them in a browser or tries to connect them as ONVIF
- 🔌 **USB webcams on this PC** — brute-force search with a frame preview; if OpenCV is missing, the app offers to install it in one click

## Requirements

- Python 3.9+ (Windows / Linux; tkinter ships with the standard Python installer for Windows)
- Optional: `pip install pillow` — show snapshots in a window (without Pillow a snapshot is saved to a file and opened by the system viewer)
- Optional: ffplay (from the ffmpeg package) or VLC — for live video

## Running from source

```bat
python app.py
```

1. Click **"Scan network"** — cameras appear in the list on the left.
2. Enter the camera login/password at the top and select a device.
3. Tabs on the right: info, video/snapshots, PTZ, maintenance.

## Ready-made build (Windows)

Download `ONVIF Device Scan.exe` from the
[Releases page](https://github.com/sheppard5/onvif-device-scan/releases/latest) —
a single file, no install and no Python needed. Windows SmartScreen may warn
because the .exe is not code-signed → **More info → Run anyway**.

## Files

| file | purpose |
| --- | --- |
| `app.py` | GUI (tkinter), threads, logging |
| `onvif_client.py` | engine: WS-Discovery, SOAP, Device/Media/PTZ |
| `webscan.py` | subnet scan + USB cameras |
| `test_onvif_client.py` | offline tests (`python -m unittest test_onvif_client`) |

## Android

An Android app (Kotlin + Jetpack Compose, ExoPlayer/RTSP) lives in
[`onvif-android/`](onvif-android/) — discovery, add by IP, info, live RTSP
(video + audio), snapshot, PTZ and reboot. Build it in Android Studio.

## Common problems

- **"Access denied" with the correct password** — most often the camera clock is off (digest auth is time-sensitive). The app shows a warning in the log; sync the time on the "Maintenance" tab.
- **Camera not found by scanning** — it is on another VLAN, or multicast is blocked on the switch. Add it manually by IP.
- **Snapshot won't load while RTSP works** — some cameras serve the snapshot only to other user rights, or don't support a snapshot URI at all.

## Roadmap (v2)

PTZ presets, a network-settings tab, device user management, events (PullPoint),
built-in video playback.

## Saved cameras, grid view & ordering (desktop)

- **Per-camera credentials** are saved automatically on a successful Connect and
  reused next time. Passwords are encrypted with Windows DPAPI (tied to your
  Windows account) in `%APPDATA%\OnvifDeviceScan\config.json`.
- The **camera list persists** across restarts. Right-click a camera to remove it.
- **Order:** select a camera and use the **▲ / ▼** buttons above the list.
- **All cameras** button opens a live mosaic (periodic snapshots). **Double-click**
  a tile to enlarge it full-screen; **← / →** switch cameras, **Esc** closes.
  The grid needs Pillow (`pip install pillow`).
