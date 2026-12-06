"""vo_part_fan stands down for an M106 or M107 that isn't Valve Oil's, and ends the cancel's cooldown on part fan speed
commands only. Its fast path against the shipped macros is tested end to end in
installer/tests/gcode_flow/test_command_cost.py."""
from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import load_extra

part_fan = load_extra("part_fan")

SHIPPED_M106 = "\n".join(["{% set p = params.P|default(0)|int %}", "SET_FAN_SPEED FAN=cooling_fan SPEED={speed}"])


class Macro:
    def __init__(self, variables=None):
        self.variables = variables or {}

    def cmd(self, gcmd):
        gcmd.ran_macro = True


class Fan:
    def __init__(self):
        self.speeds = []

    def set_speed_from_command(self, value):
        self.speeds.append(value)


class FanGeneric:
    def __init__(self):
        self.fan = Fan()
        self.commands = []

    def cmd_SET_FAN_SPEED(self, gcmd):
        self.commands.append(gcmd)


class Gcode:
    """Klipper's G-code dispatcher as far as commands are registered: extended commands get Klipper's parameter
    lambda, and a mux command the dispatcher's own lambda inside it (klipper/klippy/gcode.py, QIDI's the same)."""

    def __init__(self):
        self.ready_gcode_handlers = {}
        self.gcode_help = {}
        self.mux_commands = {}

    def register_command(self, cmd, func, desc=None):
        if func is None:
            return self.ready_gcode_handlers.pop(cmd, None)
        if not cmd.startswith("M"):
            origfunc = func
            func = lambda params: origfunc(self._get_extended_params(params))
        self.ready_gcode_handlers[cmd] = func

    def register_mux_command(self, cmd, key, value, func):
        prev = self.mux_commands.get(cmd)
        if prev is None:
            handler = lambda gcmd: self._cmd_mux(cmd, gcmd)
            self.register_command(cmd, handler)
            self.mux_commands[cmd] = prev = (key, {})
        prev[1][value] = func

    def _get_extended_params(self, gcmd):
        return gcmd

    def _cmd_mux(self, command, gcmd):
        key, values = self.mux_commands[command]
        values[gcmd.get_command_parameters()[key]](gcmd)


class Gcmd:
    def __init__(self, **params):
        self.params = dict(params)
        self.ran_macro = False
        self.ran = []

    def get_command_parameters(self):
        return self.params


class Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback


class Config:
    def __init__(self, printer, sections):
        self.printer, self.sections = printer, sections

    def get_printer(self):
        return self.printer

    def has_section(self, name):
        return name in self.sections

    def getsection(self, name):
        text = self.sections[name]
        return type("Section", (), {"get": lambda self, option, default=None: text})()


def build(m106_text, m107_text="SET_FAN_SPEED FAN=cooling_fan SPEED=0", fan=True):
    gcode = Gcode()
    macros = {"M106": Macro(), "M107": Macro()}
    cooldown = Macro({"active": 1, "holding": 0})
    objects = {"gcode": gcode, "gcode_macro M106": macros["M106"], "gcode_macro M107": macros["M107"],
               "gcode_macro _VO_CANCEL_COOLDOWN": cooldown}
    fan_generic = FanGeneric()
    if fan:
        objects["fan_generic cooling_fan"] = fan_generic
        gcode.register_mux_command("SET_FAN_SPEED", "FAN", "cooling_fan", fan_generic.cmd_SET_FAN_SPEED)
    # QIDI's auxiliary fan, as the exhaust and side fans: their speed isn't the part fan's.
    objects["fan_generic auxiliary_cooling_fan"] = other = FanGeneric()
    gcode.register_mux_command("SET_FAN_SPEED", "FAN", "auxiliary_cooling_fan", other.cmd_SET_FAN_SPEED)
    for name, macro in macros.items():
        gcode.ready_gcode_handlers[name] = macro.cmd
    printer = Printer(objects)
    module = part_fan.PartFan(Config(printer, {"gcode_macro M106": m106_text, "gcode_macro M107": m107_text}))
    return module, printer, gcode, fan_generic, cooldown


