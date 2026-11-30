from __future__ import annotations

import hashlib
import logging
import sys
import threading
import types
import unittest
from unittest import mock

from installer.tests.klipper_fakes import FEED_TIME, BoxAutoFeed, CommandError, Reactor, load_extra

cold_cut = load_extra("cold_cut")

# Klipper's greenlet, which only names the running command here.
sys.modules.setdefault("greenlet", types.SimpleNamespace(getcurrent=lambda: None))
box_flow_recovery = load_extra("box_flow_recovery")

MIN_EXTRUDE_TEMP = 135.


class Params:
    """Klipper's GCodeCommand for a command line."""

    def __init__(self, line):
        self.line = line
        self.params = dict(arg.split("=", 1) for arg in line.split()[1:] if "=" in arg)

    def get_commandline(self):
        return self.line

    def get(self, name, default=None):
        return self.params.get(name, default)

    def get_command_parameters(self):
        return dict(self.params)

    def respond_info(self, message):
        pass

    def get_float(self, name, default=None, above=None):
        if name not in self.params:
            if default is None:
                raise CommandError("Error on '%s': missing %s" % (self.line, name))
            return default
        value = float(self.params[name])
        if above is not None and value <= above:
            raise CommandError("Error on '%s': %s must be above %s" % (self.line, name, above))
        return value


class Heater:
    """QIDI's heater: can_extrude follows every temperature reading."""

    def __init__(self, temp):
        self.lock = threading.Lock()
        self.min_extrude_temp = MIN_EXTRUDE_TEMP
        self.smoothed_temp = temp
        self.can_extrude = temp >= MIN_EXTRUDE_TEMP

    def temperature_callback(self):
        with self.lock:
            self.can_extrude = self.smoothed_temp >= self.min_extrude_temp


class Extruder:
    """QIDI's extruder check, which refuses retracts too."""

    def __init__(self, heater):
        self.heater = heater

    def get_heater(self):
        return self.heater

    def check_move(self, move):
        if not self.heater.can_extrude:
            raise CommandError("Extrude below minimum temp")


class Printer:
    def __init__(self, temp, print_state="standby", task=None, cut_error=None):
        self.heater = Heater(temp)
        self.extruder = Extruder(self.heater)
        self.command_error = CommandError
        self.scripts = []
        self.moves = []
        self.handlers = {}
        self.cut_error = cut_error
        self.shutdown = False
        # Events sent, with the queued moves' end when each was sent.
        self.events = []
        self.last_move_time = 0.
        printer = self
        toolhead = types.SimpleNamespace(
            get_extruder=lambda: self.extruder,
            get_status=lambda e: {"max_accel": 20000.},
            get_position=lambda: [0., 0., 0., sum(self.moves)],
            get_last_move_time=lambda: self.last_move_time,
        )
        statuses = {
            "toolhead": toolhead,
            "print_stats": types.SimpleNamespace(get_status=lambda e: {"state": print_state}),
            "multi_color_controller": types.SimpleNamespace(
                get_status=lambda e: {"task": task or {"flow_id": None, "current_queue": [],
                                                       "current_step": None, "is_paused": False}}),
        }

        class GCode:
            def register_command(self, name, handler, desc=None):
                printer.handlers[name] = handler

            def run_script_from_command(self, script):
                printer.scripts.append(script)
                command = script.split()[0]
                if command in printer.handlers:
                    printer.handlers[command](Params(script))
                elif script == cold_cut.CUT_MACRO:
                    self.run_script_from_command("_VO_CUTTER_STRIKE EXIT_X=15 EXIT_F=8000")
                elif script == cold_cut.STRIKE_MACRO:
                    printer.heater.temperature_callback()
                    printer.move(-4.)
                    if printer.cut_error:
                        raise CommandError(printer.cut_error)

        self.objects = dict(statuses, gcode=GCode())

    def move(self, e):
        self.extruder.check_move(types.SimpleNamespace(axes_d=[0., 0., 0., e]))
        self.moves.append(e)
        self.last_move_time += 1.

    def send_event(self, event, *params):
        self.events.append((event,) + params)

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def get_reactor(self):
        return types.SimpleNamespace(monotonic=lambda: 0., pause=lambda waketime: waketime, NEVER=9e15,
                                     register_timer=lambda callback, waketime=9e15: callback,
                                     update_timer=lambda timer, waketime: None)

    def is_shutdown(self):
        return self.shutdown


