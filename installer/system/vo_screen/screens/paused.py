"""A paused print: why it paused, Resume (with the RESUME's progress once it runs), Tune, and Cancel. When a Box slot
ran out, it names the slot and offers every loaded slot to continue from, the one with the same filament first, through
Klipper's VO_RUNOUT_CONTINUE (ui/src/components/printing/RunoutContinue.tsx). A new spool in the slot that ran out
shows up as a choice too."""
from __future__ import annotations

from typing import Optional

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3, LINE, PINK, SURFACE, mix

from .. import box as qidi_box
from ..app import Context, Screen
from ..job import RunoutStatus, read_runout, resuming
from ..ui import LEFT, RIGHT, Painter
from . import common
from .printing import ask_cancel
from .tune import Tune


class Paused(Screen):
    def title(self, ctx: Context) -> str:
        runout = read_runout(ctx.state.status)
        if runout is not None:
            return f"Paused: slot {_label(ctx, runout.slot)} ran out"
        if ctx.job.ran_out:
            return "Paused: the external spool ran out"
        return "Paused"

    def draw(self, p: Painter, ctx: Context) -> None:
        job = ctx.job
        where = f"Paused at {int(job.progress * 100)}%"
        if job.current_layer is not None:
            where += f", layer {job.current_layer}"
        p.line(LEFT, 62, 28, where + ".", "body", INK_2, BG)
        top = 100
        running = resuming(ctx.state.status)
        if running is not None:
            text = (f"Heating the nozzle to {running.target}°" if running.heating
                    else "Purging and wiping the nozzle")
            p.line(LEFT, top, 30, text, "body_semibold", AMBER, BG)
            top += 40
        elif job.message:
            fill = mix(AMBER, BG, 0.12)
            p.card(LEFT, top, RIGHT - LEFT, 48, fill=fill, border=AMBER, radius=12)
            p.line(LEFT + 16, top, 48, job.message, "body", INK, fill, width=RIGHT - LEFT - 32)
            top += 62
        runout = read_runout(ctx.state.status)
        if runout is not None and ctx.box is not None:
            _continue_from(p, ctx, runout, running is not None, top)
        resume = None if running is not None else ctx.do(ctx.controls.resume)
        common.bottom_row(p, [("Cancel print", lambda: ask_cancel(ctx), "danger", "stop"),
                              ("Tune", lambda: ctx.app.push(Tune()), "normal", "tune"),
                              ("Resuming…" if running else "Resume", resume, "primary", "play")])


def _label(ctx: Context, index: int) -> str:
    slot = ctx.box.slot(index) if ctx.box is not None else None
    return slot.label if slot is not None else str(index)


def _continue_from(p: Painter, ctx: Context, runout: RunoutStatus, resuming_now: bool, top: float) -> None:
    """The slot that ran out, a loaded slot with the same filament, and every other loaded slot, each continuing the
    print from that slot. Nothing is offered while a continue or a resume runs."""
    choices = qidi_box.runout_choices(ctx.box.slots, runout.slot)
    loading: Optional[int] = runout.continuing
    busy = loading is not None or resuming_now
    if loading is not None:
        p.line(LEFT, top, 28, f"Loading slot {_label(ctx, loading)} to continue the print.", "body_semibold", AMBER,
               BG)
    else:
        p.overline(LEFT, top, "Continue from")
    if runout.error and loading is None:
        p.line(LEFT, top + 22, 26, runout.error, "footer", PINK, BG, width=RIGHT - LEFT)
        top += 26
    slots = ([choices.suggested] if choices.suggested else []) + list(choices.others)
    if not slots:
        p.line(LEFT, top + 24, 30, "No slot has filament loaded. Load a spool to continue.", "chip", INK_2, BG)
        return
    width = (RIGHT - LEFT - 3 * 8) / 4
    for position, slot in enumerate(slots[:8]):
        row, column = divmod(position, 4)
        x, y = LEFT + column * (width + 8), top + 24 + row * 64
        suggested = slot is choices.suggested
        p.card(x, y, width, 56, border=AMBER if suggested else LINE)
        p.swatch(qidi_box.rgb(slot.color), 26, x + 10, y + 15, SURFACE)
        p.line(x + 46, y + 6, 24, f"{slot.label} · {slot.type or ''}", "chip", INK if not busy else INK_3, SURFACE,
               width=width - 54)
        note = ("refilled" if slot.index == runout.slot else "same filament" if suggested
                else common.slot_name(slot))
        p.line(x + 46, y + 28, 22, note, "footer", AMBER if suggested else INK_3, SURFACE, width=width - 54)
        p.tap(x, y, width, 56, None if busy else ctx.do(ctx.controls.runout_continue, runout, slot.index))
