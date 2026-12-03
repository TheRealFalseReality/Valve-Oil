# Nozzle heater off after QIDI's CLEAR_NOZZLE outside a print.
#
# QIDI's CLEAR_NOZZLE heats the nozzle (250 °C unless HOTEND= says
# otherwise), purges, sets the nozzle to 140 °C, wipes, and returns with it
# still at 140 °C. That suits QIDI's print start and bed calibration, which
# carry on from 140 °C, but run on its own, from Fluidd's macros or the
# console, it left the nozzle at 140 °C until something turned it off or the
# 12-hour idle timeout did.
#
# This module runs QIDI's CLEAR_NOZZLE unchanged and then, when no print is
# running or paused and QIDI's status says the printer is ready rather than
# in print start or calibration, turns the nozzle heater off. It does so also
# when CLEAR_NOZZLE stops with an error, which can leave the nozzle heating
# to 250 °C.

import logging

COMMAND = "CLEAR_NOZZLE"


class ClearNozzle:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.vendor = None
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        vendor = self.gcode.register_command(COMMAND, None)
        if vendor is None:
            logging.info("vo_clear_nozzle: no %s; nothing to do", COMMAND)
            return
        self.vendor = vendor
        self.gcode.register_command(
            COMMAND, self.cmd_CLEAR_NOZZLE,
            desc=self.gcode.gcode_help.get(COMMAND))

    def _in_job(self):
        lookup = self.printer.lookup_object
        sdcard = lookup("virtual_sdcard", None)
        if sdcard is not None and sdcard.is_active():
            return True
        pause_resume = lookup("pause_resume", None)
        if pause_resume is not None and pause_resume.is_paused:
            return True
        # QIDI's print start and bed calibration set their own main status.
        status = lookup("print_stats_manager", None)
        main = getattr(status, "get_main_status", None)
        return callable(main) and main() != "ready"

    def cmd_CLEAR_NOZZLE(self, gcmd):
        try:
            self.vendor(gcmd)
        finally:
            if not self._in_job():
                self._heater_off()

    def _heater_off(self):
        try:
            self.gcode.run_script_from_command("M104 S0")
        except Exception:
            logging.exception("vo_clear_nozzle: M104 S0 failed")
            return
        self.gcode.respond_info(
            "CLEAR_NOZZLE ran outside a print, so the nozzle heater is off.")


def load_config(config):
    return ClearNozzle(config)