class GCmd:
    def __init__(self):
        self.messages = []

    def error(self, message):
        return CommandError(message)

    def respond_info(self, message):
        self.messages.append(message)


def make(printer):
    config = types.SimpleNamespace(get_printer=lambda: printer)
    return cold_cut.ColdCut(config)


class ColdRetractsTest(unittest.TestCase):
    """Only retracts get past the cold-extrusion check, and only while held."""

    def test_cold_nozzle_retracts_but_does_not_extrude_while_held(self) -> None:
        printer = Printer(25.)
        module = make(printer)
        with self.assertRaises(CommandError):
            printer.move(-4.)
        with module.cold_retracts():
            printer.heater.temperature_callback()
            printer.move(-4.)
            printer.move(-120.)
            with self.assertRaises(CommandError):
                printer.move(5.)
        with self.assertRaises(CommandError):
            printer.move(-4.)
        printer.heater.temperature_callback()
        self.assertEqual(printer.moves, [-4., -120.])
        self.assertEqual(printer.heater.min_extrude_temp, MIN_EXTRUDE_TEMP)
        self.assertFalse(printer.heater.can_extrude)
        self.assertNotIn("check_move", vars(printer.extruder))

    def test_hot_nozzle_still_extrudes_while_held(self) -> None:
        printer = Printer(200.)
        with make(printer).cold_retracts():
            printer.move(5.)
        printer.move(5.)
        self.assertEqual(printer.moves, [5., 5.])
        self.assertTrue(printer.heater.can_extrude)

    def test_error_inside_restores_the_check(self) -> None:
        printer = Printer(25.)
        with self.assertRaises(RuntimeError):
            with make(printer).cold_retracts():
                raise RuntimeError("step failed")
        with self.assertRaises(CommandError):
            printer.move(-4.)


class CutterStrikeTest(unittest.TestCase):
    """Every cut presses the cutter through _VO_CUTTER_STRIKE, which pulls
    back at any nozzle temperature and always leaves the cutter."""

    LEAVE = "G1 X15.000 F8000.000"

    def strike(self, printer):
        make(printer)
        printer.handlers["_VO_CUTTER_STRIKE"](Params("_VO_CUTTER_STRIKE EXIT_X=15 EXIT_F=8000"))

    def test_cold_cut_by_hand_or_while_paused_pulls_back_and_leaves(self) -> None:
        for state in ("standby", "paused", "printing"):
            with self.subTest(state=state):
                printer = Printer(25., print_state=state)
                self.strike(printer)
                self.assertEqual(printer.moves, [-4.])
                self.assertEqual(printer.scripts[-1], self.LEAVE)
                with self.assertRaises(CommandError):
                    printer.move(-4.)

    def test_failed_strike_still_leaves_the_cutter(self) -> None:
        printer = Printer(25., cut_error="Move out of range")
        with self.assertRaisesRegex(CommandError, "Move out of range"):
            self.strike(printer)
        self.assertEqual(printer.scripts[-1], self.LEAVE)
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_strike_is_announced_to_the_step_loss_monitor(self) -> None:
        # The end event carries the print time the strike's last queued move
        # ends, the pull-back here, so the monitor waits for the strike to
        # happen, not only to be queued; also after a failed strike.
        for cut_error in (None, "Move out of range"):
            with self.subTest(cut_error=cut_error):
                printer = Printer(25., cut_error=cut_error)
                try:
                    self.strike(printer)
                except CommandError:
                    pass
                self.assertEqual(printer.events, [(cold_cut.STRIKE_BEGIN_EVENT,),
                                                  (cold_cut.STRIKE_END_EVENT, 1.)])

    def test_no_move_after_a_shutdown(self) -> None:
        printer = Printer(25., cut_error="MCU shutdown")
        printer.shutdown = True
        with self.assertRaises(CommandError):
            self.strike(printer)
        self.assertNotIn(self.LEAVE, printer.scripts)
        self.assertEqual(printer.events[-1], (cold_cut.STRIKE_END_EVENT, None))


