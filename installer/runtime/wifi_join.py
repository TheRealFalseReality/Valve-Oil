"""Joins a Wi-Fi network for Valve Oil's status service (installer/system/vo_status.py), which runs this from the
installed bundle as root (systemd-run) and writes {"ssid": "...", "password": "..." | null} to its input.

It works through the control socket of the wpa_supplicant QIDI's firmware runs on wlan0 (makerbase-wlan0.service), as
QIDI's touchscreen app does, and keeps the printer on the network it's on until the new one works:

1. The new network is added beside the saved ones and selected. wpa_supplicant leaves the current network for it.
2. It waits for the connection and for dhcpcd's address on wlan0. A wrong password shows as WRONG_KEY a few seconds
   after the access point is reached; a network that isn't there shows as NETWORK-NOT-FOUND after each scan.
3. If it works, the saved networks are replaced by the new one as network 0, as QIDI's app joins (REMOVE_NETWORK all,
   ADD_NETWORK, ENABLE_NETWORK 0), since QIDI's Wi-Fi switch turns network 0 on. The printer reconnects once more and
   only then is the configuration saved (SAVE_CONFIG).
4. If it doesn't, the new network is removed and the ones that were on are turned back on. Should the printer not get
   back on its network, wpa_supplicant reads the saved configuration again (RECONFIGURE), in the same process, so
   QIDI's app keeps its connection to it.

Nothing is saved until the new network has worked twice, so if this stops part way, a reboot puts the printer back on
the network it was on. The password is only sent to wpa_supplicant, never
printed, and wpa_supplicant logs it only when started with -K, which QIDI's service isn't.

Standard library only: it runs with -I -S. Prints {"outcome": "joined", "ssid", "address"} or {"outcome":
"wrong_password" | "not_found" | "timed_out" | "failed", "ssid", "error", "restored"} and exits 0, or prints {"error":
"..."} and exits 2 when it couldn't start.
"""
from __future__ import annotations

import fcntl
import ipaddress
import json
import shutil
import signal
import socket
import struct
import sys
import tempfile
import time
from pathlib import Path

try:
    from installer.runtime import wifi_scan  # from the repository, in tests
except ImportError:  # run as a script with -I, which leaves the script's folder off the path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import wifi_scan  # type: ignore[no-redef]

INTERFACE = wifi_scan.INTERFACE
CTRL_DIR = wifi_scan.CTRL_DIR
NET_CLASS = wifi_scan.NET_CLASS
COMMANDS = ("ATTACH", "DETACH", "STATUS", "LIST_NETWORKS", "ADD_NETWORK", "SET_NETWORK", "SELECT_NETWORK",
            "ENABLE_NETWORK", "REMOVE_NETWORK", "REASSOCIATE", "RECONFIGURE", "SAVE_CONFIG")
# Reaching an access point takes 4 to 15 seconds, as wpa_supplicant scans first; a wrong password is known about 4
# seconds after it's reached. NETWORK-NOT-FOUND comes after each scan, about every 9 seconds.
CONNECT_WAIT = 45.0
NOT_FOUND_SCANS = 3
# dhcpcd had an address 5 to 7 seconds after each connection on a Max 4.
ADDRESS_WAIT = 30.0
RESTORE_WAIT = 60.0
# How often the waits look again when nothing has happened.
POLL = 0.25
SSID_BYTES = 32

OUTCOME_ERRORS = {
    "wrong_password": "The network didn't accept the password.",
    "not_found": "The printer couldn't find the network.",
    "timed_out": "The printer didn't connect to the network in time.",
    "no_address": "The printer connected to the network but didn't get an address from it.",
    "failed": "The network couldn't be joined.",
}


class Stopped(Exception):
    pass


class JoinError(Exception):
    pass


def check_request(request: object) -> tuple[str, str | None]:
    """The SSID and password from the status service; JoinError when they can't be a network wpa_supplicant joins."""
    if not isinstance(request, dict):
        raise JoinError("Expected {\"ssid\": \"...\", \"password\": \"...\"}.")
    ssid, password = request.get("ssid"), request.get("password")
    if not isinstance(ssid, str) or not ssid or len(ssid.encode("utf-8")) > SSID_BYTES:
        raise JoinError("A network name has 1 to 32 bytes.")
    if password is not None and (not isinstance(password, str) or wifi_password_problem(password)):
        raise JoinError(wifi_password_problem(password if isinstance(password, str) else ""))
    return ssid, password


