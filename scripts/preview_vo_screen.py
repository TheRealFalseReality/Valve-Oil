#!/usr/bin/env python3
"""Render the VO screen's screens with made-up printer states to PNG files, to review them without a printer.

    python3 scripts/preview_vo_screen.py /tmp/vo-screen-preview

writes <screen>.png, upright as the Max 4 shows it, and <screen>-portrait.png, as the Plus 5's turned framebuffer
holds it. Development only; not part of the installed package.
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from installer.runtime import touch_ui  # noqa: E402
from installer.runtime.touch_canvas import encode_png  # noqa: E402
from installer.system.vo_screen.app import App  # noqa: E402
from installer.system.vo_screen.printer import build_model  # noqa: E402
from installer.system.vo_screen.screens import tabs  # noqa: E402
from installer.system.vo_screen.screens.dry import Dry  # noqa: E402
from installer.system.vo_screen.screens.print_setup import PrintSetup  # noqa: E402
from installer.system.vo_screen.screens.slot_setup import SlotSetup  # noqa: E402
from installer.system.vo_screen.screens.tune import Tune  # noqa: E402
from installer.system.vo_screen.screens.updates import Uninstall  # noqa: E402
from installer.system.vo_screen.session import State  # noqa: E402

NOW = time.mktime((2026, 12, 6, 14, 32, 0, 0, 0, -1))
MAX4_OBJECTS = [
    "webhooks", "print_stats", "virtual_sdcard", "display_status", "pause_resume", "toolhead", "gcode_move",
    "configfile", "stepper_enable", "print_stats_manager", "save_variables", "bed_mesh", "extruder", "heater_bed",
    "heater_generic chamber", "fan_generic cooling_fan", "fan_generic auxiliary_cooling_fan",
    "fan_generic auxiliary_cooling_fan2", "fan_generic chamber_circulation_fan", "output_pin polar_cooler",
    "filament_switch_sensor filament_switch_sensor", "multi_color_controller", "box_extras", "box485",
    "gcode_macro M106", "gcode_macro _CLIENT_LINEAR_MOVE", "vo_pause_timeout", "vo_box_flow_recovery", "vo_box_runout_continue",
    "heater_generic heater_box1", "aht20_f heater_box1", "heater_generic heater_box2", "aht20_f heater_box2",
    *[f"box_stepper slot{index}" for index in range(8)],
]
SMART5_OBJECTS = [obj for obj in MAX4_OBJECTS if obj not in (
    "heater_generic chamber", "fan_generic auxiliary_cooling_fan", "fan_generic auxiliary_cooling_fan2",
    "output_pin polar_cooler")]
SETTINGS = {"extruder": {"min_temp": 0, "max_temp": 370, "target_max_temp": 350}, "heater_bed": {"max_temp": 120},
            "heater_generic chamber": {"max_temp": 70, "target_max_temp": 65}, "z_tilt": {},
            "heater_generic heater_box1": {"max_temp": 65}, "heater_generic heater_box2": {"max_temp": 65}}
COMMANDS = ["BOX_START_DRYING", "BOX_STOP_DRYING", "VO_CUT_FILAMENT", "SET_ENABLE_RFID_READ"]
PETG, BLACK, ORANGE, WHITE, GREEN = "2F7FD8", "23272E", "F2803A", "ECECEC", "3FA66B"
DATABASE = """{"QIDI PETG Basic": {"filament_id": "QF101", "type": "PETG", "filament_vendor": "QIDI"},
 "Polymaker PETG": {"filament_id": "QF201", "type": "PETG", "filament_vendor": "Polymaker"},
 "Overture PETG": {"filament_id": "QF301", "type": "PETG", "filament_vendor": "Overture"},
 "QIDI PLA Basic": {"filament_id": "QF102", "type": "PLA", "filament_vendor": "QIDI"},
 "QIDI PLA Matte": {"filament_id": "QF103", "type": "PLA", "filament_vendor": "QIDI"},
 "Bambu PLA": {"filament_id": "QF401", "type": "PLA", "filament_vendor": "Bambu"},
 "QIDI ABS": {"filament_id": "QF104", "type": "ABS", "filament_vendor": "QIDI"},
 "QIDI ASA": {"filament_id": "QF105", "type": "ASA", "filament_vendor": "QIDI"},
 "QIDI TPU": {"filament_id": "QF106", "type": "TPU", "filament_vendor": "QIDI"},
 "QIDI PA12-CF": {"filament_id": "QF107", "type": "PA", "filament_vendor": "QIDI"},
 "QIDI PC": {"filament_id": "QF108", "type": "PC", "filament_vendor": "QIDI"}}"""


def _slot_info(index: int, name: str, kind: str, vendor: str, color: str, from_tag: int = 0) -> dict:
    return {"index": index, "filament_id": "QF101", "filament_str": name, "filament_type": kind, "vendor_str": vendor,
            "color_rgb_str": color, "box_max_temp": 65, "info_from_rfid": from_tag}


def _status(**changes) -> Dict[str, Dict[str, Any]]:
    box_one = [_slot_info(0, "PETG Black", "PETG", "QIDI", BLACK, 1), _slot_info(1, "PETG Blue", "PETG", "Polymaker",
                                                                                 PETG),
               _slot_info(2, "PETG Orange", "PETG", "Overture", ORANGE), _slot_info(3, "", "", "", "")]
    box_two = [_slot_info(0, "PLA White", "PLA", "QIDI", WHITE), _slot_info(1, "PLA Green", "PLA", "QIDI", GREEN),
               _slot_info(2, "PLA Red", "PLA", "QIDI", "D8433F"), _slot_info(3, "PLA Gray", "PLA", "QIDI", "8A9099")]
    status = {
        "webhooks": {"state": "ready"},
        "print_stats": {"state": "standby", "filename": "", "print_duration": 0, "total_duration": 0,
                        "filament_used": 0, "message": "", "info": {}},
        "virtual_sdcard": {"progress": 0}, "display_status": {"progress": 0},
        "toolhead": {"homed_axes": "xyz", "position": [195.0, 120.5, 10.0, 0], "axis_minimum": [0, 0, 0, 0],
                     "axis_maximum": [390, 390, 340, 0]},
        "gcode_move": {"speed_factor": 1.0, "extrude_factor": 1.0, "homing_origin": [0, 0, 0.02, 0]},
        "configfile": {"save_config_pending": False}, "stepper_enable": {"steppers": {"stepper_x": True}},
        "print_stats_manager": {"main_status": "ready", "sub_status": ""},
        "save_variables": {"variables": {"box_count": 2, "enable_box": 1, "slot_sync": "slot1", "value_t0": "slot0",
                                         "auto_reload_detect": 1, "vo_start_bed_mesh_profile": ""}},
        "bed_mesh": {"profile_name": "", "profiles": {"textured PEI": {}, "smooth PEI": {}, "kamp": {}}},
        "extruder": {"temperature": 24.3, "target": 0}, "heater_bed": {"temperature": 23.1, "target": 0},
        "heater_generic chamber": {"temperature": 26.0, "target": 0},
        "fan_generic cooling_fan": {"speed": 0.8}, "fan_generic auxiliary_cooling_fan": {"speed": 0.4},
        "fan_generic auxiliary_cooling_fan2": {"speed": 0.4}, "fan_generic chamber_circulation_fan": {"speed": 0.6},
        "filament_switch_sensor filament_switch_sensor": {"filament_detected": True},
        "box_extras": {"b_endstop_state": 0, "boxes": [{"filament_info": box_one, "dry_state": 0},
                                                       {"filament_info": box_two, "dry_state": 0}]},
        "multi_color_controller": {"task": {}, "extra": {"filament_info": _slot_info(0, "PLA", "PLA", "", WHITE)}},
        "aht20_f heater_box1": {"temperature": 31.2, "humidity": 14}, "aht20_f heater_box2": {"temperature": 29.8,
                                                                                            "humidity": 22},
        "heater_generic heater_box1": {"temperature": 31.2, "target": 0},
        "heater_generic heater_box2": {"temperature": 29.8, "target": 0},
    }
    for index in range(8):
        status[f"box_stepper slot{index}"] = {"runout_button": 1 if index == 3 else 0, "rfid_state": 0}
    for obj, fields in changes.items():
        status[obj.replace("__", " ")] = {**status.get(obj.replace("__", " "), {}), **fields}
    return status


FILES = [{"path": "headphone_stand.gcode", "modified": NOW - 3600 * 5, "size": 4_000_000},
         {"path": "cable_clip_x8.gcode", "modified": NOW - 600, "size": 1_000_000},
         {"path": "drawer_organizer_3x2.gcode", "modified": NOW - 86400 * 4, "size": 2_000_000},
         {"path": "benchy_calibration.gcode", "modified": NOW - 86400 * 6, "size": 900_000},
         {"path": "spool_holder_long_name_that_needs_cutting_down.gcode", "modified": NOW - 86400 * 9, "size": 1}]
META = {"estimated_time": 17460, "filament_weight_total": 212, "layer_height": 0.2,
        "preset_colours": ["#23272E", "#F2803A"], "filament_type": "PETG;PETG", "used_extruders": [0, 1]}


class FakeSession:
    """The screens' view of the printer, from a made-up state; nothing is sent."""

    def __init__(self, state: State):
        self._state = state
        self.data: Dict[str, Any] = {
            "files": FILES, "history:last": {"jobs": [{"filename": "cable_clip_x8.gcode", "status": "completed",
                                                       "end_time": NOW - 7200}]},
            "presets": {"value": [{"name": "PLA", "values": {}}, {"name": "PETG", "values": {}},
                                  {"name": "ABS", "values": {}}, {"name": "ASA", "values": {}}]},
            "box_dry": {"value": {"1": {"start": NOW - 3600, "hours": 12, "temp": 45}}},
        }
        self.files = {"lists:database": DATABASE}

    def state(self) -> State:
        return self._state

    def fetch(self, key: str, method: str, params: Optional[dict] = None) -> Any:
        return META if key.startswith("meta:") else self.data.get(key)

    def fetch_file(self, key: str, root: str, path: str) -> Any:
        return self.files.get(key)

    def forget(self, *prefixes: str) -> None:
        pass

    def gcode(self, script: str, done=None) -> None:
        pass

    def rpc(self, method: str, params=None, done=None) -> None:
        pass