class ColdCutCommandTest(unittest.TestCase):
    def run_cut(self, printer):
        make(printer)
        gcmd = GCmd()
        printer.handlers["VO_CUT_FILAMENT"](gcmd)
        return gcmd

    def test_cuts_cold_after_homing_and_restores_state(self) -> None:
        printer = Printer(25.)
        gcmd = self.run_cut(printer)
        self.assertEqual(printer.scripts[:3], [
            "SAVE_GCODE_STATE NAME=vo_cut_filament",
            "G28 O X Y",
            "_VO_CUT_FILAMENT_MOTION",
        ])
        self.assertEqual(printer.scripts[-2:], [
            "G1 X15.000 F8000.000",
            "SET_VELOCITY_LIMIT ACCEL=20000.000\nRESTORE_GCODE_STATE NAME=vo_cut_filament",
        ])
        self.assertEqual(printer.moves, [-4.])
        self.assertEqual(gcmd.messages, ["Filament cut."])
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_failed_cut_still_restores_state_and_the_check(self) -> None:
        printer = Printer(25., cut_error="Move out of range")
        with self.assertRaises(CommandError):
            self.run_cut(printer)
        self.assertEqual(printer.scripts[-1],
                         "SET_VELOCITY_LIMIT ACCEL=20000.000\nRESTORE_GCODE_STATE NAME=vo_cut_filament")
        with self.assertRaises(CommandError):
            printer.move(-4.)

    def test_refused_during_a_print_or_box_flow(self) -> None:
        for kwargs in ({"print_state": "printing"}, {"print_state": "paused"},
                       {"task": {"flow_id": 3, "current_queue": ["BOX_UNLOAD"],
                                 "current_step": "BOX_UNLOAD", "is_paused": False}},
                       {"task": {"flow_id": 1, "current_queue": [],
                                 "current_step": "BOX_LOAD", "is_paused": True}}):
            with self.subTest(**kwargs):
                printer = Printer(25., **kwargs)
                with self.assertRaises(CommandError):
                    self.run_cut(printer)
                self.assertEqual((printer.scripts, printer.moves), ([], []))



class Dispatcher:
    """Klipper's G-code dispatch: registered handlers, G1 E moves, and the
    rest recorded."""

    def __init__(self, printer):
        self.printer = printer
        self.handlers = {}
        self.gcode_help = {}
        self.sent = []
        self.messages = []

    def register_command(self, name, handler, desc=None):
        if handler is None:
            return self.handlers.pop(name, None)
        assert name not in self.handlers, name
        self.handlers[name] = handler
        if desc is not None:
            self.gcode_help[name] = desc

    def run_script_from_command(self, script):
        for line in script.split("\n"):
            line = line.strip()
            if not line:
                continue
            self.sent.append(line)
            command = line.split()[0]
            if command == "G1" and " E" in line:
                self.printer.move(float(line.split(" E")[1].split()[0]))
            elif command == "CUT_FILAMENT_1":
                self.run_script_from_command("_VO_CUTTER_STRIKE EXIT_X=15 EXIT_F=3000")
            elif command == cold_cut.STRIKE_MACRO:
                self.printer.move(-4.)
            elif command in self.handlers:
                self.handlers[command](Params(line))

    def respond_info(self, message):
        self.messages.append(message)

    def respond_raw(self, message):
        self.messages.append(message)


class Task:
    def __init__(self, steps):
        self.queue = list(steps)
        self.current_step = None
        self.is_paused = False
        self.is_cancelled = False


