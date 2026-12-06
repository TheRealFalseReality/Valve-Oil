"""The VO screen (installer/system/vo_screen/): it reaches the printer only as Valve Oil UI does, sends the commands
Valve Oil UI sends, refuses what Valve Oil UI refuses, offers only what Klipper reports, and leaves saved defaults
alone when an operator chooses something for one print."""
from __future__ import annotations

import dataclasses
import json
import socket
import threading
import unittest
from typing import Any, Callable, Dict, List, Optional
from unittest import mock

from installer.system.vo_screen import box as qidi_box
from installer.system.vo_screen import moonraker
from installer.system.vo_screen import print_choice
from installer.system.vo_screen.app import App, Confirm
from installer.system.vo_screen.controls import Controls, Refused
from installer.system.vo_screen.job import read_job, read_runout, stage_of, stages_for
from installer.system.vo_screen.printer import build_model, subscription
from installer.system.vo_screen.screens import tabs
from installer.system.vo_screen.screens.paused import Paused
from installer.system.vo_screen.screens.print_setup import PrintSetup
from installer.system.vo_screen.screens.printing import ask_cancel
from installer.system.vo_screen.screens.temperatures import ask_cool_down
from installer.system.vo_screen.session import Session, State
from installer.system.vo_screen.status import StatusStore
from installer.system.vo_screen.system import ServiceError
from installer.tests.gcode_flow.printer import FlowPrinter
from installer.tests.gcode_flow.qidi import BoxSetup

WAIT = 10.0


# ---- a fake Moonraker on the other end of a socket pair -------------------------------------------------------------

class FakeMoonraker:
    """Moonraker's Unix socket API as the VO screen uses it: answers from `answers`, every request recorded."""

    def __init__(self, answers: Dict[str, Callable[[dict], Any]]):
        self.answers = answers
        self.requests: List[dict] = []
        self.connections = 0
        self.changed = threading.Condition()
        self.socket: Optional[socket.socket] = None
        self.sockets: List[socket.socket] = []

    def close(self) -> None:
        for sock in self.sockets:
            sock.close()

    def connect(self) -> socket.socket:
        ours, theirs = socket.socketpair()
        with self.changed:
            self.connections += 1
            self.socket = ours
            self.sockets.append(ours)
            self.changed.notify_all()
        threading.Thread(target=self._serve, args=(ours,), daemon=True).start()
        return theirs

    def wait_for(self, predicate: Callable[[], bool]) -> bool:
        """Until `predicate` holds, checked each time a connection or a request arrives."""
        with self.changed:
            return self.changed.wait_for(predicate, WAIT)

    def _serve(self, sock: socket.socket) -> None:
        buffer = b""
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buffer += chunk
            while moonraker.ETX in buffer:
                frame, buffer = buffer.split(moonraker.ETX, 1)
                request = json.loads(frame)
                with self.changed:
                    self.requests.append(request)
                    self.changed.notify_all()
                answer = self.answers.get(request["method"], lambda params: "ok")(request.get("params") or {})
                self.send({"jsonrpc": "2.0", "id": request["id"], "result": answer})

    def send(self, message: dict) -> None:
        self.socket.sendall(json.dumps(message).encode() + moonraker.ETX)

    def methods(self) -> List[str]:
        return [request["method"] for request in self.requests]


class Changes:
    """A session's on_change, which lets a test wait for a state the session reaches."""

    def __init__(self):
        self.changed = threading.Condition()

    def __call__(self) -> None:
        with self.changed:
            self.changed.notify_all()

    def wait_for(self, predicate: Callable[[], bool]) -> bool:
        with self.changed:
            return self.changed.wait_for(predicate, WAIT)


# ---- printers -------------------------------------------------------------------------------------------------------

def stock_model(printer_id: str):
    """The model Klipper's report gives on a printer with Valve Oil installed into its newest stock config."""
    printer = FlowPrinter(printer_id, box=BoxSetup(boxes=1))
    objects = [name for name, obj in printer.objects.items() if hasattr(obj, "get_status")]
    settings = printer.lookup_object("configfile").validate.status_settings
    return build_model(objects, settings, list(printer.gcode.ready_gcode_handlers)), objects