SYSTEM = {
    "status": {
        "release": {"installed": "26.12.06.1", "channel": "release", "commit": None},
        "check": {"at": "2026-12-06T13:40:00Z", "result": "ok", "running": False},
        "check_now": {"allowed": True, "blocked_by": [], "last": None},
        "pending": [{"kind": "release", "version": "26.12.12.1", "current": "26.12.06.1"}],
        "boards": [], "run": None, "job": None, "busy": False,
        "update_now": {"allowed": True, "blocked_by": []}, "uninstall": {"allowed": True, "blocked_by": []},
        "screen": {"selected": "valve_oil", "installed": True, "running": "valve_oil", "fallback": None,
                   "switch": {"to": "qidi", "allowed": True, "blocked_by": []}},
    },
    "wifi": {
        "adapter": True, "wifi": {"present": True, "up": True, "address": "192.168.1.146"},
        "ethernet": {"present": True, "up": False, "address": None},
        "scan": {"state": "done", "current": {"ssid": "Workshop", "frequency": 5180, "signal": -52, "security": "wpa"},
                 "networks": [{"ssid": "Workshop", "frequency": 5180, "signal": -52, "security": "wpa", "current": True},
                              {"ssid": "Workshop 2.4", "frequency": 2437, "signal": -61, "security": "wpa"},
                              {"ssid": "Neighbours", "frequency": 2412, "signal": -83, "security": "wpa"},
                              {"ssid": "Guest", "frequency": 5240, "signal": -70, "security": "open"}]},
        "scan_allowed": True, "blocked_by": [],
    },
}
UPDATING = {"status": {**SYSTEM["status"], "busy": True, "pending": [], "check_now": {"allowed": False, "blocked_by": [
    {"code": "run_in_progress", "message": "an update is running"}], "last": None}, "update_now": {"allowed": False, "blocked_by": [
    {"code": "run_in_progress", "message": "another update is still running"}]},
    "run": {"id": "r1", "kind": "update_now", "state": "running", "step": "install",
            "step_label": "Installing Valve Oil 26.12.12.1", "started_at": "2026-12-06T14:30:00Z"}}}
