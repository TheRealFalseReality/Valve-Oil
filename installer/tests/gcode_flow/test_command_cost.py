"""What a print's commands cost Klipper's main loop, and that the cheaper paths do what the expensive ones did. A field
Max 4 slipped X and Y after a 0.71 s main-loop block (2026-11-30), with Klipper busy about 54% of a core for the whole
print; its slicer's overhang fan setting alone sent 33,978 M106 (OpenSpec change reduce-klipper-command-cost). Valve
Oil's Klipper (klipper/klippy) parses and moves here as on the printer; vo_klipper_fixes' copies for QIDI's Klipper
are tested in installer/tests/klipper/test_klipper_fixes.py."""
from __future__ import annotations

import random
import shlex
import types
import unittest


from installer.tests.gcode_flow import checks
from installer.tests.gcode_flow.printer import FIRMWARE, KLIPPY, FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup
from installer.tests.helpers import load_source

# Part fan commands a slicer, the console, and Valve Oil's macros send, and some they shouldn't.
FAN_COMMANDS = (
    "M106 S255", "M106 S0", "M106 S128", "M106 S127.5", "M106 S.5", "M106 S255.", "M106 P0 S64", "M106", "M106 P0",
    "M106 SABC", "M106 S-1", "M106 S1e2", "M106 P2 S128", "M106 P2", "M106 P3 S100", "M106 P3 S0", "M106 P4 S1",
    "M106 P4 S0", "M106 P1 S100", "M106 P00 S100", "M107", "M107 P2", "M106 S200 ; comment",
    # Python's float raises on these where the macro's |float reads 0.
    "M106 S1.2.3", "M106 S5-", "M106 S.", "M106 S1..",
)


def shlex_words(text):
    """Klipper's extended parameter split, as it was: shlex with # and ; comments."""
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = "#;"
    return list(lexer)


def parameter_texts(count=200000, seed=11):
    """Parameter text for an extended command: everything up to five characters from a set that has every
    character shlex treats specially, then random longer ones."""
    alphabet = list("Aa0=._ \t\r\n\"'\\#;\xa0\x0b")
    rnd = random.Random(seed)
    for length in range(4):
        for i in range(len(alphabet) ** length):
            text, n = "", i
            for _ in range(length):
                n, digit = divmod(n, len(alphabet))
                text += alphabet[digit]
            yield text
    for _ in range(count):
        yield "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 24)))


def fan_state(printer):
    cooldown = printer.lookup_object("gcode_macro _VO_CANCEL_COOLDOWN").variables
    return (printer.lookup_object("fan_generic cooling_fan").speed,
            printer.lookup_object("fan_generic auxiliary_cooling_fan").speed
            if printer.lookup_object("fan_generic auxiliary_cooling_fan", None) else None,
            printer.lookup_object("fan_generic chamber_circulation_fan").speed
            if printer.lookup_object("fan_generic chamber_circulation_fan", None) else None,
            cooldown.get("active"), cooldown.get("holding"))


def use_macros(printer):
    """Put the M106 and M107 macros back in front, as when vo_part_fan stands down."""
    part_fan = printer.lookup_object("vo_part_fan")
    for name, original in part_fan.originals.items():
        printer.gcode.register_command(name, None)
        printer.gcode.register_command(name, original)