class Manager:
    """QIDI's TaskQueueManager on firmware 01.01.07.01, as the harness ran it."""

    FLOW_MAP = {3: ["BOX_HEAT", "BOX_CUT", "BOX_UNLOAD"],
                6: ["EXT_HEAT", "EXT_LOAD", "EXT_WIPE"]}

    def __init__(self, gcode):
        self.gcode = gcode
        self.current_task = None
        self.current_flow_temp = None
        self.wipe_errors = 0
        # The Box slot whose unload from the toolhead BOX_UNLOAD runs.
        self.stepper = None
        run = gcode.run_script_from_command
        self.method_map = {
            "BOX_HEAT": lambda: run("MOVE_TO_TRASH\nM109 S%s" % (self.current_flow_temp,)) or True,
            "BOX_CUT": lambda: run("CUT_FILAMENT_1") or True,
            "BOX_UNLOAD": self.unload,
            "EXT_HEAT": lambda: run("MOVE_TO_TRASH\nM109 S%s" % (self.current_flow_temp,)) or True,
            "EXT_LOAD": lambda: True,
            "EXT_WIPE": self.external_wipe,
        }

    def external_wipe(self):
        # QIDI's ExternalAdapter.wipe: its script's errors raise, and it
        # returns False once the script has run.
        self.gcode.run_script_from_command("MOVE_TO_TRASH\nWIPE_NOZZLE_DROP\nM118 cleaning complete")
        if self.wipe_errors:
            self.wipe_errors -= 1
            raise CommandError("Move out of range")
        return False

    def unload(self):
        run = self.gcode.run_script_from_command
        run("MOVE_TO_TRASH\n")
        run("M109 S%s" % (self.current_flow_temp if self.current_flow_temp is not None else 0,))
        return self.stepper.extruder_unload_single_func()

    def start_flow(self, flow_id, on_complete):
        self.current_task = Task(self.FLOW_MAP[flow_id])
        self.on_complete = on_complete
        self._run()

    def _run(self):
        task = self.current_task
        while task.queue:
            task.current_step = task.queue[0]
            if not self.method_map[task.current_step]():
                task.is_paused = True
                self.gcode.respond_info("Step %s failed. Pausing flow." % (task.current_step,))
                return
            task.queue.pop(0)
        self.on_complete(task)
        self.current_task = None
        self.current_flow_temp = None

    def retry(self, can_next=0):
        if self.current_flow_temp is not None:
            self.gcode.run_script_from_command("M109 S%s\n" % (self.current_flow_temp,))
        self.current_task.is_paused = False
        self._run()

    def stop(self):
        self.current_task = None


class Controller:
    def __init__(self, gcode, flow):
        self.gcode = gcode
        self.flow = flow
        self.task_queue_manager = Manager(gcode)
        for name in ("UNLOAD_FILAMENT_CONTROL", "EJECT_FILAMENT_CONTROL"):
            gcode.register_command(name, self.cmd_FILAMENT_CONTROL)
        gcode.register_command("FLOW_STOP", lambda gcmd: self.task_queue_manager.stop())
        gcode.register_command("FLOW_RETRY", lambda gcmd: self.task_queue_manager.retry())
        gcode.register_command("T_MANAGER", lambda gcmd: None)

    def cmd_FILAMENT_CONTROL(self, gcmd):
        manager = self.task_queue_manager
        manager.current_flow_temp = 260
        manager.start_flow(self.flow, self.normal_complete_script)

    def normal_complete_script(self, task):
        self.gcode.run_script_from_command(
            "MOVE_TO_TRASH\nM104 S0\nSET_STEPPER_ENABLE STEPPER=extruder enable=0\n")
        if self.task_queue_manager.current_flow_temp is not None:
            self.gcode.run_script_from_command("G4 P5000\nWIPE_NOZZLE_DROP\n")


class FilamentCommand:
    def __init__(self, **params):
        self.params = params

    def get_int(self, name, default=None, minval=None, maxval=None):
        return int(self.params.get(name, default)) if self.params.get(name, default) is not None else None

    def get(self, name, default=None):
        return self.params.get(name, default)

    def error(self, message):
        return CommandError(message)

    def respond_info(self, message):
        pass


class ColdBoxFlowTest(unittest.TestCase):
    """COLD=1 refused while a print runs. Kept here because the G-code flow
    harness can't send a console command while QIDI's print loop runs: the
    loop is one timer there, and its timers aren't greenlets. The paused case
    and the cold flows themselves are gcode_flow/test_box_flows.py's."""

    def test_cold_refused_while_a_print_runs(self) -> None:
        """COLD=1 skips the flow's heating and lets cold pull-backs through;
        a running print's filament and temperature aren't the operator's to
        change that way, so nothing may be sent or moved."""
        printer = Printer(25., print_state="printing")
        gcode = printer.objects["gcode"] = Dispatcher(printer)
        printer.objects["multi_color_controller"] = Controller(gcode, 3)
        config = types.SimpleNamespace(get_printer=lambda: printer)
        printer.objects["vo_cold_cut"] = cold_cut.ColdCut(config)
        printer.register_event_handler = lambda event, handler: None
        box_flow_recovery.BoxFlowRecovery(config)._handle_ready()
        with self.assertRaises(CommandError):
            gcode.handlers["UNLOAD_FILAMENT_CONTROL"](FilamentCommand(SLOT=2, COLD=1))
        self.assertEqual((gcode.sent, printer.moves), ([], []))


