"""Temperatures: Valve Oil UI's presets in one tap, cool down, and each heater the printer has with − target +
(ui/src/components/control/Thermals.tsx, TargetStepper.tsx, use-cool-down.ts; ui/src/state/presets.ts)."""
from __future__ import annotations

from typing import List, Mapping

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3, LINE, SURFACE

from ..app import Context, Screen
from ..controls import PRESETS
from ..gcode import start_target
from ..printer import Heater
from ..ui import BLUE, LEFT, RIGHT, Painter

ROW = 66
TEMP_STEP = 5  # TargetStepper's default step


def presets(ctx: Context) -> List[Mapping]:
    """The temperature presets Valve Oil UI and Fluidd keep in Moonraker's database."""
    namespace, key = PRESETS
    answer = ctx.fetch("presets", "server.database.get_item", {"namespace": namespace, "key": key})
    value = answer.get("value") if isinstance(answer, Mapping) else None
    return [preset for preset in value if isinstance(preset, Mapping) and preset.get("name")] \
        if isinstance(value, list) else []


def ask_cool_down(ctx: Context) -> None:
    """use-cool-down.ts: during a print, ask first."""
    if not ctx.job.active:
        ctx.app.act(lambda: ctx.controls.cool_down(ctx.state))
        return
    ctx.app.confirm("Turn off the heaters?", "The printer is busy. Turning off the heaters may result in a failed "
                    "print.", "Cool down", lambda: ctx.controls.cool_down(ctx.app.session.state()))


class Temperatures(Screen):
    nav = "control"
    temps = False

    def title(self, ctx: Context) -> str:
        return "Temperatures"

    def draw(self, p: Painter, ctx: Context) -> None:
        cool = "Cool down"
        cool_width = 32 + p.font("chip").measure(cool)
        items = [(str(preset["name"]), ctx.do(ctx.controls.apply_preset, preset), False) for preset in presets(ctx)]
        if items:
            p.chips(LEFT, 62, items, right=RIGHT - cool_width - 16)
        else:
            p.line(LEFT, 62, 42, "No presets yet. Add them in Valve Oil UI's Settings.", "chip", INK_3, BG)
        _cool_chip(p, ctx, RIGHT - cool_width, 62, cool)
        heaters = ctx.state.model.heaters
        p.card(LEFT, 118, RIGHT - LEFT, ROW * len(heaters) + 4)
        for index, heater in enumerate(heaters):
            y = 120 + index * ROW
            if index:
                p.c.fill(LEFT + 14, y, RIGHT - LEFT - 28, 1, LINE)
            _row(p, ctx, heater, y)


def _cool_chip(p: Painter, ctx: Context, x: float, y: float, label: str) -> None:
    width = 32 + p.font("chip").measure(label)
    p.c.round_rect(x, y, width, 42, 21, SURFACE, (0x3B, 0x5B, 0x7A))
    p.line(x + width / 2, y, 42, label, "chip", BLUE, SURFACE, align="center")
    p.tap(x, y, width, 42, lambda: ask_cool_down(ctx))


def _row(p: Painter, ctx: Context, heater: Heater, y: float) -> None:
    status = ctx.state.status.get(heater.obj, {})
    target = round(float(status.get("target") or 0))
    temperature = status.get("temperature")
    hot = target > 0
    p.icon(heater.icon, 24, LEFT + 14, y + (ROW - 24) / 2, AMBER if hot else INK_3, SURFACE)
    p.line(LEFT + 50, y, ROW, heater.label, "detail_now", INK, SURFACE)
    current = f"{round(temperature)}°" if isinstance(temperature, (int, float)) else "—"
    p.line(LEFT + 150, y, ROW, current, "vo_value", INK, SURFACE)
    if hot and isinstance(temperature, (int, float)):
        state = "heating" if temperature < target - 2 else "cooling" if temperature > target + 2 else "at target"
    else:
        state = "off"
    p.line(LEFT + 240, y, ROW, state, "chip", INK_2, SURFACE)
    start = start_target(heater.obj)
    lower = ctx.do(ctx.controls.step_heater, heater.obj, False, TEMP_STEP, start) if target else None
    locked = heater.limits.locked or heater.limits.maximum <= 0 or target >= heater.limits.maximum
    upper = None if locked else ctx.do(ctx.controls.step_heater, heater.obj, True, TEMP_STEP, start)
    p.stepper(RIGHT - 14 - 210, y + 6, 210, 54, f"{target}°" if target else "Off", "", lower, upper,
              color=AMBER if hot else INK_3)
