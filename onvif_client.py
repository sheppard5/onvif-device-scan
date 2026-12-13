# -*- coding: utf-8 -*-
"""
onvif_client.py — двигун ONVIF для «ONVIF Device Manager 2».

Чиста стандартна бібліотека Python 3.9+:
  * WS-Discovery (UDP multicast) — пошук камер у локальній мережі
  * SOAP 1.2 поверх http.client із WS-Security UsernameToken (PasswordDigest)
  * Device / Media / PTZ сервіси: інформація, профілі, RTSP, знімки, PTZ, час, reboot

Жодного GUI тут немає — модуль можна використовувати і зі скриптів.
"""

import base64
import hashlib
import http.client
import os
import re
import socket
import ssl
import struct
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# Простори імен ONVIF / SOAP
# ---------------------------------------------------------------------------
NS = {
    "s": "http://www.w3.org/2003/05/soap-envelope",
    "a": "http://schemas.xmlsoap.org/ws/2004/08/addressing",
    "d": "http://schemas.xmlsoap.org/ws/2005/04/discovery",
    "dn": "http://www.onvif.org/ver10/network/wsdl",
    "tds": "http://www.onvif.org/ver10/device/wsdl",
    "trt": "http://www.onvif.org/ver10/media/wsdl",
    "tptz": "http://www.onvif.org/ver20/ptz/wsdl",
    "tt": "http://www.onvif.org/ver10/schema",
    "wsse": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd",
    "wsu": "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd",
}

MULTICAST_ADDR = "239.255.255.250"
MULTICAST_PORT = 3702


def _local(tag):
    """Local tag name without the namespace."""
    return tag.rsplit("}", 1)[-1]


def _find_all(root, name):
    """All elements with local name `name`, regardless of prefixes."""
    return [el for el in root.iter() if _local(el.tag) == name]


def _find_one(root, name):
    found = _find_all(root, name)
    return found[0] if found else None


def _text(root, name, default=""):
    el = _find_one(root, name)
    return (el.text or "").strip() if el is not None and el.text else default


# ---------------------------------------------------------------------------
# Моделі
# ---------------------------------------------------------------------------
@dataclass
class Device:
    """A camera/device found on the network or added manually."""
    xaddr: str                      # адреса сервісу Device, напр. http://192.168.88.15/onvif/device_service
    epr: str = ""                   # EndpointReference (uuid)
    name: str = ""                  # зі scope onvif://www.onvif.org/name/...
    hardware: str = ""
    location: str = ""
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    media_xaddr: str = ""
    ptz_xaddr: str = ""
    time_offset: float = 0.0        # зсув годинника пристрою відносно ПК, сек
    scopes: list = field(default_factory=list)

    @property
    def host(self):
        try:
            return urllib.parse.urlparse(self.xaddr).hostname or ""
        except Exception:
            return ""

    @property
    def display_name(self):
        return self.name or self.model or self.host or self.xaddr


class OnvifError(Exception):
    """A SOAP/network error with a human-readable message."""


# ---------------------------------------------------------------------------
# WS-Discovery
# ---------------------------------------------------------------------------
def _probe_message():
    msg_id = uuid.uuid4()
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<s:Envelope xmlns:s="{s}" xmlns:a="{a}" xmlns:d="{d}" xmlns:dn="{dn}">'
        "<s:Header>"
        "<a:Action s:mustUnderstand=\"1\">http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>"
        "<a:MessageID>urn:uuid:{mid}</a:MessageID>"
        "<a:To s:mustUnderstand=\"1\">urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>"
        "</s:Header>"
        "<s:Body><d:Probe><d:Types>dn:NetworkVideoTransmitter</d:Types></d:Probe></s:Body>"
        "</s:Envelope>"
    ).format(s=NS["s"], a=NS["a"], d=NS["d"], dn=NS["dn"], mid=msg_id).encode("utf-8")


def _local_ipv4_addresses():
    """All local IPv4 addresses (to probe every interface)."""
    addrs = set()
    try:
        host = socket.gethostname()
        for ip in socket.gethostbyname_ex(host)[2]:
            if not ip.startswith("127."):
                addrs.add(ip)
    except OSError:
        pass
    # запасний спосіб: куди ОС маршрутизує назовні
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        addrs.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(addrs) or ["0.0.0.0"]