class PartFanTests(checks.FlowTestCase):
    def test_part_fan_commands_skip_the_macros_on_every_printer(self):
        """The fast path is what saves the time, and it stands down when the shipped M106 or M107 changes without
        its hash (vo_part_fan.SHIPPED_MACROS); this fails then, with the hash Klipper's config reader gives."""
        for printer_id in FIRMWARE:
            with self.subTest(printer=printer_id):
                printer = FlowPrinter(printer_id, box=BoxSetup())
                part_fan = printer.lookup_object("vo_part_fan")
                self.assertEqual(sorted(part_fan.originals), ["M106", "M107"],
                                 "update vo_part_fan.SHIPPED_MACROS to %s" % (part_fan.hashes,))
                printer.trace.clear()
                printer.run("M106 S128\nM107")
                self.assertEqual([c.name for c in printer.trace], ["M106", "M107"])

    def test_part_fan_commands_do_what_the_macros_do(self):
        """Every fan command, with and without a cancel holding the fan on, has to leave the fans, the cancel
        cooldown, and the console as the macros do."""
        def run(printer_id, macros, holding):
            printer = FlowPrinter(printer_id, box=BoxSetup())
            if macros:
                use_macros(printer)
            printer.run("SET_GCODE_VARIABLE MACRO=_VO_CANCEL_COOLDOWN VARIABLE=holding VALUE=%d" % holding)
            states = []
            for command in FAN_COMMANDS:
                printer.run("SET_GCODE_VARIABLE MACRO=_VO_CANCEL_COOLDOWN VARIABLE=active VALUE=1")
                printer.responses.lines.clear()
                try:
                    printer.run(command)
                    error = None
                except printer.command_error as e:
                    error = str(e)
                states.append((command, fan_state(printer), error, list(printer.responses.lines)))
            return states
        for printer_id in FIRMWARE:
            for holding in (0, 1):
                with self.subTest(printer=printer_id, holding=holding):
                    self.assertEqual(run(printer_id, False, holding), run(printer_id, True, holding))

    def test_part_fan_commands_set_the_fans_the_macro_describes(self):
        """The equivalence test above can't see a change both paths share, such as the macro's own reading of M106.
        M106 without S runs the fan at full, and only no P or P0 is the part fan (the macro's description: P0 part
        cooling, P2 auxiliary, P3 exhaust, P4 polar cooler)."""
        printer = FlowPrinter("max4", box=BoxSetup())
        fan = printer.lookup_object("fan_generic cooling_fan")
        for command, speed in (("M106 S51", .2), ("M106", 1.), ("M106 P1 S100", 1.), ("M106 P2 S255", 1.),
                               ("M107", 0.), ("M106 P0 S255", 1.), ("M106 S0", 0.)):
            printer.run(command)
            self.assertAlmostEqual(fan.speed, speed, msg=command)

    def test_the_part_fan_macro_renders_no_blank_lines(self):
        """The macro still runs for anything the fast path passes on, and each blank line it rendered was a command
        for Klipper to dispatch; trimming its tags mustn't glue two commands onto one line."""
        printer = FlowPrinter("max4", box=BoxSetup())
        use_macros(printer)
        rendered = []
        macro = printer.lookup_object("gcode_macro M106")
        run = macro.template.run_gcode_from_command

        def capture(context=None):
            rendered.append(macro.template.render(context))
            return run(context)
        macro.template.run_gcode_from_command = capture
        for command in ("M106 S128", "M106 P2 S128", "M106 P3 S128", "M106 P4 S1"):
            rendered.clear()
            printer.run(command)
            lines = rendered[0].split("\n")
            self.assertEqual([line for line in lines if not line.strip()], [], command)
            self.assertTrue(all(line.strip().count("SET_") <= 1 for line in lines), (command, lines))


