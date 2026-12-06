"""A print that ended: how long it took and what it used, Print again, and Done (JobCard's finished state)."""
from __future__ import annotations

from installer.runtime.touch_canvas import BG, INK, INK_2, PINK, SURFACE

from ..app import Context, Screen
from ..fmt import display_name, duration, metres
from ..ui import LEFT, RIGHT, Painter
from . import common
from .print_setup import PrintSetup
from .printing import estimated_time

TITLES = {"complete": "Finished", "cancelled": "Cancelled", "error": "Stopped with an error"}


class Finished(Screen):
    def title(self, ctx: Context) -> str:
        return TITLES.get(ctx.job.state, "Finished")

    def draw(self, p: Painter, ctx: Context) -> None:
        job = ctx.job
        common.file_picture(p, LEFT, 66, 170, None)
        x, width = LEFT + 190, RIGHT - LEFT - 190
        p.line(x, 62, 32, display_name(job.filename), "body_bold", INK, BG, width=width)
        estimate = estimated_time(ctx)
        rows = [("Printing", duration(job.print_duration)),
                ("Filament", metres(job.filament_used) if job.filament_used > 0 else "—"),
                ("Slicer", duration(estimate) if estimate else "—")]
        p.card(x, 104, width, 16 + 44 * len(rows))
        for index, (label, value) in enumerate(rows):
            y = 112 + index * 44
            if index:
                p.c.fill(x + 16, y, width - 32, 1, (0x2B, 0x34, 0x40))
            p.line(x + 16, y, 44, label, "body", INK_2, SURFACE)
            p.line(x + 140, y, 44, value, "body", INK, SURFACE, width=width - 156)
        if job.state == "error" and job.message:
            p.line(x, 260, 30, job.message, "detail", PINK, BG, width=width)
        common.bottom_row(p, [("Print again", lambda: ctx.app.push(PrintSetup(job.filename)), "normal", "refresh"),
                              ("Done", ctx.do(ctx.controls.clear_finished), "primary", "check")])
