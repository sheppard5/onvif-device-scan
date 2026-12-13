# -*- coding: utf-8 -*-
"""
webscan.py — додаткові способи пошуку камер для ONVIF Device Manager 2.

1. Сканування підмережі (TCP) — знаходить пристрої з веб-інтерфейсом/RTSP,
   які НЕ відповідають на ONVIF WS-Discovery (вимкнений ONVIF, старі моделі).
   Призначено для власної/клієнтської мережі, яку ви обслуговуєте.
2. USB веб-камери цього ПК — через OpenCV (опційна залежність).

Стандартна бібліотека; OpenCV потрібен лише для USB-частини.
"""

import concurrent.futures
import http.client
import importlib
import re
import socket
import ssl
import subprocess
import sys

import onvif_client as oc

# Порти, типові для IP-камер/реєстраторів
CAMERA_PORTS = (80, 443, 554, 8000, 8080)

# Підказки за заголовком Server / realm / title
_CAMERA_SIGNS = (
    "hikvision", "dahua", "ipcam", "ip camera", "netcam", "webcam", "dvr",
    "nvr", "goahead", "boa", "uc-httpd", "hipcam", "camera", "axis",
    "reolink", "uniview", "tp-link ipc", "vivotek", "milesight",
)


# ---------------------------------------------------------------------------
# Сканування підмережі
# ---------------------------------------------------------------------------
def local_prefixes():
    """List of local /24 prefixes, e.g. ['192.168.88.']."""
    prefixes = []
    for ip in oc._local_ipv4_addresses():
        parts = ip.split(".")
        if len(parts) == 4:
            p = ".".join(parts[:3]) + "."
            if p not in prefixes:
                prefixes.append(p)
    return prefixes


