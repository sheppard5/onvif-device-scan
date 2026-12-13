# -*- coding: utf-8 -*-
"""
Persistent configuration for ONVIF Device Scan: the saved camera list, each
camera's login/password, and the display order.

Passwords are encrypted with Windows DPAPI (CryptProtectData) — tied to the
current Windows user account, no extra dependencies. On non-Windows, or if DPAPI
is unavailable, a base64 fallback is used (obfuscation only, not encryption).
The config file lives in %APPDATA%\\OnvifDeviceScan\\config.json on Windows.
"""

import base64
import json
import os
import sys


def config_path():
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        folder = os.path.join(base, "OnvifDeviceScan")
    else:
        folder = os.path.join(os.path.expanduser("~"), ".onvif_device_scan")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        folder = os.path.expanduser("~")
    return os.path.join(folder, "config.json")


# --------------------------------------------------------------- DPAPI --------
def _dpapi(encrypt, data):
    """Encrypt/decrypt bytes with Windows DPAPI. Raises on failure."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD),
                    ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(bytes(data), len(data))
    blob_in = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = BLOB()
    fn = (ctypes.windll.crypt32.CryptProtectData if encrypt
          else ctypes.windll.crypt32.CryptUnprotectData)
    if not fn(ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)):
        raise OSError("DPAPI call failed")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(blob_out.pbData)


def encrypt_pw(pw):
    raw = (pw or "").encode("utf-8")
    if sys.platform == "win32":
        try:
            return "dpapi:" + base64.b64encode(_dpapi(True, raw)).decode("ascii")
        except Exception:
            pass
    return "b64:" + base64.b64encode(raw).decode("ascii")


def decrypt_pw(stored):
    if not stored:
        return ""
    try:
        if stored.startswith("dpapi:"):
            return _dpapi(False, base64.b64decode(stored[6:])).decode("utf-8")
        if stored.startswith("b64:"):
            return base64.b64decode(stored[4:]).decode("utf-8")
    except Exception:
        return ""
    return ""


# --------------------------------------------------------------- load/save ----
def load():
    try:
        with open(config_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("cameras"), list):
            return data
    except Exception:
        pass
    return {"cameras": []}


def save(data):
    try:
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception:
        return False


# --------------------------------------------------- Windows autostart --------
_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_APP_NAME = "ONVIF Device Scan"


def set_autostart(enabled, command):
    """Add/remove the app from the current user's Windows startup (HKCU Run)."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE)
        try:
            if enabled:
                winreg.SetValueEx(key, _APP_NAME, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, _APP_NAME)
                except FileNotFoundError:
                    pass
        finally:
            winreg.CloseKey(key)
        return True
    except OSError:
        return False


def get_autostart():
    """True if the app is registered to start with Windows for this user."""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_READ)
        try:
            winreg.QueryValueEx(key, _APP_NAME)
            return True
        except FileNotFoundError:
            return False
        finally:
            winreg.CloseKey(key)
    except OSError:
        return False


# ----------------------------------------------- Windows theme detection ------
def windows_theme():
    """Return (mode, accent_hex) following the current Windows personalization.

    mode is "light" or "dark" (per Settings ▸ Personalization ▸ Colors ▸
    "Choose your mode"); accent_hex is the system accent colour as "#rrggbb",
    or None if it can't be read. Safe fallbacks off Windows or on any error."""
    mode = "light"
    accent = None
    if sys.platform == "win32":
        import winreg
        try:
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
            try:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                mode = "light" if val else "dark"
            finally:
                winreg.CloseKey(key)
        except OSError:
            pass
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                 r"Software\Microsoft\Windows\DWM")
            try:
                val, _ = winreg.QueryValueEx(key, "AccentColor")   # 0xAABBGGRR
                r, g, b = val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF
                accent = "#%02x%02x%02x" % (r, g, b)
            finally:
                winreg.CloseKey(key)
        except OSError:
            pass
    return mode, accent