def _parse_probe_matches(data):
    """Parse ProbeMatch replies -> list of Device."""
    devices = []
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return devices
    for match in _find_all(root, "ProbeMatch"):
        xaddrs = _text(match, "XAddrs").split()
        if not xaddrs:
            continue
        # віддаємо перевагу адресі з IPv4 (не link-local IPv6)
        xaddr = next((x for x in xaddrs if re.search(r"//\d+\.\d+\.\d+\.\d+", x)), xaddrs[0])
        dev = Device(xaddr=xaddr)
        dev.epr = _text(match, "Address")
        scopes = _text(match, "Scopes").split()
        dev.scopes = scopes
        for sc in scopes:
            dec = urllib.parse.unquote(sc)
            if "/name/" in dec:
                dev.name = dec.split("/name/", 1)[1].replace("_", " ")
            elif "/hardware/" in dec:
                dev.hardware = dec.split("/hardware/", 1)[1]
            elif "/location/" in dec:
                dev.location = dec.split("/location/", 1)[1]
        devices.append(dev)
    return devices


def discover(timeout=4.0, on_found=None):
    """
    Пошук камер через WS-Discovery з усіх локальних інтерфейсів.
    on_found(device) викликається для кожного нового пристрою (для живого оновлення GUI).
    Повертає список Device без дублікатів.
    """
    probe = _probe_message()
    sockets = []
    for ip in _local_ipv4_addresses():
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
            try:
                s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            except OSError:
                pass
            s.bind((ip, 0))
            s.settimeout(0.3)
            s.sendto(probe, (MULTICAST_ADDR, MULTICAST_PORT))
            sockets.append(s)
        except OSError:
            continue

    found = {}
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and sockets:
        for s in list(sockets):
            try:
                data, _src = s.recvfrom(65535)
            except socket.timeout:
                continue
            except OSError:
                sockets.remove(s)
                continue
            for dev in _parse_probe_matches(data):
                key = dev.epr or dev.xaddr
                if key not in found:
                    found[key] = dev
                    if on_found:
                        on_found(dev)
    for s in sockets:
        try:
            s.close()
        except OSError:
            pass
    return list(found.values())