class BoxStepper:
    """QIDI's Box slot, as the harness ran its unload from the toolhead on the
    Max 4, Plus 5, and Smart 5: after the pull-back, 10 mm pulls while the
    toolhead sensor detects filament, up to seven, and three attempts in all
    before QDE_004_008. The Box pulls only once the sensor is clear."""

    stepper_name = "slot2"

    def __init__(self, printer, gcode, clears_after, pull="G1 E-10 F300"):
        self.printer = printer
        self.gcode = gcode
        self.clears_after = clears_after
        self.pull = pull
        self.box_pulls = 0
        self.start = None
        self.runout_helper = self
        # Tied to the extruder by QIDI's slot_sync, and on in Klipper's motor tracking.
        self.sync_extruder_bind_stepper = False
        self.enabled = False

    @property
    def filament_present(self):
        pulled = -sum(self.printer.moves[self.start:]) if self.start is not None else 0.
        return int(self.clears_after is None or pulled < self.clears_after)

    def sync_unbind_extruder(self):
        if self.sync_extruder_bind_stepper:
            self.sync_extruder_bind_stepper = False
            self.extruder_stepper.sync_to_extruder("")

    def disable_stepper(self):
        self.enabled = False

    def extruder_unload_single_func(self):
        self.start = len(self.printer.moves)
        getattr(self, "during_unload", lambda: None)()
        # QIDI aborts auto-feed, unbinds the slot, and ties it to the extruder for the pull-back.
        extruder_stepper = getattr(self, "extruder_stepper", None)
        if extruder_stepper is not None:
            self.printer.lookup_object("box_autofeed").auto_abort()
            self.sync_extruder_bind_stepper = True
            extruder_stepper.sync_to_extruder("extruder")
            self.enabled = True
        sensor = self.printer.lookup_object(box_flow_recovery.TOOLHEAD_SENSOR)
        for attempt in range(3):
            if attempt:
                self.gcode.run_script_from_command("G1 Y380 F9000\nG1 X30 F9000\nG1 X30 Y30 F15000\nM400")
            for line in ("M83\n", "G1 E-30 F300\n", "M400\n", "G1 E-55 F600\n", "M400\n"):
                self.gcode.run_script_from_command(line)
            for _ in range(7):
                if not sensor.runout_helper.filament_present:
                    break
                for line in ("M83\n", self.pull + "\n", "M400\n"):
                    self.gcode.run_script_from_command(line)
            if not sensor.runout_helper.filament_present:
                self.box_pulls += 1
                self.printer.objects["box_extras"].b_endstop_state = 1
                if extruder_stepper is not None:
                    self.sync_unbind_extruder()
                    self.disable_stepper()
                return True
        self.gcode.run_script_from_command("MOVE_TO_TRASH\nM400")
        self.gcode.respond_info("Code:QDE_004_008; Message:Extruder unloading failure.")
        if extruder_stepper is not None:
            self.sync_unbind_extruder()
            self.disable_stepper()
        return False


class BoxMcu:
    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name


class SlotStepper:
    """Klipper's MCU_stepper of a Box slot: resetting its step clock, as a homing end does, goes to its Box."""

    def __init__(self, printer, name, mcu):
        self.printer, self.name, self.mcu = printer, name, mcu

    def get_mcu(self):
        return self.mcu

    def note_homing_end(self):
        self.printer.lookup_object("box_autofeed").reset_step_clock(self.name)


class ExtruderStepper:
    """QIDI's slot extruder_stepper; notes the slot's step clock on its Box whenever it is tied to the extruder."""

    def __init__(self, printer, stepper):
        self.printer, self.stepper = printer, stepper
        self.synced = None
        self.at_sync = []

    def sync_to_extruder(self, name):
        self.synced = name or None
        if name:
            autofeed = self.printer.lookup_object("box_autofeed")
            self.at_sync.append((autofeed.offset(self.stepper.name), autofeed.device(self.stepper.name).state))


def qidi_box(printer, stepper, reactor):
    """QIDI's auto-feed for the slot STEPPER unloads (slot2 on Box 1) and slot5 on Box 2."""
    box1, box2 = (BoxMcu("mcu_box%d" % number) for number in (1, 2))
    stepper.extruder_stepper = ExtruderStepper(printer, SlotStepper(printer, "slot2", box1))
    stepper.stepper = stepper.extruder_stepper.stepper
    other = types.SimpleNamespace(stepper_name="slot5", stepper=SlotStepper(printer, "slot5", box2))
    autofeed = printer.objects["box_autofeed"] = BoxAutoFeed(reactor, {"slot2": stepper, "slot5": other})
    return autofeed, other