class SpeedOnlyMoveTests(checks.FlowTestCase):
    def test_a_speed_change_queues_no_move_and_sets_the_next_moves_speed(self):
        """Slicers send G1 F<speed> on a line of its own, 55,565 times in the field print; each built a move of no
        length for the toolhead to drop."""
        printer = FlowPrinter("max4", box=BoxSetup())
        printer.start_print("G1 X100 Y100 F6000\nG1 F3000\nG1 F3000\nG1 X120 Y100\nG1 F600\nG1 X120 Y120 E1\n")
        checks.assert_no_errors(self, printer)
        moves = printer.toolhead.moves
        self.assertEqual([m.end[:2] for m in moves[-2:]], [(120., 100.), (120., 120.)])
        self.assertAlmostEqual(moves[-2].speed, 50.)
        self.assertAlmostEqual(moves[-1].speed, 10.)

    def test_a_speed_change_after_an_outside_move_moves_back_first(self):
        """A module that moves the toolhead without telling G-code (a direct toolhead move) left G-code's position
        behind; the next G1, speed only or not, has always moved back to it. Without that a following G1 E would
        extrude along the way back."""
        printer = FlowPrinter("max4", box=BoxSetup())
        printer.idle(at=(150., 150., 5.))
        heater = printer.lookup_object("heaters").lookup_heater("extruder")
        heater.set_temp(220.)
        heater.set_smoothed_temp(220.)
        printer.run("G90\nM83\nG1 X100 Y100 F6000")
        printer.toolhead.move([110., 110., 5., 0.], 50.)
        before = len(printer.toolhead.moves)
        printer.run("G1 F3000\nG1 E1 F300")
        moves = printer.toolhead.moves[before:]
        self.assertEqual([(m.end[:2], m.end[3] - m.start[3]) for m in moves], [((100., 100.), 0.), ((100., 100.), 1.)])

    def test_a_move_the_extruder_accumulator_held_back_is_sent_after_it_turns_off(self):
        """QIDI's toolhead, which Valve Oil's Klipper keeps, drops a whole move, XY included, whose extrusion is under
        e_d while SET_EXTRUDER_ENABLE is on; QIDI's virtual_sdcard turns it on and off around outer walls for fuzzy
        skin. The G1 F after it has to carry the toolhead to G-code's position, as it did."""
        printer = FlowPrinter("max4", box=BoxSetup())
        printer.idle(at=(150., 150., 5.))
        heater = printer.lookup_object("heaters").lookup_heater("extruder")
        heater.set_temp(220.)
        heater.set_smoothed_temp(220.)
        toolhead = printer.toolhead
        move = toolhead.move

        def accumulating(newpos, speed):
            if getattr(toolhead, "e_enable", False) and 0 < abs(newpos[3] - toolhead.commanded_pos[3]) < .01:
                return
            move(newpos, speed)
        toolhead.move = accumulating
        printer.lookup_object("gcode_move").move_with_transform = accumulating
        printer.run("G90\nM83\nG1 X100 Y100 E1 F6000")
        toolhead.e_enable = True
        printer.run("G1 X102 E.005")
        toolhead.e_enable = False
        printer.run("G1 F3000")
        self.assertEqual(toolhead.commanded_pos[:2], [102., 100.])


    def flow_printer(self):
        printer = FlowPrinter("max4", box=BoxSetup())
        printer.idle(at=(150., 150., 5.))
        heater = printer.lookup_object("heaters").lookup_heater("extruder")
        heater.set_temp(220.)
        heater.set_smoothed_temp(220.)
        return printer

    def test_a_speed_change_once_the_accumulator_is_on_goes_through(self):
        """QIDI's virtual_sdcard turns SET_EXTRUDER_ENABLE on before outer walls, and its accumulator resets on every
        G1 that reaches the toolhead."""
        printer = self.flow_printer()
        toolhead = printer.toolhead
        seen = []
        move = toolhead.move
        printer.lookup_object("gcode_move").move_with_transform = lambda newpos, speed: (
            seen.append(list(newpos)), move(newpos, speed))
        printer.run("G90\nM83\nG1 X100 Y100 F6000")
        toolhead.e_enable = True
        printer.run("G1 F3000")
        toolhead.e_enable = False
        self.assertEqual(len(seen), 2)

    def test_a_reset_while_the_move_waited_isnt_lost(self):
        """A move can wait for queue space and let a position reset run meanwhile (BED_MESH_OFFSET, a mesh load);
        the next G1 F has to go through the transforms after it, as it always did."""
        printer = self.flow_printer()
        gcode_move = printer.lookup_object("gcode_move")
        seen = []
        move = gcode_move.move_with_transform

        def waiting(newpos, speed):
            seen.append(list(newpos))
            move(newpos, speed)
            if len(seen) == 1:
                gcode_move.reset_last_position()
        gcode_move.move_with_transform = waiting
        printer.run("G90\nM83\nG1 X100 Y100 F6000\nG1 F3000")
        self.assertEqual(len(seen), 2)

    def test_a_position_a_module_changed_directly_is_moved_to(self):
        """A module that edits G-code's position in place, without a move, has always had the next G1 F carry the
        toolhead there."""
        printer = self.flow_printer()
        printer.run("G90\nM83\nG1 X100 Y100 F6000")
        printer.lookup_object("gcode_move").last_position[1] = 110.
        printer.run("G1 F3000")
        self.assertEqual(printer.toolhead.commanded_pos[:2], [100., 110.])

    def test_cancelled_parts_move_as_they_did(self):
        """Once a part is cancelled, exclude_object enters or leaves it on whatever move comes next and sets its
        retract compensation from that move. A G1 F right after EXCLUDE_OBJECT_END was that move; skipping it took the
        next travel along another path and retracted 0.6 mm where it had retracted 0.8 mm."""
        script = "\n".join([
            "EXCLUDE_OBJECT_DEFINE NAME=A CENTER=100,100", "EXCLUDE_OBJECT_DEFINE NAME=B CENTER=200,200",
            "EXCLUDE_OBJECT_DEFINE NAME=C CENTER=300,300", "EXCLUDE_OBJECT NAME=B", "EXCLUDE_OBJECT NAME=C",
            "EXCLUDE_OBJECT_START NAME=A", "G1 X100 Y100 Z.2 F30000", "G1 E.8 F1800", "G1 X110 Y100 E.5 F3000",
            "G1 X110 Y110 E.5", "G1 X100 Y110 E.5", "G1 X100 Y100 E.5", "G1 X110 Y100 E.5", "G1 X110 Y110 E.5",
            "G1 E-.8 F1800", "EXCLUDE_OBJECT_END NAME=A", "G1 X200 Y200 F30000", "EXCLUDE_OBJECT_START NAME=B",
            "G1 E.8 F1800", "G1 X210 Y200 E.5 F3000", "G1 X210 Y210 E.5", "G1 E-.8 F1800",
            "EXCLUDE_OBJECT_END NAME=B", "G1 F30000", "G1 E-.2 F1800", "G1 X300 Y300 F30000",
            "EXCLUDE_OBJECT_START NAME=C", "G1 E.8 F1800", "G1 X310 Y300 E.5 F3000", "G1 E-.8 F1800",
            "EXCLUDE_OBJECT_END NAME=C", "G1 F30000", "G1 X100 Y100 F30000", "EXCLUDE_OBJECT_START NAME=A",
            "G1 F1800", "G1 E.8 F1800", "G1 X110 Y100 E.5 F3000", "EXCLUDE_OBJECT_END NAME=A", ""])

        def moves(every_g1_moves):
            printer = FlowPrinter("max4", box=BoxSetup())
            printer.idle(at=(150., 150., 5.))
            heater = printer.lookup_object("heaters").lookup_heater("extruder")
            heater.set_temp(220.)
            heater.set_smoothed_temp(220.)
            if every_g1_moves:
                # cmd_G1 as it was: nothing counts as already sent.
                move = printer.lookup_object("gcode_move")

                def g1(gcmd):
                    move.sent_position = None
                    move.cmd_G1(gcmd)
                for cmd in ("G0", "G1"):
                    printer.gcode.register_command(cmd, None)
                    printer.gcode.register_command(cmd, g1)
            printer.run("G90\nM83")
            before = len(printer.toolhead.moves)
            printer.run(script)
            checks.assert_no_errors(self, printer)
            return [(m.start, m.end, m.speed) for m in printer.toolhead.moves[before:]]

        self.assertEqual(moves(False), moves(True))


    def test_a_speed_change_after_a_position_reset_goes_through_the_transforms(self):
        """reset_last_position asks the move transforms for the position (BED_MESH_OFFSET, a mesh load,
        ACTIVATE_EXTRUDER), and a transform may apply what it picked up then on the next move, as Klipper's
        z_thermal_adjust applies a frame temperature change. A G1 F after it has always carried that change."""
        import importlib
        z_thermal_adjust = importlib.import_module("extras.z_thermal_adjust")

        def moves(every_g1_moves):
            printer = FlowPrinter("max4", box=BoxSetup())
            printer.idle(at=(150., 150., 5.))
            adjuster = object.__new__(z_thermal_adjust.ZThermalAdjuster)
            adjuster.printer, adjuster.gcode = printer, printer.gcode
            adjuster.temp_coeff, adjuster.off_above_z, adjuster.max_z_adjust_mm = -.01, 1e8, 1e8
            adjuster.smoothed_temp = adjuster.ref_temperature = 30.
            adjuster.z_adjust_mm = adjuster.last_z_adjust_mm = 0.
            adjuster.adjust_enable, adjuster.last_position, adjuster.z_step_dist = True, [0.] * 4, .0025
            move = printer.lookup_object("gcode_move")
            adjuster.next_transform = move.set_move_transform(adjuster, force=True)
            move.reset_last_position()
            if every_g1_moves:
                def g1(gcmd):
                    move.sent_position = None
                    move.cmd_G1(gcmd)
                for cmd in ("G0", "G1"):
                    printer.gcode.register_command(cmd, None)
                    printer.gcode.register_command(cmd, g1)
            printer.run("G90\nM83\nG1 X100 Y100 F6000")
            before = len(printer.toolhead.moves)
            adjuster.smoothed_temp = 40.
            move.reset_last_position()
            printer.run("G1 F3000")
            return [(m.start, m.end) for m in printer.toolhead.moves[before:]]

        self.assertEqual(moves(False), moves(True))
        self.assertEqual(len(moves(False)), 1)