MAX4_OBJECTS = [
    "webhooks", "print_stats", "virtual_sdcard", "display_status", "toolhead", "gcode_move", "configfile",
    "print_stats_manager", "save_variables", "bed_mesh", "extruder", "heater_bed", "heater_generic chamber",
    "fan_generic cooling_fan", "fan_generic auxiliary_cooling_fan", "fan_generic auxiliary_cooling_fan2",
    "fan_generic chamber_circulation_fan", "filament_switch_sensor filament_switch_sensor", "multi_color_controller",
    "box_extras", "gcode_macro M106", "gcode_macro _CLIENT_LINEAR_MOVE", "heater_generic heater_box1",
    *[f"box_stepper slot{index}" for index in range(4)],
]
SMART5_OBJECTS = [obj for obj in MAX4_OBJECTS if obj not in (
    "heater_generic chamber", "fan_generic auxiliary_cooling_fan", "fan_generic auxiliary_cooling_fan2",
    "gcode_macro _CLIENT_LINEAR_MOVE")]
SETTINGS = {"extruder": {"min_temp": 0, "max_temp": 370, "target_max_temp": 350}, "heater_bed": {"max_temp": 120},
            "heater_generic chamber": {"max_temp": 70, "target_max_temp": 65}}
COMMANDS = ["BOX_START_DRYING", "BOX_STOP_DRYING", "VO_CUT_FILAMENT"]


def status(state: str = "standby", **changes) -> Dict[str, Dict[str, Any]]:
    infos = [{"index": index, "filament_id": "QF101", "filament_str": name, "filament_type": kind,
              "color_rgb_str": color, "box_max_temp": 65}
             for index, (name, kind, color) in enumerate((("PETG Black", "PETG", "23272E"),
                                                          ("PETG Blue", "PETG", "2F7FD8"),
                                                          ("PLA Orange", "PLA", "F2803A"), ("", "", "")))]
    result = {
        "webhooks": {"state": "ready"},
        "print_stats": {"state": state, "filename": "part.gcode" if state != "standby" else ""},
        "toolhead": {"homed_axes": "xyz", "position": [195.0, 120.0, 10.0, 0.0], "axis_minimum": [0, 0, 0, 0],
                     "axis_maximum": [390, 390, 340, 0]},
        "gcode_move": {"speed_factor": 1.0, "extrude_factor": 1.0, "homing_origin": [0, 0, 0.0, 0]},
        "configfile": {"save_config_pending": True},
        "save_variables": {"variables": {"box_count": 1, "enable_box": 1, "slot_sync": "slot1",
                                         "last_load_slot": "slot1", "vo_start_bed_mesh_profile": "",
                                         "enable_polar_cooler": 0}},
        "bed_mesh": {"profiles": {"textured": {}, "kamp": {}}},
        "extruder": {"temperature": 25.0, "target": 0}, "heater_bed": {"temperature": 25.0, "target": 0},
        "heater_generic chamber": {"temperature": 25.0, "target": 0},
        "fan_generic cooling_fan": {"speed": 0.0}, "fan_generic chamber_circulation_fan": {"speed": 0.0},
        "filament_switch_sensor filament_switch_sensor": {"filament_detected": True},
        "box_extras": {"b_endstop_state": 0, "boxes": [{"filament_info": infos, "dry_state": 0}]},
        "multi_color_controller": {"task": {}},
        "heater_generic heater_box1": {"temperature": 30.0, "target": 0},
        **{f"box_stepper slot{index}": {"runout_button": 0 if index < 3 else 1} for index in range(4)},
    }
    for obj, fields in changes.items():
        result[obj] = {**result.get(obj, {}), **fields}
    return result


def state(objects=MAX4_OBJECTS, job: str = "standby", **changes) -> State:
    return State(True, "ready", "", build_model(objects, SETTINGS, COMMANDS), status(job, **changes), frozenset())


class Sent:
    """A Sender that records what the controls send and answers each request with `answers`."""

    def __init__(self, answers: Optional[Dict[str, Any]] = None):
        self.answers = answers or {}
        self.gcodes: List[str] = []
        self.calls: List[tuple] = []

    def gcode(self, script: str, done=None) -> None:
        self.gcodes.append(script)
        if done is not None:
            done("ok", None)

    def rpc(self, method: str, params=None, done=None) -> None:
        self.calls.append((method, params))
        if done is not None:
            done(self.answers.get(method, "ok"), None)


class FakeSession(Sent):
    """What App needs of a session: a state, data, and a Sender."""

    def __init__(self, current: State, data: Optional[Dict[str, Any]] = None, answers=None):
        super().__init__(answers)
        self.current, self.data = current, data or {}

    def state(self) -> State:
        return self.current

    def fetch(self, key: str, method: str, params=None) -> Any:
        return self.data.get(key.split(":")[0] if key.startswith("meta:") else key)

    def fetch_file(self, key: str, root: str, path: str) -> Any:
        return None

    def forget(self, *prefixes: str) -> None:
        pass


