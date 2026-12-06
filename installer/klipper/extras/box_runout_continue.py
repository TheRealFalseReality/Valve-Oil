# Continue a print paused by a QIDI Box slot runout from another slot.
#
# When a Box slot runs out and QIDI's automatic reload doesn't take over,
# the print pauses with the sub status box_filament_exhausted (or
# auto_reloading_failed after a reload that failed). QIDI's resume with the
# Box enabled reads the running tool (extrude_state) and loads the slot
# saved as its value_t<tool>, unloading last_load_slot first when filament
# is still at the hub. So the operator could only refill the slot that ran
# out or cancel.
#
# VO_RUNOUT_CONTINUE SLOT=<n> saves slot n as the running tool's
# value_t<tool> and runs RESUME, so the slot loads through QIDI's resume and
# the rest of the print uses it for that tool. Choosing the slot that ran
# out, after loading a new spool into it, resumes from it as RESUME does.
# It is refused unless the print is paused for a Box slot runout and the
# slot has filament at its inlet. While it runs, `continuing` names the
# slot. If the slot doesn't load, the tool's slot goes back to what it was,
# the print stays paused, and `error` says why, with QIDI's error codes.
# The mapping returns to identity when the print ends, as every print's
# does.

import logging

RUNOUT_SUB_STATUSES = ("box_filament_exhausted", "auto_reloading_failed")
# Main statuses that end a paused print: a resume, a cancel, or another
# print. Not "ready", which QIDI sets after any command error, such as a
# load that failed while the print stays paused.
PAUSE_ENDS = ("printing", "print_start", "cancelling", "print_completing")
EXTERNAL_SLOT = 16


