"""Uninstall's board step: QIDI's firmware back on every board Valve Oil flashes, as `thr-firmware.sh restore`,
`mainboard-firmware.sh restore`, and `box-firmware.sh restore` do, without their FLASH prompt.

It runs before the uninstall changes anything else, while Klipper and Valve Oil's tools are as the install left them. A
board it can't restore without writing to it (no copy of QIDI's image, Klipper not ready, a board it doesn't recognize)
keeps its firmware, and the uninstall carries on and names the command that restores it. A write that wasn't verified
leaves its record and stops the uninstall, with nothing else changed, until the board's rescue has run.
"""
from __future__ import annotations

import subprocess
import time
import urllib.request

from .board_firmware import board_names, reported_versions
from .board_images import installed_printer, load_board_manifest, managed_boards
from .box_firmware import discover_boxes, run_box_firmware, usb_path_for_serial
from .errors import InstallerError
from .mainboard_firmware import run_mainboard_firmware
from .safety import BOX_RECOVERY_MARKER, MAINBOARD_RECOVERY_MARKER, THR_RECOVERY_MARKER
from .thr_firmware import check_thr_printer_ready, run_thr_firmware

LABELS = {"thr": "THR", "mcu": "Mainboard", "box": "USB Box firmware"}
COMMANDS = {"thr": "./thr-firmware.sh restore", "mcu": "./mainboard-firmware.sh restore",
            "box": "./box-firmware.sh restore"}
RECORDS = (THR_RECOVERY_MARKER, MAINBOARD_RECOVERY_MARKER, BOX_RECOVERY_MARKER)
SUBJECT = "Putting QIDI's board firmware back"


def restore_board_firmware(*, paths, reporter, input_stream=None, environ=None, run=subprocess.run,
                           urlopen=urllib.request.urlopen, sleep=time.sleep, clock=time.monotonic,
                           resolve_usb=usb_path_for_serial) -> tuple[str, ...]:
    """Put QIDI's firmware back on the THR, the mainboard, and the USB Boxes this release manages on the printer.
    Returns the boards ("thr", "mcu", "box") left on other firmware. Raises when a write wasn't verified."""
    env = {} if environ is None else environ
    try:
        _, printer, _ = installed_printer(paths)
    except InstallerError as exc:
        reporter.line("Board firmware was not checked. " + exc.message)
        return ()
    managed = managed_boards(paths.bundle_root, printer)
    if not managed:
        return ()
    boxes = discover_boxes(paths, resolve_usb=resolve_usb) if "box" in managed else []
    names = board_names(paths, printer, boxes)
    versions = reported_versions(paths, names, urlopen)
    specs = {board: load_board_manifest(paths.bundle_root, board, printer)[board] for board in managed}
    reported = {"thr": [versions.get("thr")], "mcu": [versions.get("mcu")],
                "box": [versions.get(f"box{box.number}") for box in boxes]}
    unread = [board for board in managed if None in reported[board] and board != "box"]
    wanted = [board for board in managed if board not in unread and _needs_restore(board, reported[board], specs[board])]
    if unread:
        # Klipper isn't reporting the board (not ready, or halted on an error, which an uninstall allows).
        reporter.line(", ".join(LABELS[board] for board in unread) + " didn't report its firmware to Klipper, so it "
                      "was not checked.")
    if not wanted:
        return _left(reporter, unread) if unread else ()
    seams = dict(environ=env, input_stream=input_stream, run=run, urlopen=urlopen, sleep=sleep, clock=clock)
    try:
        check_thr_printer_ready(paths, urlopen=urlopen, subject=SUBJECT)
    except InstallerError as exc:
        return _left(reporter, wanted + unread, exc.message)

    reporter.line("Putting QIDI's firmware back on the boards Valve Oil flashed. Keep the printer powered on; "
                  "Klipper and the touchscreen stop and start again for each board.")
    left = []
    for board in wanted:
        outcomes = {}
        try:
            if board == "thr":
                ok = run_thr_firmware(paths=paths, reporter=reporter, action="restore", confirmed=True, **seams) == 0
            elif board == "mcu":
                run_mainboard_firmware(paths=paths, reporter=reporter, action="restore", confirmed=True,
                                       outcomes=outcomes, **seams)
                ok = all(kind in ("current", "restored") for kind, _ in outcomes.values())
            else:
                # Only the Boxes on Valve Oil's firmware; a Box on its maker's firmware stays on it.
                numbers = [box.number for box in boxes if _valve_oil_version(versions.get(f"box{box.number}"), specs["box"])]
                run_box_firmware(paths=paths, reporter=reporter, action="restore", boxes=numbers, confirmed=True,
                                 outcomes=outcomes, resolve_usb=resolve_usb, **seams)
                ok = all(kind in ("current", "restored") for kind, _ in outcomes.values())
        except InstallerError as exc:
            if any((paths.printer_data_root / record).exists() for record in RECORDS):
                raise  # the write wasn't verified; its rescue comes first
            reporter.line(f"{LABELS[board]}: QIDI's firmware was not put back. {exc.message}")
            ok = False
        if not ok:
            left.append(board)
    left += unread
    return _left(reporter, left) if left else ()


def _needs_restore(board, versions, spec) -> bool:
    """Whether the board may run firmware Valve Oil built: by the version it reports, this release's or an earlier
    build's. On the Max 4 the earlier THR build reported QIDI's version, so thr-firmware.sh reads that board. Anything
    else, such as QIDI's own images or a Box's maker firmware, is left as it is."""
    return any(_valve_oil_version(version, spec) for version in versions)


def _valve_oil_version(version, spec) -> bool:
    return version is not None and version in {spec["patched_version"],
                                               *(entry["version"] for entry in spec.get("superseded", ()))}


def _left(reporter, boards, reason=None) -> tuple[str, ...]:
    if reason is not None:
        reporter.line("QIDI's board firmware was not put back. " + reason)
    reporter.line("Board firmware left as it is: " + ", ".join(LABELS[board] for board in boards) + ". To put QIDI's "
                  "firmware back later, run " + " and ".join(COMMANDS[board] for board in boards) + " from ~/valve-oil.")
    return tuple(boards)