def wifi_password_problem(password: str) -> str | None:
    """Why `password` can't be a WPA password: 8 to 63 printable ASCII characters, or 64 hexadecimal digits."""
    if len(password) == 64 and all(c in "0123456789abcdefABCDEF" for c in password):
        return None
    if not 8 <= len(password) <= 63 or not all(" " <= c <= "~" for c in password):
        return "A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only."
    return None


def ipv4(name: str = INTERFACE) -> str | None:
    """wlan0's IPv4 address, unless it's one the printer gave itself (169.254.x.x)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            packed = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack("256s", name.encode("ascii")[:15]))
    except OSError:
        return None
    address = socket.inet_ntoa(packed[20:24])
    return None if ipaddress.ip_address(address).is_link_local else address


class Join:
    def __init__(self, ctrl_path: Path, folder: str, *, address=ipv4, clock=time.monotonic, sleep=time.sleep) -> None:
        self.address = address
        self.clock, self.sleep = clock, sleep
        self.ctrl = wifi_scan.Control(ctrl_path, folder, "ctrl", COMMANDS)
        self.monitor = wifi_scan.Control(ctrl_path, folder, "monitor", COMMANDS)
        self.replaced = False
        if self.monitor.request("ATTACH").strip() != "OK":
            raise JoinError("wpa_supplicant didn't report its connections.")

    def close(self) -> None:
        try:
            self.monitor.request("DETACH")
        except (OSError, wifi_scan.ScanError):
            pass
        for control in (self.monitor, self.ctrl):
            control.close()

    def ok(self, command: str) -> str:
        reply = self.ctrl.request(command).strip()
        if reply.startswith("FAIL") or reply.startswith("UNKNOWN"):
            raise JoinError(f"wpa_supplicant refused {command.split(' ', 1)[0]}.")
        return reply

    def networks(self) -> list[tuple[str, str, str]]:
        """Each saved network's id, SSID, and flags."""
        rows = []
        for line in self.ctrl.request("LIST_NETWORKS").splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) >= 4 and parts[0].isdigit():
                rows.append((parts[0], wifi_scan.decode_ssid(parts[1]), parts[3]))
        return rows

    def status(self) -> dict:
        return wifi_scan.parse_status(self.ctrl.request("STATUS"))

    def event(self) -> str | None:
        """The next event wpa_supplicant has sent, or None when there's none yet."""
        return self.monitor.receive(time.monotonic() + 0.001)

    def drain(self) -> None:
        while self.event() is not None:
            pass

    def add(self, ssid: str, password: str | None) -> str:
        network = self.ok("ADD_NETWORK")
        if not network.isdigit():
            raise JoinError("wpa_supplicant didn't add the network.")
        # An SSID in hexadecimal can't be misread whatever bytes it has.
        self.ok(f"SET_NETWORK {network} ssid {ssid.encode('utf-8').hex()}")
        if password is None:
            self.ok(f"SET_NETWORK {network} key_mgmt NONE")
        elif len(password) == 64:
            self.ok(f"SET_NETWORK {network} psk {password}")
        else:
            self.ok(f'SET_NETWORK {network} psk "{password}"')
        return network

    def wait_connected(self, network: str) -> str:
        """'connected', or the outcome that ended the wait."""
        deadline = self.clock() + CONNECT_WAIT
        not_found = 0
        while True:
            event = self.event()
            if event is None:
                if self.clock() < deadline:
                    self.sleep(POLL)
                    continue
                state = self.status()
                return "connected" if state.get("wpa_state") == "COMPLETED" and state.get("id") == network \
                    else "timed_out"
            if "CTRL-EVENT-CONNECTED" in event and f"[id={network} " in event:
                return "connected"
            if "CTRL-EVENT-SSID-TEMP-DISABLED" in event and f"id={network} " in event and "WRONG_KEY" in event:
                return "wrong_password"
            if "CTRL-EVENT-NETWORK-NOT-FOUND" in event:
                not_found += 1
                if not_found >= NOT_FOUND_SCANS:
                    return "not_found"

    def wait_address(self) -> str | None:
        deadline = self.clock() + ADDRESS_WAIT
        while True:
            address = self.address()
            if address is not None or self.clock() >= deadline:
                return address
            self.sleep(POLL)

    def connect(self, network: str) -> tuple[str, str | None]:
        self.drain()
        self.ok(f"SELECT_NETWORK {network}")
        outcome = self.wait_connected(network)
        if outcome != "connected":
            return outcome, None
        address = self.wait_address()
        return ("connected", address) if address else ("no_address", None)

    def run(self, ssid: str, password: str | None) -> dict:
        before = self.networks()
        enabled = [network for network, _, flags in before if "[DISABLED]" not in flags]
        was = self.status()
        was_connected = was.get("wpa_state") == "COMPLETED"
        added = None
        finished = False
        try:
            added = self.add(ssid, password)
            outcome, address = self.connect(added)
            if outcome == "connected":
                # It works: the saved networks become the new one alone, as network 0.
                self.replaced = True
                self.ok("REMOVE_NETWORK all")
                added = None
                network = self.add(ssid, password)
                outcome, address = self.connect(network)
                if outcome == "connected":
                    self.ok("SAVE_CONFIG")
                    finished = True
                    return {"outcome": "joined", "ssid": ssid, "address": address}
                outcome = "failed"
            restored = self.restore(added, enabled, was if was_connected else None)
            finished = True
            return {"outcome": outcome, "ssid": ssid, "error": OUTCOME_ERRORS.get(outcome, OUTCOME_ERRORS["failed"]),
                    "restored": restored}
        finally:
            if not finished:
                self.restore(added, enabled, was if was_connected else None)

    def restore(self, added: str | None, enabled: list[str], was: dict | None) -> bool:
        """Puts back the networks that were on; whether the printer is back on the one it was on, or, when it was on
        none, whether they're back as they were."""
        if not self.replaced:
            try:
                if added is not None:
                    self.ctrl.request(f"REMOVE_NETWORK {added}")
                for network in enabled:
                    self.ctrl.request(f"ENABLE_NETWORK {network}")
                if was is None:
                    return True
                self.drain()
                self.ctrl.request("REASSOCIATE")
                if self.back_on(was):
                    return True
            except (OSError, wifi_scan.ScanError):
                pass
        # wpa_supplicant reads the saved configuration again, which nothing here changed.
        try:
            self.ctrl.request("RECONFIGURE")
            return True if was is None else self.back_on(was)
        except (OSError, wifi_scan.ScanError):
            return False

    def back_on(self, was: dict) -> bool:
        deadline = self.clock() + RESTORE_WAIT
        while True:
            state = self.status()
            if state.get("wpa_state") == "COMPLETED" and state.get("ssid") == was.get("ssid") and self.address():
                return True
            if self.clock() >= deadline:
                return False
            self.sleep(POLL)