def arm(autofeed, box_stepper):
    """QIDI's slot_sync(True): arm auto-feed on the slot."""
    autofeed.auto_start(40, 40, 18, 1, box_stepper)


class BoxUnloadSetup:
    """An idle printer with Valve Oil's flow recovery on QIDI's Box flows, slot2 at the toolhead."""

    def setUp(self) -> None:
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def setup(self, clears_after, print_state="standby", box=False, objects=None, **stepper):
        printer = Printer(260., print_state=print_state)
        reactor = self.reactor = Reactor()
        reactor.on_pause = lambda waketime: setattr(reactor, "now", max(reactor.now, waketime))
        printer.get_reactor = lambda: reactor
        gcode = printer.objects["gcode"] = Dispatcher(printer)
        controller = Controller(gcode, 3)
        manager = controller.task_queue_manager
        stepper = manager.stepper = BoxStepper(printer, gcode, clears_after, **stepper)
        if box:
            printer.objects["toolhead"].wait_moves = lambda: None
            printer.objects["toolhead"].flush_step_generation = lambda: None
            self.autofeed, self.other = qidi_box(printer, stepper, reactor)
            gcode.handlers["SET_LIMIT_A"] = self.autofeed.cmd_SET_LIMIT_A
        printer.objects["multi_color_controller"] = controller
        printer.objects[box_flow_recovery.TOOLHEAD_SENSOR] = stepper
        printer.objects["box_extras"] = types.SimpleNamespace(b_endstop_state=0)
        printer.objects.update(objects or {})
        printer.lookup_objects = lambda prefix: [("box_stepper slot2", stepper)]
        printer.register_event_handler = lambda event, handler: None
        gcode.handlers["PAUSE"] = lambda gcmd: gcode.sent.append("PAUSED")

        def tool_change(gcmd):
            # T_MANAGER runs a print's tool change steps itself.
            manager.current_task = Task(["BOX_CUT", "BOX_UNLOAD", "BOX_LOAD"])
            manager.method_map["BOX_LOAD"] = lambda: True
            manager._run()
        gcode.handlers["T_MANAGER"] = tool_change
        config = types.SimpleNamespace(get_printer=lambda: printer)
        box_flow_recovery.BoxFlowRecovery(config)._handle_ready()
        return printer, gcode, manager, stepper

    def unload(self, gcode):
        gcode.handlers["UNLOAD_FILAMENT_CONTROL"](FilamentCommand(SLOT=2))


class AutoFeedArmTest(BoxUnloadSetup, unittest.TestCase):
    """QIDI arming auto-feed on a slot whose Box is feeding, as print start's tool change does after the purge,
    leaves the slot's step clock where Klipper has it."""

    def test_qidi_arm_keeps_the_slots_step_clock_whatever_the_box_is_doing(self) -> None:
        for name, since_feed in (("feeding", FEED_TIME / 2), ("in the 10 ms after a feed", FEED_TIME + .005),
                                 ("between feeds", None)):
            with self.subTest(name):
                printer, gcode, manager, stepper = self.setup(40., box=True)
                autofeed = self.autofeed
                arm(autofeed, stepper)
                autofeed.buffer(True)
                if since_feed is None:
                    autofeed.buffer(False)
                    since_feed = 2 * FEED_TIME
                self.reactor.now += since_feed
                arm(autofeed, stepper)
                autofeed.buffer(False)
                self.reactor.now += 2 * FEED_TIME
                self.assertEqual(autofeed.offset("slot2"), 0.)
                self.assertEqual((autofeed.bind_stepper, autofeed.device("slot2").state), ("slot2", 1))
                self.assertFalse(autofeed.box_shut_down)

    def test_other_wrappers_of_qidis_arm_still_run(self) -> None:
        printer, gcode, manager, stepper = self.setup(40., box=True)
        autofeed, calls = self.autofeed, []
        inner = autofeed.auto_start
        autofeed.auto_start = lambda *args: (calls.append(args[4].stepper_name), inner(*args))[1]
        arm(autofeed, stepper)
        self.assertEqual(calls, ["slot2"])
        self.assertEqual(autofeed.bind_stepper, "slot2")
        self.assertGreater(autofeed.aborts, 0)

    def test_arm_where_klipper_cant_wait_is_left_as_qidis(self) -> None:
        # Klipper's reactor can't pause in the serial reader's thread.
        printer, gcode, manager, stepper = self.setup(40., box=True)
        autofeed, now = self.autofeed, self.reactor.now
        thread = threading.Thread(target=arm, args=(autofeed, stepper))
        thread.start()
        thread.join()
        self.assertEqual(autofeed.bind_stepper, "slot2")
        self.assertEqual((autofeed.aborts, self.reactor.now), (0, now))


