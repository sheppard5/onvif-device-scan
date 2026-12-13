# -*- coding: utf-8 -*-
"""Офлайн-тести двигуна: парсинг WS-Discovery, WS-Security digest, допоміжні функції."""
import base64
import hashlib
import re
import unittest
import xml.etree.ElementTree as ET

import onvif_client as oc

PROBE_MATCH = b"""<?xml version="1.0" encoding="UTF-8"?>
<SOAP-ENV:Envelope xmlns:SOAP-ENV="http://www.w3.org/2003/05/soap-envelope"
 xmlns:wsa="http://schemas.xmlsoap.org/ws/2004/08/addressing"
 xmlns:d="http://schemas.xmlsoap.org/ws/2005/04/discovery"
 xmlns:dn="http://www.onvif.org/ver10/network/wsdl">
 <SOAP-ENV:Body>
  <d:ProbeMatches>
   <d:ProbeMatch>
    <wsa:EndpointReference><wsa:Address>urn:uuid:aa-bb-cc</wsa:Address></wsa:EndpointReference>
    <d:Types>dn:NetworkVideoTransmitter</d:Types>
    <d:Scopes>onvif://www.onvif.org/name/Cam_Office onvif://www.onvif.org/hardware/HW123 onvif://www.onvif.org/location/warehouse</d:Scopes>
    <d:XAddrs>http://192.168.88.15/onvif/device_service http://[fe80::1]/onvif/device_service</d:XAddrs>
   </d:ProbeMatch>
  </d:ProbeMatches>
 </SOAP-ENV:Body>
</SOAP-ENV:Envelope>"""


class TestDiscoveryParsing(unittest.TestCase):
    def test_probe_match(self):
        devs = oc._parse_probe_matches(PROBE_MATCH)
        self.assertEqual(len(devs), 1)
        d = devs[0]
        self.assertEqual(d.xaddr, "http://192.168.88.15/onvif/device_service")  # IPv4 перевага
        self.assertEqual(d.epr, "urn:uuid:aa-bb-cc")
        self.assertEqual(d.name, "Cam Office")
        self.assertEqual(d.hardware, "HW123")
        self.assertEqual(d.location, "warehouse")
        self.assertEqual(d.host, "192.168.88.15")

    def test_garbage_input(self):
        self.assertEqual(oc._parse_probe_matches(b"not xml at all"), [])

    def test_probe_message_is_valid_xml(self):
        root = ET.fromstring(oc._probe_message())
        types = [el for el in root.iter() if el.tag.endswith("Types")]
        self.assertTrue(types and "NetworkVideoTransmitter" in types[0].text)


class TestSecurityHeader(unittest.TestCase):
    def test_digest_formula(self):
        dev = oc.Device(xaddr="http://10.0.0.5/onvif/device_service")
        cl = oc.OnvifClient(dev, "admin", "secret")
        hdr = cl._security_header()
        nonce = base64.b64decode(re.search(r"Base64Binary\">([^<]+)</wsse:Nonce>", hdr).group(1))
        created = re.search(r"<wsu:Created>([^<]+)</wsu:Created>", hdr).group(1)
        digest = re.search(r"PasswordDigest\">([^<]+)</wsse:Password>", hdr).group(1)
        expected = base64.b64encode(
            hashlib.sha1(nonce + created.encode() + b"secret").digest()).decode()
        self.assertEqual(digest, expected)

    def test_no_header_without_user(self):
        cl = oc.OnvifClient(oc.Device(xaddr="http://10.0.0.5/x"))
        self.assertEqual(cl._security_header(), "")

    def test_header_is_wellformed_xml(self):
        cl = oc.OnvifClient(oc.Device(xaddr="http://10.0.0.5/x"), "a<d&m'i\"n", "p<w&d")
        # заголовок живе всередині конверта, де оголошено префікс s:
        envelope = '<s:Envelope xmlns:s="%s"><s:Header>%s</s:Header></s:Envelope>' % (
            oc.NS["s"], cl._security_header())
        root = ET.fromstring(envelope)  # не повинно кидати ParseError
        users = [el for el in root.iter() if el.tag.endswith("Username")]
        self.assertEqual(users[0].text, "a<d&m'i\"n")  # екранування працює в обидва боки


