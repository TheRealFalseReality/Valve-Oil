"""A paused print: why it paused, Resume (with the RESUME's progress once it runs), Tune, and Cancel. When a Box slot
ran out, it names the slot and the loaded slots holding the same filament; continuing from one of them waits on the
continue-from-another-slot-after-runout change."""
from __future__ import annotations

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, INK_3, LINE, SURFACE, mix

from .. import box as qidi_box
from ..app import Context, Screen
from ..hooks import CONTINUE_FROM_ANOTHER_SLOT
from ..job import resuming
from ..ui import LEFT, RIGHT, Painter
from . import common
from .printing import ask_cancel
from .tune import Tune


class Paused(Screen):
    def title(self, ctx: Context) -> str:
        slot = _ran_out(ctx)
        if slot is not None:
            return f"Paused: slot {slot.label} ran out"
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
        slot = _ran_out(ctx)
        if slot is not None:
            _continue_from(p, ctx, slot, top)
        resume = None if running is not None else ctx.do(ctx.controls.resume)
        common.bottom_row(p, [("Cancel print", lambda: ask_cancel(ctx), "danger", "stop"),
                              ("Tune", lambda: ctx.app.push(Tune()), "normal", "tune"),
                              ("Resuming…" if running else "Resume", resume, "primary", "play")])


def _ran_out(ctx: Context):
    """The Box slot that ran out: the one feeding when the print paused."""
    if not ctx.job.ran_out or ctx.box is None or ctx.job.sub_status != "box_filament_exhausted":
        return None
    slot = ctx.box.slot(ctx.box.loaded_slot)
    return slot if slot is not None and slot.index != qidi_box.EXTERNAL_SLOT else None


def _same(empty: qidi_box.Slot, slot: qidi_box.Slot) -> bool:
    """The same filament as the slot that ran out: its type and color."""
    return slot.type == empty.type and slot.color == empty.color


def _continue_from(p: Painter, ctx: Context, empty: qidi_box.Slot, top: float) -> None:
    """Every loaded slot, the ones with the same filament first and marked, drawn disabled until the hook's change
    lands."""
    p.overline(LEFT, top, "Continue from")
    loaded = [slot for slot in ctx.box.slots
              if slot.index not in (empty.index, qidi_box.EXTERNAL_SLOT) and slot.present]
    loaded.sort(key=lambda slot: (not _same(empty, slot), slot.index))
    if not loaded:
        p.line(LEFT, top + 24, 30, "No other slot has filament loaded.", "chip", INK_2, BG)
    width = (RIGHT - LEFT - 3 * 8) / 4
    for position, slot in enumerate(loaded[:8]):
        row, column = divmod(position, 4)
        x, y = LEFT + column * (width + 8), top + 24 + row * 64
        same = _same(empty, slot)
        p.card(x, y, width, 56, border=AMBER if same else LINE)
        p.swatch(qidi_box.rgb(slot.color), 26, x + 10, y + 15, SURFACE)
        p.line(x + 46, y + 6, 24, f"{slot.label} · {slot.type or ''}", "chip", INK_2, SURFACE, width=width - 54)
        p.line(x + 46, y + 28, 22, "same filament" if same else common.slot_name(slot), "footer",
               AMBER if same else INK_3, SURFACE, width=width - 54)
    rows = (min(8, len(loaded)) + 3) // 4
    p.line(LEFT, top + 24 + rows * 64, 26, CONTINUE_FROM_ANOTHER_SLOT.note, "footer", INK_3, BG, width=RIGHT - LEFT)
