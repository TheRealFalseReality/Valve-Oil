"""Printing: progress, time left and when it's done, the layer, the slot feeding, and Pause, Tune, and Cancel
(screens/Home.tsx JobCard)."""
from __future__ import annotations

from typing import Optional

from installer.runtime.touch_canvas import BG, INK, INK_2, INK_3, SURFACE_2

from .. import box as qidi_box
from ..app import Context, Screen
from ..fmt import display_name, duration, eta
from ..job import remaining_seconds
from ..ui import LEFT, RIGHT, Painter
from . import common
from .tune import Tune


def ask_cancel(ctx: Context) -> None:
    """JobCard's confirmCancel: a tap on Cancel asks first."""
    ctx.app.confirm("Cancel this print?", "The printer stops and runs its cancel steps. A cancelled print can't be "
                    "resumed.", "Cancel print", lambda: ctx.controls.cancel(ctx.state), keep="Keep printing")


def estimated_time(ctx: Context) -> Optional[float]:
    """The slicer's estimate for the file printing, from its metadata."""
    if not ctx.job.filename:
        return None
    value = common.file_meta(ctx, ctx.job.filename).get("estimated_time")
    return float(value) if isinstance(value, (int, float)) else None


def feeding(p: Painter, ctx: Context, x: float, y: float) -> None:
    """The slot feeding the extruder, as a chip with its color."""
    box = ctx.box
    slot = box.slot(box.loaded_slot) if box is not None else None
    if slot is None:
        return
    place = "External spool" if slot.index == qidi_box.EXTERNAL_SLOT else f"Slot {slot.label}"
    text = f"{common.slot_name(slot)} · {place}"
    width = p.font("chip").measure(text) + 58
    p.c.round_rect(x, y, width, 42, 21, SURFACE_2, None)
    p.swatch(qidi_box.rgb(slot.color), 18, x + 14, y + 12, SURFACE_2)
    p.line(x + 42, y, 42, text, "chip", INK, SURFACE_2)


class Printing(Screen):
    def title(self, ctx: Context) -> str:
        return display_name(ctx.job.filename)

    def draw(self, p: Painter, ctx: Context) -> None:
        job = ctx.job
        progress = job.progress
        percent = str(int(progress * 100))
        advance = p.line(LEFT, 70, 80, percent, "vo_big", INK, BG)
        p.line(LEFT + advance + 4, 92, 50, "%", "title_small", INK_3, BG)
        remaining = remaining_seconds(job, estimated_time(ctx))
        x = LEFT + 210
        x += p.line(x, 76, 30, f"{duration(remaining)} left", "body", INK, BG)
        p.line(x, 76, 30, f" · done at {eta(remaining, ctx.now)}", "body", INK_2, BG)
        details = []
        if job.total_layers is not None:
            details.append(f"Layer {job.current_layer or 0} of {job.total_layers}")
        details.append(f"{round(job.speed_factor * 100)}% speed")
        p.line(LEFT + 210, 108, 26, " · ".join(details), "chip", INK_2, BG)
        p.bar(LEFT, 168, RIGHT - LEFT, 12, progress)
        feeding(p, ctx, LEFT, 200)
        x = LEFT
        for label in (f"Speed {round(job.speed_factor * 100)}%", f"Flow {round(job.extrude_factor * 100)}%",
                      f"Z {job.z_offset:+.3f}"):
            x += p.chip(x, 258, label, lambda: ctx.app.push(Tune())) + 8
        common.bottom_row(p, [("Pause", ctx.do(ctx.controls.pause), "normal", "pause"),
                              ("Tune", lambda: ctx.app.push(Tune()), "normal", "tune"),
                              ("Cancel", lambda: ask_cancel(ctx), "danger", "stop")])
