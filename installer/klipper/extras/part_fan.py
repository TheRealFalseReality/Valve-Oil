# Part fan commands for Valve Oil.
#
# A print's slicer sends the part fan M106 S<n> and M107 thousands of times;
# an overhang fan setting sent 33,978 in one field print. Each ran Valve
# Oil's M106 or M107 macro: a Jinja render, then Klipper parsing the
# SET_FAN_SPEED it emitted, about 0.7 ms each on the printer. When those two
# macros are the ones Valve Oil ships, unchanged, this module runs a part
# fan M106 (no P, or P0, and S a plain number) and a plain M107 in Python
# with the macros' result: the fan speed the macro's SET_FAN_SPEED would
# set, and M107 doing nothing while a cancel holds the fan on. Every other
# M106 and M107 runs its macro, including the exhaust guard and its
# warnings. An operator's own macro turns this off, as does a SET_FAN_SPEED
# that isn't Klipper's own (a rename_existing macro or another module's
# wrapper, which saw every part fan M106 and M107 through the macros);
# klippy.log says why.
#
# It also ends the cancel's nozzle cooldown (cancel.cfg) on any part fan
# speed command, SET_FAN_SPEED FAN=cooling_fan from Fluidd's and Valve Oil
# UI's fan sliders as well as M106 and M107, so the cooldown never turns a
# fan the operator set back off. M106 and M107 used to end it themselves.
# vo_box_flow_recovery's own part fan changes around chute wipes keep the
# cooldown going, as before.

import contextlib
import hashlib
import logging
import re
import types

PART_FAN = "cooling_fan"
COOLDOWN_MACRO = "gcode_macro _VO_CANCEL_COOLDOWN"
# SHA-256 of each macro's gcode as Klipper's config reader gives it, each
# line stripped and blank lines left out. Change these with the macros:
# installer/tests/klipper/test_part_fan.py prints the new values.
SHIPPED_MACROS = {
    "M106": "7100f58b78a915f3be7f6a79bd8faadac3ee455f03c84d35155f81025983ee48",
    "M107": "96bde933dff219fce470f6254ca7909cd3121744f606a0ac87fbd4ecac907843",
}
# What the macros' params.S|float reads the same as Python's float.
PLAIN_NUMBER = re.compile(r"(?:\d+\.?\d*|\.\d+)\Z")


def macro_hash(gcode):
    lines = [line.strip() for line in gcode.replace("\r", "").split("\n")]
    text = "\n".join(line for line in lines if line)
    return hashlib.sha256(text.encode()).hexdigest()


