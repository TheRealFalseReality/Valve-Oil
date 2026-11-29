"""vo_cancel_probing: a print cancelled during its probing stops before the next probe touch, in the greenlet whose
script was running when the cancel came; other greenlets' scripts, such as Box drying's timers, and scripts started
after the cancel probe as before. The whole flow, from print start's mesh to CANCEL_PRINT, is in
installer/tests/gcode_flow/test_cancel.py."""
from __future__ import annotations

import types
import unittest

import greenlet

from installer.tests.klipper_fakes import CommandError, load_extra

cancel_probing = load_extra("cancel_probing")


class Gcode:
    """QIDI's GCodeDispatch as far as this module reads it: each command here is a callable."""

    def __init__(self):
        self.abort_epoch = 0

    def _process_commands(self, commands, need_ack=True):
        local_epoch = self.abort_epoch
        for command in commands:
            if self.abort_epoch != local_epoch:
                break
            command()

    def abort_waits(self):
        self.abort_epoch += 1


class Template:
    def render(self, context=None):
        return "VO_CANCEL_PRINT_ON_ERROR"


class Printer:
    command_error = CommandError

    def __init__(self, gcode=None):
        self.gcode = gcode or Gcode()
        self.touches = []
        self.homing = types.SimpleNamespace(probing_move=self._probing_move)
        self.print_stats = types.SimpleNamespace(state="printing")
        self.sdcard = types.SimpleNamespace(on_error_gcode=Template())
        self.objects = {"gcode": self.gcode, "homing": self.homing, "print_stats": self.print_stats,
                        "virtual_sdcard": self.sdcard}
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, callback):
        self.handlers.setdefault(event, []).append(callback)

    def _probing_move(self, mcu_probe, pos, speed, check_movement=True):
        self.touches.append(tuple(pos))
        return pos


def connected(printer):
    module = cancel_probing.load_config(types.SimpleNamespace(get_printer=lambda: printer))
    for callback in printer.handlers["klippy:connect"]:
        callback()
    return module


class CancelProbingTest(unittest.TestCase):
    def test_a_cancel_stops_the_print_greenlets_probing_and_nothing_else(self):
        printer = Printer()
        connected(printer)
        gcode, homing, main = printer.gcode, printer.homing, greenlet.getcurrent()
        errors = []

        def touch(x):
            def run():
                homing.probing_move(None, [x, 0., 0.], 5.)
                # The touch takes a while; the reactor runs others meanwhile.
                main.switch()
            return run

        def mesh():
            # One command: a cancel doesn't end it between its touches.
            for x in (10., 20., 30.):
                touch(x)()

        def print_line():
            try:
                gcode._process_commands([lambda: gcode._process_commands([mesh])])
            except CommandError as e:
                errors.append(str(e))

        # Box drying's timer runs RUN_STEPPER without the G-code lock, in its own greenlet: here it starts before the
        # print's line and ends after the cancel, in the middle of the mesh.
        drying = greenlet.greenlet(lambda: gcode._process_commands([main.switch, lambda: None]))
        printing = greenlet.greenlet(print_line)
        drying.switch()
        printing.switch()
        gcode.abort_waits()
        drying.switch()
        printing.switch()

        self.assertEqual(printer.touches, [(10., 0., 0.)])
        self.assertEqual(errors, [cancel_probing.STOPPED])
        self.assertTrue(printing.dead and drying.dead)
        # CANCEL_PRINT, and every script after the cancel, probes as before.
        gcode._process_commands([lambda: homing.probing_move(None, [40., 0., 0.], 5.)])
        homing.probing_move(None, [50., 0., 0.], 5.)
        self.assertEqual(printer.touches[1:], [(40., 0., 0.), (50., 0., 0.)])

    def test_on_error_gcode_runs_nothing_once_the_print_is_cancelled(self):
        printer = Printer()
        connected(printer)
        on_error = printer.sdcard.on_error_gcode
        self.assertEqual(on_error.render(), "VO_CANCEL_PRINT_ON_ERROR")
        printer.print_stats.state = "cancelled"
        self.assertEqual(on_error.render(), "")
        printer.print_stats.state = "error"
        self.assertEqual(on_error.render(), "VO_CANCEL_PRINT_ON_ERROR")

    def test_klipper_without_qidis_abort_counter_is_left_as_it_was(self):
        gcode = types.SimpleNamespace(_process_commands=lambda commands, need_ack=True: None)
        printer = Printer(gcode)
        probing_move, process_commands, template = (
            printer.homing.probing_move, gcode._process_commands, printer.sdcard.on_error_gcode)
        connected(printer)
        self.assertIs(printer.homing.probing_move, probing_move)
        self.assertIs(gcode._process_commands, process_commands)
        self.assertIs(printer.sdcard.on_error_gcode, template)


if __name__ == "__main__":
    unittest.main()
