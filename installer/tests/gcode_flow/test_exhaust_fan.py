"""The exhaust fan (M106 P3) while the chamber heats, on every printer with a chamber heater and an exhaust fan."""
from __future__ import annotations

import unittest

from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

QUARTER = 64 / 255.


class ExhaustFanTests(unittest.TestCase):
    def test_after_the_guard_stops_the_exhaust_only_a_person_turns_it_back_on(self):
        """Issue #467: once the exhaust guard turned the fan off, every later M106 P3 was refused for the rest of the
        print, so the exhaust couldn't be turned on from Valve Oil UI, the console, or the touchscreen either. The
        print file's own requests, from the filament profile's air filtration, stay skipped; a request from anywhere
        else applies."""
        tested = []
        for printer_id in FIRMWARE:
            printer = FlowPrinter(printer_id, box=BoxSetup())
            fan = printer.lookup_object("fan_generic chamber_circulation_fan", None)
            if fan is None or printer.lookup_object("heater_generic chamber", None) is None:
                continue
            tested.append(printer_id)
            with self.subTest(printer=printer_id):
                guard = printer.lookup_object("vo_chamber_exhaust_guard")
                printer.command("SET_HEATER_TEMPERATURE HEATER=chamber TARGET=60")
                printer.start_print("M106 P3 S64\nPAUSE\nM106 P3 S64\nG1 X120 Y100 F3000\nPAUSE\n")
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertAlmostEqual(fan.speed, QUARTER)

                # As the guard leaves the print when the chamber falls behind.
                printer.command("SET_FAN_SPEED FAN=chamber_circulation_fan SPEED=0")
                guard.stopped = True

                printer.command("RESUME")
                self.assertEqual(printer.status("print_stats")["state"], "paused")
                self.assertEqual(fan.speed, 0.)

                printer.command("M106 P3 S64")
                self.assertAlmostEqual(fan.speed, QUARTER)
                checks.assert_no_errors(self, printer)
        self.assertTrue(tested)


if __name__ == "__main__":
    unittest.main()