class PartFan:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.gcode = self.printer.lookup_object("gcode")
        # Each macro's gcode hash, or None when there's no such macro.
        self.hashes = {}
        for name in SHIPPED_MACROS:
            section = "gcode_macro " + name
            text = None
            if config.has_section(section):
                text = config.getsection(section).get("gcode", None)
            self.hashes[name] = None if text is None else macro_hash(text)
        self.fan = None
        self.cooldown = None
        # SET_FAN_SPEED's handler at klippy:ready, Klipper's own.
        self.set_fan_speed = None
        self.originals = {}
        # vo_box_flow_recovery's own fan changes, which leave the cooldown.
        self._keeping = 0
        self.printer.register_event_handler("klippy:ready", self._ready)

    # ------------------------------------------------------------- setup
    def _ready(self):
        self.cooldown = self.printer.lookup_object(COOLDOWN_MACRO, None)
        fan_generic = self.printer.lookup_object(
            "fan_generic " + PART_FAN, None)
        set_speed = self._wrap_set_fan_speed(fan_generic)
        fan = getattr(fan_generic, "fan", None)
        if set_speed is None or not callable(
                getattr(fan, "set_speed_from_command", None)):
            logging.info("vo_part_fan: M106 and M107 run their macros; no "
                         "part fan (fan_generic %s)", PART_FAN)
            return
        if getattr(set_speed, "__self__", None) is not fan_generic:
            logging.info("vo_part_fan: M106 and M107 run their macros; "
                         "SET_FAN_SPEED FAN=%s isn't fan_generic's own",
                         PART_FAN)
            return
        if not self._klippers_set_fan_speed():
            logging.info("vo_part_fan: M106 and M107 run their macros; "
                         "SET_FAN_SPEED isn't Klipper's own")
            return
        self.set_fan_speed = self.gcode.ready_gcode_handlers["SET_FAN_SPEED"]
        self.fan = fan
        for name, handler in (("M106", self.cmd_M106),
                              ("M107", self.cmd_M107)):
            reason = self._why_not(name)
            if reason is not None:
                logging.info("vo_part_fan: %s runs its macro: %s", name,
                             reason)
                continue
            self.originals[name] = self.gcode.register_command(name, None)
            self.gcode.register_command(
                name, handler, desc=self.gcode.gcode_help.get(name))
        if self.originals:
            logging.info("vo_part_fan: part fan %s without the macro",
                         " and ".join(sorted(self.originals)))

    def _why_not(self, name):
        """Why NAME's macro has to run, or None when it's Valve Oil's."""
        macro = self.printer.lookup_object("gcode_macro " + name, None)
        handler = self.gcode.ready_gcode_handlers.get(name)
        if macro is None or getattr(handler, "__self__", None) is not macro:
            return "another command is registered as %s" % (name,)
        if self.hashes.get(name) != SHIPPED_MACROS[name]:
            return "the [gcode_macro %s] in the config isn't Valve Oil's" \
                % (name,)
        return None

    def _klippers_set_fan_speed(self):
        """Whether SET_FAN_SPEED is still the one fan_generic registered:
        the lambda the dispatcher's register_command wraps every extended
        command in, around the lambda its register_mux_command dispatches a
        mux command with, both closing over this dispatcher. Each Klipper
        function holds one lambda, and every handler it makes runs that
        lambda's code object, so a wrapper of any shape fails."""
        outer = self.gcode.ready_gcode_handlers.get("SET_FAN_SPEED")
        values = self._klipper_lambda(outer, "register_command")
        if values is None:
            return False
        inner = [value for value in values if value is not self.gcode]
        return len(inner) == 1 and self._klipper_lambda(
            inner[0], "register_mux_command") is not None

    def _klipper_lambda(self, func, maker):
        """func's closure values when func is the lambda the dispatcher's
        method `maker` creates, closing over this dispatcher; else None."""
        method = getattr(type(self.gcode), maker, None)
        consts = getattr(getattr(method, "__code__", None), "co_consts", ())
        lambdas = [c for c in consts if isinstance(c, types.CodeType)]
        if len(lambdas) != 1 \
                or getattr(func, "__code__", None) is not lambdas[0]:
            return None
        values = []
        for cell in getattr(func, "__closure__", None) or ():
            try:
                values.append(cell.cell_contents)
            except ValueError:
                return None
        if not any(value is self.gcode for value in values):
            return None
        return values

    def _wrap_set_fan_speed(self, fan_generic):
        """Put this module's SET_FAN_SPEED FAN=cooling_fan in front of the
        fan's; returns the fan's, or None without the fan."""
        mux = getattr(self.gcode, "mux_commands", {}).get("SET_FAN_SPEED")
        if fan_generic is None or mux is None or PART_FAN not in mux[1]:
            return None
        values = mux[1]
        original = values[PART_FAN]

        def cmd_SET_FAN_SPEED(gcmd):
            original(gcmd)
            self._end_cooldown()
        values[PART_FAN] = cmd_SET_FAN_SPEED
        return original

    # ---------------------------------------------------------- cooldown
    def _end_cooldown(self):
        cooldown = self.cooldown
        if cooldown is None or self._keeping:
            return
        variables = cooldown.variables
        if variables.get("active"):
            # As SET_GCODE_VARIABLE sets it: a new dict, which status
            # updates see as a change.
            variables = dict(variables)
            variables["active"] = 0
            cooldown.variables = variables

    @contextlib.contextmanager
    def keep_cooldown(self):
        """Part fan changes inside this leave the cancel's cooldown going."""
        self._keeping += 1
        try:
            yield
        finally:
            self._keeping -= 1

    # ---------------------------------------------------------- commands
    def _taken(self):
        """Whether something has replaced SET_FAN_SPEED since klippy:ready;
        it has to see the macros' SET_FAN_SPEED."""
        return self.gcode.ready_gcode_handlers.get("SET_FAN_SPEED") \
            is not self.set_fan_speed

    def cmd_M106(self, gcmd):
        params = gcmd.get_command_parameters()
        value = params.get("S")
        if params.get("P", "0") != "0" or value is None \
                or PLAIN_NUMBER.match(value) is None or self._taken():
            # Other fans, no S, an S the macro reads its own way, or a
            # SET_FAN_SPEED that isn't Klipper's.
            return self.originals["M106"](gcmd)
        self.fan.set_speed_from_command(float(value) / 255.0)
        self._end_cooldown()

    def cmd_M107(self, gcmd):
        params = gcmd.get_command_parameters()
        if any(key != "M" for key in params) or self._taken():
            return self.originals["M107"](gcmd)
        cooldown = self.cooldown
        if cooldown is None:
            # The macro reads the cooldown; let it say it's missing.
            return self.originals["M107"](gcmd)
        if cooldown.variables.get("holding"):
            # The cancel's own print end; the fan stays at full.
            return
        self.fan.set_speed_from_command(0.)
        self._end_cooldown()


def load_config(config):
    return PartFan(config)