class FakeSystem:
    """What App needs of the status service: its readings, and each action posted, answered from `answers`."""

    def __init__(self, readings: Optional[Dict[str, Any]] = None, answers: Optional[Dict[str, Any]] = None):
        self.readings, self.answers = readings or {}, answers or {}
        self.posted: List[tuple] = []

    def status(self) -> Any:
        return self.readings.get("status")

    def wifi(self) -> Any:
        return self.readings.get("wifi")

    def post(self, action: str, body: dict, done) -> None:
        self.posted.append((action, body))
        answer = self.answers.get(action, {})
        if isinstance(answer, ServiceError):
            done(None, answer)
        else:
            done(answer, None)


# ---- the connection -------------------------------------------------------------------------------------------------

class ConnectionTest(unittest.TestCase):
    def connection(self, fake: FakeMoonraker, **kwargs) -> moonraker.Connection:
        self.addCleanup(fake.close)
        opened = threading.Event()
        connection = moonraker.Connection(on_notify=lambda method, params: None,
                                          on_state=lambda up: opened.set() if up else None, connect=fake.connect,
                                          **kwargs)
        connection.start()
        self.addCleanup(connection.close)
        self.assertTrue(opened.wait(WAIT))
        return connection

    def test_requests_from_many_threads_each_get_their_own_answer(self):
        # The prototype's unlocked id counter could give two requests one id, and one caller another's answer.
        fake = FakeMoonraker({"echo": lambda params: params["n"]})
        connection = self.connection(fake)
        answers: Dict[int, Any] = {}

        def ask(n: int) -> None:
            answers[n] = connection.call("echo", {"n": n}, timeout=WAIT)

        threads = [threading.Thread(target=ask, args=(n,)) for n in range(200)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(WAIT)
        self.assertEqual(answers, {n: n for n in range(200)})
        ids = [request["id"] for request in fake.requests]
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_message_past_the_size_cap_drops_the_connection_and_it_comes_back(self):
        fake = FakeMoonraker({})
        waits: List[float] = []
        with mock.patch.object(moonraker, "MAX_FRAME", 1024):
            connection = self.connection(fake, wait=lambda seconds: waits.append(seconds) or False)
            failed: List[Exception] = []
            fake.answers["printer.info"] = lambda params: fake.socket.sendall(b"x" * 4096)  # and no ETX
            connection.request("printer.info", None, lambda result, error: failed.append(error))
            self.assertTrue(fake.wait_for(lambda: fake.connections == 2))
        self.assertIsInstance(failed[0], moonraker.Disconnected)

    def test_a_missing_moonraker_is_tried_again_with_growing_waits(self):
        fake = FakeMoonraker({})
        attempts = []

        def connect() -> socket.socket:
            attempts.append(1)
            if len(attempts) <= 4:
                raise ConnectionRefusedError("no socket yet")
            return fake.connect()

        waits: List[float] = []
        opened = threading.Event()
        self.addCleanup(fake.close)
        connection = moonraker.Connection(on_notify=lambda method, params: None,
                                          on_state=lambda up: opened.set() if up else None,
                                          connect=connect, wait=lambda seconds: waits.append(seconds) or False)
        connection.start()
        self.addCleanup(connection.close)
        self.assertTrue(opened.wait(WAIT))
        self.assertEqual(waits, list(moonraker.BACKOFF[:4]))


class SessionTest(unittest.TestCase):
    def test_it_subscribes_only_to_the_fields_the_screens_read(self):
        objects = MAX4_OBJECTS + ["motion_report", "exclude_object", "tmc2240 stepper_x", "probe"]
        settings_status = {"configfile": {"settings": SETTINGS}, "gcode": {"commands": {}}}
        fake = FakeMoonraker({
            "server.info": lambda params: {"klippy_state": "ready", "components": []},
            "printer.objects.list": lambda params: {"objects": objects},
            "printer.objects.query": lambda params: {"status": settings_status},
            "printer.objects.subscribe": lambda params: {"status": status()},
        })
        changes = Changes()
        self.addCleanup(fake.close)
        session = Session(on_change=changes, connect=fake.connect)
        session.start()
        self.addCleanup(session.close)
        self.assertTrue(changes.wait_for(lambda: session.state().ready))
        subscribe = next(request for request in fake.requests if request["method"] == "printer.objects.subscribe")
        wanted = subscribe["params"]["objects"]
        self.assertTrue(set(wanted) <= set(objects))
        self.assertNotIn("motion_report", wanted)
        self.assertNotIn("tmc2240 stepper_x", wanted)
        for obj, fields in wanted.items():
            self.assertIsInstance(fields, list, obj)  # never a whole object
        self.assertNotIn("settings", wanted["configfile"])
        self.assertEqual(session.state().status["toolhead"]["homed_axes"], "xyz")

    def test_box_controller_updates_merge_into_what_it_reported(self):
        store = StatusStore()
        store.replace({"multi_color_controller": {"task": {"current_step": "BOX_LOAD", "is_paused": False}}})
        store.update({"multi_color_controller": {"task": {"is_paused": True}}})
        self.assertEqual(store.snapshot()["multi_color_controller"]["task"],
                         {"current_step": "BOX_LOAD", "is_paused": True})


# ---- the printer model ----------------------------------------------------------------------------------------------

class PrinterModelTest(unittest.TestCase):
    def test_each_printer_offers_the_heaters_and_fans_its_klipper_reports(self):
        expected = {
            "max4": (["extruder", "heater_bed", "heater_generic chamber"],
                     [("fan_generic cooling_fan", 0), ("fan_generic auxiliary_cooling_fan", 2),
                      ("fan_generic chamber_circulation_fan", 3)], True),
            "plus5": (["extruder", "heater_bed", "heater_generic chamber"],
                      [("fan_generic cooling_fan", 0), ("fan_generic auxiliary_cooling_fan", 2),
                       ("fan_generic chamber_circulation_fan", 3)], True),
            "smart5": (["extruder", "heater_bed"],
                       [("fan_generic cooling_fan", 0), ("fan_generic chamber_circulation_fan", 3)], False),
        }
        for printer_id, (heaters, tune_fans, has_chamber) in expected.items():
            with self.subTest(printer_id):
                model, objects = stock_model(printer_id)
                self.assertEqual([heater.obj for heater in model.heaters], heaters)
                self.assertEqual([(fan.obj, fan.p_index) for fan in model.tune_fans], tune_fans)
                self.assertEqual(model.chamber is not None, has_chamber)
                self.assertEqual(model.aux_fan, has_chamber)
                self.assertTrue(model.box_controller)
                self.assertEqual(model.z_tilt, printer_id != "smart5")
                self.assertEqual(model.screws_tilt_adjust, printer_id != "smart5")
                fans = [fan.obj for fan in model.fans]
                self.assertEqual("fan_generic auxiliary_cooling_fan2" in fans, printer_id == "max4")
                self.assertFalse(any(obj in ("fan", "fan_generic cooling_filter_fan") for obj in fans))
                self.assertEqual("heater_generic chamber" in subscription(objects), has_chamber)

    def test_a_printer_without_a_chamber_or_aux_fan_is_offered_neither_anywhere(self):
        smart5 = state(SMART5_OBJECTS)
        app = App(FakeSession(smart5, {"presets": {"value": []}}), FakeSystem(), tabs, clock_now=lambda: 0.0,
                  monotonic=lambda: 0.0)
        for name in ("home", "control"):
            app.switch(name)
            for sub in ("move", "heat", "fans") if name == "control" else ("",):
                if sub:
                    app.tabs["control"].show(sub)
                app.compose(smart5)
        self.assertNotIn("heater_generic chamber", [heater.obj for heater in smart5.model.heaters])
        self.assertEqual([fan.label for fan in smart5.model.tune_fans], ["Part fan", "Exhaust fan"])
        self.assertEqual(stages_for(smart5.model)[1].key, "home")  # no chamber warm-up stage


# ---- guards ---------------------------------------------------------------------------------------------------------

class GuardTest(unittest.TestCase):
    def test_moves_homing_motors_off_and_save_config_are_refused_during_a_print(self):
        for job in ("printing", "paused"):
            current = state(job=job)
            sent = Sent()
            controls = Controls(sent, lambda message: None)
            for action, args in ((controls.jog, ("X", 10)), (controls.z_end, (True,)), (controls.home, ()),
                                 (controls.home, ("Z",)), (controls.motors_off, ()), (controls.save_config, ())):
                with self.subTest(job=job, action=action.__name__), self.assertRaises(Refused):
                    action(current, *args)
            self.assertEqual((sent.gcodes, sent.calls), ([], []))

    def test_save_config_is_sent_only_after_a_fresh_read_finds_no_print(self):
        for live, sends in (("standby", True), ("printing", False), ("paused", False)):
            sent = Sent({"printer.objects.query": {"status": {"print_stats": {"state": live}}}})
            reported: List[str] = []
            Controls(sent, reported.append).save_config(state())
            self.assertEqual(sent.gcodes, ["SAVE_CONFIG"] if sends else [], live)
            self.assertEqual(sent.calls, [("printer.objects.query", {"objects": {"print_stats": ["state"]}})])

    def test_a_jog_needs_the_axis_homed(self):
        controls = Controls(Sent(), lambda message: None)
        with self.assertRaises(Refused):
            controls.jog(state(toolhead={"homed_axes": "xy"}), "Z", 1)

    def test_cancel_and_cool_down_ask_first_during_a_print(self):
        printing = state(job="printing")
        session = FakeSession(printing)
        app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        ctx = app.context(printing)
        ask_cancel(ctx)
        ask_cool_down(ctx)
        self.assertEqual((session.gcodes, session.calls), ([], []))  # an accidental tap leaves the print going
        cool_down, cancel = app.stack.pop(), app.stack.pop()
        self.assertIsInstance(cancel, Confirm)
        cancel.action()
        cool_down.action()
        self.assertEqual(session.calls, [("printer.print.cancel", None)])
        self.assertEqual(session.gcodes, ["TURN_OFF_HEATERS"])

    def test_cool_down_between_prints_does_not_ask(self):
        idle = state()
        session = FakeSession(idle)
        app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        ask_cool_down(app.context(idle))
        self.assertEqual((app.stack, session.gcodes), ([], ["TURN_OFF_HEATERS"]))

    def test_a_print_from_an_empty_external_spool_is_refused(self):
        controls = Controls(Sent(), lambda message: None)
        current = state(save_variables={"variables": {"box_count": 0}},
                        **{"filament_switch_sensor filament_switch_sensor": {"filament_detected": False}})
        box = qidi_box.derive(current.status, current.model, qidi_box.Lists())
        with self.assertRaises(Refused):
            controls.start_print(current, "part.gcode", (qidi_box.FileTool(0, "PLA", ""),), True, {}, box)


# ---- the commands Valve Oil UI sends --------------------------------------------------------------------------------

class CommandTest(unittest.TestCase):
    def sends(self, action: Callable[[Controls], None]) -> List[str]:
        sent = Sent({"server.database.get_item": {"value": {"1": {"start": 1.0, "hours": 4, "temp": 50}}}})
        action(Controls(sent, lambda message: None, clock=lambda: 1000.0))
        return sent.gcodes

    def test_each_command_is_the_one_valve_oil_ui_sends(self):
        idle, smart5 = state(), state(SMART5_OBJECTS)
        at_end = state(toolhead={"position": [385.0, 120.0, 10.0, 0.0]})
        box = qidi_box.derive(idle.status, idle.model, qidi_box.Lists())
        fans = {fan.obj: fan for fan in idle.model.fans}
        tune = {fan.obj: fan for fan in idle.model.tune_fans}
        cases = {
            # Move.tsx and common.tsx jog, through Fluidd's client move macro, or a saved G-code state without it.
            "jog": (lambda c: c.jog(idle, "X", 10), ["_CLIENT_LINEAR_MOVE X=10 F=7800"]),
            "jog without the client macro": (lambda c: c.jog(smart5, "Y", -1), [
                "SAVE_GCODE_STATE NAME=_ui_movement\nG91\nG1 Y-1 F7800\nRESTORE_GCODE_STATE NAME=_ui_movement"]),
            "jog to the end of travel": (lambda c: c.jog(at_end, "X", 10), ["_CLIENT_LINEAR_MOVE X=5 F=7800"]),
            "Z jog at most 25 mm": (lambda c: c.jog(idle, "Z", 50), ["_CLIENT_LINEAR_MOVE Z=25 F=600"]),
            "Z all the way up": (lambda c: c.z_end(idle, True), ["_CLIENT_LINEAR_MOVE Z=10 F=600 ABSOLUTE=1"]),
            "Z all the way down": (lambda c: c.z_end(idle, False), ["_CLIENT_LINEAR_MOVE Z=330 F=600 ABSOLUTE=1"]),
            "home all": (lambda c: c.home(idle), ["G28"]),
            "home X and Y": (lambda c: c.home(idle, "XY"), ["G28 X Y"]),
            "home Z": (lambda c: c.home(idle, "Z"), ["G28 Z"]),
            "motors off": (lambda c: c.motors_off(idle), ["M84"]),
            "nozzle": (lambda c: c.set_heater(idle, "extruder", 250),
                       ["SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250"]),
            "chamber": (lambda c: c.set_heater(idle, "heater_generic chamber", 45),
                        ["SET_HEATER_TEMPERATURE HEATER=chamber TARGET=45"]),
            "+ from off": (lambda c: c.step_heater(idle, "heater_bed", True, 5, 60),
                           ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=60"]),
            "cool down": (lambda c: c.cool_down(idle), ["TURN_OFF_HEATERS"]),
            # TunePanel.tsx
            "tune aux fan": (lambda c: c.set_tune_fan(idle, tune["fan_generic auxiliary_cooling_fan"], 40),
                             ["M106 P2 S102"]),
            "tune part fan": (lambda c: c.set_tune_fan(idle, tune["fan_generic cooling_fan"], 100), ["M106 P0 S255"]),
            "speed": (lambda c: c.set_speed(idle, 105), ["M220 S105"]),
            "flow": (lambda c: c.set_flow(idle, 99), ["M221 S99"]),
            "Z offset": (lambda c: c.adjust_z_offset(idle, -0.005), ["SET_GCODE_OFFSET Z_ADJUST=-0.005 MOVE=1"]),
            # Outputs.tsx fanSpeedGcode
            "part fan": (lambda c: c.set_fan(idle, fans["fan_generic cooling_fan"], 50),
                         ["SET_FAN_SPEED FAN=cooling_fan SPEED=0.5"]),
            "exhaust fan": (lambda c: c.set_fan(idle, fans["fan_generic chamber_circulation_fan"], 60),
                            ["M106 P3 S153"]),
            # box-model.ts boxCommands
            "load": (lambda c: c.load(idle, box, box.slot(0)), ["LOAD_FILAMENT_CONTROL SLOT=0"]),
            "unload": (lambda c: c.unload(idle, box, box.slot(1)), ["UNLOAD_FILAMENT_CONTROL SLOT=1 COLD=1"]),
            "read a tag": (lambda c: c.read_tag(idle, box, box.slot(2)), ["READ_RFID SLOT=2"]),
            "Use QIDI Box": (lambda c: c.use_box(idle, False), ["SAVE_VARIABLE VARIABLE=enable_box VALUE=0"]),
            "done": (lambda c: c.clear_finished(idle), ["SDCARD_RESET_FILE"]),
        }
        for name, (action, expected) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.sends(action), expected)

    def test_a_valve_oil_ui_preset_with_an_aux_fan(self):
        preset = {"name": "PETG", "gcode": "M117 PETG", "values": {
            "extruder": {"value": 250, "type": "heater", "active": True},
            "heater_bed": {"value": 80, "type": "heater", "active": True},
            "heater_generic chamber": {"value": 45, "type": "heater", "active": True},
            "fan_generic auxiliary_cooling_fan": {"value": 40, "type": "fan_speed", "active": True},
            "fan_generic cooling_fan": {"value": 100, "type": "fan_speed", "active": False},
        }}
        # presetGcode: the same lines in the same order as Valve Oil UI's applyPreset.
        self.assertEqual(self.sends(lambda c: c.apply_preset(state(), preset)), [
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=80\n"
            "SET_HEATER_TEMPERATURE HEATER=chamber TARGET=45\nM106 P2 S102\nM117 PETG"])
        # A printer without a chamber or aux fan is sent neither.
        self.assertEqual(self.sends(lambda c: c.apply_preset(state(SMART5_OBJECTS), preset)), [
            "SET_HEATER_TEMPERATURE HEATER=extruder TARGET=250\nSET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=80\n"
            "M117 PETG"])

    def test_a_slot_set_on_the_screen_is_saved_as_valve_oil_ui_saves_it(self):
        database = qidi_box.parse_filament_database(json.dumps({
            "Polymaker PETG": {"filament_id": "QF201", "type": "PETG", "filament_vendor": "Polymaker"}}))
        current = state()
        box = qidi_box.derive(current.status, current.model, qidi_box.Lists(database=database))
        # FilamentDialog.tsx's save on 01.01.07.01: a QF filament ID and a one-element RGB list.
        self.assertEqual(self.sends(lambda c: c.set_filament(current, box, box.slot(2), "QF201", "#f2803a")), [
            "SAVE_VARIABLE VARIABLE=filament_slot2 VALUE='\"QF201\"'"])
        self.assertEqual(self.sends(lambda c: c.set_filament(current, box, box.slot(2), "QF201", "#11AA22")), [
            "SAVE_VARIABLE VARIABLE=filament_slot2 VALUE='\"QF201\"'\n"
            "SAVE_VARIABLE VARIABLE=color_slot2 VALUE=\"['11AA22']\""])
        with self.assertRaises(Refused):  # nothing but a filament list's ID reaches the command
            Controls(Sent(), lambda message: None).set_filament(current, box, box.slot(2), "QF1'\nM84", None)

    def test_drying_is_recorded_where_valve_oil_ui_reads_its_time_then_started(self):
        current = state(**{"box_stepper slot0": {"runout_button": 1}, "box_stepper slot1": {"runout_button": 1},
                           "box_stepper slot2": {"runout_button": 1}},
                        save_variables={"variables": {"box_count": 1, "slot_sync": ""}},
                        box_extras={"b_endstop_state": 1})
        box = qidi_box.derive(current.status, current.model, qidi_box.Lists())
        sent = Sent({"server.database.get_item": {"value": {"2": {"start": 5.0, "hours": 4, "temp": 50}}}})
        Controls(sent, lambda message: None, clock=lambda: 1000.0).start_dry(current, box, 1, 45, 12)
        self.assertEqual(sent.calls[1], ("server.database.post_item", {
            "namespace": "valve_oil_ui", "key": "box_dry",
            "value": {"2": {"start": 5.0, "hours": 4, "temp": 50}, "1": {"start": 1000.0, "hours": 12, "temp": 45}}}))
        self.assertEqual(sent.gcodes, ["BOX_START_DRYING BOX=1 TEMP=45 TIME=12"])
        with self.assertRaises(Refused):  # filament in a slot would be driven by the drying's motors
            Controls(Sent(), lambda message: None).start_dry(state(), qidi_box.derive(
                state().status, state().model, qidi_box.Lists()), 1, 45, 12)


# ---- one print's choices --------------------------------------------------------------------------------------------

class PrintChoicesTest(unittest.TestCase):
    META = {"estimated_time": 3600, "filament_type": "PETG;PETG", "preset_colours": ["#23272E", "#2F7FD8"],
            "used_extruders": [0, 1]}

    def test_no_tap_before_a_print_changes_a_saved_default(self):
        # A choice for one print never writes vo_start_bed_mesh_profile or enable_polar_cooler (the prototype did).
        idle = state()
        probe = App(FakeSession(idle, {"meta": self.META}), FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        probe.push(PrintSetup("part.gcode"))
        count = len(probe.compose(idle).targets)
        sent: List[str] = []
        for index in range(count):
            session = FakeSession(idle, {"meta": self.META})
            app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
            app.push(PrintSetup("part.gcode"))
            app.frame = app.compose(idle)
            app.tapped(index)
            sent += session.gcodes + [json.dumps(call) for call in session.calls]
        self.assertTrue(sent)
        for line in sent:
            self.assertNotIn("vo_start_bed_mesh_profile", line)
            self.assertNotIn("enable_polar_cooler", line)
            self.assertNotIn("timelapse", line)

    def test_starting_saves_each_tools_slot_before_the_print(self):
        idle = state()
        session = FakeSession(idle, {"meta": self.META})
        app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        setup = PrintSetup("part.gcode")
        app.push(setup)
        app.compose(idle)
        self.assertEqual(setup.mapping, {0: 0, 1: 1})  # nearest color of the file's type, each slot once
        ctx = app.context(idle)
        tools, named = setup.tools(ctx)
        ctx.controls.start_print(idle, "part.gcode", tools, named, setup.mapping, ctx.box)
        self.assertEqual(session.gcodes, ["SAVE_VARIABLE VARIABLE=value_t0 VALUE=\"'slot0'\"\n"
                                          "SAVE_VARIABLE VARIABLE=value_t1 VALUE=\"'slot1'\""])
        self.assertEqual(session.calls, [("printer.print.start", {"filename": "part.gcode"})])


    def test_a_mesh_chosen_for_one_print_goes_to_klipper_just_before_the_start(self):
        idle = state()
        session = FakeSession(idle, {"meta": self.META})
        app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        setup = PrintSetup("part.gcode")
        app.push(setup)
        app.compose(idle)
        setup.changes["mesh"] = "textured"
        ctx = app.context(idle)
        start = setup._defaults(ctx, self.META)
        choice = print_choice.command("part.gcode", setup._chosen(start), start)
        self.assertEqual(choice, 'VO_PRINT_CHOICE FILE="part.gcode" MESH_PROFILE="textured"')
        tools, named = setup.tools(ctx)
        ctx.controls.start_print(idle, "part.gcode", tools, named, setup.mapping, ctx.box, choice)
        self.assertEqual(session.gcodes[-1], choice)
        self.assertEqual(session.calls, [("printer.print.start", {"filename": "part.gcode"})])

    def test_a_choice_whose_print_does_not_start_is_dropped(self):
        class Refusing(Sent):
            def rpc(self, method, params=None, done=None):
                self.calls.append((method, params))
                done(None, RuntimeError("Klipper is busy"))

        sent, reports = Refusing(), []
        idle = state()
        controls = Controls(sent, reports.append)
        controls.start_print(idle, "part.gcode", (), True, {}, _box(idle),
                             'VO_PRINT_CHOICE FILE="part.gcode" MESH_PROFILE=""')
        self.assertEqual(sent.gcodes[-1], print_choice.CLEAR_COMMAND)
        self.assertEqual(reports, ["Klipper is busy"])

    def test_a_setup_left_as_it_opened_sends_no_choice(self):
        variables = {"vo_start_bed_mesh_profile": "textured", "enable_polar_cooler": 1,
                     "vo_polar_cooler_attached": 1}
        start = print_choice.defaults(variables, True, "QIDIStudio")
        self.assertEqual(start, print_choice.PrintChoice("textured", True))
        self.assertIsNone(print_choice.command("part.gcode", start, start))
        self.assertEqual(print_choice.command("a b.gcode", print_choice.PrintChoice("textured", False), start),
                         'VO_PRINT_CHOICE FILE="a b.gcode" POLAR_COOLER=0')

    def test_the_polar_cooler_is_offered_only_when_one_is_known_to_be_attached(self):
        objects = MAX4_OBJECTS + ["output_pin polar_cooler"]
        self.assertFalse(print_choice.polar_cooler_offered(objects, {}))
        self.assertFalse(print_choice.polar_cooler_offered(MAX4_OBJECTS, {"vo_polar_cooler_attached": 1}))
        self.assertTrue(print_choice.polar_cooler_offered(objects, {"vo_polar_cooler_attached": "yes"}))
        self.assertIsNone(print_choice.defaults({}, False, "OrcaSlicer").polar_cooler)
        self.assertTrue(print_choice.defaults({}, True, "OrcaSlicer 2.3").polar_cooler)


def _box(current: State) -> qidi_box.BoxState:
    """The Box as the screens read it from `current`."""
    return App(FakeSession(current), FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0).context(current).box


class RunoutContinueTest(unittest.TestCase):
    RUNOUT = {"runout": True, "tool": 0, "runout_slot": 1, "continuing": -1, "error": ""}

    def paused(self, **report) -> State:
        return state(job="paused", vo_box_runout_continue={**self.RUNOUT, **report},
                     **{"box_stepper slot1": {"runout_button": 1}})

    def test_each_loaded_slot_continues_the_print_through_klipper(self):
        paused = self.paused()
        session = FakeSession(paused)
        app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
        app.push(Paused())
        count = len(app.compose(paused).targets)
        sent = []
        for index in range(count):
            session = FakeSession(paused)
            app = App(session, FakeSystem(), tabs, clock_now=lambda: 0.0, monotonic=lambda: 0.0)
            app.push(Paused())
            app.frame = app.compose(paused)
            app.tapped(index)
            sent += [line for line in session.gcodes if line.startswith("VO_RUNOUT_CONTINUE")]
        self.assertEqual(sorted(sent), ["VO_RUNOUT_CONTINUE SLOT=0", "VO_RUNOUT_CONTINUE SLOT=2"])

    def test_nothing_is_offered_while_a_continue_runs_and_it_is_refused_outside_a_runout(self):
        loading = self.paused(continuing=2)
        runout = read_runout(loading.status)
        self.assertEqual(runout.continuing, 2)
        controls = Controls(Sent(), lambda _: None)
        with self.assertRaises(Refused):
            controls.runout_continue(loading, runout, 0)
        printing = state(job="printing")
        self.assertIsNone(read_runout(printing.status))
        with self.assertRaises(Refused):
            controls.runout_continue(printing, None, 0)

    def test_the_suggestion_is_the_slot_with_the_same_filament(self):
        box = _box(self.paused())
        ran_out = box.slots[1]
        twin = dataclasses.replace(box.slots[0], index=3, label="1D", name=ran_out.name, vendor=ran_out.vendor,
                                   color=ran_out.color, present=True)
        choices = qidi_box.runout_choices([*box.slots[:3], twin], 1)
        self.assertIs(choices.suggested, twin)


# ---- the print's state ----------------------------------------------------------------------------------------------

class JobTest(unittest.TestCase):
    def test_the_start_stage_comes_from_print_stats_manager(self):
        current = status("printing", print_stats_manager={"main_status": "print_start",
                                                          "sub_status": "wait_chamber_temp"})
        job = read_job(current)
        self.assertTrue(job.starting)
        self.assertEqual(stage_of(job.sub_status), "chamber")
        self.assertEqual(stage_of("auto_bed_adjust"), "mesh")
        self.assertFalse(read_job(status("printing", print_stats_manager={"main_status": "printing"})).starting)

    def test_progress_has_one_source_at_a_time(self):
        self.assertEqual(read_job(status("printing", virtual_sdcard={"progress": 0.4},
                                         display_status={"progress": 0.0})).progress, 0.4)
        self.assertEqual(read_job(status("printing", virtual_sdcard={"progress": 0.4},
                                         display_status={"progress": 0.47})).progress, 0.47)


if __name__ == "__main__":
    unittest.main()
