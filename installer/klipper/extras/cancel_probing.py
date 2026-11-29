# Cancelling a print stops its probing, for Valve Oil.
#
# Fluidd's, Valve Oil UI's, and Moonraker's cancel go through Klipper's
# pause_resume/cancel endpoint. QIDI's endpoint calls virtual_sdcard's
# do_cancel first, which ends the file print and raises the G-code abort
# counter, so every running G-code script, a print-start macro included,
# stops before its next line, and then queues CANCEL_PRINT behind the command
# running. A bed mesh is one command, so a cancel during print start's mesh
# waited for its last probe point, minutes on a large mesh, with the nozzle
# still touching down on the bed.
#
# This module makes the probing stop too. It notes the abort counter when
# each greenlet's outermost G-code script starts, and every probe touch, on
# QIDI's Klipper and Valve Oil's a homing module probing_move, raises a
# command error once the counter has moved on since then. So a cancel during
# a mesh ends it before its next probe touch, and CANCEL_PRINT runs. Scripts
# started after the cancel, CANCEL_PRINT's own included, probe as before.
#
# The error ends the print-start line, and virtual_sdcard then runs
# on_error_gcode, Valve Oil's VO_CANCEL_PRINT_ON_ERROR. CANCEL_PRINT has
# already run by then, and the print is already recorded as cancelled, so
# on_error_gcode runs nothing for a cancelled print. Otherwise it said the
# print failed and its M107 turned the part fan off while the cancel cooled
# the nozzle with it.
#
# Klipper without QIDI's abort counter leaves both as they were.

import logging

try:
    from greenlet import getcurrent as _current
except ImportError:  # Klipper always has greenlet; the tests run without it.
    def _current():
        return None

STOPPED = "Probing stopped because the print was cancelled"


class _OnErrorUnlessCancelled:
    """virtual_sdcard's on_error_gcode template, rendering nothing once the
    print is cancelled."""

    def __init__(self, template, print_stats):
        self.template = template
        self.print_stats = print_stats

    def render(self, *args, **kwargs):
        if getattr(self.print_stats, "state", None) == "cancelled":
            logging.info("vo_cancel_probing: print already cancelled;"
                         " skipping on_error_gcode")
            return ""
        return self.template.render(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.template, name)


class CancelProbing:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        # The abort counter when each greenlet's outermost script started.
        self.script_epochs = {}
        self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        gcode = self.gcode
        homing = self.printer.lookup_object("homing", None)
        if not hasattr(gcode, "abort_epoch") or \
                not hasattr(gcode, "_process_commands") or \
                not hasattr(homing, "probing_move"):
            logging.info("vo_cancel_probing: no G-code abort counter or"
                         " probing_move; a cancel waits for probing to end")
            return
        process_commands = gcode._process_commands
        epochs = self.script_epochs

        def noted_process_commands(*args, **kwargs):
            key = _current()
            outermost = key not in epochs
            if outermost:
                epochs[key] = gcode.abort_epoch
            try:
                return process_commands(*args, **kwargs)
            finally:
                if outermost:
                    del epochs[key]
        gcode._process_commands = noted_process_commands

        probing_move = homing.probing_move

        def cancellable_probing_move(*args, **kwargs):
            epoch = epochs.get(_current())
            if epoch is not None and epoch != gcode.abort_epoch:
                raise self.printer.command_error(STOPPED)
            return probing_move(*args, **kwargs)
        homing.probing_move = cancellable_probing_move

        sdcard = self.printer.lookup_object("virtual_sdcard", None)
        print_stats = self.printer.lookup_object("print_stats", None)
        template = getattr(sdcard, "on_error_gcode", None)
        if print_stats is not None and hasattr(template, "render"):
            sdcard.on_error_gcode = _OnErrorUnlessCancelled(
                template, print_stats)


def load_config(config):
    return CancelProbing(config)
