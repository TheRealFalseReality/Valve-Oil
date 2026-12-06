"""What the printer has, from what Klipper reports: its objects (printer.objects.list), its parsed configuration
(configfile.settings), and its commands (gcode.commands). Heaters, fans, and tools are offered only when Klipper
reports them, never by printer model.

subscription() names the fields the screens read, for printer.objects.subscribe.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Mapping, Optional, Tuple

from .gcode import TargetRange, target_range

NOZZLE, BED, CHAMBER = "extruder", "heater_bed", "heater_generic chamber"
AUX_FAN_OBJECT = "fan_generic auxiliary_cooling_fan"
TOOLHEAD_SENSOR = "filament_switch_sensor filament_switch_sensor"
CLIENT_MOVE_MACRO = "gcode_macro _CLIENT_LINEAR_MOVE"

# The heaters a screen offers, in order, with their names in Valve Oil UI (app.heaters.*) and their icons.
HEATERS = ((NOZZLE, "Nozzle", "nozzle"), (BED, "Bed", "bed"), (CHAMBER, "Chamber", "chamber"))

# TunePanel.tsx QIDI_FANS: QIDI's fans and the M106 P index the printer's fan macro takes for each; P2 drives both
# auxiliary fans. Labels are home.tune.*.
TUNE_FANS = (("fan_generic cooling_fan", "Part fan", 0), (AUX_FAN_OBJECT, "Aux fan", 2),
             ("fan_generic chamber_circulation_fan", "Exhaust fan", 3))

# Outputs.tsx QIDI_FAN_NAMES, in its order; other fans follow, named from their object (objectLabel).
FAN_NAMES = (("cooling_fan", "Part fan"), ("auxiliary_cooling_fan", "Auxiliary fan"),
             ("auxiliary_cooling_fan2", "Auxiliary fan 2"), ("chamber_circulation_fan", "Chamber exhaust fan"))
SETTABLE_FAN_TYPES = ("fan", "fan_generic")


@dataclass(frozen=True)
class Heater:
    obj: str
    label: str
    icon: str
    limits: TargetRange


@dataclass(frozen=True)
class TuneFan:
    obj: str
    label: str
    p_index: int  # -1 for Klipper's `fan`, set with plain M106 and M107


@dataclass(frozen=True)
class Fan:
    obj: str
    label: str
    max_power: float
    off_below: float


@dataclass(frozen=True)
class PrinterModel:
    objects: FrozenSet[str]
    commands: FrozenSet[str]
    heaters: Tuple[Heater, ...]
    tune_fans: Tuple[TuneFan, ...]
    fans: Tuple[Fan, ...]
    box_heaters: Tuple[str, ...]
    z_tilt: bool
    screws_tilt_adjust: bool
    probe: bool
    box_settings: Mapping[str, Mapping]

    def has(self, obj: str) -> bool:
        return obj in self.objects

    def can(self, command: str) -> bool:
        return command.upper() in self.commands

    @property
    def chamber(self) -> Optional[Heater]:
        return next((heater for heater in self.heaters if heater.obj == CHAMBER), None)

    @property
    def aux_fan(self) -> bool:
        return AUX_FAN_OBJECT in self.objects

    @property
    def box_controller(self) -> bool:
        """QIDI's Box controller, which runs the Box's flows on 01.01.07.01 and later."""
        return "multi_color_controller" in self.objects

    @property
    def client_macro(self) -> Optional[str]:
        """Move.tsx useClientMacro: the move macro Fluidd and Valve Oil UI send moves through."""
        return "_CLIENT_LINEAR_MOVE" if CLIENT_MOVE_MACRO in self.objects else None

    @property
    def m106_macro(self) -> bool:
        return "gcode_macro M106" in self.objects

    def heater(self, obj: str) -> Optional[Heater]:
        return next((heater for heater in self.heaters if heater.obj == obj), None)


def object_label(obj: str) -> str:
    """common.tsx objectLabel: a Klipper object's name in sentence case, all-caps words kept."""
    name = obj.split(" ", 1)[1] if " " in obj else obj
    words = [word for word in name.replace("_", " ").split() if word]
    return " ".join(word if len(word) > 1 and word == word.upper() else
                    (word[0].upper() + word[1:].lower() if index == 0 else word.lower())
                    for index, word in enumerate(words))


