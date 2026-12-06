from __future__ import annotations

import io
import json
import shutil
import socket
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import wifi_join

PASSWORDS = {"Home": "home-secret-1", "Shop": "shop-secret-2"}
ADDRESSES = {"Home": "192.168.1.50", "Shop": "10.0.0.7", "Cafe": "172.16.0.9"}


class FakeWpaSupplicant:
    """wpa_supplicant's control socket as the test printers showed it (openspec/observations/qidi-platform.md "Wi-Fi"):
    networks live in memory until SAVE_CONFIG writes them to the saved configuration, which RECONFIGURE, like a restart, reads again.
    Selecting a network sends what the printers sent: CONNECTED with the right password, WRONG_KEY with a wrong one,
    and NETWORK-NOT-FOUND after each scan for a name nobody broadcasts. "Quiet" is in range but never answers."""

    def __init__(self, folder: str, saved: list[dict], *, in_range=("Home", "Shop", "Quiet")) -> None:
        self.folder = folder
        self.path = str(Path(folder) / "wlan0")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.bind(self.path)
        self.sock.settimeout(0.05)
        self.in_range = in_range
        self.saved = [dict(network) for network in saved]
        self.received: list[str] = []
        self.attached: list = []
        self.reconfigured = 0
        self.load()
        self.stopped = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def load(self) -> None:
        """Reads the saved configuration and connects, as wpa_supplicant does when it starts."""
        self.networks = {str(i): {**network, "disabled": False} for i, network in enumerate(self.saved)}
        self.current = None
        self.reassociate()

    def reconfigure(self) -> None:
        self.reconfigured += 1
        self.leave()
        self.load()

    def address(self) -> str | None:
        return ADDRESSES.get(self.networks[self.current]["ssid"]) if self.current is not None else None

    def emit(self, text: str) -> None:
        for client in list(self.attached):
            try:
                self.sock.sendto(f"<3>{text}".encode(), client)
            except OSError:  # wpa_supplicant detaches a monitor that can't receive
                self.attached.remove(client)

    def try_network(self, network: str) -> None:
        entry = self.networks[network]
        ssid = entry["ssid"]
        if ssid not in self.in_range:
            for _ in range(4):
                self.emit("CTRL-EVENT-NETWORK-NOT-FOUND")
        elif ssid == "Quiet":
            pass
        elif ssid in PASSWORDS and entry.get("psk") != f'"{PASSWORDS[ssid]}"':
            self.emit("CTRL-EVENT-DISCONNECTED bssid=aa:bb:cc:00:00:01 reason=15")
            self.emit(f'CTRL-EVENT-SSID-TEMP-DISABLED id={network} ssid="{ssid}" auth_failures=1 duration=10 '
                      "reason=WRONG_KEY")
        else:
            self.current = network
            self.emit(f"CTRL-EVENT-CONNECTED - Connection to aa:bb:cc:00:00:01 completed [id={network} id_str=]")

    def reassociate(self) -> None:
        for network, entry in self.networks.items():
            if not entry["disabled"]:
                self.try_network(network)
                if self.current is not None:
                    return

    def leave(self) -> None:
        if self.current is not None:
            self.current = None
            self.emit("CTRL-EVENT-DISCONNECTED bssid=aa:bb:cc:00:00:01 reason=3 locally_generated=1")

    def answer(self, command: str) -> str:
        verb, _, rest = command.partition(" ")
        if verb == "STATUS":
            if self.current is None:
                return "wpa_state=SCANNING\nip_address=192.168.1.50\n"
            ssid = self.networks[self.current]["ssid"]
            return f"ssid={ssid}\nid={self.current}\nwpa_state=COMPLETED\nip_address={ADDRESSES.get(ssid)}\n"
        if verb == "LIST_NETWORKS":
            rows = ["network id / ssid / bssid / flags"]
            for network, entry in self.networks.items():
                flags = "[CURRENT]" if network == self.current else "[DISABLED]" if entry["disabled"] else ""
                rows.append(f"{network}\t{entry['ssid']}\tany\t{flags}")
            return "\n".join(rows) + "\n"
        if verb == "ADD_NETWORK":
            network = str(max(map(int, self.networks), default=-1) + 1)
            self.networks[network] = {"ssid": "", "disabled": True}
            return network + "\n"
        if verb == "SET_NETWORK":
            network, field, value = rest.split(" ", 2)
            if network not in self.networks:
                return "FAIL\n"
            self.networks[network][field] = bytes.fromhex(value).decode() if field == "ssid" else value
            return "OK\n"
        if verb == "SELECT_NETWORK":
            if rest not in self.networks:
                return "FAIL\n"
            self.leave()
            for network, entry in self.networks.items():
                entry["disabled"] = network != rest
            self.try_network(rest)
            return "OK\n"
        if verb == "ENABLE_NETWORK":
            if rest not in self.networks:
                return "FAIL\n"
            self.networks[rest]["disabled"] = False
            return "OK\n"
        if verb == "REMOVE_NETWORK":
            removed = list(self.networks) if rest == "all" else [rest] if rest in self.networks else []
            if not removed:
                return "FAIL\n"
            if self.current in removed:
                self.leave()
            for network in removed:
                del self.networks[network]
            return "OK\n"
        if verb == "REASSOCIATE":
            self.leave()
            self.reassociate()
            return "OK\n"
        if verb == "RECONFIGURE":
            self.reconfigure()
            return "OK\n"
        if verb == "SAVE_CONFIG":
            self.saved = [{key: value for key, value in entry.items() if key != "disabled"}
                          for entry in self.networks.values()]
            return "OK\n"
        return "UNKNOWN COMMAND\n"

    def _serve(self) -> None:
        while not self.stopped.is_set():
            try:
                data, sender = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            command = data.decode()
            self.received.append(command)
            if command == "ATTACH":
                self.attached.append(sender)
                reply = "OK\n"
            elif command == "DETACH":
                if sender in self.attached:
                    self.attached.remove(sender)
                reply = "OK\n"
            else:
                reply = self.answer(command)
            self.sock.sendto(reply.encode(), sender)

    def stop(self) -> None:
        self.stopped.set()
        self.thread.join(2)
        self.sock.close()


