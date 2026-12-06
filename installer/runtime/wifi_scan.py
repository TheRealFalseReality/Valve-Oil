"""The Wi-Fi networks the printer sees, for Valve Oil's status service (installer/system/vo_status.py), which runs this
from the installed bundle as root, through systemd-run.

QIDI's firmware runs wpa_supplicant on wlan0 (makerbase-wlan0.service), and QIDI's touchscreen app scans and joins
networks through wpa_supplicant's control socket. This asks the same socket for the network wlan0 is on (STATUS),
starts a scan and waits for it to finish, reads the results (SCAN_RESULTS), and prints them as JSON. It sends no other
command, so it changes no network setting and nothing QIDI's Wi-Fi page reads; a scan while connected doesn't drop the
connection. Access points' hardware addresses are only used to find the current network's signal and are not printed.

Standard library only: it runs with -I -S. Prints {"current": {...} | null, "networks": [...]} and exits 0, or prints
{"error": "..."} and exits 2.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

INTERFACE = "wlan0"
NET_CLASS = Path("/sys/class/net")
CTRL_DIR = Path("/var/run/wpa_supplicant")
REQUEST_TIMEOUT = 5.0
# How long a scan may take before the results wpa_supplicant has are read anyway; a scan of both bands takes 3 to 8 s.
SCAN_WAIT = 15.0
# The commands this sends; anything else would change wpa_supplicant's networks or connection.
COMMANDS = ("STATUS", "ATTACH", "DETACH", "SCAN", "SCAN_RESULTS")
SCAN_DONE = ("CTRL-EVENT-SCAN-RESULTS", "CTRL-EVENT-SCAN-FAILED")
REPLY_BYTES = 65536


class ScanError(Exception):
    pass


class Control:
    """One connection to wpa_supplicant's control socket, as libwpa_client makes it: a datagram socket bound to a
    path of our own, which wpa_supplicant answers."""

    allowed: tuple[str, ...] = COMMANDS

    def __init__(self, path: Path, folder: str, name: str, allowed: tuple[str, ...] = COMMANDS) -> None:
        self.allowed = allowed
        self.local = os.path.join(folder, name)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            self.sock.bind(self.local)
            self.sock.connect(str(path))
        except OSError:
            self.close()
            raise

    def request(self, command: str, timeout: float = REQUEST_TIMEOUT) -> str:
        # Only the command's name is checked and named, so a refused command can't put a password in an error.
        verb = command.split(" ", 1)[0]
        if verb not in self.allowed:
            raise ValueError(verb)
        self.sock.sendall(command.encode("ascii"))
        deadline = time.monotonic() + timeout
        while True:
            reply = self.receive(deadline)
            if reply is None:
                raise ScanError(f"wpa_supplicant didn't answer {command}.")
            if not reply.startswith("<"):  # an event on an attached connection, not the reply
                return reply

    def receive(self, deadline: float) -> str | None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        self.sock.settimeout(remaining)
        try:
            return self.sock.recv(REPLY_BYTES).decode("utf-8", "replace")
        except socket.timeout:
            return None

    def close(self) -> None:
        self.sock.close()
        try:
            os.unlink(self.local)
        except OSError:
            pass


def decode_ssid(text: str) -> str:
    """An SSID as wpa_supplicant prints it (printf_encode: \\\\, \\", \\e, \\n, \\r, \\t, and \\xNN for other bytes),
    as text."""
    out = bytearray()
    raw = text.encode("utf-8", "surrogateescape")
    i = 0
    while i < len(raw):
        c = raw[i]
        if c == 0x5C and i + 1 < len(raw):
            n = raw[i + 1]
            simple = {0x5C: 0x5C, 0x22: 0x22, 0x6E: 0x0A, 0x72: 0x0D, 0x74: 0x09, 0x65: 0x1B}
            if n in simple:
                out.append(simple[n])
                i += 2
                continue
            if n == 0x78 and i + 3 < len(raw):
                try:
                    out.append(int(raw[i + 2:i + 4].decode("ascii"), 16))
                    i += 4
                    continue
                except ValueError:
                    pass
        out.append(c)
        i += 1
    return out.decode("utf-8", "replace")


def security(flags: str) -> str:
    if "EAP" in flags:
        return "enterprise"
    if any(word in flags for word in ("WPA", "RSN", "SAE", "PSK", "OWE")):
        return "wpa"
    if "WEP" in flags:
        return "wep"
    return "open"


def parse_status(reply: str) -> dict:
    fields = {}
    for line in reply.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            fields[key] = value
    return fields


def parse_scan_results(reply: str) -> list[dict]:
    """Each access point in SCAN_RESULTS: bssid, frequency, signal level, flags, and SSID, tab-separated after a
    header line. The SSID is last and printf-encoded, so a tab or colon in it can't split it."""
    found = []
    for line in reply.splitlines()[1:]:
        parts = line.split("\t", 4)
        if len(parts) != 5:
            continue
        bssid, frequency, signal_level, flags, ssid = parts
        name = decode_ssid(ssid)
        if not name or not name.strip("\x00"):
            continue  # a hidden network
        try:
            found.append({"bssid": bssid.lower(), "frequency": int(frequency), "signal": int(signal_level),
                          "security": security(flags), "ssid": name})
        except ValueError:
            continue
    return found


def networks(points: list[dict], status: dict) -> tuple[dict | None, list[dict]]:
    """The current network and every network by name, its strongest access point's signal, strongest first."""
    connected = status.get("wpa_state") == "COMPLETED"
    current_ssid = decode_ssid(status.get("ssid", "")) if connected else ""
    current_bssid = status.get("bssid", "").lower() if connected else ""
    best: dict[str, dict] = {}
    for point in points:
        kept = best.get(point["ssid"])
        if kept is None or point["signal"] > kept["signal"]:
            best[point["ssid"]] = point
    listed = sorted(best.values(), key=lambda point: (-point["signal"], point["ssid"]))
    result = [{"ssid": point["ssid"], "frequency": point["frequency"], "signal": point["signal"],
               "security": point["security"], "current": point["ssid"] == current_ssid} for point in listed]
    current = None
    if current_ssid:
        here = next((point for point in points if point["bssid"] == current_bssid), None) or best.get(current_ssid)
        frequency = status.get("freq")
        current = {"ssid": current_ssid,
                   "frequency": int(frequency) if frequency and frequency.isdigit() else (here or {}).get("frequency"),
                   "signal": here["signal"] if here else None,
                   "security": here["security"] if here else None}
    return current, result


def scan(ctrl_path: Path, wait: float = SCAN_WAIT) -> dict:
    folder = tempfile.mkdtemp(prefix="vo-wifi-")
    try:
        ctrl = Control(ctrl_path, folder, "ctrl")
        try:
            monitor = Control(ctrl_path, folder, "monitor")
            try:
                status = parse_status(ctrl.request("STATUS"))
                if monitor.request("ATTACH").strip() != "OK":
                    raise ScanError("wpa_supplicant didn't report its scans.")
                try:
                    reply = ctrl.request("SCAN").strip()
                    # FAIL-BUSY: a scan is already running, whose results serve as well.
                    if reply not in ("OK", "FAIL-BUSY"):
                        raise ScanError(f"wpa_supplicant didn't start a scan ({reply}).")
                    deadline = time.monotonic() + wait
                    while True:
                        event = monitor.receive(deadline)
                        if event is None or any(done in event for done in SCAN_DONE):
                            break
                finally:
                    try:
                        monitor.request("DETACH")
                    except (OSError, ScanError):
                        pass
                points = parse_scan_results(ctrl.request("SCAN_RESULTS"))
            finally:
                monitor.close()
        finally:
            ctrl.close()
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    current, listed = networks(points, status)
    return {"current": current, "networks": listed}


def main(argv: list[str] | None = None) -> int:
    del argv
    if not (NET_CLASS / INTERFACE).exists():
        result, code = {"error": "This printer has no Wi-Fi adapter."}, 2
    elif not (CTRL_DIR / INTERFACE).exists():
        result, code = {"error": "Wi-Fi is off: wpa_supplicant isn't running on wlan0."}, 2
    else:
        try:
            result, code = scan(CTRL_DIR / INTERFACE), 0
        except (OSError, ScanError) as exc:
            message = str(exc) if isinstance(exc, ScanError) else f"wpa_supplicant couldn't be reached: {exc.strerror or exc}"
            result, code = {"error": message}, 2
    print(json.dumps(result))
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
