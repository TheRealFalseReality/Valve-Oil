#!/usr/bin/env python3
"""Check the repository's identifiers: none that must not be published, and Valve Oil's own named VO.

Must not be published:
- A Klipper board's USB serial (`usb-Klipper_<chip>_<hex id>-if00`) or CAN bus UUID copied from a real printer.
- config/MCU_ID.cfg and config/box.cfg, which QIDI writes on each printer: every by-id serial is REDACTED.
- Kevin O'Connor's address outside the upstream Klipper GPL copyright headers that carry it.

Valve Oil's names (VO_, _VO_, vo_, vo-; never TLTG, the project's earlier name):
- A [gcode_macro] in installer/klipper/ is VO_ or _VO_, or replaces one of QIDI's macros or Klipper's commands.
- A command a module in installer/klipper/extras/ registers is VO_ or _VO_, or replaces QIDI's or Klipper's.
- A variable installer/klipper/ saves with SAVE_VARIABLE is vo_, or is one of QIDI's.
- A systemd unit the installer names is vo-, or is QIDI's or the system's (SYSTEM_UNITS).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

USB_SERIAL = re.compile(r"usb-Klipper_[\w.-]*?_([0-9A-Fa-f]{12,})-if\d+")
CANBUS_UUID = re.compile(r"canbus_uuid\s*[:=]\s*[0-9A-Fa-f]{12}\b")
KLIPPER_EMAIL = "kevin" + "@koconnor.net"  # split so this file doesn't hold the address
KLIPPER_COPYRIGHT = re.compile(r"^\s*(?:#|//)\s*Copyright \(C\) [\d, -]+\s+Kevin O'Connor <%s>\s*$"
                               % re.escape(KLIPPER_EMAIL))
REDACTED_FILES = ("config/MCU_ID.cfg", "config/box.cfg")
BY_ID_SERIAL = re.compile(r"^\s*serial\s*[:=]\s*(/dev/serial/by-id/\S+)")

VO_NAME = re.compile(r"^_?vo_", re.IGNORECASE)
MACRO = re.compile(r"^\[gcode_macro ([^\]\s]+)\]", re.MULTILINE)
REGISTERED = re.compile(r"register_command\(\s*[\"']([A-Za-z0-9_.]+)[\"']")
SAVED = re.compile(r"\bSAVE_VARIABLE VARIABLE=([A-Za-z_]\w*)\b")
UNIT = re.compile(r"(?<![\w.{}%-])([a-z][\w@-]*(?:\.\d+)?)\.(?:service|timer)\b")
STRING = re.compile(r"\"[^\"\n]*\"|'[^'\n]*'")
# Slicer packs already in operators' profiles call these, so they keep their names.
SLICER_MACROS = {
    "OPTIMIZED_CUT_FILAMENT", "OPTIMIZED_END_NOZZLE_COOLDOWN_START", "OPTIMIZED_END_PRINT_FILAMENT_PREP",
    "OPTIMIZED_END_STAGED_NOZZLE_WIPE", "OPTIMIZED_MOVE_TO_TRASH", "OPTIMIZED_PRINT_START_HOME",
    "OPTIMIZED_START_PRINT_FILAMENT_PREP",
}
# Commands QIDI's compiled modules register, so they're in no source here (openspec/observations/qidi-platform.md).
QIDI_COMPILED_COMMANDS = {"RESET_MOTOR_POSITION_ERROR"}
# QIDI's and the system's units, and the tltg- units earlier releases installed, which the installer removes.
SYSTEM_UNITS = {
    "algo_app", "cpufrequtils", "crowsnest", "irqbalance", "klipper", "makerbase-webcam", "makerbase-wlan0",
    "moonraker", "nginx", "qidi-client", "qidi-tuning", "rockchip", "usbdevice", "systemd-journald", "systemd-udev-trigger",
}
EARLIER_UNITS = {
    "tltg-addons", "tltg-boot-animation", "tltg-box-monitor", "tltg-firmware-update", "tltg-optimized-auto-update",
    "tltg-remote-screen", "tltg-status", "tltg-zram-swap",
}


def repository_files() -> list[str]:
    listed = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                            cwd=REPO_ROOT, check=True, capture_output=True, text=True).stdout
    return sorted(path for path in listed.split("\0") if path and (REPO_ROOT / path).is_file())


def read(paths: list[str]) -> dict[str, str]:
    return {path: (REPO_ROOT / path).read_text(encoding="utf-8", errors="replace") for path in paths}


def line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def naming_failures(paths: list[str]) -> list[str]:
    """Valve Oil's macros, commands, saved variables, and units that aren't named VO and replace nothing of QIDI's."""
    upstream = read([p for p in paths if p.startswith(("klipper/", "installer/klipper/qidi/", "installer/stock/",
                                                       "config/")) and p.endswith((".py", ".cfg"))])
    existing = set(QIDI_COMPILED_COMMANDS)
    for text in upstream.values():
        existing |= {name.upper() for name in MACRO.findall(text)} | set(REGISTERED.findall(text))
    qidi_text = "\n".join(text for path, text in upstream.items() if not path.startswith("klipper/"))
    ours = read([p for p in paths if p.startswith("installer/klipper/") and not p.startswith("installer/klipper/qidi/")
                 and p.endswith((".py", ".cfg"))])
    failures = []
    for path, text in ours.items():
        for kind, pattern in (("macro", MACRO), ("command", REGISTERED)):
            for match in pattern.finditer(text):
                name = match.group(1)
                if VO_NAME.match(name) or name.upper() in existing or name.upper() in SLICER_MACROS:
                    continue
                failures.append(f"{path}:{line_of(text, match.start())}: the {kind} {name} replaces nothing of "
                                f"QIDI's or Klipper's; name it VO_{name.upper()}, or _VO_{name.upper()} when only "
                                "macros call it")
        for match in SAVED.finditer(text):
            name = match.group(1)
            if name.startswith("vo_") or re.search(rf"\b{name}\b", qidi_text):
                continue
            failures.append(f"{path}:{line_of(text, match.start())}: the saved variable {name} isn't QIDI's; "
                            f"name it vo_{name}")
    installer = read([p for p in paths if p.startswith(("installer/runtime/", "installer/release/"))
                      and "/vendor/" not in p and p.endswith((".py", ".sh"))])
    for path, text in installer.items():
        # In Python, unit names are strings; `item.service` is an attribute.
        spans = [m for m in STRING.finditer(text)] if path.endswith(".py") else [re.match(r"(?s).*", text)]
        for match in (unit for span in spans for unit in UNIT.finditer(text, span.start(), span.end())):
            unit = match.group(1)
            if unit.startswith("vo-") or unit in SYSTEM_UNITS or unit in EARLIER_UNITS or "{" in unit:
                continue
            failures.append(f"{path}:{line_of(text, match.start())}: the systemd unit {unit} isn't named vo-. "
                            "Name Valve Oil's units vo-<name>; if it's QIDI's or the system's, add it to SYSTEM_UNITS "
                            "in scripts/check_identifiers.py")
    return failures


def main() -> int:
    failures: list[str] = []
    for path in repository_files():
        data = (REPO_ROOT / path).read_bytes()
        if b"\0" in data[:8192]:
            continue
        for number, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
            if USB_SERIAL.search(line) or CANBUS_UUID.search(line):
                failures.append(f"{path}:{number}: a board's serial or CAN UUID; replace the id with REDACTED")
            if KLIPPER_EMAIL in line and not KLIPPER_COPYRIGHT.match(line):
                failures.append(f"{path}:{number}: {KLIPPER_EMAIL} belongs only in Klipper's GPL copyright header")
            if path in REDACTED_FILES:
                match = BY_ID_SERIAL.match(line)
                if match and "REDACTED" not in match.group(1):
                    failures.append(f"{path}:{number}: replace the board's id in {match.group(1)} with REDACTED")
    names = naming_failures(repository_files())
    if failures:
        print("Identifiers that must not be published:", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
    if names:
        print("Names that aren't Valve Oil's (VO_, _VO_, vo_, vo-):", file=sys.stderr)
        for failure in names:
            print(f"  {failure}", file=sys.stderr)
    if failures or names:
        return 1
    print("no hardware identifiers or personal addresses found, and Valve Oil's names are VO")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
