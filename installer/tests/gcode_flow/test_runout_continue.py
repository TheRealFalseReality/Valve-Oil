"""A print paused by a QIDI Box slot runout, continued from another slot or the refilled one with
VO_RUNOUT_CONTINUE (Valve Oil's box_runout_continue module), on every printer."""
from __future__ import annotations

from installer.tests.gcode_flow import checks, slicer
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

PRINT_TEMPERATURE = 220.
AT = (150., 150.)
TOOLS = {0: "slot0", 1: "slot2"}


def box(**overrides):
    setup = dict(boxes=1, enable_box=1, loaded_slot="slot0", current_tool=0, tools=dict(TOOLS),
                 inlets=frozenset({"slot0", "slot1", "slot2"}))
    setup.update(overrides)
    return BoxSetup(**setup)


class RunoutContinueTests(checks.FlowTestCase):
    def runout(self, printer_id, setup=None, after=()):
        """A print on T0 whose slot, 1A, runs out partway, then `after`. On the printer the toolhead sensor's runout
        G-code, VO_FILAMENT_SENSOR_RUNOUT, runs once the line running when the sensor tripped finishes; here the trip
        is a line and the runout G-code the next. The tail is past the hub by then."""
        printer = FlowPrinter(printer_id, box=setup or box())
        sensor = printer.lookup_object("filament_switch_sensor filament_switch_sensor").runout_helper

        def trip(gcmd):
            printer.vendor.inlets.discard("slot0")
            printer.vendor.hub_slot = None
            sensor.filament_present = False

        printer.gcode.register_command("TEST_SLOT_RUNS_OUT", trip)
        x, y = AT
        before = [
            f"G1 X{x - 10:g} Y{y:g} F12000",
            "G1 Z2 F600",
            f"G1 X{x:g} Y{y:g} E0.5 F3000",
            "TEST_SLOT_RUNS_OUT",
            "VO_FILAMENT_SENSOR_RUNOUT",
        ]
        rest = [f"G1 X{x + 5:g} Y{y:g} E0.25 F3000", *after, f"G1 X{x:g} Y{y:g} E0.25 F3000"]
        printer.start_print("\n".join(before + rest), nozzle=PRINT_TEMPERATURE)
        self.assertTrue(printer.status("pause_resume")["is_paused"])
        self.assertEqual(printer.status("print_stats_manager")["sub_status"], "box_filament_exhausted")
        return printer, len(before)

    def continue_from(self, printer, slot):
        printer.trace.clear()
        printer.command("VO_RUNOUT_CONTINUE SLOT=%d" % (slot,))

    def test_the_status_names_the_runout_and_the_tool(self):
        """Valve Oil UI and the VO screen read which tool is paused on which slot."""
        printer, _ = self.runout("max4")
        status = printer.status("vo_box_runout_continue")
        self.assertEqual(status, {"runout": True, "tool": 0, "runout_slot": 0, "continuing": -1, "error": ""})

    def test_continue_from_another_slot_loads_it_and_resumes_the_print(self):
        """The tool's slot becomes the chosen one, QIDI's resume loads it at the chute, and the print carries on where
        it stopped at its temperature, purging only at the chute."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, resume_line = self.runout(printer_id)
                paused_at = len(printer.toolhead.moves)
                self.continue_from(printer, 1)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot1")
                self.assertEqual(printer.variables()["last_load_slot"], "slot1")
                self.assertEqual(printer.variables()["value_t1"], "slot2")
                resumed_at = printer.moves_from_line(resume_line)
                checks.assert_purges_only_at_the_chute(self, printer, paused_at, resumed_at)
                checks.assert_rear_moves_around_the_chute(self, printer)
                self.assertEqual(printer.toolhead.moves[resumed_at - 1].end[:3], (*AT, 2.))
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)
                self.assertEqual(printer.status("vo_box_runout_continue")["runout"], False)

    def test_later_changes_to_the_tool_use_the_new_slot(self):
        """After the continue the print changes to T1 (2C) and back to T0, which loads 1B, not the empty 1A."""
        filaments = [slicer.Filament(temperature=220), slicer.Filament(temperature=220)]
        changes = []
        for current, following in ((0, 1), (1, 0)):
            context = slicer.change_filament_context(filaments, current, following, slicer.Layer())
            changes += slicer.expand(slicer.pack_file("orca", "max4", "change_filament.gcode"), context).splitlines()
            changes.append(f"G1 X{AT[0]:g} Y{AT[1]:g} E0.25 F3000")
        printer, _ = self.runout("max4", after=changes)
        self.continue_from(printer, 1)

        checks.assert_no_errors(self, printer)
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual([c.line for c in printer.trace if c.name == "T_MANAGER"], ["T_MANAGER T=1", "T_MANAGER T=0"])
        loaded = [c.line.split("VALUE=")[1] for c in printer.trace
                  if c.line.startswith("SAVE_VARIABLE VARIABLE=last_load_slot")]
        self.assertEqual(loaded, ["'\"slot1\"'", "'\"slot16\"'", "'\"slot2\"'", "'\"slot16\"'", "'\"slot1\"'"])

    def test_continue_from_the_refilled_slot_resumes_from_it(self):
        """A new spool in the slot that ran out: QIDI feeds it to the hub, and the resume pulls it back and loads it."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer, _ = self.runout(printer_id)
                printer.vendor.inlets.add("slot0")
                printer.vendor.hub_slot = "slot0"
                self.continue_from(printer, 0)

                checks.assert_no_errors(self, printer)
                self.assertEqual(printer.status("print_stats")["state"], "complete")
                self.assertEqual(printer.variables()["value_t0"], "slot0")
                self.assertEqual(printer.variables()["last_load_slot"], "slot0")
                self.assertEqual(printer.status("extruder")["target"], PRINT_TEMPERATURE)

    def test_refused_without_a_runout_pause_or_filament_in_the_slot(self):
        """Nothing saves, heats, or moves when the command is refused."""
        cases = {
            "the empty slot that ran out": (0, "1A has no filament at its inlet"),
            "a slot on no Box": (5, "slot 5 isn't on a connected Box"),
        }
        for case, (slot, message) in cases.items():
            with self.subTest(case):
                printer, _ = self.runout("max4")
                moves = len(printer.toolhead.moves)
                with self.assertRaisesRegex(printer.command_error, message):
                    self.continue_from(printer, slot)
                self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])
                self.assertEqual(len(printer.toolhead.moves), moves)
                self.assertTrue(printer.status("pause_resume")["is_paused"])
                self.assertEqual(printer.status("extruder")["target"], 0.)

        with self.subTest("a pause from the slicer"):
            printer = FlowPrinter("max4", box=box())
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a Box slot that ran out"):
                self.continue_from(printer, 1)
            self.assertEqual([c.name for c in printer.trace], ["VO_RUNOUT_CONTINUE"])

        with self.subTest("a pause in the next print, after the runout print was cancelled"):
            printer, _ = self.runout("max4")
            printer.command("CANCEL_PRINT")
            job = slicer.print_with_pause("orca", "max4")
            printer.start_print(job.text, nozzle=PRINT_TEMPERATURE)
            self.assertTrue(printer.status("pause_resume")["is_paused"])
            self.assertFalse(printer.status("vo_box_runout_continue")["runout"])
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a Box slot that ran out"):
                self.continue_from(printer, 1)

        with self.subTest("a slot whose inlet sensor isn't reported"):
            printer, _ = self.runout("max4")
            printer.vendor.stepper("slot1").get_status = lambda eventtime=None: {}
            with self.assertRaisesRegex(printer.command_error, "1B has no filament at its inlet"):
                self.continue_from(printer, 1)
            self.assertEqual(printer.variables()["value_t0"], "slot0")

        with self.subTest("a second request after the print resumed"):
            printer, _ = self.runout("max4")
            self.continue_from(printer, 1)
            with self.assertRaisesRegex(printer.command_error, "isn't paused for a Box slot that ran out"):
                self.continue_from(printer, 2)
            self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_request_while_one_runs_is_refused_and_the_status_names_the_slot(self):
        printer, _ = self.runout("max4")
        stepper = printer.vendor.stepper("slot1")
        load = stepper.extruder_load_single_func
        seen = {}

        def loading():
            seen["status"] = printer.status("vo_box_runout_continue")
            try:
                printer.gcode.run_script_from_command("VO_RUNOUT_CONTINUE SLOT=2")
            except printer.command_error as e:
                seen["refused"] = str(e)
            return load()

        stepper.extruder_load_single_func = loading
        self.continue_from(printer, 1)
        self.assertEqual(seen["status"]["continuing"], 1)
        self.assertIn("already continuing from 1B", seen["refused"])
        self.assertEqual(printer.status("print_stats")["state"], "complete")
        self.assertEqual(printer.variables()["value_t0"], "slot1")

    def test_a_failed_load_stays_paused_keeps_the_tools_slot_and_says_why(self):
        """The resume stops before printing. The tool keeps the slot it had, so the next try starts from what the
        printer holds, and the status and the error give QIDI's reason."""
        cases = {
            # The old tail still at the hub, and its unload's motor homing times out.
            "the unload raises": (dict(hub="slot0", unload_error="Communication timeout during homing"),
                                  "Communication timeout during homing"),
            # Filament at the hub that QIDI has no record of: its resume refuses without loading.
            "QIDI's resume refuses": (dict(hub="slot1", loaded_slot="slot16"), None),
        }
        for case, (overrides, reason) in cases.items():
            for printer_id in FIRMWARE:
                with self.subTest(case, printer=printer_id):
                    printer, _ = self.runout(printer_id, box(**overrides))
                    printer.vendor.hub_slot = overrides["hub"]
                    with self.assertRaisesRegex(printer.command_error, "1B didn't load, so the print is still paused"):
                        self.continue_from(printer, 1)

                    self.assertTrue(printer.status("pause_resume")["is_paused"])
                    self.assertEqual(printer.status("print_stats")["state"], "paused")
                    self.assertEqual(printer.variables()["value_t0"], "slot0")
                    status = printer.status("vo_box_runout_continue")
                    self.assertTrue(status["runout"])
                    self.assertEqual(status["continuing"], -1)
                    self.assertIn("1B didn't load", status["error"])
                    if reason:
                        self.assertIn(reason, status["error"])
                    elif printer.vendor.box_extras_0702:
                        self.assertIn("QDE_004_021", status["error"])
                    # A second try is still a runout continue, though QIDI cleared its sub status on the error.
                    printer.vendor.unload_error = None
                    printer.vendor.hub_slot = None
                    self.continue_from(printer, 1)
                    self.assertEqual(printer.status("print_stats")["state"], "complete")
                    self.assertEqual(printer.variables()["value_t0"], "slot1")
