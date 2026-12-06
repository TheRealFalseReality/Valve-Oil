"""Tune, while printing: heater targets first (the chamber only where there is one), then speed, flow, and Z offset,
then the fans the printer has, each as − value + (ui/src/components/printing/TunePanel.tsx)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Tuple

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3, LINE, SURFACE

from ..app import Context, Screen
from ..gcode import js_round, start_target
from ..printer import Heater, TuneFan
from ..ui import LEFT, RIGHT, Action, Painter, hot_border
from . import common

Z_STEPS = (0.005, 0.01, 0.05)  # TunePanel's Z_STEPS
TEMP_STEPS = (5, 1)  # TunePanel's TEMP_STEPS
# TunePanel's PercentTiles: step, lowest, highest.
SPEED, FLOW = (5, 10, 500), (1, 50, 200)
Z_RANGE = 5.0
HEIGHT, GAP = 100, 10


@dataclass(frozen=True)
class Tile:
    label: str
    icon: str
    value: str
    unit: str
    lower: Optional[Action]
    upper: Optional[Action]
    now: str = ""
    heater: bool = False


class Tune(Screen):
    def __init__(self):
        self.z_step, self.temp_step = Z_STEPS[0], TEMP_STEPS[0]

    def title(self, ctx: Context) -> str:
        return "Tune"

    def draw(self, p: Painter, ctx: Context) -> None:
        model = ctx.state.model
        rows = ([self._heater(ctx, heater) for heater in model.heaters],
                [_percent(ctx, "Speed", "tune", ctx.job.speed_factor, SPEED, ctx.controls.set_speed),
                 _percent(ctx, "Flow", "drop", ctx.job.extrude_factor, FLOW, ctx.controls.set_flow),
                 self._z_offset(ctx)],
                [_fan(ctx, fan) for fan in model.tune_fans])
        y = 62
        width = (RIGHT - LEFT - GAP * 2) / 3
        for row in rows:
            if not row:
                continue
            for index, tile in enumerate(row):
                _draw_tile(p, LEFT + index * (width + GAP), y, width, tile)
            y += HEIGHT + GAP
        self._steps(p)

    def _heater(self, ctx: Context, heater: Heater) -> Tile:
        """TargetStepper: − from the lowest target turns the heater off, + from off starts at a usual target."""
        status = ctx.state.status.get(heater.obj, {})
        target = js_round(float(status.get("target") or 0))
        temperature = status.get("temperature")
        start = start_target(heater.obj)
        lower = ctx.do(ctx.controls.step_heater, heater.obj, False, self.temp_step, start) if target else None
        locked = heater.limits.locked or heater.limits.maximum <= 0 or target >= heater.limits.maximum
        upper = None if locked else ctx.do(ctx.controls.step_heater, heater.obj, True, self.temp_step, start)
        return Tile(heater.label, heater.icon, str(target) if target else "Off", "°" if target else "", lower, upper,
                    f"now {round(temperature)}°" if isinstance(temperature, (int, float)) else "", heater=True)

    def _z_offset(self, ctx: Context) -> Tile:
        z = ctx.job.z_offset
        lower = ctx.do(ctx.controls.adjust_z_offset, -self.z_step) if z - self.z_step >= -Z_RANGE else None
        upper = ctx.do(ctx.controls.adjust_z_offset, self.z_step) if z + self.z_step <= Z_RANGE else None
        return Tile("Z offset", "down", f"{z:+.3f}", "", lower, upper)

    def _steps(self, p: Painter) -> None:
        y = common.BOTTOM_Y + 8
        x = LEFT + p.line(LEFT, y, 42, "Z offset step", "chip", INK_2, BG) + 12
        for step in Z_STEPS:
            x += p.chip(x, y, f"{step}", _setter(self, "z_step", step), on=step == self.z_step) + 8
        x += 16
        x += p.line(x, y, 42, "Temperature step", "chip", INK_2, BG) + 12
        for step in TEMP_STEPS:
            x += p.chip(x, y, f"{step}°", _setter(self, "temp_step", step), on=step == self.temp_step) + 8


def _setter(screen: Tune, name: str, value) -> Action:
    return lambda: setattr(screen, name, value)


def _percent(ctx: Context, label: str, icon: str, factor: float, limits: Tuple[int, int, int],
             send: Callable) -> Tile:
    """TunePanel's PercentTile: the factor in percent, M220 or M221 with the stepped value."""
    step, lowest, highest = limits
    value = js_round(factor * 100)
    lower = ctx.do(send, max(lowest, value - step)) if value > lowest else None
    upper = ctx.do(send, min(highest, value + step)) if value < highest else None
    return Tile(label, icon, str(value), "%", lower, upper)


def _fan(ctx: Context, fan: TuneFan) -> Tile:
    """TunePanel's FanTile: steps of 10%."""
    speed = js_round(float(ctx.state.status.get(fan.obj, {}).get("speed") or 0) * 100)
    lower = ctx.do(ctx.controls.set_tune_fan, fan, max(0, speed - 10)) if speed > 0 else None
    upper = ctx.do(ctx.controls.set_tune_fan, fan, min(100, speed + 10)) if speed < 100 else None
    return Tile(fan.label, "fan", str(speed), "%", lower, upper)


def _draw_tile(p: Painter, x: float, y: float, w: float, tile: Tile) -> None:
    p.card(x, y, w, HEIGHT, border=hot_border() if tile.heater else LINE)
    p.icon(tile.icon, 18, x + 12, y + 11, INK_2, SURFACE)
    p.line(x + 36, y + 8, 24, tile.label, "chip", INK_2, SURFACE)
    if tile.now:
        p.line(x + w - 12, y + 8, 24, tile.now, "chip", INK_3, SURFACE, align="right")
    color = AMBER if tile.heater and tile.unit else INK
    p.stepper(x + 10, y + 42, w - 20, 48, tile.value, tile.unit, tile.lower, tile.upper, color=color)
