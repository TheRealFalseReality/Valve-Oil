"""Move: the X/Y jog pad with Z beside it, homing each axis or all, Z all the way up and down, motors off, and Save
config when Klipper has changes to save (ui/src/components/control/Move.tsx and home-deck/ToolheadCard.tsx).

Up on the Z buttons moves the bed toward the nozzle (Z−). Moves, homing, motors off, and Save config are locked during
a print, printing or paused.
"""
from __future__ import annotations

from typing import Optional

from installer.runtime.touch_canvas import AMBER, BG, BUTTON_LINE, INK, INK_2, INK_3, LINE, SURFACE, SURFACE_2

from ..app import Context, Screen
from ..controls import Z_STEP_MAX
from ..gcode import z_ends
from ..ui import LEFT, RIGHT, Action, Painter
from . import common

STEPS = (0.1, 1, 10, 50)
PAD, PAD_TOP = 236, 66
Z_X = LEFT + PAD + 18
INFO_X = Z_X + 66 + 18


class Move(Screen):
    nav = "control"
    temps = False

    def __init__(self):
        self.step = 10.0

    def title(self, ctx: Context) -> str:
        return "Move"

    def draw(self, p: Painter, ctx: Context) -> None:
        locked = ctx.job.active
        homed = str(ctx.state.status.get("toolhead", {}).get("homed_axes") or "")
        self._pad(p, ctx, locked, homed)
        self._z(p, ctx, locked, homed)
        self._position(p, ctx, homed)
        self._homing(p, ctx, locked)
        self._ends(p, ctx, locked, homed)
        self._bottom(p, ctx, locked)

    def _jog(self, ctx: Context, axis: str, direction: int, homed: str, locked: bool) -> Optional[Action]:
        if locked or axis.lower() not in homed:
            return None
        distance = direction * (min(self.step, Z_STEP_MAX) if axis == "Z" else self.step)
        return ctx.do(ctx.controls.jog, axis, distance)

    def _pad(self, p: Painter, ctx: Context, locked: bool, homed: str) -> None:
        x, y = LEFT, PAD_TOP
        p.c.round_rect(x, y, PAD, PAD, PAD // 2, SURFACE, LINE)
        for icon, axis, direction, ax, ay in (("up", "Y", 1, 88, 8), ("down", "Y", -1, 88, 168),
                                              ("left", "X", -1, 8, 88), ("chev", "X", 1, 168, 88)):
            action = self._jog(ctx, axis, direction, homed, locked)
            p.icon(icon, 30, x + ax + 15, y + ay + 15, INK if action else INK_3, SURFACE)
            p.tap(x + ax, y + ay, 60, 60, action)
        p.c.round_rect(x + 78, y + 78, 80, 80, 40, SURFACE_2, BUTTON_LINE)
        home = None if locked else ctx.do(ctx.controls.home, "XY")
        p.icon("home", 30, x + 103, y + 103, AMBER if home else INK_3, SURFACE_2)
        p.tap(x + 78, y + 78, 80, 80, home)
        p.line(x + 118, y + 60, 14, "Y", "vo_overline", INK_3, SURFACE, align="center")
        p.line(x + 176, y + 111, 14, "X", "vo_overline", INK_3, SURFACE, align="center")

    def _z(self, p: Painter, ctx: Context, locked: bool, homed: str) -> None:
        for label, icon, direction, y in (("Bed up", "up", -1, PAD_TOP), ("Bed down", "down", 1, PAD_TOP + 140)):
            action = self._jog(ctx, "Z", direction, homed, locked)
            fill = SURFACE_2 if action else BG
            p.c.round_rect(Z_X, y, 66, 96, 13, fill, BUTTON_LINE if action else LINE)
            p.icon(icon, 30, Z_X + 18, y + 18, INK if action else INK_3, fill)
            p.line(Z_X + 33, y + 58, 24, label, "vo_nav", INK_2 if action else INK_3, fill, align="center")
            p.tap(Z_X, y, 66, 96, action)
        p.line(Z_X + 33, PAD_TOP + 96, 44, "Z", "vo_overline", INK_3, BG, align="center")

    def _position(self, p: Painter, ctx: Context, homed: str) -> None:
        position = ctx.state.status.get("toolhead", {}).get("position") or []
        p.card(INFO_X, PAD_TOP, RIGHT - INFO_X, 3 * 34 + 8)
        for index, axis in enumerate("XYZ"):
            y = PAD_TOP + 4 + index * 34
            if index:
                p.c.fill(INFO_X + 14, y, RIGHT - INFO_X - 28, 1, LINE)
            p.line(INFO_X + 14, y, 34, axis, "body_bold", INK_2, SURFACE)
            if axis.lower() in homed and len(position) > index:
                value = f"{float(position[index]):.{3 if axis == 'Z' else 1}f} mm"
                p.line(RIGHT - 14, y, 34, value, "body_semibold", INK, SURFACE, align="right")
            else:
                p.line(RIGHT - 14, y, 34, "not homed", "chip", INK_3, SURFACE, align="right")

    def _homing(self, p: Painter, ctx: Context, locked: bool) -> None:
        y = PAD_TOP + 120
        p.line(INFO_X, y, 50, "Home", "chip", INK_2, BG)
        left = INFO_X + 56
        width = (RIGHT - left - 3 * 8) / 4
        for index, (label, axes) in enumerate((("X", "X"), ("Y", "Y"), ("Z", "Z"), ("All", ""))):
            p.button(left + index * (width + 8), y, width, 50, label,
                     None if locked else ctx.do(ctx.controls.home, axes))

    def _ends(self, p: Painter, ctx: Context, locked: bool, homed: str) -> None:
        maximum = ctx.state.status.get("toolhead", {}).get("axis_maximum")
        up, down = z_ends(float(maximum[2]) if isinstance(maximum, list) and len(maximum) > 2 else None)
        y, width = PAD_TOP + 182, (RIGHT - INFO_X - 8) / 2
        for index, (label, z, top) in enumerate((("Z all the way up", up, True), ("Z all the way down", down, False))):
            enabled = not locked and "z" in homed and z is not None
            x = INFO_X + index * (width + 8)
            p.button(x, y, width, 54, label, ctx.do(ctx.controls.z_end, top) if enabled else None, style="chip")
            if z is not None:
                p.line(x + width / 2, y + 54, 20, f"bed to Z {z:g} mm", "footer", INK_3, BG, align="center")

    def _bottom(self, p: Painter, ctx: Context, locked: bool) -> None:
        y = common.BOTTOM_Y + 8
        if locked:
            p.line(LEFT, y, 42, "The toolhead can't be moved or homed during a print.", "chip", AMBER, BG)
            return
        x = LEFT + p.line(LEFT, y, 42, "Step", "chip", INK_2, BG) + 12
        for step in STEPS:
            x += p.chip(x, y, f"{step:g} mm", self._choose(step), on=step == self.step) + 8
        right = RIGHT
        steppers = ctx.state.status.get("stepper_enable", {}).get("steppers")
        on = any(steppers.values()) if isinstance(steppers, dict) else True
        width = 32 + p.font("chip").measure("Motors off")
        right -= p.chip(right - width, y, "Motors off", ctx.do(ctx.controls.motors_off) if on else None)
        if ctx.state.status.get("configfile", {}).get("save_config_pending") is True:
            width = 32 + p.font("chip").measure("Save config")
            p.chip(right - 8 - width, y, "Save config", lambda: _ask_save_config(ctx), on=True)

    def _choose(self, step: float) -> Action:
        def choose() -> None:
            self.step = float(step)
        return choose


def _ask_save_config(ctx: Context) -> None:
    """save-config.tsx: confirmed first, then sent only after a fresh read finds no print."""
    ctx.app.confirm("Save config and restart Klipper?",
                    "SAVE_CONFIG writes Klipper's pending changes to printer.cfg and restarts Klipper.",
                    "Save and restart", lambda: ctx.controls.save_config(ctx.app.session.state()))