def valid_prefix(prefix):
    return bool(re.fullmatch(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.", prefix or ""))


def _valid_ip(s):
    return (bool(re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s)) and
            all(0 <= int(p) <= 255 for p in s.split(".")))


def _ip_to_int(s):
    a, b, c, d = (int(x) for x in s.split("."))
    return (a << 24) | (b << 16) | (c << 8) | d


def _int_to_ip(n):
    return "%d.%d.%d.%d" % ((n >> 24) & 255, (n >> 16) & 255, (n >> 8) & 255, n & 255)


MAX_TARGETS = 4096


def parse_targets(text):
    """
    Turn a user string into a list of IPs. Accepts:
      - a whole /24 prefix:        192.168.1.
      - a single IP:               192.168.1.50
      - a last-octet range:        192.168.1.10-60
      - a full start-end range:    192.168.1.10-192.168.2.20
    Raises ValueError on bad input or a range larger than MAX_TARGETS.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty range")
    if valid_prefix(text):
        return [text + str(i) for i in range(1, 255)]
    if _valid_ip(text):
        return [text]
    if "-" in text:
        a, b = (s.strip() for s in text.split("-", 1))
        if not _valid_ip(a):
            raise ValueError("Invalid start address: %s" % a)
        if re.fullmatch(r"\d{1,3}", b):                      # 192.168.1.10-60
            pa = a.split(".")
            start, end = int(pa[3]), int(b)
            if not (0 <= end <= 255) or end < start:
                raise ValueError("Invalid last-octet range")
            return ["%s.%s.%s.%d" % (pa[0], pa[1], pa[2], i)
                    for i in range(start, end + 1)]
        if _valid_ip(b):                                     # 192.168.1.10-192.168.2.20
            ai, bi = _ip_to_int(a), _ip_to_int(b)
            if bi < ai:
                raise ValueError("End address is before the start")
            if bi - ai + 1 > MAX_TARGETS:
                raise ValueError("Range too large (max %d addresses)" % MAX_TARGETS)
            return [_int_to_ip(x) for x in range(ai, bi + 1)]
    raise ValueError("Use a prefix (192.168.1.), an IP, or a range "
                     "(192.168.1.10-60 or 192.168.1.10-192.168.1.60)")


def scan_targets(ips, ports=CAMERA_PORTS, timeout=0.4, workers=128,
                 on_found=None, on_progress=None):
    """Scan an explicit list of IPs for open camera ports (see scan_prefix)."""
    total = len(ips)
    done = [0]
    results = []

    def check(ip):
        open_ports = [p for p in ports if _port_open(ip, p, timeout)]
        done[0] += 1
        if on_progress and done[0] % 16 == 0:
            on_progress(done[0], total)
        if not open_ports:
            return None
        info = identify(ip, open_ports)
        if on_found:
            on_found(info)
        return info

    if total == 0:
        return results
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(workers, total)) as ex:
        for res in ex.map(check, ips):
            if res:
                results.append(res)
    if on_progress:
        on_progress(total, total)
    return results


def _port_open(ip, port, timeout):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except OSError:
        return False
    finally:
        s.close()


def identify(ip, open_ports, timeout=2.0):
    """Probe a web port and collect hints: Server, realm, <title>."""
    info = {"ip": ip, "ports": sorted(open_ports), "server": "", "title": "",
            "realm": "", "hint": ""}
    port = next((p for p in (80, 8080, 8000, 443) if p in open_ports),
                next((p for p in open_ports if p != 554), None))
    if port:
        try:
            if port == 443:
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                conn = http.client.HTTPSConnection(ip, port, timeout=timeout, context=ctx)
            else:
                conn = http.client.HTTPConnection(ip, port, timeout=timeout)
            conn.request("GET", "/", headers={"User-Agent": "ONVIF-DM2"})
            resp = conn.getresponse()
            info["server"] = resp.getheader("Server", "") or ""
            auth = resp.getheader("WWW-Authenticate", "") or ""
            m = re.search(r'realm="([^"]*)"', auth)
            if m:
                info["realm"] = m.group(1)
            body = resp.read(4096).decode("utf-8", "ignore")
            m = re.search(r"<title[^>]*>([^<]{1,80})</title>", body, re.I)
            if m:
                info["title"] = m.group(1).strip()
            conn.close()
        except (OSError, http.client.HTTPException, ssl.SSLError):
            pass

    haystack = (" ".join([info["server"], info["title"], info["realm"]])).lower()
    if any(s in haystack for s in _CAMERA_SIGNS):
        info["hint"] = "looks like a camera/recorder"
    elif 554 in open_ports:
        info["hint"] = "RTSP open — likely a camera"
    else:
        info["hint"] = "web device"
    return info


def scan_prefix(prefix, ports=CAMERA_PORTS, timeout=0.4, workers=128,
                on_found=None, on_progress=None):
    """
    Просканувати prefix.1–254 за портами ports.
    on_found(info) — для кожного знайденого; on_progress(done, total) — поступ.
    """
    if not valid_prefix(prefix):
        raise ValueError("Invalid subnet format, example: 192.168.1.")
    total = 254
    done = [0]
    results = []

    def check(host_i):
        ip = prefix + str(host_i)
        open_ports = [p for p in ports if _port_open(ip, p, timeout)]
        done[0] += 1
        if on_progress and done[0] % 16 == 0:
            on_progress(done[0], total)
        if not open_ports:
            return None
        info = identify(ip, open_ports)
        if on_found:
            on_found(info)
        return info

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(check, range(1, 255)):
            if res:
                results.append(res)
    if on_progress:
        on_progress(total, total)
    return results


# ---------------------------------------------------------------------------
# USB веб-камери (OpenCV, опційно)
# ---------------------------------------------------------------------------
def opencv_available():
    try:
        import cv2  # noqa: F401
        return True
    except ImportError:
        return False


def install_opencv(on_line=None):
    """
    Встановити opencv-python через pip цього ж Python (без консолі користувача).
    on_line(рядок) — виведення pip у журнал. Повертає True при успіху.
    """
    cmd = [sys.executable, "-m", "pip", "install", "opencv-python"]
    if on_line:
        on_line("Installing: " + " ".join(cmd))
    kwargs = {}
    if sys.platform == "win32":  # не блимати вікном консолі
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, **kwargs)
        for line in proc.stdout:
            line = line.strip()
            if line and on_line:
                on_line("pip: " + line)
        proc.wait()
    except OSError as e:
        if on_line:
            on_line("pip did not start: %s" % e)
        return False
    if proc.returncode != 0:
        if on_line:
            on_line("pip exited with code %d" % proc.returncode)
        return False
    importlib.invalidate_caches()
    return opencv_available()


def _cv2():
    try:
        import cv2
        return cv2
    except ImportError:
        raise RuntimeError(
            "USB cameras need OpenCV:  pip install opencv-python")


def _capture(cv2, index):
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    return cv2.VideoCapture(index, backend)


def list_usb_cameras(max_index=6):
    """Probe indices 0..max_index-1, return working cameras."""
    cv2 = _cv2()
    found = []
    for i in range(max_index):
        cap = _capture(cv2, i)
        try:
            if cap.isOpened():
                ok, frame = cap.read()
                if ok and frame is not None:
                    h, w = frame.shape[:2]
                    found.append({"index": i, "resolution": "%dx%d" % (w, h)})
        finally:
            cap.release()
    return found


def frame_to_ppm(frame_rgb):
    """RGB array (numpy) -> PPM (P6), which tkinter PhotoImage reads without Pillow."""
    h, w = frame_rgb.shape[:2]
    return b"P6\n%d %d\n255\n" % (w, h) + frame_rgb.tobytes()


def grab_usb_frame_ppm(index):
    """A single frame from a USB camera in PPM format for tkinter."""
    cv2 = _cv2()
    cap = _capture(cv2, index)
    try:
        ok, frame = cap.read()
    finally:
        cap.release()
    if not ok or frame is None:
        raise RuntimeError("Camera %d did not return a frame" % index)
    return frame_to_ppm(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