HOME = {"ssid": "Home", "psk": f'"{PASSWORDS["Home"]}"'}


class WifiJoinTests(unittest.TestCase):
    """Valve Oil UI joins a network without ever leaving the printer off every network: the old network stays saved
    and comes back unless the new one connects and gets an address, and nothing is saved before that."""

    def setUp(self) -> None:
        # Short, as a Unix socket's path is limited to about 100 bytes.
        self.folder = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.clock = types.SimpleNamespace(now=0.0)

    def supplicant(self, saved=(HOME,), **kwargs) -> FakeWpaSupplicant:
        fake = FakeWpaSupplicant(tempfile.mkdtemp(dir=self.folder), list(saved), **kwargs)
        self.addCleanup(fake.stop)
        return fake

    def join(self, fake: FakeWpaSupplicant, ssid: str, password: str | None, *, address=None) -> dict:
        def sleep(seconds: float) -> None:
            self.clock.now += seconds

        joiner = wifi_join.Join(Path(fake.path), fake.folder, address=address or fake.address,
                                clock=lambda: self.clock.now, sleep=sleep)
        try:
            return joiner.run(ssid, password)
        finally:
            joiner.close()

    def test_a_joined_network_is_saved_alone_as_network_0_as_qidis_app_leaves_it(self):
        # QIDI's Wi-Fi switch and page work on network 0, so the join ends where QIDI's own join would.
        fake = self.supplicant()
        result = self.join(fake, "Shop", PASSWORDS["Shop"])
        self.assertEqual(result, {"outcome": "joined", "ssid": "Shop", "address": "10.0.0.7"})
        self.assertEqual(fake.saved, [{"ssid": "Shop", "psk": f'"{PASSWORDS["Shop"]}"'}])
        self.assertEqual((fake.current, fake.networks["0"]["ssid"]), ("0", "Shop"))
        # Saved once, and only after the new network had worked.
        saves = [i for i, command in enumerate(fake.received) if command == "SAVE_CONFIG"]
        self.assertEqual(len(saves), 1)
        self.assertGreater(saves[0], fake.received.index("REMOVE_NETWORK all"))

    def test_an_open_network_needs_no_password(self):
        fake = self.supplicant(in_range=("Home", "Cafe"))
        self.assertEqual(self.join(fake, "Cafe", None)["outcome"], "joined")
        self.assertEqual(fake.saved, [{"ssid": "Cafe", "key_mgmt": "NONE"}])

    def test_a_wrong_password_leaves_the_printer_on_its_network(self):
        fake = self.supplicant()
        result = self.join(fake, "Shop", "not-the-password")
        self.assertEqual((result["outcome"], result["restored"]), ("wrong_password", True))
        self.assertEqual(fake.networks[fake.current]["ssid"], "Home")
        self.assertEqual(fake.saved, [HOME])
        self.assertNotIn("SAVE_CONFIG", fake.received)
        self.assertEqual(list(fake.networks), ["0"])  # the new network is gone again
        self.assertLess(self.clock.now, wifi_join.CONNECT_WAIT)  # known at once, not after the whole wait

    def test_a_network_out_of_range_or_that_never_answers_leaves_the_printer_on_its_network(self):
        for ssid, outcome in (("Gone", "not_found"), ("Quiet", "timed_out")):
            with self.subTest(ssid=ssid):
                fake = self.supplicant()
                result = self.join(fake, ssid, "any-password-1")
                self.assertEqual((result["outcome"], result["restored"]), (outcome, True))
                self.assertEqual((fake.networks[fake.current]["ssid"], fake.saved), ("Home", [HOME]))
                self.assertNotIn("SAVE_CONFIG", fake.received)
                fake.stop()

    def test_a_network_that_gives_no_address_is_left(self):
        fake = self.supplicant()
        result = self.join(fake, "Shop", PASSWORDS["Shop"],
                           address=lambda: ADDRESSES["Home"] if fake.current == "0" else None)
        self.assertEqual((result["outcome"], result["restored"]), ("no_address", True))
        self.assertEqual((fake.networks[fake.current]["ssid"], fake.saved), ("Home", [HOME]))

    def test_a_printer_off_wifi_stays_off_after_a_failed_join(self):
        # A Max 4 on Ethernet with QIDI's Wi-Fi switch off: its saved network is disabled and nothing reconnects it.
        fake = self.supplicant()
        fake.answer("REMOVE_NETWORK all")
        fake.networks = {"0": {**HOME, "disabled": True}}
        result = self.join(fake, "Shop", "not-the-password")
        self.assertEqual((result["outcome"], fake.current, fake.networks["0"]["disabled"]),
                         ("wrong_password", None, True))
        self.assertNotIn("REASSOCIATE", fake.received)

    def test_a_join_stopped_part_way_leaves_the_saved_networks_and_puts_the_printer_back(self):
        # Stopped (systemd stopping the unit, or the service going away) while waiting for an address on the new
        # network, and while reconnecting to it as network 0 after the old networks were removed from memory. Nothing
        # was saved, so the old network is back, by turning it on again or by wpa_supplicant reading its file again
        # (RECONFIGURE), as a reboot after a power cut would.
        for stop_after in (1, 2):
            with self.subTest(stop_after=stop_after):
                fake = self.supplicant()
                calls = []

                def address():
                    if fake.current is not None and fake.networks[fake.current]["ssid"] == "Shop":
                        calls.append(1)
                        if len(calls) == stop_after:
                            raise wifi_join.Stopped()
                    return fake.address()

                with self.assertRaises(wifi_join.Stopped):
                    self.join(fake, "Shop", PASSWORDS["Shop"], address=address)
                self.assertEqual((fake.networks[fake.current]["ssid"], fake.saved), ("Home", [HOME]))
                self.assertNotIn("SAVE_CONFIG", fake.received)
                self.assertEqual(fake.reconfigured, stop_after - 1)
                fake.stop()

    def test_the_password_reaches_only_wpa_supplicant(self):
        # The status service writes the request to the script's input; the script's answer and errors never hold it.
        fake = self.supplicant()
        real = wifi_join.Join
        password = "shop-secret-2"
        net = Path(self.folder) / "net"
        (net / "wlan0").mkdir(parents=True)
        for request in ({"ssid": "Shop", "password": password}, {"ssid": "Shop", "password": "wrong-secret-9"},
                        {"ssid": "Shop", "password": "short"}, {"ssid": "Shop", "password": "bad\nsecret-1"}):
            with self.subTest(request=request["password"][:3]):
                out = io.StringIO()
                joiner = mock.patch.object(wifi_join, "Join", side_effect=lambda path, folder: real(
                    path, folder, address=fake.address, clock=lambda: self.clock.now,
                    sleep=lambda seconds: setattr(self.clock, "now", self.clock.now + seconds)))
                with mock.patch.object(wifi_join, "NET_CLASS", net), mock.patch.object(wifi_join.signal, "signal"), \
                        mock.patch.object(wifi_join, "CTRL_DIR", Path(fake.folder)), joiner, \
                        mock.patch("sys.stdin", io.StringIO(json.dumps(request) + "\n")), mock.patch("sys.stdout", out):
                    wifi_join.main([])
                answer = json.loads(out.getvalue())
                self.assertIn(answer.get("outcome", "refused"), ("joined", "wrong_password", "refused"))
                self.assertNotIn(request["password"], out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["error"].split(",")[0], "A Wi-Fi password has 8 to 63 characters")

    def test_only_network_commands_can_be_sent_and_a_refused_one_names_only_its_verb(self):
        with self.assertRaises(ValueError) as caught:
            wifi_join.wifi_scan.Control.request(types.SimpleNamespace(allowed=wifi_join.COMMANDS),
                                                'TERMINATE "secret-password"')
        self.assertEqual(str(caught.exception), "TERMINATE")


if __name__ == "__main__":
    unittest.main()
