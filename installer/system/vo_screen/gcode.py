"""The G-code the VO screen sends, built as Valve Oil UI builds it, so the printer gets the same commands from either.

Each function names the TypeScript it tracks; keep them in step.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Mapping, Optional

# ---- ui/src/components/control/gcode.ts ------------------------------------------------------------------------------

_QUOTABLE = re.compile(r"[ '\"#;=\\]")


def js_round(value: float) -> int:
    """JavaScript's Math.round: halves round up."""
    return math.floor(value + 0.5)


def gcode_number(value: float) -> str:
    """gcodeNumber: a number in plain decimals to six places, as Klipper reads it."""
    text = f"{round(float(value), 6):.6f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


def encode_param(value: str) -> str:
    """encodeGcodeParamValue: a parameter value, quoted when Klipper would otherwise split or misread it."""
    if _QUOTABLE.search(value):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return value


def move_gcode(movement: Mapping[str, float], rate: float, absolute: bool, client_macro: Optional[str]) -> str:
    """moveGcode: a toolhead move, through _CLIENT_LINEAR_MOVE when the printer has it. Rates are mm/s."""
    separator = "=" if client_macro else ""
    words = " ".join(f"{axis}{separator}{gcode_number(distance)}" for axis, distance in movement.items())
    feed = gcode_number(rate * 60)
    if client_macro:
        return f"{client_macro.upper()} {words} F={feed}" + (" ABSOLUTE=1" if absolute else "")
    return (f"SAVE_GCODE_STATE NAME=_ui_movement\nG9{0 if absolute else 1}\nG1 {words} F{feed}\n"
            "RESTORE_GCODE_STATE NAME=_ui_movement")


def clamp_jog(position: Optional[float], distance: float, minimum: Optional[float],
              maximum: Optional[float]) -> float:
    """clampJog: a jog shortened to stay inside the axis limits Klipper reports."""
    if position is None:
        return distance
    target = position + distance
    if maximum is not None and target > maximum:
        target = maximum
    if minimum is not None and target < minimum:
        target = minimum
    return js_round((target - position) * 1000) / 1000


Z_END_MARGIN = 10


def z_ends(max_z: Optional[float]) -> tuple:
    """zEnds: where "Z all the way up" and "all the way down" send the bed; down is None without room for it."""
    bottom = None
    if max_z is not None and max_z - Z_END_MARGIN > Z_END_MARGIN:
        bottom = js_round((max_z - Z_END_MARGIN) * 1000) / 1000
    return Z_END_MARGIN, bottom


# ---- ui/src/components/control/heaters.ts and TargetStepper.tsx ------------------------------------------------------

@dataclass(frozen=True)
class TargetRange:
    minimum: float
    maximum: float
    locked: bool


def target_range(config: Optional[Mapping], box_limit: Optional[float] = None, target: float = 0) -> TargetRange:
    """targetRange: the targets a heater accepts besides 0 (off)."""
    config = config or {}
    min_temp = config.get("min_temp", 0)
    max_temp = config.get("max_temp", 500)
    config_target_max = config.get("target_max_temp")
    target_max = config_target_max
    if box_limit is not None:
        target_max = min(box_limit, config_target_max if config_target_max is not None else box_limit)
    minimum = max(min_temp, config.get("target_min_temp", min_temp))
    maximum = min(max_temp, target_max if target_max is not None else max_temp)
    return TargetRange(minimum, maximum, target_max == 0 and not target)


def target_error(value: float, limits: TargetRange) -> Optional[str]:
    """targetError: why a target can't be set, or None. 0 always turns the heater off."""
    if value == 0:
        return None
    if limits.locked or limits.maximum <= 0:
        return "This heater can’t be turned on with the filament loaded."
    if value < limits.minimum:
        return f"Enter 0 or at least {gcode_number(limits.minimum)} °C."
    if value > limits.maximum:
        return f"Enter 0 or at most {gcode_number(limits.maximum)} °C."
    return None


def heater_param(obj: str) -> str:
    """heaterParam: a heater's name as SET_HEATER_TEMPERATURE takes it."""
    return encode_param(obj[len("heater_generic "):] if obj.startswith("heater_generic ") else obj)


def heater_gcode(obj: str, target: float) -> str:
    """heaterGcode: sets a heater's target; 0 turns it off."""
    return f"SET_HEATER_TEMPERATURE HEATER={heater_param(obj)} TARGET={gcode_number(target)}"


def start_target(obj: str) -> int:
    """startTarget: where + starts a heater that's off."""
    if obj == "extruder":
        return 200
    if obj == "heater_bed":
        return 60
    return 45 if "heater_box" in obj else 40


def target_steps(target: float, limits: TargetRange, step: int, start: int) -> tuple:
    """TargetStepper's − and + targets from `target`: − from the lowest target turns the heater off, and + from off
    starts at `start`."""
    current = js_round(target)
    lowest = max(limits.minimum, 1)
    down = 0 if current <= lowest else max(lowest, current - step)
    up = min(limits.maximum, max(lowest, start)) if current == 0 else min(limits.maximum, current + step)
    return down, up


# ---- ui/src/state/preset-gcode.ts -----------------------------------------------------------------------------------

AUX_FAN = "auxiliary_cooling_fan"


def preset_gcode(values: Mapping[str, Mapping], extra: str = "") -> str:
    """presetGcode: each active heater's target, temperature fan's target, and fan's speed, then the preset's own
    G-code."""
    lines = []
    for name, value in values.items():
        if not value.get("active"):
            continue
        short = name.split(" ")[-1]
        kind, number = value.get("type"), float(value.get("value") or 0)
        if kind == "heater":
            lines.append(f"SET_HEATER_TEMPERATURE HEATER={short} TARGET={gcode_number(number)}")
        elif kind == "fan":
            lines.append(f"SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN={short} TARGET={gcode_number(number)}")
        elif kind == "fan_speed":
            percent = min(100.0, max(0.0, number))
            # M106 P2 sets the auxiliary fan, and the Max 4's second auxiliary fan with it.
            if short == AUX_FAN:
                lines.append(f"M106 P2 S{js_round(percent * 255 / 100)}")
            else:
                lines.append(f"SET_FAN_SPEED FAN={short} SPEED={gcode_number(percent / 100)}")
    if extra.strip():
        lines.append(extra.strip())
    return "\n".join(lines)


# ---- ui/src/components/control/Outputs.tsx and printing/TunePanel.tsx ------------------------------------------------

def fan_speed_gcode(obj: str, percent: float, has_m106_macro: bool) -> str:
    """fanSpeedGcode: sets a fan Valve Oil UI's Fans card can set (`fan` or `fan_generic`)."""
    kind, _, name = obj.partition(" ")
    if kind == "fan":
        return f"M106 S{math.ceil(percent * 2.55)}"
    if name == "chamber_circulation_fan" and has_m106_macro:
        return f"M106 P3 S{math.ceil(percent * 2.55)}"
    return f"SET_FAN_SPEED FAN={encode_param(name)} SPEED={gcode_number(percent / 100)}"


def tune_fan_gcode(p_index: int, percent: float) -> str:
    """TunePanel's FanTile: the printer's M106 with the fan's P index, or plain M106 and M107 for `fan`."""
    speed = js_round(min(100.0, max(0.0, percent)) / 100 * 255)
    if p_index < 0:
        return f"M106 S{speed}" if speed else "M107"
    return f"M106 P{p_index} S{speed}"