class ToolheadUnloadTest(BoxUnloadSetup, unittest.TestCase):
    """Filament caught at the toolhead stops a Box unload 20 mm past its
    pull-back, on any Box code's pulls, instead of three rounds of
    pull-backs; the slot's step clock is reset before it is tied to the
    extruder. The caught-filament flows themselves are gcode_flow's."""

    def test_filament_that_clears_within_two_pulls_unloads_as_qidis_does(self) -> None:
        for clears_after, pulls in ((40., []), (95., [-10.]), (105., [-10., -10.])):
            with self.subTest(clears_after=clears_after):
                printer, gcode, manager, stepper = self.setup(clears_after)
                self.unload(gcode)
                self.assertEqual(printer.moves, [-30., -55.] + pulls)
                self.assertEqual(stepper.box_pulls, 1)
                self.assertIsNone(manager.current_task)

    def test_pulls_klipper_did_not_move_say_so(self) -> None:
        printer, gcode, manager, stepper = self.setup(40.)
        printer.move = lambda e: None
        with self.assertRaises(CommandError) as caught:
            self.unload(gcode)
        self.assertEqual(stepper.box_pulls, 0)
        message = str(caught.exception)
        self.assertIn("didn't move the extruder for the 105 mm", message)
        self.assertNotIn("Something is holding", message)

    def test_unload_pulls_back_with_its_slots_box_idle_and_step_clock_reset(self) -> None:
        def feeding(autofeed, stepper, other):
            arm(autofeed, stepper)
            autofeed.buffer(True)
            self.reactor.now += FEED_TIME / 2

        def feed_just_ended(autofeed, stepper, other):
            # QIDI's abort in the 10 ms after a feed's last step only switches the motor off, and the Box then
            # starts the next feed itself while the buffer wants one.
            arm(autofeed, stepper)
            autofeed.buffer(True)
            self.reactor.now += FEED_TIME + .005

        def armed(autofeed, stepper, other):
            arm(autofeed, stepper)
            autofeed.buffer(False)

        def other_box_set_up_last(autofeed, stepper, other):
            # QIDI's abort, and MCB_AUTO_ABORT, then reach Box 2 while Box 1 feeds the slot being unloaded.
            feeding(autofeed, stepper, other)
            arm(autofeed, other)

        for before in (feeding, feed_just_ended, armed, other_box_set_up_last):
            with self.subTest(before.__name__):
                printer, gcode, manager, stepper = self.setup(40., box=True)
                autofeed = self.autofeed
                before(autofeed, stepper, self.other)
                buffer = autofeed.limit_a_state
                self.unload(gcode)
                self.assertEqual(stepper.box_pulls, 1)
                # Tied to the extruder with nothing stepping it on the Box and its clock Klipper's.
                self.assertEqual(stepper.extruder_stepper.at_sync, [(0., 0)])
                self.assertFalse(autofeed.box_shut_down)
                # QIDI's next arm tells the Box what the buffer switch last said.
                self.assertEqual(autofeed.limit_a_state, buffer)
                arm(autofeed, stepper)
                self.assertEqual(autofeed.device("slot2").limit, buffer)
                self.assertNotIn("sync_to_extruder", vars(stepper.extruder_stepper))

    def test_unload_log_counts_the_box_feeds_before_and_during_it(self) -> None:
        logging.disable(logging.NOTSET)
        root = logging.getLogger()
        lines = []
        capture = logging.Handler(logging.INFO)
        capture.emit = lambda record: lines.append(record.getMessage())
        root.addHandler(capture)
        self.addCleanup(root.removeHandler, capture)
        self.addCleanup(root.setLevel, root.level)
        root.setLevel(logging.INFO)
        # vo_box_watch counts the feeds each Box starts; QIDI keeps what it last read from the buffer switch.
        boxes = {"mcu_box1": types.SimpleNamespace(feeds=0), "mcu_box2": types.SimpleNamespace(feeds=0)}
        autofeed = types.SimpleNamespace(limit_a_state=0)
        printer, gcode, manager, stepper = self.setup(
            40., objects={"vo_box_watch": types.SimpleNamespace(boxes=boxes), "box_autofeed": autofeed})
        boxes["mcu_box1"].feeds += 2
        boxes["mcu_box2"].feeds += 1

        def during_unload():
            boxes["mcu_box1"].feeds += 1
            autofeed.limit_a_state = 1
        stepper.during_unload = during_unload
        # Klipper makes the slot motor's steps, synced to the extruder, when the M400 after a pull runs.
        flushed = []
        real_run = gcode.run_script_from_command
        gcode.run_script_from_command = lambda script: (real_run(script), script.strip() == "M400"
                                                        and flushed.append(sum(printer.moves)))
        stepper.stepper = types.SimpleNamespace(get_mcu_position=lambda: flushed[-1] * 100 if flushed else 0,
                                                get_step_dist=lambda: .01)
        self.unload(gcode)
        self.unload(gcode)
        unloads = [line for line in lines if "1C unload from the toolhead" in line]
        self.assertIn("slot motor moved -85 mm during the pulls", unloads[0])
        self.assertIn("Box auto-feed 3 feeds before it since the last unload from the toolhead, 1 during it, "
                      "buffer switch pressed", unloads[0])
        self.assertIn("Box auto-feed 0 feeds before it since the last unload from the toolhead, 1 during it",
                      unloads[1])

    def test_box_code_with_other_pulls_stops_after_the_same_20_mm(self) -> None:
        printer, gcode, manager, stepper = self.setup(None, pull="G1 E-5 F600")
        with self.assertRaises(CommandError):
            self.unload(gcode)
        self.assertEqual(printer.moves, [-30., -55., -5., -5., -5., -5.])
        self.assertEqual(stepper.box_pulls, 0)
        self.assertTrue(manager.current_task.is_paused)