PRINTING_SYSTEM = {**SYSTEM, "status": {**SYSTEM["status"], "screen": {**SYSTEM["status"]["screen"], "switch": {
    "to": "qidi", "allowed": False, "blocked_by": [{"code": "printing", "message": "a print is running"}]}}}}


class FakeSystem:
    """The status service's readings, made up; nothing is posted."""

    def __init__(self, readings: Dict[str, Any]):
        self.readings = readings

    def status(self) -> Any:
        return self.readings.get("status")

    def wifi(self) -> Any:
        return self.readings.get("wifi")

    def post(self, action: str, body: dict, done) -> None:
        pass


class FakeBacklight:
    path = "brightness"

    def percent(self) -> int:
        return 80


def _state(objects=MAX4_OBJECTS, **changes) -> State:
    return State(True, "ready", "", build_model(objects, SETTINGS, COMMANDS), _status(**changes), frozenset())


def _app(state: State, setup: Callable[[App], None] = lambda app: None, system: Dict[str, Any] = SYSTEM) -> App:
    app = App(FakeSession(state), FakeSystem(system), tabs, backlight=FakeBacklight(), clock_now=lambda: NOW,
              monotonic=lambda: 0.0)
    setup(app)
    return app


PRINTING = dict(print_stats={"state": "printing", "filename": "headphone_stand.gcode", "print_duration": 8100,
                             "total_duration": 8300, "info": {"current_layer": 128, "total_layer": 272}},
                virtual_sdcard={"progress": 0.47}, extruder={"temperature": 249.6, "target": 250},
                heater_bed={"temperature": 60.1, "target": 60}, heater_generic__chamber={"temperature": 44.8,
                                                                                        "target": 45},
                print_stats_manager={"main_status": "printing"})