# ---------------------------------------------------------------------------
# SOAP-клієнт
# ---------------------------------------------------------------------------
class OnvifClient:
    """SOAP calls to a single device. All methods block — call from a background thread."""

    def __init__(self, device, username="", password="", timeout=8.0, logger=None):
        self.dev = device
        self.username = username
        self.password = password
        self.timeout = timeout
        self.log = logger or (lambda msg: None)

    # -- WS-Security -------------------------------------------------------
    def _security_header(self):
        if not self.username:
            return ""
        created_dt = datetime.now(timezone.utc) + timedelta(seconds=self.dev.time_offset)
        created = created_dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        nonce = os.urandom(16)
        digest = base64.b64encode(
            hashlib.sha1(nonce + created.encode() + self.password.encode()).digest()
        ).decode()
        return (
            '<wsse:Security s:mustUnderstand="1" xmlns:wsse="{wsse}" xmlns:wsu="{wsu}">'
            "<wsse:UsernameToken>"
            "<wsse:Username>{user}</wsse:Username>"
            '<wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-username-token-profile-1.0#PasswordDigest">{digest}</wsse:Password>'
            '<wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/'
            'oasis-200401-wss-soap-message-security-1.0#Base64Binary">{nonce}</wsse:Nonce>'
            "<wsu:Created>{created}</wsu:Created>"
            "</wsse:UsernameToken></wsse:Security>"
        ).format(
            wsse=NS["wsse"], wsu=NS["wsu"],
            user=_xml_escape(self.username),
            digest=digest,
            nonce=base64.b64encode(nonce).decode(),
            created=created,
        )

    # -- транспорт ----------------------------------------------------------
    def _call(self, xaddr, body, with_auth=True):
        envelope = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<s:Envelope xmlns:s="{s}" xmlns:tds="{tds}" xmlns:trt="{trt}" '
            'xmlns:tptz="{tptz}" xmlns:tt="{tt}">'
            "<s:Header>{sec}</s:Header>"
            "<s:Body>{body}</s:Body></s:Envelope>"
        ).format(
            s=NS["s"], tds=NS["tds"], trt=NS["trt"], tptz=NS["tptz"], tt=NS["tt"],
            sec=self._security_header() if with_auth else "",
            body=body,
        ).encode("utf-8")

        url = urllib.parse.urlparse(xaddr)
        if url.scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE  # камери майже завжди із самопідписаними сертифікатами
            conn = http.client.HTTPSConnection(url.hostname, url.port or 443,
                                               timeout=self.timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=self.timeout)

        op = re.search(r"<(?:\w+:)?(\w+)\s*/?>?", body)
        op_name = op.group(1) if op else "?"
        self.log("→ %s %s" % (self.dev.host, op_name))
        try:
            conn.request("POST", url.path or "/onvif/device_service", envelope, {
                "Content-Type": 'application/soap+xml; charset=utf-8',
            })
            resp = conn.getresponse()
            data = resp.read()
        except (OSError, http.client.HTTPException) as e:
            raise OnvifError("No connection to %s: %s" % (self.dev.host, e))
        finally:
            conn.close()

        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            raise OnvifError("Device returned a non-XML response (HTTP %s)" % resp.status)

        fault = _find_one(root, "Fault")
        if fault is not None:
            reason = _text(fault, "Text") or _text(fault, "Reason") or "SOAP Fault"
            sub = _text(fault, "Subcode")
            if "NotAuthorized" in (sub + reason) or resp.status == 401:
                raise OnvifError("Access denied — check login/password (%s)" % reason)
            raise OnvifError("Device error: %s" % reason)
        if resp.status == 401:
            raise OnvifError("Access denied (HTTP 401) — check login/password")
        self.log("← %s %s OK" % (self.dev.host, op_name))
        return root

    # -- Device service ------------------------------------------------------
    def sync_time_offset(self):
        """Read the device clock offset (no auth) — saves digest auth."""
        try:
            root = self._call(self.dev.xaddr, "<tds:GetSystemDateAndTime/>", with_auth=False)
            utc = _find_one(root, "UTCDateTime")
            if utc is None:
                return 0.0
            t, d = _find_one(utc, "Time"), _find_one(utc, "Date")
            dev_dt = datetime(
                int(_text(d, "Year")), int(_text(d, "Month")), int(_text(d, "Day")),
                int(_text(t, "Hour")), int(_text(t, "Minute")), int(_text(t, "Second")),
                tzinfo=timezone.utc,
            )
            self.dev.time_offset = (dev_dt - datetime.now(timezone.utc)).total_seconds()
            return self.dev.time_offset
        except (OnvifError, ValueError):
            return 0.0

    def get_device_information(self):
        root = self._call(self.dev.xaddr, "<tds:GetDeviceInformation/>")
        self.dev.manufacturer = _text(root, "Manufacturer")
        self.dev.model = _text(root, "Model")
        self.dev.firmware = _text(root, "FirmwareVersion")
        self.dev.serial = _text(root, "SerialNumber")
        return {
            "Manufacturer": self.dev.manufacturer,
            "Model": self.dev.model,
            "Firmware": self.dev.firmware,
            "Serial number": self.dev.serial,
            "HardwareId": _text(root, "HardwareId"),
        }

    def get_capabilities(self):
        root = self._call(self.dev.xaddr, '<tds:GetCapabilities><tds:Category>All</tds:Category></tds:GetCapabilities>')
        caps = {}
        for cat in ("Media", "PTZ", "Imaging", "Events", "Analytics", "Device"):
            el = _find_one(root, cat)
            if el is not None:
                caps[cat] = _text(el, "XAddr")
        self.dev.media_xaddr = caps.get("Media", "")
        self.dev.ptz_xaddr = caps.get("PTZ", "")
        return caps

    def get_network_interfaces(self):
        root = self._call(self.dev.xaddr, "<tds:GetNetworkInterfaces/>")
        result = []
        for iface in _find_all(root, "NetworkInterfaces"):
            info = {
                "token": iface.attrib.get("token", ""),
                "name": _text(iface, "Name"),
                "mac": _text(iface, "HwAddress"),
                "dhcp": _text(iface, "DHCP").lower() == "true",
                "ip": "", "prefix": "",
            }
            addr = _find_one(iface, "FromDHCP") or _find_one(iface, "Manual")
            if addr is not None:
                info["ip"] = _text(addr, "Address")
                info["prefix"] = _text(addr, "PrefixLength")
            result.append(info)
        return result

    def get_network_default_gateway(self):
        root = self._call(self.dev.xaddr, "<tds:GetNetworkDefaultGateway/>")
        gw = _find_one(root, "NetworkGateway")
        return _text(gw, "IPv4Address") if gw is not None else _text(root, "IPv4Address")

    def get_dns(self):
        root = self._call(self.dev.xaddr, "<tds:GetDNS/>")
        servers = []
        for tag in ("DNSManual", "DNSFromDHCP"):
            for el in _find_all(root, tag):
                ip = _text(el, "IPv4Address")
                if ip and ip not in servers:
                    servers.append(ip)
        from_dhcp = _text(root, "FromDHCP").lower() == "true"
        return {"from_dhcp": from_dhcp, "servers": servers}

    def set_network_interface(self, token, dhcp, ip="", prefix=""):
        """
        Змінити IPv4-налаштування інтерфейсу. Повертає True, якщо пристрій
        просить перезавантаження (RebootNeeded).
        УВАГА: після зміни IP камера стане недоступною за старою адресою.
        """
        if dhcp:
            ipv4 = "<tt:Enabled>true</tt:Enabled><tt:DHCP>true</tt:DHCP>"
        else:
            if not valid_ipv4(ip):
                raise OnvifError("Invalid IP address: %r" % ip)
            try:
                pfx = int(prefix)
                if not 0 < pfx < 32:
                    raise ValueError
            except (TypeError, ValueError):
                raise OnvifError("Invalid mask prefix (1-31): %r" % prefix)
            ipv4 = (
                "<tt:Enabled>true</tt:Enabled>"
                "<tt:Manual><tt:Address>{ip}</tt:Address>"
                "<tt:PrefixLength>{pfx}</tt:PrefixLength></tt:Manual>"
                "<tt:DHCP>false</tt:DHCP>"
            ).format(ip=_xml_escape(ip), pfx=pfx)
        body = (
            "<tds:SetNetworkInterfaces>"
            "<tds:InterfaceToken>{tok}</tds:InterfaceToken>"
            "<tds:NetworkInterface><tt:Enabled>true</tt:Enabled>"
            "<tt:IPv4>{ipv4}</tt:IPv4></tds:NetworkInterface>"
            "</tds:SetNetworkInterfaces>"
        ).format(tok=_xml_escape(token), ipv4=ipv4)
        root = self._call(self.dev.xaddr, body)
        return _text(root, "RebootNeeded").lower() == "true"

    def set_network_default_gateway(self, gateway_ip):
        if not valid_ipv4(gateway_ip):
            raise OnvifError("Invalid gateway address: %r" % gateway_ip)
        body = ("<tds:SetNetworkDefaultGateway><tds:IPv4Address>%s</tds:IPv4Address>"
                "</tds:SetNetworkDefaultGateway>" % _xml_escape(gateway_ip))
        self._call(self.dev.xaddr, body)

    def set_dns(self, servers):
        for s in servers:
            if not valid_ipv4(s):
                raise OnvifError("Invalid DNS address: %r" % s)
        manual = "".join(
            "<tds:DNSManual><tt:Type>IPv4</tt:Type><tt:IPv4Address>%s</tt:IPv4Address>"
            "</tds:DNSManual>" % _xml_escape(s) for s in servers)
        body = ("<tds:SetDNS><tds:FromDHCP>%s</tds:FromDHCP>%s</tds:SetDNS>"
                % ("true" if not servers else "false", manual))
        self._call(self.dev.xaddr, body)

    def get_device_time(self):
        root = self._call(self.dev.xaddr, "<tds:GetSystemDateAndTime/>", with_auth=False)
        utc = _find_one(root, "UTCDateTime")
        if utc is None:
            raise OnvifError("Device did not return time")
        t, d = _find_one(utc, "Time"), _find_one(utc, "Date")
        return datetime(
            int(_text(d, "Year")), int(_text(d, "Month")), int(_text(d, "Day")),
            int(_text(t, "Hour")), int(_text(t, "Minute")), int(_text(t, "Second")),
            tzinfo=timezone.utc,
        )

    def set_device_time_to_now(self):
        """Set the device to this PC's current UTC time (manual mode)."""
        now = datetime.now(timezone.utc)
        body = (
            "<tds:SetSystemDateAndTime>"
            "<tds:DateTimeType>Manual</tds:DateTimeType>"
            "<tds:DaylightSavings>false</tds:DaylightSavings>"
            "<tds:UTCDateTime>"
            "<tt:Time><tt:Hour>{h}</tt:Hour><tt:Minute>{m}</tt:Minute><tt:Second>{s}</tt:Second></tt:Time>"
            "<tt:Date><tt:Year>{Y}</tt:Year><tt:Month>{M}</tt:Month><tt:Day>{D}</tt:Day></tt:Date>"
            "</tds:UTCDateTime></tds:SetSystemDateAndTime>"
        ).format(h=now.hour, m=now.minute, s=now.second, Y=now.year, M=now.month, D=now.day)
        self._call(self.dev.xaddr, body)
        self.dev.time_offset = 0.0

    def system_reboot(self):
        root = self._call(self.dev.xaddr, "<tds:SystemReboot/>")
        return _text(root, "Message", "Device is rebooting")

    # -- оновлення прошивки (ONVIF Device Management) -----------------------
    def start_firmware_upgrade(self):
        """
        Повідомити пристрій про початок оновлення.
        Повертає (upload_uri, затримка_перед_завантаженням_с, очікуваний_простій_с).
        Якщо камера не підтримує цей механізм — OnvifError з поясненням.
        """
        try:
            root = self._call(self.dev.xaddr, "<tds:StartFirmwareUpgrade/>")
        except OnvifError as e:
            if "NotSupported" in str(e) or "not implemented" in str(e).lower():
                raise OnvifError(
                    "The camera does not support firmware update over ONVIF — "
                    "use its web interface")
            raise
        uri = _text(root, "UploadUri")
        if not uri:
            raise OnvifError("Device did not return an upload address for the firmware")
        return (uri,
                parse_iso_duration(_text(root, "UploadDelay")),
                parse_iso_duration(_text(root, "ExpectedDownTime")))

    def upload_firmware(self, upload_uri, data):
        """Upload the firmware file to UploadUri (HTTP POST, basic/digest auth)."""
        pwd_mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        if self.username:
            pwd_mgr.add_password(None, upload_uri, self.username, self.password)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        opener = urllib.request.build_opener(
            urllib.request.HTTPBasicAuthHandler(pwd_mgr),
            urllib.request.HTTPDigestAuthHandler(pwd_mgr),
            urllib.request.HTTPSHandler(context=ctx),
        )
        req = urllib.request.Request(
            upload_uri, data=data, method="POST",
            headers={"Content-Type": "application/octet-stream"})
        try:
            with opener.open(req, timeout=600) as resp:
                return resp.status
        except Exception as e:
            raise OnvifError("Failed to upload firmware: %s" % e)

    # -- Media service -------------------------------------------------------
    def _media(self):
        return self.dev.media_xaddr or self.dev.xaddr

    def get_profiles(self):
        root = self._call(self._media(), "<trt:GetProfiles/>")
        profiles = []
        for p in _find_all(root, "Profiles"):
            prof = {
                "token": p.attrib.get("token", ""),
                "name": _text(p, "Name"),
                "codec": "", "resolution": "", "fps": "",
            }
            enc = _find_one(p, "VideoEncoderConfiguration")
            if enc is not None:
                prof["codec"] = _text(enc, "Encoding")
                res = _find_one(enc, "Resolution")
                if res is not None:
                    prof["resolution"] = "%sx%s" % (_text(res, "Width"), _text(res, "Height"))
                prof["fps"] = _text(enc, "FrameRateLimit")
            profiles.append(prof)
        return profiles

    def get_stream_uri(self, profile_token):
        body = (
            "<trt:GetStreamUri>"
            "<trt:StreamSetup>"
            "<tt:Stream>RTP-Unicast</tt:Stream>"
            "<tt:Transport><tt:Protocol>RTSP</tt:Protocol></tt:Transport>"
            "</trt:StreamSetup>"
            "<trt:ProfileToken>{tok}</trt:ProfileToken>"
            "</trt:GetStreamUri>"
        ).format(tok=_xml_escape(profile_token))
        root = self._call(self._media(), body)
        return _text(root, "Uri")

    def get_snapshot_uri(self, profile_token):
        body = ("<trt:GetSnapshotUri><trt:ProfileToken>{tok}</trt:ProfileToken></trt:GetSnapshotUri>"
                ).format(tok=_xml_escape(profile_token))
        root = self._call(self._media(), body)
        return _text(root, "Uri")

    def fetch_snapshot(self, snapshot_uri):
        """Fetch a JPEG snapshot: tries no auth, then Basic/Digest."""
        pwd_mgr = urllib.request.HTTPPasswordMgrWithDefaultRealm()
        if self.username:
            pwd_mgr.add_password(None, snapshot_uri, self.username, self.password)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        opener = urllib.request.build_opener(
            urllib.request.HTTPBasicAuthHandler(pwd_mgr),
            urllib.request.HTTPDigestAuthHandler(pwd_mgr),
            urllib.request.HTTPSHandler(context=ctx),
        )
        try:
            with opener.open(snapshot_uri, timeout=self.timeout) as resp:
                return resp.read()
        except Exception as e:
            raise OnvifError("Failed to fetch snapshot: %s" % e)

    def rtsp_with_credentials(self, rtsp_uri):
        """Insert login/password into the RTSP address (for an external player)."""
        if not self.username or "@" in rtsp_uri.split("//", 1)[-1].split("/", 1)[0]:
            return rtsp_uri
        user = urllib.parse.quote(self.username, safe="")
        pwd = urllib.parse.quote(self.password, safe="")
        return rtsp_uri.replace("rtsp://", "rtsp://%s:%s@" % (user, pwd), 1)

    # -- PTZ service -----------------------------------------------------------
    def _ptz(self):
        if not self.dev.ptz_xaddr:
            raise OnvifError("Device does not support PTZ")
        return self.dev.ptz_xaddr

    def ptz_continuous_move(self, profile_token, pan=0.0, tilt=0.0, zoom=0.0):
        body = (
            "<tptz:ContinuousMove>"
            "<tptz:ProfileToken>{tok}</tptz:ProfileToken>"
            "<tptz:Velocity>"
            '<tt:PanTilt x="{pan}" y="{tilt}"/>'
            '<tt:Zoom x="{zoom}"/>'
            "</tptz:Velocity>"
            "</tptz:ContinuousMove>"
        ).format(tok=_xml_escape(profile_token), pan=pan, tilt=tilt, zoom=zoom)
        self._call(self._ptz(), body)

    def ptz_stop(self, profile_token):
        body = ("<tptz:Stop><tptz:ProfileToken>{tok}</tptz:ProfileToken>"
                "<tptz:PanTilt>true</tptz:PanTilt><tptz:Zoom>true</tptz:Zoom></tptz:Stop>"
                ).format(tok=_xml_escape(profile_token))
        self._call(self._ptz(), body)


def valid_ipv4(s):
    """Whether the string looks like a valid IPv4 address."""
    if not s or not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", s.strip()):
        return False
    return all(0 <= int(p) <= 255 for p in s.strip().split("."))


def parse_iso_duration(s):
    """ISO 8601 duration (PT5S, PT2M30S, PT1H) -> seconds (float). Empty/unknown -> 0."""
    if not s:
        return 0.0
    m = re.fullmatch(
        r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", s.strip())
    if not m:
        return 0.0
    d, h, mi, sec = (float(x) if x else 0.0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + sec


def _xml_escape(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;").replace("'", "&apos;"))


def probe_onvif(ip, timeout=2.0):
    """Quick check: does this host answer ONVIF at the standard service path?"""
    cl = OnvifClient(Device(xaddr=xaddr_from_host(ip)), timeout=timeout)
    try:
        cl.get_device_time()
        return True
    except Exception:
        return False


def xaddr_from_host(host):
    """Build a standard Device service address from an IP/host (manual add)."""
    host = host.strip()
    if host.startswith("http://") or host.startswith("https://"):
        return host
    return "http://%s/onvif/device_service" % host