class ExternalLoadTest(unittest.TestCase):
    """QIDI's external-spool load ends with a wipe that reports failure after
    it has run."""

    def load(self, reviewed, wipe_errors=0):
        printer = Printer(25.)
        gcode = printer.objects["gcode"] = Dispatcher(printer)
        controller = Controller(gcode, 6)
        manager = controller.task_queue_manager
        manager.wipe_errors = wipe_errors
        printer.objects["multi_color_controller"] = controller
        config = types.SimpleNamespace(get_printer=lambda: printer)
        printer.register_event_handler = lambda event, handler: None
        with open(__file__, "rb") as f:
            build = hashlib.sha256(f.read()).hexdigest()
        builds = frozenset((build,)) if reviewed else box_flow_recovery.EXTERNAL_WIPE_FALSE_BUILDS
        with mock.patch.object(box_flow_recovery, "EXTERNAL_WIPE_FALSE_BUILDS", builds):
            box_flow_recovery.BoxFlowRecovery(config)._handle_ready()
            completed = []
            try:
                manager.start_flow(6, completed.append)
            except CommandError:
                pass
        return gcode, manager, completed

    def test_load_completes_after_the_wipe_runs(self) -> None:
        gcode, manager, completed = self.load(reviewed=True)
        self.assertIn("M118 cleaning complete", gcode.sent)
        self.assertEqual(len(completed), 1)
        self.assertIsNone(manager.current_task)
        self.assertFalse(any("failed" in message for message in gcode.messages))

    def test_wipe_error_still_pauses_the_flow(self) -> None:
        gcode, manager, completed = self.load(reviewed=True, wipe_errors=1)
        self.assertEqual(completed, [])
        self.assertTrue(manager.current_task.is_paused)
        self.assertIn("Step EXT_WIPE failed. Pausing flow.", gcode.messages)

    def test_other_builds_keep_qidis_result(self) -> None:
        gcode, manager, completed = self.load(reviewed=False)
        self.assertEqual(completed, [])
        self.assertTrue(manager.current_task.is_paused)
        self.assertIn("Step EXT_WIPE failed. Pausing flow.", gcode.messages)


if __name__ == "__main__":
    unittest.main()