class PartFanTests(unittest.TestCase):
    def shipped(self):
        saved = dict(part_fan.SHIPPED_MACROS)
        self.addCleanup(part_fan.SHIPPED_MACROS.update, saved)
        part_fan.SHIPPED_MACROS.update(
            M106=part_fan.macro_hash(SHIPPED_M106),
            M107=part_fan.macro_hash("SET_FAN_SPEED FAN=cooling_fan SPEED=0"))

    def test_an_operators_own_m106_runs_and_m107_still_skips_its_macro(self):
        """An operator's own [gcode_macro M106] has to run as written; only the macros Valve Oil ships may be skipped,
        each judged on its own."""
        self.shipped()
        module, printer, gcode, fan_generic, _ = build("SET_FAN_SPEED FAN=cooling_fan SPEED=0.5\nM118 mine")
        with self.assertLogs(level="INFO") as logs:
            printer.handlers["klippy:ready"]()
        self.assertTrue(any("M106 runs its macro" in line for line in logs.output))
        gcmd = Gcmd(M="106", S="255")
        gcode.ready_gcode_handlers["M106"](gcmd)
        self.assertTrue(gcmd.ran_macro)
        gcode.ready_gcode_handlers["M107"](Gcmd(M="107"))
        self.assertEqual(fan_generic.fan.speeds, [0.])

    def test_same_text_with_other_spacing_still_counts_as_valve_oils(self):
        self.shipped()
        module, printer, gcode, fan_generic, _ = build("\n  " + SHIPPED_M106.replace("\n", "\n\n    ") + "  \n")
        printer.handlers["klippy:ready"]()
        gcode.ready_gcode_handlers["M106"](Gcmd(M="106", S="51"))
        self.assertEqual(fan_generic.fan.speeds, [51 / 255.])

    def test_without_a_part_fan_the_macros_run(self):
        self.shipped()
        module, printer, gcode, _, _ = build(SHIPPED_M106, fan=False)
        printer.handlers["klippy:ready"]()
        self.assertEqual(module.originals, {})

    def test_part_fan_speed_commands_end_the_cooldown_and_others_dont(self):
        """A fan slider during a cancel's cooldown has to keep its speed (the spec's "an operator fan command keeps
        the fan where it set it"); with no cooldown running nothing is written, so status updates see no change."""
        self.shipped()
        module, printer, gcode, fan_generic, cooldown = build(SHIPPED_M106)
        printer.handlers["klippy:ready"]()
        set_fan = gcode.mux_commands["SET_FAN_SPEED"][1]["cooling_fan"]
        with module.keep_cooldown():
            set_fan(Gcmd(FAN="cooling_fan", SPEED="1"))
        self.assertEqual(cooldown.variables["active"], 1)
        before = cooldown.variables
        set_fan(Gcmd(FAN="cooling_fan", SPEED="0.3"))
        self.assertEqual(len(fan_generic.commands), 2)
        self.assertEqual(cooldown.variables["active"], 0)
        self.assertIsNot(cooldown.variables, before)
        unchanged = cooldown.variables
        set_fan(Gcmd(FAN="cooling_fan", SPEED="0.5"))
        gcode.ready_gcode_handlers["M106"](Gcmd(M="106", S="10"))
        self.assertIs(cooldown.variables, unchanged)


    def test_other_fans_leave_the_cooldown_alone(self):
        """Only the part fan's speed is the operator's choice the cooldown has to keep; M106 P2, P3, and P4 run
        their macro, and another fan's SET_FAN_SPEED goes to that fan."""
        self.shipped()
        module, printer, gcode, fan_generic, cooldown = build(SHIPPED_M106)
        printer.handlers["klippy:ready"]()
        for params in ({"P": "2", "S": "255"}, {"P": "3", "S": "100"}, {"P": "4", "S": "0"}):
            gcmd = Gcmd(M="106", **params)
            gcode.ready_gcode_handlers["M106"](gcmd)
            self.assertTrue(gcmd.ran_macro, params)
        gcode.ready_gcode_handlers["SET_FAN_SPEED"](Gcmd(FAN="auxiliary_cooling_fan", SPEED="1"))
        self.assertEqual(cooldown.variables["active"], 1)
        self.assertEqual(fan_generic.fan.speeds, [])

    def assert_macros_run(self, module, printer, gcode, fan_generic, reason):
        with self.assertLogs(level="INFO") as logs:
            printer.handlers["klippy:ready"]()
        self.assertTrue(any(reason in line for line in logs.output), logs.output)
        for name, gcmd in (("M106", Gcmd(M="106", S="255")), ("M107", Gcmd(M="107"))):
            gcode.ready_gcode_handlers[name](gcmd)
            self.assertTrue(gcmd.ran_macro, name)
        self.assertEqual(fan_generic.fan.speeds, [])

    def test_another_m106_command_runs(self):
        """A module that registered its own M106 (not the [gcode_macro M106]) has to keep getting it."""
        self.shipped()
        module, printer, gcode, fan_generic, _ = build(SHIPPED_M106)
        mine = Macro()
        gcode.register_command("M106", None)
        gcode.register_command("M106", mine.cmd)
        with self.assertLogs(level="INFO") as logs:
            printer.handlers["klippy:ready"]()
        self.assertTrue(any("another command is registered as M106" in line for line in logs.output))
        gcmd = Gcmd(M="106", S="255")
        gcode.ready_gcode_handlers["M106"](gcmd)
        self.assertTrue(gcmd.ran_macro)
        self.assertEqual(fan_generic.fan.speeds, [])

    def test_a_part_fan_set_fan_speed_that_isnt_fan_generics_runs_the_macros(self):
        self.shipped()
        built = build(SHIPPED_M106)
        gcode = built[2]
        gcode.mux_commands["SET_FAN_SPEED"][1]["cooling_fan"] = lambda gcmd: None
        self.assert_macros_run(*built[:4], "isn't fan_generic's own")

    def test_a_wrapped_set_fan_speed_runs_the_macros(self):
        """A [gcode_macro SET_FAN_SPEED] with rename_existing, or another module's wrapper, saw every part fan M106
        and M107 through the macros' SET_FAN_SPEED and has to keep seeing them."""
        self.shipped()
        for wrap in ("macro", "function"):
            with self.subTest(wrap=wrap):
                built = build(SHIPPED_M106)
                gcode = built[2]
                original = gcode.register_command("SET_FAN_SPEED", None)
                if wrap == "macro":
                    gcode.ready_gcode_handlers["SET_FAN_SPEED"] = Macro().cmd
                else:
                    gcode.register_command("SET_FAN_SPEED", lambda gcmd: original(gcmd))
                self.assert_macros_run(*built[:4], "SET_FAN_SPEED isn't Klipper's own")

    def test_a_wrapper_shaped_like_klippers_isnt_taken_for_it(self):
        """Only Klipper's own two lambdas pass: a wrapper that parses the command itself before calling the original,
        or a method doing the same, still stands the fast path down."""
        self.shipped()
        for shape in ("parses then calls", "method", "Klipper's shape"):
            with self.subTest(shape=shape):
                module, printer, gcode, fan_generic, _ = build(SHIPPED_M106)
                original = gcode.register_command("SET_FAN_SPEED", None)
                if shape == "parses then calls":
                    def wrapper(gcmd):
                        return original(gcode._get_extended_params(gcmd))
                elif shape == "method":
                    class Wrapper:
                        def __init__(self):
                            self.gcode = gcode

                        def run(self, gcmd):
                            return original(self.gcode._get_extended_params(gcmd))
                    wrapper = Wrapper().run
                else:
                    # Klipper's own two lambdas, written out again around the inner one.
                    mux = original.__closure__[[c.cell_contents is gcode for c in original.__closure__].index(False)]
                    mux = mux.cell_contents

                    def wrapper(params):
                        return mux(gcode._get_extended_params(params))
                gcode.ready_gcode_handlers["SET_FAN_SPEED"] = wrapper
                printer.handlers["klippy:ready"]()
                self.assertEqual(module.originals, {})

    def test_a_set_fan_speed_from_another_dispatcher_isnt_this_ones(self):
        """Klipper's own lambdas, but made by another dispatcher (one from before a restart): it dispatches to its
        own fans."""
        self.shipped()
        module, printer, gcode, fan_generic, _ = build(SHIPPED_M106)
        other = Gcode()
        other.register_mux_command("SET_FAN_SPEED", "FAN", "cooling_fan", fan_generic.cmd_SET_FAN_SPEED)
        gcode.ready_gcode_handlers["SET_FAN_SPEED"] = other.ready_gcode_handlers["SET_FAN_SPEED"]
        printer.handlers["klippy:ready"]()
        self.assertEqual(module.originals, {})

    def test_a_set_fan_speed_wrapped_after_startup_gets_the_macros_again(self):
        self.shipped()
        module, printer, gcode, fan_generic, _ = build(SHIPPED_M106)
        printer.handlers["klippy:ready"]()
        gcode.ready_gcode_handlers["M106"](Gcmd(M="106", S="255"))
        self.assertEqual(fan_generic.fan.speeds, [1.])
        original = gcode.register_command("SET_FAN_SPEED", None)
        gcode.register_command("SET_FAN_SPEED", lambda gcmd: original(gcmd))
        for name, gcmd in (("M106", Gcmd(M="106", S="0")), ("M107", Gcmd(M="107"))):
            gcode.ready_gcode_handlers[name](gcmd)
            self.assertTrue(gcmd.ran_macro, name)
        self.assertEqual(fan_generic.fan.speeds, [1.])


if __name__ == "__main__":
    unittest.main()
