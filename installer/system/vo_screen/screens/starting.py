"""The print start as named stages, with the current one marked, read from Klipper's print_stats_manager whichever UI
started the print."""
from __future__ import annotations

from typing import Optional, Set, Tuple

from installer.runtime.touch_canvas import AMBER, BG, GREEN, INK, INK_2, INK_3

from ..app import Context, Screen
from ..fmt import display_name
from ..job import Stage, stage_of, stages_for
from ..printer import BED, CHAMBER, NOZZLE
from ..ui import LEFT, RIGHT, Painter
from . import common
from .printing import ask_cancel

# Stages that wait for a heater, and the heater.
HEATING = {"bed": BED, "chamber": CHAMBER, "nozzle": NOZZLE}


class Starting(Screen):
    def __init__(self):
        # The stages this start has been through, while this screen has watched it.
        self.start: Optional[Tuple[str, float]] = None
        self.seen: Set[str] = set()

    def title(self, ctx: Context) -> str:
        return f"Starting {display_name(ctx.job.filename)}"

    def _follow(self, ctx: Context, current: Optional[str]) -> None:
        start = (ctx.job.filename, ctx.job.total_duration)
        if self.start is None or self.start[0] != start[0] or start[1] < self.start[1]:
            self.seen = set()
        self.start = start
        if current is not None:
            self.seen.add(current)

    def draw(self, p: Painter, ctx: Context) -> None:
        stages = stages_for(ctx.state.model)
        current = stage_of(ctx.job.sub_status)
        self._follow(ctx, current)
        now = next((stage for stage in stages if stage.key == current), None)
        runs = [("plain", now.label if now else "Getting ready")]
        detail = _heating_detail(ctx, now)
        x = LEFT + p.line(LEFT, 66, 30, runs[0][1], "body", INK, BG)
        if detail:
            p.line(x, 66, 30, f" · {detail}", "body", INK_2, BG, width=RIGHT - x)
        done = [stage for stage in stages if stage.key in self.seen and stage.key != current]
        p.bar(LEFT, 106, RIGHT - LEFT, 12, len(done) / max(1, len(stages)))
        _steps(p, 140, stages, self.seen, current)
        common.bottom_row(p, [("Cancel", lambda: ask_cancel(ctx), "danger", "stop")], left=RIGHT - 190)


def _heating_detail(ctx: Context, stage: Optional[Stage]) -> str:
    """"38 of 45 °C" while a stage waits for a heater."""
    if stage is None or stage.key not in HEATING:
        return ""
    status = ctx.state.status.get(HEATING[stage.key], {})
    temperature, target = status.get("temperature"), status.get("target")
    if not isinstance(temperature, (int, float)) or not isinstance(target, (int, float)) or target <= 0:
        return ""
    return f"{round(temperature)} of {round(target)} °C"


def _steps(p: Painter, top: float, stages, seen: Set[str], current: Optional[str]) -> None:
    """Two columns of stages, as screens.html's .steps: done ticked, the current one marked."""
    rows = (len(stages) + 1) // 2
    column_width = (RIGHT - LEFT - 22) / 2
    for index, stage in enumerate(stages):
        column, row = divmod(index, rows)
        x, y = LEFT + column * (column_width + 22), top + row * 32
        if stage.key == current:
            p.line(x + 9, y, 28, "›", "detail_now", AMBER, BG, align="center")
            p.line(x + 28, y, 28, stage.label, "detail_now", INK, BG, width=column_width - 28)
        elif stage.key in seen:
            p.icon("check", 18, x, y + 5, GREEN, BG)
            p.line(x + 28, y, 28, stage.label, "detail", INK_2, BG, width=column_width - 28)
        else:
            p.line(x + 9, y, 28, "•", "detail", INK_3, BG, align="center")
            p.line(x + 28, y, 28, stage.label, "detail", INK_3, BG, width=column_width - 28)