def fan_label(obj: str) -> str:
    """Outputs.tsx fanLabel."""
    if obj == "fan":
        return "Part fan"
    return dict(FAN_NAMES).get(obj.split(" ", 1)[-1]) or object_label(obj)


def _fans(objects: FrozenSet[str], settings: Mapping[str, Mapping]) -> Tuple[Fan, ...]:
    """Outputs.tsx FansCard's settable fans: `fan` and `fan_generic`, QIDI's in their order, then by name."""
    order = [name for name, _ in FAN_NAMES]
    found = sorted((obj for obj in objects if obj.split(" ", 1)[0] in SETTABLE_FAN_TYPES
                    and (obj == "fan" or not obj.split(" ", 1)[-1].startswith("_"))),
                   key=lambda obj: (order.index(obj.split(" ", 1)[-1]) if obj.split(" ", 1)[-1] in order else 99, obj))
    fans = []
    for obj in found:
        config = settings.get(obj.lower(), {})
        fans.append(Fan(obj, fan_label(obj), float(config.get("max_power") or 1.0),
                        float(config.get("off_below") or 0.0)))
    return tuple(fans)


def build_model(objects: List[str], settings: Mapping[str, Mapping], commands: List[str]) -> PrinterModel:
    present = frozenset(objects)
    heaters = tuple(Heater(obj, label, icon, target_range(settings.get(obj)))
                    for obj, label, icon in HEATERS if obj in present)
    tune_fans = tuple(TuneFan(obj, label, p_index) for obj, label, p_index in TUNE_FANS if obj in present)
    if not tune_fans and "fan" in present:
        tune_fans = (TuneFan("fan", "Part fan", -1),)
    box_heaters = tuple(sorted(obj for obj in present if obj.startswith("heater_generic heater_box")))
    return PrinterModel(
        objects=present,
        commands=frozenset(command.upper() for command in commands),
        heaters=heaters,
        tune_fans=tune_fans,
        fans=_fans(present, settings),
        box_heaters=box_heaters,
        z_tilt="z_tilt" in settings,
        screws_tilt_adjust="screws_tilt_adjust" in settings,
        probe=any(section in settings for section in ("probe", "bltouch", "smart_effector")),
        box_settings={obj: dict(settings.get(obj, {})) for obj in box_heaters},
    )


# The fields the screens read, by object; a name ending in a space covers every object of that type.
FIELDS: Dict[str, List[str]] = {
    "webhooks": ["state", "state_message"],
    "print_stats": ["state", "filename", "print_duration", "total_duration", "filament_used", "message", "info"],
    "virtual_sdcard": ["progress"],
    "display_status": ["progress"],
    "pause_resume": ["is_paused"],
    "toolhead": ["homed_axes", "position", "axis_minimum", "axis_maximum"],
    "gcode_move": ["speed_factor", "extrude_factor", "homing_origin"],
    "configfile": ["save_config_pending"],
    "stepper_enable": ["steppers"],
    "print_stats_manager": ["main_status", "sub_status"],
    "save_variables": ["variables"],
    "bed_mesh": ["profile_name", "profiles"],
    "vo_pause_timeout": ["resuming"],
    "vo_box_flow_recovery": ["wiping"],
    TOOLHEAD_SENSOR: ["filament_detected"],
    "box_extras": ["boxes", "b_endstop_state", "box_button_state"],
    "multi_color_controller": ["task", "box", "operation", "extra", "box_warning_info"],
    NOZZLE: ["temperature", "target", "can_extrude"],
    BED: ["temperature", "target"],
    "fan": ["speed"],
    "heater_generic ": ["temperature", "target"],
    "fan_generic ": ["speed"],
    "box_stepper ": ["runout_button", "rfid_state"],
    "aht20_f ": ["temperature", "humidity"],
}


def subscription(objects: List[str]) -> Dict[str, List[str]]:
    """printer.objects.subscribe's objects: each object the screens read that the printer has, with its fields."""
    wanted = {}
    for obj in objects:
        fields = FIELDS.get(obj)
        if fields is None and " " in obj:
            fields = FIELDS.get(obj.split(" ", 1)[0] + " ")
        if fields is not None:
            wanted[obj] = list(fields)
    return wanted
