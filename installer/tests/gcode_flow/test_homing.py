"""Homing through Valve Oil's homing_override, on every printer."""
from __future__ import annotations

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup


class HomingTests(checks.FlowTestCase):
    def test_an_xy_home_keeps_the_bed_mesh_and_a_z_home_clears_it(self):
        """Homing X and Y on a paused print, as the step-loss monitor asks after a slip, cleared the print's mesh, and
        the resumed print ran flat over a bed that isn't (a Max 4 on 2026-11-28). The mesh is measured from Z's zero,
        so only a home that includes Z clears it."""
        for printer_id in FIRMWARE:
            for axes, kept in (("X Y", True), ("X", True), ("Y", True), ("Z", False), ("", False)):
                with self.subTest(printer=printer_id, axes=axes or "all"):
                    printer = FlowPrinter(printer_id, box=BoxSetup())
                    printer.idle()
                    printer.command("BED_MESH_PROFILE LOAD=kamp")
                    printer.command(("G28 " + axes).strip())
                    self.assertEqual(printer.status("bed_mesh")["profile_name"], "kamp" if kept else "")
                    checks.assert_no_errors(self, printer)
