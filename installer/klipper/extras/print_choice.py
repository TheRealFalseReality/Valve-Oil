# One print's bed mesh and polar cooler, chosen when it starts.
#
# The print start uses the printer's settings: vo_start_bed_mesh_profile for
# the mesh, and the polar cooler as the print file and QIDI's
# enable_polar_cooler turn it on. Valve Oil UI's print dialog can choose
# either for the one print it starts. It sends
#
#   VO_PRINT_CHOICE FILE=<file> [MESH_PROFILE=<saved mesh, or "" for an
#                   adaptive mesh>] [POLAR_COOLER=0|1]
#
# and then starts the file. This module holds the choice in memory until a
# print starts. The first print that starts after it claims it: the choice
# applies to that print when it is the named file, and is dropped when it
# isn't. A choice no print claims within TIMEOUT seconds (longer while QIDI
# extracts a 3MF) is dropped, as it is on VO_PRINT_CHOICE CLEAR=1 and when
# Klipper restarts. A claimed choice lasts until that print ends, is
# cancelled, or fails.
#
# The start print's _VO_PREPARE_PRINT_MESH and _VO_PRINT_POLAR_COOLER read
# mesh_profile and polar_cooler (None when no choice applies). While
# polar_cooler is 0, M106 P4 and VO_M1004 leave the cooler off, so the
# M106 P4 S255 in Valve Oil's OrcaSlicer start G-code doesn't turn it on.

import logging

TIMEOUT = 30.
# How much longer a choice waits while QIDI's virtual SD card extracts a 3MF.
EXTRACTING_WAIT = 5.
RUNNING = ("printing", "paused")


def _file(name):
    return (name or "").lstrip("/")


class PrintChoice:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.gcode = self.printer.lookup_object("gcode")
        self.print_stats = None
        # The choice no print has claimed: file, mesh, polar cooler, and when.
        self.pending = None
        # The claimed choice, and the start time of the print that claimed it.
        self.active = None
        self.timer = self.reactor.register_timer(self._expire)
        self.printer.register_event_handler("klippy:connect", self._connect)
        self.gcode.register_command(
            "VO_PRINT_CHOICE", self.cmd_VO_PRINT_CHOICE,
            desc="Choose the bed mesh and polar cooler for the next print of "
                 "a file")

    def _connect(self):
        self.print_stats = self.printer.lookup_object("print_stats", None)

    # ------------------------------------------------------------- state
    def _print(self, eventtime):
        """The print's state, file, and start time (None when unknown)."""
        if self.print_stats is None:
            return None, "", None
        status = self.print_stats.get_status(eventtime)
        return (status.get("state"), _file(status.get("filename")),
                getattr(self.print_stats, "print_start_time", None))

    def _update(self, eventtime):
        if self.pending is None and self.active is None:
            return
        state, filename, started = self._print(eventtime)
        running = state in RUNNING
        if self.active is not None and (
                not running or started != self.active["started"]):
            logging.info("vo_print_choice: %s ended; its choice with it",
                         self.active["file"])
            self.active = None
        pending = self.pending
        if pending is None:
            return
        if running and (started is None or started >= pending["held"]):
            self.pending = None
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            if filename != pending["file"]:
                logging.info("vo_print_choice: %s started first; dropped "
                             "the choice for %s", filename, pending["file"])
                return
            self.active = dict(pending, started=started)
            logging.info("vo_print_choice: %s uses mesh %r, polar cooler %r",
                         filename, pending["mesh_profile"],
                         pending["polar_cooler"])

    def _expire(self, eventtime):
        self._update(eventtime)
        if self.pending is None:
            return self.reactor.NEVER
        state = self._print(eventtime)[0]
        if state == "extracting":
            return eventtime + EXTRACTING_WAIT
        logging.info("vo_print_choice: no print of %s started; dropped its "
                     "choice", self.pending["file"])
        self.pending = None
        return self.reactor.NEVER

    def get_status(self, eventtime):
        self._update(eventtime)
        active = self.active or {}
        return {
            "pending_file": self.pending["file"] if self.pending else "",
            "mesh_profile": active.get("mesh_profile"),
            "polar_cooler": active.get("polar_cooler"),
        }

    # ----------------------------------------------------------- command
    def cmd_VO_PRINT_CHOICE(self, gcmd):
        eventtime = self.reactor.monotonic()
        if gcmd.get_int("CLEAR", 0):
            self._update(eventtime)
            self.pending = None
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            return
        filename = _file(gcmd.get("FILE"))
        if not filename:
            raise gcmd.error("VO_PRINT_CHOICE needs FILE=")
        if self._print(eventtime)[0] in RUNNING + ("extracting",):
            raise gcmd.error("A print is running; choose for the next one "
                             "when it has ended.")
        mesh = gcmd.get("MESH_PROFILE", None)
        if mesh:
            bed_mesh = self.printer.lookup_object("bed_mesh", None)
            profiles = (bed_mesh.get_status(eventtime).get("profiles", {})
                        if bed_mesh is not None else {})
            if mesh not in profiles:
                raise gcmd.error("No saved bed mesh is named '%s'." % mesh)
        polar = gcmd.get_int("POLAR_COOLER", None, minval=0, maxval=1)
        if polar is not None and self.printer.lookup_object(
                "output_pin polar_cooler", None) is None:
            raise gcmd.error("This printer has no polar cooler.")
        self._update(eventtime)
        self.pending = None
        if mesh is None and polar is None:
            self.reactor.update_timer(self.timer, self.reactor.NEVER)
            return
        self.pending = {"file": filename, "mesh_profile": mesh,
                        "polar_cooler": polar, "held": eventtime}
        self.reactor.update_timer(self.timer, eventtime + TIMEOUT)
        logging.info("vo_print_choice: holding mesh %r, polar cooler %r for "
                     "%s", mesh, polar, filename)


def load_config(config):
    return PrintChoice(config)