def stop(signum, frame) -> None:
    raise Stopped()


def main(argv: list[str] | None = None) -> int:
    del argv
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    try:
        ssid, password = check_request(json.loads(sys.stdin.readline() or "null"))
    except ValueError:
        result, code = {"error": "Expected {\"ssid\": \"...\", \"password\": \"...\"}."}, 2
    except JoinError as exc:
        result, code = {"error": str(exc)}, 2
    else:
        if not (NET_CLASS / INTERFACE).exists():
            result, code = {"error": "This printer has no Wi-Fi adapter."}, 2
        elif not (CTRL_DIR / INTERFACE).exists():
            result, code = {"error": "Wi-Fi is off: wpa_supplicant isn't running on wlan0."}, 2
        else:
            folder = tempfile.mkdtemp(prefix="vo-wifi-join-")
            join = None
            try:
                join = Join(CTRL_DIR / INTERFACE, folder)
                result, code = join.run(ssid, password), 0
            except (OSError, wifi_scan.ScanError, JoinError, Stopped) as exc:
                message = str(exc) if isinstance(exc, (wifi_scan.ScanError, JoinError)) else "The join stopped."
                result, code = {"outcome": "failed", "ssid": ssid, "error": message}, 0 if join else 2
            finally:
                if join is not None:
                    join.close()
                shutil.rmtree(folder, ignore_errors=True)
    try:
        print(json.dumps(result), flush=True)
    except OSError:
        pass  # the status service went away; what happened is in wpa_supplicant's state
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
