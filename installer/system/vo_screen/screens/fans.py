"""Fans: each fan the printer reports that can be set, with its speed, − and +, and Valve Oil UI's speed presets
(ui/src/components/control/Outputs.tsx FansCard and FanRow)."""
from __future__ import annotations

from installer.runtime.touch_canvas import BG, INK, INK_2, LINE, SURFACE

from ..app import Context, Screen
from ..gcode import js_round
from ..printer import Fan
from ..ui import LEFT, RIGHT, Painter

PRESETS = (0, 25, 50, 75, 100)  # Outputs.tsx FAN_PRESETS
STEP = 10
ROW = 64


class Fans(Screen):
    nav = "control"
    temps = False

    def title(self, ctx: Context) -> str:
        return "Fans"

    def draw(self, p: Painter, ctx: Context) -> None:
        fans = ctx.state.model.fans[:5]
        if not fans:
            p.line(LEFT, 66, 30, "This printer reports no fans to set.", "body", INK_2, BG)
            return
        p.card(LEFT, 62, RIGHT - LEFT, ROW * len(fans) + 4)
        for index, fan in enumerate(fans):
            y = 64 + index * ROW
            if index:
                p.c.fill(LEFT + 14, y, RIGHT - LEFT - 28, 1, LINE)
            _row(p, ctx, fan, y)


def _row(p: Painter, ctx: Context, fan: Fan, y: float) -> None:
    """FanRow: the speed as a share of the fan's max_power."""
    speed = float(ctx.state.status.get(fan.obj, {}).get("speed") or 0)
    value = js_round(speed / (fan.max_power or 1) * 100)
    p.line(LEFT + 16, y, ROW, fan.label, "detail_now", INK, SURFACE, width=176)
    lower = ctx.do(ctx.controls.set_fan, fan, max(0, value - STEP)) if value > 0 else None
    upper = ctx.do(ctx.controls.set_fan, fan, min(100, value + STEP)) if value < 100 else None
    p.stepper(LEFT + 196, y + 8, 168, 48, f"{value}%" if value else "Off", "", lower, upper, style="body_bold")
    x, right = LEFT + 380, RIGHT - 14
    width = (right - x - 4 * (len(PRESETS) - 1)) / len(PRESETS)
    for preset in PRESETS:
        label = f"{preset}%" if preset else "Off"
        p.chip(x, y + 11, label, ctx.do(ctx.controls.set_fan, fan, preset) if preset != value else None,
               on=preset == value, h=42, bg=SURFACE, width=width)
        x += width + 4
