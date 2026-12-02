# Chamber exhaust guard for Valve Oil.
#
# Valve Oil's M106 leaves the chamber heater on when the exhaust fan (P3)
# turns on. The exhaust can then pull the chamber far enough below its target
# that Klipper's verify_heater check stops the printer with "Heater chamber
# not heating at expected rate". This module reads that check's own state each
# second and turns the exhaust fan off before it fails:
#
#   holding   the chamber has stopped approaching its target; turn the fan off
#             once the check's shortfall reaches half its max_error, or once a
#             chamber that held at or above 1 °C over the hysteresis band's
#             lower edge for READINGS readings in a row stays below that line
#             for READINGS readings in a row. Below the band the check counts
#             the shortfall every second and only clears it once the chamber
#             is back inside, so a chamber that falls through it while the
#             exhaust runs fails unless it recovers fast.
#   heating   the chamber is still approaching its target; turn the fan off
#             once half of check_gain_time has passed without the required gain
#
# The chamber sensor wanders by a tenth of a degree from one reading to the
# next, so no single reading turns the fan off: a chamber sitting at the band's
# edge dips in and out of it, and each dip adds only that tenth to the
# shortfall before the check clears it again.
#
# During a print the fan then stays off as far as the print file goes:
# _VO_EXHAUST_FAN, which Valve Oil's M106 P3 calls, skips a speed above 0
# from the print file while the chamber heater has a target. A speed from the
# console, Fluidd, Valve Oil UI, or the touchscreen still applies, and the
# guard turns the fan off again if the chamber falls behind. `stopped` clears
# when no print is running or paused. The heater and the check itself are
# unchanged.

import logging

CHECK_TIME = 1.0
MARGIN = 1.0
# Readings in a row on one side of the line before the guard acts on it.
READINGS = 10
# Share of the check's max_error the shortfall may reach before the fan stops.
ERROR_SHARE = 0.5
VERIFY_HEATER = "verify_heater chamber"
HEATER = "chamber"
FAN = "chamber_circulation_fan"
REQUIRED = ("error", "max_error", "hysteresis", "approaching_target",
            "goal_systime", "check_gain_time")


