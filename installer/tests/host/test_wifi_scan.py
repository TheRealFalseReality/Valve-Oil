from __future__ import annotations

import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path

from installer.runtime import wifi_scan

# SCAN_RESULTS as wpa_supplicant prints them: the SSID last and printf-encoded, so a tab, colon, quote, or byte that
# isn't printable can't split a line. The prototype touchscreen split nmcli's colon-separated output and misread
# names with a colon in them.
SCAN_RESULTS = "\n".join([
    "bssid / frequency / signal level / flags / ssid",
    "aa:bb:cc:00:00:01\t2437\t-48\t[WPA2-PSK-CCMP][ESS]\tHome:Upstairs",
    "aa:bb:cc:00:00:02\t5180\t-61\t[WPA2-PSK-CCMP][ESS]\tHome:Upstairs",
    "aa:bb:cc:00:00:03\t2412\t-70\t[ESS]\tCafe \\\"Free\\\"",
    "aa:bb:cc:00:00:04\t2462\t-80\t[WPA2-EAP-CCMP][ESS]\tWork\\tLab",
    "aa:bb:cc:00:00:05\t2462\t-75\t[WEP][ESS]\tOld",
    "aa:bb:cc:00:00:06\t2462\t-55\t[WPA2-PSK-CCMP][ESS]\t",
    "aa:bb:cc:00:00:07\t2462\t-66\t[SAE][ESS]\t\\xe2\\x98\\x95 Coffee",
]) + "\n"
STATUS = "bssid=aa:bb:cc:00:00:02\nfreq=5180\nssid=Home:Upstairs\nid=0\nmode=station\nwpa_state=COMPLETED\n" \
         "ip_address=192.168.1.50\nkey_mgmt=WPA2-PSK\n"


class FakeWpaSupplicant:
    """wpa_supplicant's control socket: answers requests, and sends a finished scan's event to attached clients."""

    def __init__(self, folder: str, *, status: str = STATUS, scan_reply: str = "OK\n", event: bool = True) -> None:
        self.path = os.path.join(folder, "wlan0")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(self.path)
        self.sock.settimeout(0.2)
        self.status, self.scan_reply, self.event = status, scan_reply, event
        self.received: list[str] = []
        self.attached: list = []
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        while not self.stopped.is_set():
            try:
                data, sender = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            command = data.decode()
            self.received.append(command)
            if command == "STATUS":
                self.sock.sendto(self.status.encode(), sender)
            elif command == "ATTACH":
                self.attached.append(sender)
                self.sock.sendto(b"OK\n", sender)
            elif command == "DETACH":
                self.attached.remove(sender)
                self.sock.sendto(b"OK\n", sender)
            elif command == "SCAN":
                self.sock.sendto(self.scan_reply.encode(), sender)
                if self.event:
                    for client in self.attached:
                        self.sock.sendto(b"<2>CTRL-EVENT-SCAN-STARTED ", client)
                        self.sock.sendto(b"<2>CTRL-EVENT-SCAN-RESULTS ", client)
            elif command == "SCAN_RESULTS":
                self.sock.sendto(SCAN_RESULTS.encode(), sender)
            else:
                self.sock.sendto(b"UNKNOWN COMMAND\n", sender)

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join(2)
        self.sock.close()


class WifiScanTests(unittest.TestCase):
    """Valve Oil UI lists Wi-Fi networks through the wpa_supplicant QIDI's firmware runs, as root. Listing must change
    nothing: only status and scan commands are sent, never one that adds, selects, or saves a network."""

    def setUp(self) -> None:
        # Short, as a Unix socket's path is limited to about 100 bytes.
        self.folder = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.folder, ignore_errors=True))

    def supplicant(self, **kwargs) -> FakeWpaSupplicant:
        fake = FakeWpaSupplicant(self.folder, **kwargs)
        self.addCleanup(fake.stop)
        return fake

    def test_lists_networks_by_name_with_their_strongest_signal_and_changes_nothing(self):
        fake = self.supplicant()
        result = wifi_scan.scan(Path(fake.path), wait=2.0)
        self.assertEqual(result["current"], {"ssid": "Home:Upstairs", "frequency": 5180, "signal": -61, "security": "wpa"})
        self.assertEqual(result["networks"], [
            {"ssid": "Home:Upstairs", "frequency": 2437, "signal": -48, "security": "wpa", "current": True},
            {"ssid": "☕ Coffee", "frequency": 2462, "signal": -66, "security": "wpa", "current": False},
            {"ssid": 'Cafe "Free"', "frequency": 2412, "signal": -70, "security": "open", "current": False},
            {"ssid": "Old", "frequency": 2462, "signal": -75, "security": "wep", "current": False},
            {"ssid": "Work\tLab", "frequency": 2462, "signal": -80, "security": "enterprise", "current": False},
        ])
        self.assertNotIn("bssid", str(result))
        self.assertTrue(set(fake.received) <= set(wifi_scan.COMMANDS))
        self.assertEqual(fake.attached, [])  # detached again, so wpa_supplicant sends it nothing more

    def test_a_scan_already_running_serves_as_well(self):
        fake = self.supplicant(scan_reply="FAIL-BUSY\n")
        result = wifi_scan.scan(Path(fake.path), wait=2.0)
        self.assertEqual(len(result["networks"]), 5)

    def test_not_connected_has_no_current_network(self):
        fake = self.supplicant(status="wpa_state=SCANNING\n")
        result = wifi_scan.scan(Path(fake.path), wait=2.0)
        self.assertIsNone(result["current"])
        self.assertFalse(any(network["current"] for network in result["networks"]))

    def test_refused_scan_is_an_error(self):
        fake = self.supplicant(scan_reply="FAIL\n")
        with self.assertRaises(wifi_scan.ScanError):
            wifi_scan.scan(Path(fake.path), wait=2.0)

    def test_only_listing_commands_can_be_sent(self):
        with self.assertRaises(ValueError):
            wifi_scan.Control.request(object.__new__(wifi_scan.Control), "SAVE_CONFIG")
