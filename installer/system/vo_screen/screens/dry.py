"""Drying a Box: QIDI's timed drying (BOX_START_DRYING) at a temperature for some hours, between prints and with every
slot empty, as Valve Oil UI's Box heater dialog starts it (ui/src/components/box/HeaterDialog.tsx). Valve Oil UI's
record of each dry, in Moonraker's database, gives the time left on both."""
from __future__ import annotations

from typing import Mapping, Optional

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3

from .. import box as qidi_box
from ..app import Context, Screen
from ..controls import DRY_RUNS
from ..fmt import duration, eta
from ..ui import LEFT, RIGHT, Painter
from . import common


class Dry(Screen):
    nav = "box"
    temps = False

    def __init__(self, box_number: int):
        self.box_number = box_number
        self.temp: Optional[int] = None
        self.hours = qidi_box.DRY_TIME
        self.was_drying = False

    def title(self, ctx: Context) -> str:
        return f"Box {self.box_number} heater"

    def draw(self, p: Painter, ctx: Context) -> None:
        box = ctx.box
        climate = next((climate for climate in box.climates if climate.box == self.box_number), None) if box else None
        if climate is None:
            return
        if climate.drying != self.was_drying:
            # A dry started elsewhere: read the records again, as box-dry.ts does when drying begins.
            self.was_drying = climate.drying
            ctx.app.session.forget("box_dry")
        if climate.drying:
            self._drying(p, ctx, climate)
        elif climate.target:
            p.line(LEFT, 66, 34, f"Heating to {round(climate.target)} °C", "body_bold", AMBER, BG)
            p.line(LEFT, 104, 28, "Holds until you turn it off.", "body", INK_2, BG)
            common.bottom_row(p, [("Turn off", ctx.do(ctx.controls.box_heater_off, self.box_number), "danger", None)],
                              left=RIGHT - 240)
        else:
            self._choose(p, ctx, box)

    def _drying(self, p: Painter, ctx: Context, climate: qidi_box.Climate) -> None:
        p.line(LEFT, 66, 34, f"Drying at {round(climate.target or 0)} °C", "body_bold", AMBER, BG)
        variables = ctx.state.status.get("save_variables", {}).get("variables") or {}
        turns = str(variables.get("box_drying_roll_enable", 1)) != "0"
        p.line(LEFT, 104, 28, "The spools turn every 5 minutes." if turns else "The spools stay still.", "body", INK_2,
               BG)
        record = ctx.fetch("box_dry", "server.database.get_item", {"namespace": DRY_RUNS[0], "key": DRY_RUNS[1]})
        runs = record.get("value") if isinstance(record, Mapping) else None
        run = runs.get(str(self.box_number)) if isinstance(runs, Mapping) else None
        left = qidi_box.dry_left(run, climate, ctx.now)
        if left is not None:
            total = float(run["hours"]) * 3600
            p.bar(LEFT, 150, RIGHT - LEFT, 12, 1 - left / total if total else 0)
            text = f"{duration(left)} left · ends {eta(left, ctx.now)}" if left > 0 else "Ending"
            p.line(LEFT, 172, 30, text, "body", INK, BG)
        common.bottom_row(p, [("Stop drying", ctx.do(ctx.controls.stop_dry, self.box_number), "danger", None)],
                          left=RIGHT - 240)

    def _choose(self, p: Painter, ctx: Context, box: qidi_box.BoxState) -> None:
        if not box.can_dry:
            p.line(LEFT, 66, 30, "This firmware has no timed Box drying.", "body", INK_2, BG)
            return
        highest = qidi_box.dry_temp_max(ctx.state.model, self.box_number)
        temps = [temp for temp in qidi_box.DRY_TEMPS if temp <= highest]
        if not temps:
            p.line(LEFT, 66, 30, "This Box's heater can't reach a drying temperature.", "body", INK_2, BG)
            return
        if self.temp not in temps:
            self.temp = max((temp for temp in temps if temp <= qidi_box.DRY_TEMP), default=temps[0])
        p.overline(LEFT, 62, "Temperature")
        p.chips(LEFT, 84, [(f"{temp} °C", self._set("temp", temp), temp == self.temp) for temp in temps])
        p.overline(LEFT, 142, "Time")
        p.chips(LEFT, 164, [(f"{hours} h", self._set("hours", hours), hours == self.hours)
                            for hours in qidi_box.DRY_HOURS])
        blocker = qidi_box.dry_blocker(box, self.box_number)
        top = 226
        if blocker:
            top = common.paragraph(p, LEFT, top, RIGHT - LEFT, blocker, color=AMBER)
        variables = ctx.state.status.get("save_variables", {}).get("variables") or {}
        turns = str(variables.get("box_drying_roll_enable", 1)) != "0"
        p.line(LEFT, top + 6, 26, "Set time, turning the spools" if turns else "Runs for a set time", "chip", INK_3, BG)
        start = None if blocker else ctx.do(ctx.controls.start_dry, box, self.box_number, self.temp, self.hours)
        common.bottom_row(p, [(f"Dry {self.hours} h at {self.temp} °C", start, "primary", "sun")], left=RIGHT - 300)

    def _set(self, name: str, value: int):
        return lambda: setattr(self, name, value)
