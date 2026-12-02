"""Uninstall puts QIDI's firmware back on the boards Valve Oil flashed (installer/runtime/board_restore.py).

Each board's own restore, with its safety checks, readback, and rescue, is covered by its flow's tests; these cover which
boards an uninstall restores, what it does when it can't, and that an unverified write stops it.
"""
from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from installer.runtime import board_restore
from installer.runtime.errors import InstallerError
from installer.runtime.safety import THR_RECOVERY_MARKER
from installer.tests.firmware import harness
from installer.tests.helpers import REPO_ROOT

MAX4 = ("01.01.07.02", "QD_MAX4_SOC_")
SMART5 = ("01.01.02.01", "S5_SOC_")
BOX_CFG = "[mcu mcu_box1]\nserial: /dev/serial/by-id/box1\n\n[mcu mcu_box2]\nserial: /dev/serial/by-id/box2\n"


def manifest(name):
    return json.loads((REPO_ROOT / "firmware" / name).read_text())


THR = manifest("max4-thr-valve-oil-v1.json")["thr"]
MCU = manifest("max4-mcu-valve-oil-v1.json")["mcu"]
BOX = manifest("max4-box-valve-oil-v1.json")["box"]


class UninstallBoardRestoreTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.failures = {}
        self.selected = {}
        for board, name in (("thr", "run_thr_firmware"), ("mcu", "run_mainboard_firmware"),
                            ("box", "run_box_firmware")):
            patcher = mock.patch.object(board_restore, name, side_effect=self.flow(board))
            patcher.start()
            self.addCleanup(patcher.stop)

    def flow(self, board):
        def restore(*, paths, action, confirmed, outcomes=None, **kwargs):
            self.calls.append((board, action, confirmed))
            self.selected[board] = kwargs.get("boxes")
            failure = self.failures.get(board)
            if failure == "unverified":
                (paths.printer_data_root / THR_RECOVERY_MARKER).write_text("{}")
            if failure:
                raise InstallerError(f"{board} was not changed")
            if outcomes is not None:
                outcomes[board] = ("restored", "QIDI stock firmware restored and verified")
            return 0
        return restore

    def printer(self, firmware=MAX4, *, versions, state="standby", boxes=True):
        paths, reporter = harness.printer_home("uninstall-boards-", config={"box.cfg": BOX_CFG} if boxes else {},
                                               firmware=harness.qidi_firmware(*firmware))
        self.queries = []

        def urlopen(url, timeout=0):
            self.queries.append(url)
            status = {"print_stats": {"state": state}, "webhooks": {"state": "ready"},
                      "idle_timeout": {"state": "Idle"}, "heaters": {"available_heaters": ["extruder", "heater_bed"]},
                      "extruder": {"target": 0}, "heater_bed": {"target": 0}}
            status.update({name: {"mcu_version": version} for name, version in versions.items()})
            return io.BytesIO(json.dumps({"result": {"status": status}}).encode())

        return paths, reporter, urlopen

    def restore(self, paths, reporter, urlopen):
        return board_restore.restore_board_firmware(paths=paths, reporter=reporter, urlopen=urlopen,
                                                    resolve_usb=lambda serial: "1-1" if serial else None)

    def test_every_board_on_valve_oils_firmware_gets_qidis_back_without_a_prompt(self):
        paths, reporter, urlopen = self.printer(versions={
            "mcu THR": THR["patched_version"], "mcu": MCU["patched_version"], "mcu mcu_box1": BOX["patched_version"],
            # A Box on its maker's firmware, which Valve Oil never flashed, keeps it.
            "mcu mcu_box2": "KLP_MCU_MKS_V1_1.1.1"})
        self.assertEqual(self.restore(paths, reporter, urlopen), ())
        self.assertEqual(self.selected["box"], [1])
        self.assertEqual(sorted(self.calls), [("box", "restore", True), ("mcu", "restore", True), ("thr", "restore", True)])

    def test_boards_on_qidis_firmware_are_left_alone(self):
        # The Max 4's THR is read anyway, since the earlier build of the fix reported QIDI's version; the Smart 5's
        # isn't, and its mainboard and Boxes' firmware, which Valve Oil doesn't flash, aren't touched either.
        for firmware, expected in ((MAX4, [("thr", "restore", True)]), (SMART5, [])):
            with self.subTest(firmware=firmware):
                self.calls.clear()
                stock = manifest("smart5-thr-valve-oil-v1.json")["thr"]["stock_version"] if firmware == SMART5 \
                    else THR["stock_version"]
                paths, reporter, urlopen = self.printer(firmware, versions={
                    "mcu THR": stock, "mcu": MCU["stock_version"], "mcu mcu_box1": BOX["stock_version"],
                    "mcu mcu_box2": "KLP_MCU_MKS_V1_1.1.1"})
                self.assertEqual(self.restore(paths, reporter, urlopen), ())
                self.assertEqual(self.calls, expected)

    def test_boards_it_cant_read_or_restore_are_named_and_the_uninstall_carries_on(self):
        # Klipper not reporting the boards, as when it's halted on an error.
        paths, reporter, urlopen = self.printer(versions={})
        self.assertEqual(self.restore(paths, reporter, urlopen), ("thr", "mcu"))
        self.assertEqual(self.calls, [])
        self.assertIn("./thr-firmware.sh restore and ./mainboard-firmware.sh restore", reporter.stream.getvalue())
        # A print running: nothing is stopped.
        on_valve_oil = {"mcu THR": THR["patched_version"], "mcu": MCU["patched_version"]}
        paths, reporter, urlopen = self.printer(versions=on_valve_oil, state="printing", boxes=False)
        self.assertEqual(self.restore(paths, reporter, urlopen), ("thr", "mcu"))
        self.assertEqual(self.calls, [])
        # One board that can't be restored without writing to it doesn't keep the others on Valve Oil's firmware.
        self.failures["thr"] = "not-changed"
        paths, reporter, urlopen = self.printer(versions=on_valve_oil, boxes=False)
        self.assertEqual(self.restore(paths, reporter, urlopen), ("thr",))
        self.assertEqual(sorted(board for board, _, _ in self.calls), ["mcu", "thr"])

    def test_an_unverified_write_stops_before_the_next_board(self):
        self.failures["thr"] = "unverified"
        paths, reporter, urlopen = self.printer(versions={
            "mcu THR": THR["patched_version"], "mcu": MCU["patched_version"]}, boxes=False)
        with self.assertRaises(InstallerError):
            self.restore(paths, reporter, urlopen)
        self.assertEqual([board for board, _, _ in self.calls], ["thr"])


if __name__ == "__main__":
    unittest.main()
