"""A print's start from the slicer packs' start G-code on an idle, cold printer, through Valve Oil's print start
macros, on every printer: homing, heating, leveling, meshing, priming, and the Box's part in it."""
from __future__ import annotations

import itertools
import unittest

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

FIRST_LAYER_MIN_Y = 140.
# A bed mesh saved by a name Valve Oil UI has to quote.
SAVED_MESH = 'cold "PEI" plate'
# The name as VO_PRINT_CHOICE takes it.
MESH_PARAM = 'MESH_PROFILE="cold \\"PEI\\" plate"'


class PrintStartTests(checks.FlowTestCase):
    def started(self, printer_id, slicer_name, box, tool=0):
        printer = FlowPrinter(printer_id, box=box)
        printer.set_filament_detected(True)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()] * 8, tool=tool)
        printer.print_file(job.text)
        return printer, job

    def assert_primes_only_on_the_prime_line(self, printer, job):
        """Before the first part's first move, filament leaves the nozzle only on the prime line, drawn on the first
        layer in front of the print, or at the chute."""
        last = printer.moves_from_line(job.change_lines)
        for move, out in checks.pushed_out(printer.toolhead.moves[:last]):
            if out <= .01 or checks.at_chute(printer, move.end[:2]):
                continue
            x, y, z = move.end[:3]
            self.assertTrue(z <= .3 and y <= FIRST_LAYER_MIN_Y - 5,
                            f"{out:.1f} mm left the nozzle at X{x:g} Y{y:g} Z{z:g} ({' > '.join(move.stack)})")

    def assert_z_homes_after_leveling(self, printer):
        """Z_TILT_ADJUST moves the Z motors against each other, so Z=0 is no longer where Z homed, and Klipper's docs
        home Z again before the mesh. Valve Oil's re-home never ran from March to November 2026: Klipper ran
        _VO_G29_HOME_Z_OR_FULL as _VO_G29, and QIDI's Klipper ignores unknown commands without a word."""
        names = [command.name for command in printer.trace]
        self.assertEqual("Z_TILT_ADJUST" in names, printer.lookup_object("z_tilt", None) is not None)
        if "Z_TILT_ADJUST" not in names:
            return
        tilt = max(i for i, name in enumerate(names) if name == "Z_TILT_ADJUST")
        mesh = next(i for i in range(tilt, len(names)) if names[i] in ("BED_MESH_CALIBRATE", "BED_MESH_PROFILE"))
        self.assertTrue(any(command.name == "G28" and "Z" in command.line.upper().split()[1:]
                            for command in printer.trace[tilt:mesh]))

    def test_a_print_starts_primes_in_front_and_prints(self):
        """Print start with no Box, and with the Box off, homes, heats the bed and nozzle, levels and meshes, draws
        the prime line, and hands over to the print with the nozzle at the first layer's temperature."""
        boxes = (("no Box", BoxSetup()),
                 ("Box off", BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot="slot0")))
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                for name, box in boxes:
                    with self.subTest(printer=printer_id, slicer=slicer_name, box=name):
                        printer, job = self.started(printer_id, slicer_name, box)
                        checks.assert_no_errors(self, printer)
                        self.assertEqual(printer.status("print_stats")["state"], "complete")
                        self.assertEqual(printer.status("toolhead")["homed_axes"], "xyz")
                        self.assertEqual(printer.status("extruder")["target"], slicer.Filament().temperature)
                        self.assertEqual(printer.status("heater_bed")["target"], 60.)
                        self.assert_primes_only_on_the_prime_line(printer, job)
                        self.assert_z_homes_after_leveling(printer)
                        checks.assert_rear_moves_around_the_chute(self, printer)

    def test_a_print_on_a_tool_with_no_box_slot_prints_from_the_external_spool(self):
        """QIDI's BOX_PRINT_START looks up the start tool's slot with no default, so a print starting on T4 with one
        Box shut Klipper down with "Unknown config object 'box_stepper slot4'" (three OrcaSlicer prints, operator
        klippy.log, 2026-11-17). Valve Oil turns Use QIDI Box off for that print, as the touchscreen does for the
        external spool, and says so."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
                printer, job = self.started(printer_id, "orca", box, tool=4)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["enable_box"], 0)
                self.assertTrue(any("T4 has no QIDI Box slot" in line for line in printer.responses.lines))

    def test_use_qidi_box_on_with_no_box_attached_prints_from_the_external_spool(self):
        """A Max 4 on 01.01.07.02 with no Box attached and Use QIDI Box on paused right after print start's bed mesh
        with QDE_004_029: the start G-code's T0 ran QIDI's RS-485 tool change, which QIDI picks from saved enable_box
        alone (operator klippy.log, 2026-12-01). What turned enable_box on there is unknown. With no Box attached,
        print start turns it off, the print uses the external spool, and it stays off after the print, so the
        touchscreen doesn't show the Box on between prints. A marker left from an earlier print that turned the Box
        off for a tool with no slot is cleared, so the end doesn't turn it back on either."""
        end = "OPTIMIZED_END_PRINT_FILAMENT_PREP T=0\nOPTIMIZED_END_NOZZLE_COOLDOWN_START EXHAUST_SPEED=0\n"
        box_off = "_VO_SAVE_VARIABLE_BASE VARIABLE=enable_box VALUE=0"
        for printer_id in FIRMWARE:
            for slicer_name, marker in itertools.product(slicer.PACKS, (0, 1)):
                with self.subTest(printer=printer_id, slicer=slicer_name, marker=marker):
                    printer = FlowPrinter(printer_id, box=BoxSetup(enable_box=1),
                                          variables={"vo_box_off_for_external_tool": marker})
                    printer.set_filament_detected(True)
                    job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
                    printer.print_file(job.text + "\n" + end)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    lines = [c.line for c in printer.trace]
                    self.assertLess(lines.index(box_off), lines.index("T_MANAGER T=0"))
                    self.assertNotIn("BOX_PRINT_START", [c.name for c in printer.trace])
                    self.assertTrue(any("No QIDI Box is attached" in line for line in printer.responses.lines))
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    self.assertEqual(printer.variables()["enable_box"], 0)
                    self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_a_start_on_a_box_slot_turns_use_qidi_box_back_on(self):
        """Print start turned Use QIDI Box off for a tool with no Box slot, and a cancel skipped the end that turns
        it back on. The next print start on a Box slot turns it back on and loads the tool's slot."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=0, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
                printer = FlowPrinter(printer_id, box=box, variables={"vo_box_off_for_external_tool": 1})
                printer.set_filament_detected(True)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                printer.print_file(job.text)
                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertTrue(any(c.name == "BOX_PRINT_START" for c in printer.trace))
                self.assertEqual(printer.variables()["enable_box"], 1)
                self.assertEqual(printer.variables()["vo_box_off_for_external_tool"], 0)

    def test_a_box_print_start_loads_the_tools_slot_at_the_chute(self):
        """QIDI's BOX_PRINT_START gets the start tool's slot to the toolhead: nothing to do but re-arm it when it's
        already there, a load when nothing is loaded, and a cut and unload first when another slot is. Everything it
        and Valve Oil's print start push out has to go into the chute or onto the prime line."""
        one_slot = dict(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0)
        # Keep filament loaded between prints, with the last print's tool, slot, and filament still at the toolhead:
        # the start reuses it without QIDI's BOX_PRINT_START.
        kept = {"vo_keep_loaded_between_prints": 1, "retained_tool_ready": 1, "retained_slot": "slot0",
                "slot_sync": "slot0", "filament_slot0": "QFA94", "retained_filament_id": "QFA94",
                "vendor_slot0": 1, "retained_vendor_id": 1}
        cases = (
            ("its slot loaded", BoxSetup(**one_slot), True, 0, {}),
            ("nothing loaded", BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot16", hub=None),
             False, 0, {}),
            ("another slot loaded", BoxSetup(boxes=1, enable_box=1, tools={0: "slot0", 1: "slot1"},
                                             loaded_slot="slot1", current_tool=1), True, 1, {}),
            ("kept loaded from the last print", BoxSetup(**one_slot), True, 0, kept),
        )
        for printer_id in FIRMWARE:
            for name, box, toolhead, cuts, variables in cases:
                with self.subTest(printer=printer_id, case=name):
                    printer = FlowPrinter(printer_id, box=box, variables=variables)
                    printer.set_filament_detected(toolhead)
                    job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()] * 2, tool=0)
                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                    self.assertEqual(any(c.name == "BOX_PRINT_START" for c in printer.trace), not variables)
                    self.assertEqual(checks.cuts(printer), cuts)
                    self.assert_primes_only_on_the_prime_line(printer, job)
                    self.assert_z_homes_after_leveling(printer)
                    checks.assert_rear_moves_around_the_chute(self, printer)

    def chosen_start(self, printer_id, slicer_name, choice):
        """A print started as Valve Oil UI's print dialog starts it: the choice for the file, then the file."""
        printer = FlowPrinter(printer_id, box=BoxSetup(), saved_meshes=(SAVED_MESH,))
        printer.set_filament_detected(True)
        job = slicer.print_from_start(slicer_name, printer_id, filaments=[slicer.Filament()], tool=0)
        if choice:
            printer.command("VO_PRINT_CHOICE " + choice)
        printer.print_file(job.text)
        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        return printer, job

    @staticmethod
    def polar_cooler_turned_on(printer):
        return any(c.name == "SET_PIN" and "PIN=polar_cooler" in c.line and "VALUE=1" in c.line
                   for c in printer.trace)

    def assert_uses_the_settings(self, printer):
        """The print start calibrates an adaptive mesh (vo_start_bed_mesh_profile unset) and, on a printer with a
        polar cooler, OrcaSlicer's start G-code turns it on."""
        names = [c.name for c in printer.trace]
        self.assertIn("BED_MESH_CALIBRATE", names)
        self.assertNotIn("BED_MESH_PROFILE", names)
        if printer.lookup_object("output_pin polar_cooler", None) is not None:
            self.assertTrue(self.polar_cooler_turned_on(printer))

    def test_a_mesh_and_polar_cooler_chosen_for_one_print_apply_to_that_print_only(self):
        """Valve Oil UI's print dialog chooses the bed mesh and the polar cooler for the print it starts. That print
        loads the chosen mesh, by a name that needs quoting, and keeps the polar cooler off although OrcaSlicer's
        start G-code turns it on; the printer's settings don't change, and the file's next print, as from a slicer,
        uses them."""
        for printer_id in FIRMWARE:
            for slicer_name in slicer.PACKS:
                with self.subTest(printer=printer_id, slicer=slicer_name):
                    probe = FlowPrinter(printer_id, box=BoxSetup())
                    polar = probe.lookup_object("output_pin polar_cooler", None) is not None
                    choice = "FILE=job.gcode " + MESH_PARAM + (" POLAR_COOLER=0" if polar else "")
                    printer, job = self.chosen_start(printer_id, slicer_name, choice)
                    names = [c.name for c in printer.trace]
                    self.assertNotIn("BED_MESH_CALIBRATE", names)
                    self.assertEqual(printer.status("bed_mesh")["profile_name"], SAVED_MESH)
                    self.assertFalse(self.polar_cooler_turned_on(printer))
                    if polar and slicer_name == "orca":
                        self.assertTrue(any("Polar cooler left off, as chosen for this print" in line
                                            for line in printer.responses.lines))
                    self.assertNotIn("vo_start_bed_mesh_profile", printer.variables())
                    self.assertEqual(printer.variables().get("enable_polar_cooler"),
                                     probe.variables().get("enable_polar_cooler"))
                    self.assert_primes_only_on_the_prime_line(printer, job)

                    printer.print_file(job.text)
                    checks.assert_no_errors(self, printer)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    if slicer_name == "orca":
                        self.assert_uses_the_settings(printer)
                    else:
                        self.assertIn("BED_MESH_CALIBRATE", [c.name for c in printer.trace])

    def test_a_polar_cooler_chosen_on_runs_for_a_file_that_leaves_it_off(self):
        """Valve Oil's QIDI Studio start G-code has no M106 P4, so without a Box flush the polar cooler stays off;
        turned on in the print dialog, it runs for that print."""
        for printer_id in FIRMWARE:
            if printer_id == "smart5":
                continue
            with self.subTest(printer=printer_id):
                printer, _ = self.chosen_start(printer_id, "qidistudio", "FILE=job.gcode POLAR_COOLER=1")
                self.assertTrue(self.polar_cooler_turned_on(printer))

    def test_a_choice_for_another_file_is_not_used(self):
        """A print of another file that starts after the dialog's choice, as from a slicer between the choice and
        Valve Oil UI's start, uses the printer's settings."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.chosen_start(printer_id, "orca", "FILE=other.gcode " + MESH_PARAM)
                self.assert_uses_the_settings(printer)
                self.assertEqual(printer.status("vo_print_choice")["pending_file"], "")

    def test_no_print_starts_while_a_box_dries(self):
        """QIDI's timed drying turns every slot of the Box every 5 minutes and holds the toolhead 5 seconds for each;
        a turn during print start's Z homing shut Klipper down with an internal error on RUN_STEPPER (operator
        klippy.log, 2026-11-23). Valve Oil refuses to start a print while a Box dries, before anything moves or
        heats."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                box = BoxSetup(boxes=1, enable_box=1, tools={0: "slot0"}, loaded_slot="slot0", current_tool=0,
                               drying=frozenset({0}))
                printer = FlowPrinter(printer_id, box=box)
                job = slicer.print_from_start("orca", printer_id, filaments=[slicer.Filament()], tool=0)
                with self.assertRaisesRegex(printer.command_error, "Box 1 is drying"):
                    printer.print_file(job.text)
                self.assertEqual(printer.status("print_stats")["state"], "standby")
                self.assertEqual(printer.toolhead.moves, [])
                self.assertEqual(printer.status("extruder")["target"], 0.)
                self.assertEqual(printer.status("heater_bed")["target"], 0.)


if __name__ == "__main__":
    unittest.main()