class ChamberExhaustGuard:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.check = self.heater = self.fan = self.print_stats = None
        self.sdcard = None
        # stopping: a stop is queued and the fan hasn't reported 0 yet; QIDI's
        # fan applies SET_FAN_SPEED only once queued moves reach it.
        self.stopped = False
        self.stopping = False
        self.reset_edge(None)
        self.gcode.register_command(
            "_VO_EXHAUST_FAN", self.cmd_VO_EXHAUST_FAN,
            desc="Sets the exhaust fan for M106 P3, leaving the chamber"
                 " heater on.")
        self.printer.register_event_handler("klippy:ready", self._ready)

    def _ready(self):
        self.fan = self.printer.lookup_object("fan_generic " + FAN, None)
        self.sdcard = self.printer.lookup_object("virtual_sdcard", None)
        self.print_stats = self.printer.lookup_object("print_stats", None)
        try:
            self.heater = self.printer.lookup_object("heaters").lookup_heater(
                HEATER)
        except self.printer.config_error:
            self.heater = None
        check = self.printer.lookup_object(VERIFY_HEATER, None)
        if check is None or self.fan is None or self.heater is None:
            logging.info("vo_chamber_exhaust_guard: no chamber heater check"
                         " or exhaust fan; guard off")
            return
        if not all(hasattr(check, attr) for attr in REQUIRED):
            logging.warning("vo_chamber_exhaust_guard: %s has an unexpected"
                            " layout; guard off", VERIFY_HEATER)
            return
        self.check = check
        self.reactor.register_timer(self._sample, self.reactor.NOW)

    def _printing(self, eventtime):
        if self.print_stats is None:
            return False
        state = self.print_stats.get_status(eventtime).get("state")
        return state in ("printing", "paused")

    def _from_print_file(self):
        """True while the print file's own line (or a macro it called) runs."""
        if self.sdcard is None:
            return False
        is_cmd_from_sd = getattr(self.sdcard, "is_cmd_from_sd", None)
        # A virtual_sdcard that can't say is taken as the print file.
        return True if is_cmd_from_sd is None else bool(is_cmd_from_sd())

    def reset_edge(self, target):
        self.edge_target = target
        self.held = False
        self.above = self.below = 0

    def at_risk(self, eventtime, temp, target):
        """True once the chamber check is close to counting toward a failure."""
        check = self.check
        if check.approaching_target or target != self.edge_target:
            self.reset_edge(target)
        if check.approaching_target:
            return eventtime >= check.goal_systime - check.check_gain_time / 2.
        if check.error >= check.max_error * ERROR_SHARE:
            return True
        if temp >= target - check.hysteresis + MARGIN:
            self.above, self.below = self.above + 1, 0
            self.held = self.held or self.above >= READINGS
        else:
            self.above, self.below = 0, self.below + 1
        return self.held and self.below >= READINGS

    def _sample(self, eventtime):
        if self.printer.is_shutdown():
            return self.reactor.NEVER
        if self.stopped and not self._printing(eventtime):
            self.stopped = False
        temp, target = self.heater.get_temp(eventtime)
        speed = self.fan.get_status(eventtime).get("speed", 0.)
        risk = target > 0. and self.at_risk(eventtime, temp, target)
        if speed <= 0.:
            self.stopping = False
        elif risk and not self.stopping:
            self.stopping = True
            self.reactor.register_callback(
                lambda e: self._stop_fan(temp, target))
        return eventtime + CHECK_TIME

    def _stop_fan(self, temp, target):
        try:
            self.gcode.run_script("SET_FAN_SPEED FAN=%s SPEED=0" % FAN)
        except Exception:
            logging.exception("vo_chamber_exhaust_guard: could not stop the"
                              " exhaust fan")
            self.stopping = False
            return
        self.stopped = self._printing(self.reactor.monotonic())
        message = ("WARNING: Exhaust fan turned off. The chamber is at"
                   " %.0f°C against its %.0f°C target and isn't keeping up;"
                   " if it stays more than %.0f°C below for long, Klipper"
                   " stops the print with 'Heater chamber not heating at"
                   " expected rate'." % (temp, target, self.check.hysteresis))
        if self.stopped:
            message += (" The print file can't turn it back on during this"
                        " print; the console, Fluidd, Valve Oil UI, or the"
                        " touchscreen can.")
        logging.info("vo_chamber_exhaust_guard: %s", message)
        self.gcode.respond_info(message)

    def cmd_VO_EXHAUST_FAN(self, gcmd):
        speed = gcmd.get_float("SPEED", 0.)
        eventtime = self.reactor.monotonic()
        target = self.heater.get_temp(eventtime)[1] if self.heater else 0.
        if speed > 0. and target > 0.:
            if self.stopped and self._from_print_file():
                gcmd.respond_info(
                    "Exhaust fan stays off for the rest of the print so the"
                    " chamber can hold its %.0f°C target. The console, Fluidd,"
                    " Valve Oil UI, or the touchscreen can still turn it on."
                    % target)
                return
            current = self.fan.get_status(eventtime).get("speed", 0.) \
                if self.fan else 0.
            if current <= 0.:
                gcmd.respond_info(
                    "WARNING: Exhaust fan turned on at %.0f%% while the"
                    " chamber heater is set to %.0f°C. The heater stays on."
                    " If your filament profile turned it on, turn off the"
                    " profile's exhaust fan (air filtration) to heat the"
                    " chamber fully." % (speed * 100., target))
        self.gcode.run_script_from_command(
            "SET_FAN_SPEED FAN=%s SPEED=%s" % (FAN, speed))

    def get_status(self, eventtime=None):
        return {"stopped": self.stopped}


def load_config(config):
    return ChamberExhaustGuard(config)