class ParameterTests(checks.FlowTestCase):
    def setUp(self):
        super().setUp()
        self.printer = FlowPrinter("max4", box=BoxSetup())
        self.gcode = self.printer.gcode

    def parse(self, text):
        gcmd = self.gcode.create_gcode_command("SET_X", "SET_X " + text, {})
        return dict(self.gcode._get_extended_params(gcmd).get_command_parameters())

    def test_parameters_split_as_shlex_splits_them(self):
        """Text without quotes, backslashes, or comments skips shlex; it has to give shlex's parameters, or the same
        Malformed command error, for any text."""
        for text in parameter_texts():
            try:
                expected = ("ok", {k.upper(): v for k, v in (w.split("=", 1) for w in shlex_words(text))})
            except ValueError:
                expected = ("error",)
            try:
                got = ("ok", self.parse(text))
            except self.printer.command_error:
                got = ("error",)
            self.assertEqual(got, expected, repr(text))

    def test_a_wrapped_command_is_parsed_once(self):
        """Valve Oil's wrappers (SET_VELOCITY_LIMIT, EXCLUDE_OBJECT_START, ...) hand the command on to the handler
        they replaced, which parsed it again."""
        seen = []
        self.gcode.register_command("VO_TEST_INNER", lambda gcmd: seen.append(gcmd.get("A")))
        inner = self.gcode.register_command("VO_TEST_INNER", None)
        # The wrapper's own reading of the parameters shows whether the inner handler parsed them again.
        self.gcode.register_command("VO_TEST_INNER", lambda gcmd: (
            gcmd.get_command_parameters().__setitem__("A", "2"), inner(gcmd)))
        calls = []
        parse = self.gcode._get_extended_params
        self.gcode._get_extended_params = lambda gcmd: calls.append(gcmd._extended) or parse(gcmd)
        self.printer.run("VO_TEST_INNER A=1 B='two words'")
        self.assertEqual(seen, ["2"])
        self.assertEqual(calls, [False, True])