def _push(screen) -> Callable[[App], None]:
    return lambda app: app.push(screen)


def _tab(name: str, sub: Optional[str] = None) -> Callable[[App], None]:
    def setup(app: App) -> None:
        app.switch(name)
        if sub:
            app.tabs[name].show(sub)
    return setup


def scenarios() -> Dict[str, Callable[[], App]]:
    starting = {**PRINTING, "print_stats_manager": {"main_status": "print_start", "sub_status": "wait_chamber_temp"},
                "virtual_sdcard": {"progress": 0.0}, "heater_generic__chamber": {"temperature": 38.0, "target": 45}}
    paused = {**PRINTING, "print_stats": {**PRINTING["print_stats"], "state": "paused"},
              "print_stats_manager": {"main_status": "printing", "sub_status": "box_filament_exhausted"},
              "save_variables": {"variables": {**_status()["save_variables"]["variables"], "slot_sync": "slot0"}},
              "vo_box_runout_continue": {"runout": True, "tool": 0, "runout_slot": 0, "continuing": -1, "error": ""}}
    finished = {"print_stats": {"state": "complete", "filename": "headphone_stand.gcode", "print_duration": 17280,
                                "filament_used": 71230}}
    dry_box = {"box_extras": {**_status()["box_extras"], "boxes": [{"filament_info": [], "dry_state": 1}, {}]},
               "heater_generic__heater_box1": {"temperature": 44.0, "target": 45}}

    def starting_seen(app: App) -> None:
        app.tabs["home"].starting.seen = {"bed", "home"}
        app.tabs["home"].starting.start = ("headphone_stand.gcode", 8300.0)

    return {
        "01-home": lambda: _app(_state()),
        "01b-home-smart5": lambda: _app(_state(SMART5_OBJECTS)),
        "03-files": lambda: _app(_state(), _tab("files")),
        "04-print-setup": lambda: _app(_state(), _push(PrintSetup("headphone_stand.gcode"))),
        "04b-print-setup-cooler": lambda: _app(_state(save_variables={"variables": {
            **_status()["save_variables"]["variables"], "vo_polar_cooler_attached": 1}}),
            _push(PrintSetup("headphone_stand.gcode"))),
        "05-starting": lambda: _app(_state(**starting), starting_seen),
        "06-printing": lambda: _app(_state(**PRINTING)),
        "07-tune": lambda: _app(_state(**PRINTING), _push(Tune())),
        "07b-tune-smart5": lambda: _app(_state(SMART5_OBJECTS, **PRINTING), _push(Tune())),
        "08-runout": lambda: _app(_state(**paused)),
        "08b-cancel": lambda: _app(_state(**PRINTING), lambda app: app.confirm(
            "Cancel this print?", "The printer stops and runs its cancel steps. A cancelled print can't be resumed.",
            "Cancel print", lambda: None, keep="Keep printing")),
        "09-finished": lambda: _app(_state(**finished)),
        "10-box": lambda: _app(_state(), _tab("box")),
        "11-slot": lambda: _app(_state(), lambda app: (app.switch("box"), app.push(SlotSetup(2)))),
        "11b-dry": lambda: _app(_state(), lambda app: (app.switch("box"), app.push(Dry(2)))),
        "11c-drying": lambda: _app(_state(**dry_box), lambda app: (app.switch("box"), app.push(Dry(1)))),
        "12-temperatures": lambda: _app(_state(extruder={"temperature": 212, "target": 250}), _tab("control", "heat")),
        "13-move": lambda: _app(_state(), _tab("control")),
        "13b-move-printing": lambda: _app(_state(**PRINTING), _tab("control")),
        "13c-fans": lambda: _app(_state(), _tab("control", "fans")),
        "14-settings": lambda: _app(_state(), _tab("settings")),
        "14b-settings-printing": lambda: _app(_state(**PRINTING), _tab("settings"), PRINTING_SYSTEM),
        "15-updates": lambda: _app(_state(), _tab("settings", "updates")),
        "15b-updating": lambda: _app(_state(), _tab("settings", "updates"), UPDATING),
        "15c-uninstall": lambda: _app(_state(), lambda app: (app.switch("settings"), app.push(Uninstall()))),
        "16-network": lambda: _app(_state(), _tab("settings", "network")),
        "17-klipper-shutdown": lambda: _app(dataclasses.replace(_state(), klippy="shutdown", message=(
            "MCU 'mcu' shutdown: Timer too close\nThis often indicates the host computer is overloaded. Check for "
            "other processes consuming excessive CPU time, high swap usage, disk errors, overheating, unstable "
            "voltage, or similar system problems on the host computer.\nOnce the underlying issue is corrected, use "
            "the \"FIRMWARE_RESTART\" command to reset the firmware, reload the config, and restart the host "
            "software.\nPrinter is shutdown"))),
        "18-sleep": lambda: _app(_state(**PRINTING), lambda app: setattr(app, "asleep", True)),
        "17b-klipper-updating": lambda: _app(dataclasses.replace(_state(), klippy="startup"), system=UPDATING),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("output", type=Path)
    parser.add_argument("--only", help="a comma-separated list of screens")
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    wanted = set(args.only.split(",")) if args.only else None
    for name, make in scenarios().items():
        if wanted and name not in wanted:
            continue
        app = make()
        canvas = app.compose(app.session.state()).canvas
        (args.output / f"{name}.png").write_bytes(encode_png(800, 480, bytes(canvas.pixels)))
        (args.output / f"{name}-portrait.png").write_bytes(encode_png(480, 800, touch_ui.portrait_rgb(canvas)))
        print(args.output / f"{name}.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