def slot_label(number):
    """Name a slot the way the QIDI Box card does: 5 is 2B."""
    return "%d%s" % (number // 4 + 1, "ABCD"[number % 4])


def _slot_number(value):
    value = str(value or "")
    if value.startswith("slot") and value[4:].isdigit():
        return int(value[4:])
    return None


class BoxRunoutContinue:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        self.pause_resume = self.print_stats = self.status_manager = None
        self.save_vars = None
        # Set when the sub status shows a Box slot runout, cleared when the
        # print resumes or ends. QIDI's print_stats_manager clears the sub
        # status on any command error, as a failed load raises, so it can't
        # be read again for a second try.
        self.runout_seen = False
        self.continuing = None
        self.error = ""
        self.qidi_errors = []
        self.printer.register_event_handler("klippy:ready", self._ready)
        self.printer.register_event_handler(
            "print_stats_manager:sub_stats_changed", self._sub_status)
        self.printer.register_event_handler(
            "print_stats_manager:main_stats_changed", self._main_status)
        self.gcode.register_command(
            "VO_RUNOUT_CONTINUE", self.cmd_VO_RUNOUT_CONTINUE,
            desc="Continue a print paused by a QIDI Box slot runout from"
                 " SLOT=<n>")

    def _ready(self):
        lookup = self.printer.lookup_object
        self.pause_resume = lookup("pause_resume", None)
        self.print_stats = lookup("print_stats", None)
        self.status_manager = lookup("print_stats_manager", None)
        self.save_vars = lookup("save_variables", None)
        self.gcode.register_output_handler(self._output)

    # ----------------------------------------------------------- tracking
    def _sub_status(self, old, new):
        if new in RUNOUT_SUB_STATUSES:
            self.runout_seen = True

    def _main_status(self, old, new):
        if new in PAUSE_ENDS:
            self.runout_seen = False

    def _output(self, msg):
        if self.continuing is not None and msg.startswith("!!"):
            self.qidi_errors.append(msg[2:].strip())

    # -------------------------------------------------------------- state
    def variables(self):
        return getattr(self.save_vars, "allVariables", None) or {}

    def _now(self):
        return self.printer.get_reactor().monotonic()

    def _paused(self):
        return bool(getattr(self.pause_resume, "is_paused", False))

    def runout_paused(self):
        state = None
        if self.print_stats is not None:
            state = self.print_stats.get_status(self._now()).get("state")
        if state not in ("printing", "paused"):
            self.runout_seen = False
        if not self._paused():
            return False
        sub = getattr(self.status_manager, "current_sub_status", None)
        return self.runout_seen or sub in RUNOUT_SUB_STATUSES

    def tool(self):
        try:
            tool = int(self.variables().get("extrude_state", -1))
        except (TypeError, ValueError):
            return None
        return tool if 0 <= tool < 16 else None

    def tool_slot(self, tool):
        variables = self.variables()
        number = _slot_number(variables.get("value_t%d" % (tool,)))
        return tool if number is None else number

    def inlet_filament(self, number):
        """The slot's inlet sensor: True with filament, None if unknown.
        box_stepper publishes it as runout_button, 0 with filament."""
        stepper = self.printer.lookup_object(
            "box_stepper slot%d" % (number,), None)
        get_status = getattr(stepper, "get_status", None)
        if not callable(get_status):
            return None
        button = get_status(self._now()).get("runout_button")
        return None if button is None else button == 0

    def get_status(self, eventtime):
        runout = self.runout_paused()
        tool = self.tool() if runout else None
        if not runout and self.continuing is None:
            self.error = ""
        return {
            "runout": runout,
            "tool": -1 if tool is None else tool,
            "runout_slot": -1 if tool is None else self.tool_slot(tool),
            "continuing": -1 if self.continuing is None else self.continuing,
            "error": self.error,
        }

    # ------------------------------------------------------------ command
    def cmd_VO_RUNOUT_CONTINUE(self, gcmd):
        number = gcmd.get_int("SLOT", minval=0, maxval=EXTERNAL_SLOT - 1)
        if self.continuing is not None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: already continuing from %s."
                             % (slot_label(self.continuing),))
        if not self.runout_paused():
            raise gcmd.error("VO_RUNOUT_CONTINUE: the print isn't paused"
                             " for a Box slot that ran out.")
        variables = self.variables()
        try:
            box_count = int(variables.get("box_count", 0))
        except (TypeError, ValueError):
            box_count = 0
        if number >= box_count * 4:
            raise gcmd.error("VO_RUNOUT_CONTINUE: slot %d isn't on a"
                             " connected Box." % (number,))
        label = slot_label(number)
        if not self.inlet_filament(number):
            raise gcmd.error("VO_RUNOUT_CONTINUE: %s has no filament at its"
                             " inlet. Load a spool into it first." % (label,))
        tool = self.tool()
        if tool is None:
            raise gcmd.error("VO_RUNOUT_CONTINUE: QIDI hasn't recorded which"
                             " tool is printing, so the print can't continue"
                             " from another slot.")
        previous = variables.get("value_t%d" % (tool,))
        target = "slot%d" % (number,)
        self.error = ""
        self.qidi_errors = []
        self.continuing = number
        logging.info("vo_box_runout_continue: T%d continues from %s (was %r)",
                     tool, target, previous)
        gcmd.respond_info("Continuing the print from %s." % (label,))
        failure = None
        try:
            if previous != target:
                self._save("value_t%d" % (tool,), target)
            self.gcode.run_script_from_command("RESUME")
        except self.printer.command_error as e:
            failure = str(e)
        finally:
            self.continuing = None
        if not self._paused():
            # Resumed from the new slot, even if something after it failed.
            if failure is not None:
                raise gcmd.error(failure)
            return
        # QIDI's resume says only "Printer resume failed" when a load fails;
        # its error codes say why.
        reasons = [failure] if failure else []
        reasons += [m for m in self.qidi_errors if m not in reasons]
        if previous != target and not self.printer.is_shutdown():
            if previous is None:
                previous = "slot%d" % (tool,)
            try:
                self._save("value_t%d" % (tool,), previous)
            except self.printer.command_error:
                logging.exception("vo_box_runout_continue: restoring"
                                  " value_t%d failed", tool)
        self.error = "%s didn't load, so the print is still paused." % (label,)
        if reasons:
            self.error += " " + "; ".join(reasons)
        logging.info("vo_box_runout_continue: %s", self.error)
        raise gcmd.error("VO_RUNOUT_CONTINUE: " + self.error)

    def _save(self, name, value):
        self.gcode.run_script_from_command(
            "SAVE_VARIABLE VARIABLE=%s VALUE='\"%s\"'" % (name, value))


def load_config(config):
    return BoxRunoutContinue(config)