class BlankLineTests(checks.FlowTestCase):
    def test_blank_lines_are_skipped_only_where_ignoring_them_changes_nothing(self):
        """A blank script line went to cmd_default, which ignores it while ready. Not ready it raises Klipper's state
        message, and from the console it's acknowledged with "ok"; both stay."""
        printer = FlowPrinter("max4", box=BoxSetup())
        gcode = printer.gcode
        handled = []
        gcode.cmd_default = lambda gcmd: handled.append(gcmd.get_commandline())
        gcode._process_commands(["", "  ", "\t"], need_ack=False)
        self.assertEqual(handled, [])
        gcode._process_commands(["", " "], need_ack=True)
        self.assertEqual(handled, ["", ""])
        self.assertEqual(printer.responses.lines[-2:], ["ok", "ok"])
        handled.clear()
        gcode.is_printer_ready = False
        gcode._process_commands([""], need_ack=False)
        self.assertEqual(handled, [""])


class FakeGcmd:
    def __init__(self, params):
        self.params = {k: str(v) for k, v in params.items()}
        self.replies = []

    def get_command_parameters(self):
        return self.params

    def get_float(self, name, default, minval=None, maxval=None):
        return float(self.params[name]) if name in self.params else default

    def respond_info(self, msg, log=True):
        self.replies.append(msg)


class PressureAdvanceTests(checks.FlowTestCase):
    def test_the_same_values_again_say_nothing(self):
        """Slicers send SET_PRESSURE_ADVANCE at every layer, each a klippy.log line and a console reply (285 in the
        field print). The values still apply each time; an operator asking for them still gets them."""
        extruder = load_source("vo_test_extruder", KLIPPY / "kinematics/extruder.py", stand_ins={
            name: types.ModuleType(name) for name in ("stepper", "chelper")})
        stepper = object.__new__(extruder.ExtruderStepper)
        stepper.name = "extruder"
        stepper.pressure_advance, stepper.pressure_advance_smooth_time = 0., .04
        applied, logged = [], []
        stepper._set_pressure_advance = lambda pa, st: applied.append((pa, st)) or setattr(
            stepper, "pressure_advance", pa) or setattr(stepper, "pressure_advance_smooth_time", st)
        rollover = {}

        def set_rollover_info(self, name, info, log=True):
            rollover[name] = info
            if log:
                logged.append(info)
        stepper.printer = type("P", (), {"set_rollover_info": set_rollover_info})()
        replies, headers = [], []
        # The first is the config's value: a new klippy.log still has to start with it.
        for params in ({"ADVANCE": 0.}, {"ADVANCE": .034}, {"ADVANCE": .034}, {"ADVANCE": .034, "SMOOTH_TIME": .04},
                       {}, {"SMOOTH_TIME": .02}):
            gcmd = FakeGcmd(params)
            stepper.cmd_SET_PRESSURE_ADVANCE(gcmd)
            replies.append(len(gcmd.replies))
            headers.append(rollover.get("extruder"))
        self.assertEqual(replies, [0, 1, 0, 0, 1, 1])
        self.assertEqual(len(applied), 6)
        self.assertEqual(len(logged), 3)
        self.assertEqual(headers[0], "extruder: pressure_advance: 0.000000\npressure_advance_smooth_time: 0.040000")
        self.assertEqual(headers[-1], "extruder: pressure_advance: 0.034000\npressure_advance_smooth_time: 0.020000")


if __name__ == "__main__":
    unittest.main()