class TestHelpers(unittest.TestCase):
    def test_xaddr_from_host(self):
        self.assertEqual(oc.xaddr_from_host("192.168.1.10"),
                         "http://192.168.1.10/onvif/device_service")
        self.assertEqual(oc.xaddr_from_host("http://cam/svc"), "http://cam/svc")

    def test_rtsp_credentials(self):
        dev = oc.Device(xaddr="http://10.0.0.5/x")
        cl = oc.OnvifClient(dev, "admin", "p@ss:w/rd")
        uri = cl.rtsp_with_credentials("rtsp://10.0.0.5:554/stream1")
        self.assertEqual(uri, "rtsp://admin:p%40ss%3Aw%2Frd@10.0.0.5:554/stream1")
        # уже з credentials — не чіпаємо
        self.assertEqual(cl.rtsp_with_credentials("rtsp://u:p@10.0.0.5/s"),
                         "rtsp://u:p@10.0.0.5/s")
        # без логіна — без змін
        cl2 = oc.OnvifClient(dev)
        self.assertEqual(cl2.rtsp_with_credentials("rtsp://10.0.0.5/s"), "rtsp://10.0.0.5/s")

    def test_profiles_parsing(self):
        xml = b"""<Envelope xmlns:trt="http://www.onvif.org/ver10/media/wsdl"
  xmlns:tt="http://www.onvif.org/ver10/schema"><Body><trt:GetProfilesResponse>
  <trt:Profiles token="prof1"><tt:Name>MainStream</tt:Name>
    <tt:VideoEncoderConfiguration><tt:Encoding>H264</tt:Encoding>
      <tt:Resolution><tt:Width>1920</tt:Width><tt:Height>1080</tt:Height></tt:Resolution>
      <tt:RateControl><tt:FrameRateLimit>25</tt:FrameRateLimit></tt:RateControl>
    </tt:VideoEncoderConfiguration></trt:Profiles>
  </trt:GetProfilesResponse></Body></Envelope>"""
        root = ET.fromstring(xml)
        # імітуємо шлях парсингу get_profiles без мережі
        profs = []
        for p in oc._find_all(root, "Profiles"):
            profs.append({"token": p.attrib.get("token"),
                          "name": oc._text(p, "Name"),
                          "res": None})
        self.assertEqual(profs[0]["token"], "prof1")
        self.assertEqual(profs[0]["name"], "MainStream")


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestWebScan(unittest.TestCase):
    def test_valid_prefix(self):
        import webscan
        self.assertTrue(webscan.valid_prefix("192.168.1."))
        self.assertTrue(webscan.valid_prefix("10.0.0."))
        self.assertFalse(webscan.valid_prefix("192.168.1"))
        self.assertFalse(webscan.valid_prefix("192.168.1.0"))
        self.assertFalse(webscan.valid_prefix(""))
        self.assertFalse(webscan.valid_prefix(None))

    def test_local_prefixes_format(self):
        import webscan
        for p in webscan.local_prefixes():
            self.assertTrue(webscan.valid_prefix(p))

    def test_identify_against_local_server(self):
        import http.server, threading, webscan

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"<html><title>IP CAMERA Login</title></html>"
                self.send_response(200)
                self.send_header("Server", "Hikvision-Webs")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            info = webscan.identify("127.0.0.1", [port])
            self.assertIn("Hikvision-Webs", info["server"])  # тестовий сервер додає і свій Server
            self.assertEqual(info["title"], "IP CAMERA Login")
            self.assertEqual(info["hint"], "looks like a camera/recorder")
        finally:
            srv.shutdown()

    def test_frame_to_ppm_header(self):
        import webscan

        class FakeFrame:
            shape = (2, 3, 3)
            def tobytes(self):
                return b"\x00" * 18

        ppm = webscan.frame_to_ppm(FakeFrame())
        self.assertTrue(ppm.startswith(b"P6\n3 2\n255\n"))
        self.assertEqual(len(ppm), len(b"P6\n3 2\n255\n") + 18)


class TestDuration(unittest.TestCase):
    def test_parse_iso_duration(self):
        self.assertEqual(oc.parse_iso_duration("PT5S"), 5.0)
        self.assertEqual(oc.parse_iso_duration("PT2M30S"), 150.0)
        self.assertEqual(oc.parse_iso_duration("PT1H"), 3600.0)
        self.assertEqual(oc.parse_iso_duration("P1DT1S"), 86401.0)
        self.assertEqual(oc.parse_iso_duration(""), 0.0)
        self.assertEqual(oc.parse_iso_duration("abc"), 0.0)


class TestNetwork(unittest.TestCase):
    def test_valid_ipv4(self):
        self.assertTrue(oc.valid_ipv4("192.168.1.10"))
        self.assertTrue(oc.valid_ipv4("10.0.0.1"))
        self.assertFalse(oc.valid_ipv4("256.1.1.1"))
        self.assertFalse(oc.valid_ipv4("192.168.1"))
        self.assertFalse(oc.valid_ipv4("abc"))
        self.assertFalse(oc.valid_ipv4(""))

    def test_interfaces_parsing(self):
        xml = b"""<Envelope xmlns:tds="http://www.onvif.org/ver10/device/wsdl"
  xmlns:tt="http://www.onvif.org/ver10/schema"><Body><tds:GetNetworkInterfacesResponse>
  <tds:NetworkInterfaces token="eth0"><tt:Enabled>true</tt:Enabled>
    <tt:Info><tt:Name>eth0</tt:Name><tt:HwAddress>aa:bb:cc:dd:ee:ff</tt:HwAddress></tt:Info>
    <tt:IPv4><tt:Enabled>true</tt:Enabled><tt:Config>
      <tt:Manual><tt:Address>192.168.1.41</tt:Address><tt:PrefixLength>24</tt:PrefixLength></tt:Manual>
      <tt:DHCP>false</tt:DHCP></tt:Config></tt:IPv4>
  </tds:NetworkInterfaces></tds:GetNetworkInterfacesResponse></Body></Envelope>"""
        root = ET.fromstring(xml)
        ifaces = []
        for iface in oc._find_all(root, "NetworkInterfaces"):
            ifaces.append({
                "token": iface.attrib.get("token", ""),
                "name": oc._text(iface, "Name"),
                "mac": oc._text(iface, "HwAddress"),
                "dhcp": oc._text(iface, "DHCP").lower() == "true",
                "ip": oc._text(oc._find_one(iface, "Manual"), "Address"),
            })
        self.assertEqual(ifaces[0]["token"], "eth0")
        self.assertEqual(ifaces[0]["mac"], "aa:bb:cc:dd:ee:ff")
        self.assertFalse(ifaces[0]["dhcp"])
        self.assertEqual(ifaces[0]["ip"], "192.168.1.41")

    def test_set_interface_validation(self):
        cl = oc.OnvifClient(oc.Device(xaddr="http://10.0.0.5/x"), "u", "p")
        with self.assertRaises(oc.OnvifError):
            cl.set_network_interface("eth0", False, "999.1.1.1", "24")
        with self.assertRaises(oc.OnvifError):
            cl.set_network_interface("eth0", False, "10.0.0.9", "99")


class TestParseTargets(unittest.TestCase):
    def test_prefix(self):
        import webscan
        t = webscan.parse_targets("192.168.1.")
        self.assertEqual(len(t), 254)
        self.assertEqual(t[0], "192.168.1.1")
        self.assertEqual(t[-1], "192.168.1.254")

    def test_single(self):
        import webscan
        self.assertEqual(webscan.parse_targets("10.0.0.5"), ["10.0.0.5"])

    def test_last_octet_range(self):
        import webscan
        t = webscan.parse_targets("192.168.1.10-13")
        self.assertEqual(t, ["192.168.1.10", "192.168.1.11", "192.168.1.12", "192.168.1.13"])

    def test_full_range(self):
        import webscan
        t = webscan.parse_targets("192.168.1.254-192.168.2.1")
        self.assertEqual(t, ["192.168.1.254", "192.168.1.255", "192.168.2.0", "192.168.2.1"])

    def test_errors(self):
        import webscan
        for bad in ("", "abc", "192.168.1.10-5", "999.1.1.1", "192.168.1.0-300"):
            with self.assertRaises(ValueError):
                webscan.parse_targets(bad)

    def test_too_large(self):
        import webscan
        with self.assertRaises(ValueError):
            webscan.parse_targets("10.0.0.0-10.0.255.255")
