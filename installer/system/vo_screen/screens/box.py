"""QIDI Box: each slot as a spool in its color, with a tag mark when the Box read it from RFID, the Box's air and
dryer, and Load, Unload, and Set filament for the chosen slot, enabled as Valve Oil UI's Box card enables them
(ui/src/components/box/SlotPanel.tsx, BoxUnits.tsx)."""
from __future__ import annotations

from typing import Optional

from installer.runtime.touch_canvas import AMBER, BG, BUTTON_LINE, INK, INK_2, INK_3, LINE, PINK, SURFACE

from .. import box as qidi_box
from ..app import Context, Screen
from ..ui import LEFT, RIGHT, Painter
from . import common
from .dry import Dry
from .slot_setup import SlotSetup

SLOT_TOP, SLOT_HEIGHT = 62, 226
EXTERNAL = 0  # the unit number of the external spool's tab


class BoxTab(Screen):
    nav = "box"
    temps = False

    def __init__(self):
        self.unit = 1  # Box 1, 2, ..., or EXTERNAL
        self.selected: Optional[int] = None

    def title(self, ctx: Context) -> str:
        return "QIDI Box" if ctx.box is not None and ctx.box.box_count else "External spool"

    def bar(self, p: Painter, ctx: Context, right: float) -> float:
        if ctx.box is None or not ctx.box.box_count:
            return right
        units = [(f"Box {number}", number) for number in range(1, ctx.box.box_count + 1)] + [("External", EXTERNAL)]
        return common.segmented(p, right, [(label, self._show(unit), unit == self.unit) for label, unit in units])

    def _show(self, unit: int):
        def show() -> None:
            self.unit, self.selected = unit, None
        return show

    def draw(self, p: Painter, ctx: Context) -> None:
        box = ctx.box
        if box is None:
            return
        if not box.box_count or self.unit > box.box_count:
            self.unit = EXTERNAL
        indexes = [qidi_box.EXTERNAL_SLOT] if self.unit == EXTERNAL else list(qidi_box.box_slots(self.unit))
        if self.selected not in indexes:
            self.selected = indexes[0]
        width = (RIGHT - LEFT - 10 * (len(indexes) - 1)) / len(indexes) if len(indexes) > 1 else 220
        for position, index in enumerate(indexes):
            slot = box.slot(index)
            if slot is not None:
                self._slot(p, ctx, slot, LEFT + position * (width + 10), width)
        if self.unit != EXTERNAL:
            _climate(p, ctx, self.unit, SLOT_TOP + SLOT_HEIGHT + 12)
        _task(p, ctx, SLOT_TOP + SLOT_HEIGHT + 72)
        self._actions(p, ctx, box.slot(self.selected))

    def _slot(self, p: Painter, ctx: Context, slot: qidi_box.Slot, x: float, width: float) -> None:
        box = ctx.box
        status = qidi_box.slot_status(box, slot)
        chosen = slot.index == self.selected
        p.card(x, SLOT_TOP, width, SLOT_HEIGHT, border=AMBER if chosen else LINE)
        if chosen:  # screens.html's .slot.on: a second amber line inside the border
            p.card(x + 1, SLOT_TOP + 1, width - 2, SLOT_HEIGHT - 2, border=AMBER, radius=13)
        p.line(x + 12, SLOT_TOP + 6, 24, slot.label, "chip", INK_3, SURFACE)
        if slot.from_tag:
            p.icon("tag", 18, x + width - 30, SLOT_TOP + 9, INK_3, SURFACE)
        _spool(p, slot, x + (width - 84) / 2, SLOT_TOP + 36)
        center = x + width / 2
        filled = slot.present or slot.index == qidi_box.EXTERNAL_SLOT
        p.line(center, SLOT_TOP + 128, 28, slot.type or ("" if not filled else "Not set"), "body_bold", INK, SURFACE,
               width=width - 16, align="center")
        brand = slot.vendor or ("Tap to set" if filled and box.can_edit_filament else "")
        p.line(center, SLOT_TOP + 156, 22, brand, "chip", INK_2, SURFACE, width=width - 16, align="center")
        p.line(center, SLOT_TOP + 184, 22, qidi_box.SLOT_STATUS_TEXT[status].upper(), "vo_overline",
               AMBER if status == "loaded" else INK_3, SURFACE, align="center", spacing=0.5)
        p.tap(x, SLOT_TOP, width, SLOT_HEIGHT, self._choose(ctx, slot, chosen))

    def _choose(self, ctx: Context, slot: qidi_box.Slot, chosen: bool):
        edit = qidi_box.slot_actions(ctx.box, slot).edit

        def choose() -> None:
            if chosen and edit:
                ctx.app.push(SlotSetup(slot.index))
            self.selected = slot.index
        return choose

    def _actions(self, p: Painter, ctx: Context, slot: Optional[qidi_box.Slot]) -> None:
        box = ctx.box
        if slot is None:
            return
        actions = qidi_box.slot_actions(box, slot)
        is_box = slot.index != qidi_box.EXTERNAL_SLOT
        loads = is_box or qidi_box.external_spool_loads(box)
        unloads = loads or qidi_box.external_spool_unloads_with_box(box)
        buttons = []
        if unloads:
            buttons.append(("Unload", ctx.do(ctx.controls.unload, box, slot) if actions.unload else None, "normal",
                            None))
        buttons.append(("Set filament", (lambda: ctx.app.push(SlotSetup(slot.index))) if actions.edit else None,
                        "normal", "tag"))
        if loads:
            label = f"Load slot {slot.label}" if is_box else "Load"
            buttons.append((label, ctx.do(ctx.controls.load, box, slot) if actions.load else None, "primary", None))
        common.bottom_row(p, buttons)


def _spool(p: Painter, slot: qidi_box.Slot, x: float, y: float) -> None:
    """A spool in its filament's color with its hub, as screens.html draws one; a dashed ring for an empty slot."""
    if slot.present or slot.index == qidi_box.EXTERNAL_SLOT:
        under = qidi_box.rgb(slot.color) or BUTTON_LINE
        p.c.mask("disc_84", x, y, under, SURFACE)
    else:
        under = SURFACE
        p.c.mask("ring_84", x, y, BUTTON_LINE, SURFACE)
    p.c.mask("disc_36", x + 24, y + 24, BUTTON_LINE, under)
    p.c.mask("disc_32", x + 26, y + 26, SURFACE, BUTTON_LINE)
    p.c.mask("disc_12", x + 36, y + 36, BG, SURFACE)


def _climate(p: Painter, ctx: Context, number: int, y: float) -> None:
    """The Box's temperature, humidity, and dryer, with Dry."""
    climate = next((climate for climate in ctx.box.climates if climate.box == number), None)
    if climate is None:
        return
    p.card(LEFT, y, RIGHT - LEFT, 52)
    x = LEFT + 16
    if climate.temperature is not None:
        p.icon("chamber", 18, x, y + 17, INK_3, SURFACE)
        x += 26 + p.line(x + 26, y, 52, f"{round(climate.temperature)} °C", "chip", INK, SURFACE) + 20
    if climate.humidity is not None:
        p.icon("drop", 18, x, y + 17, INK_3, SURFACE)
        x += 26 + p.line(x + 26, y, 52, f"{climate.humidity}% humidity", "chip", INK, SURFACE) + 20
    if climate.drying:
        state = f"Drying at {round(climate.target or 0)} °C"
    elif climate.target:
        state = f"Heating to {round(climate.target)} °C"
    else:
        state = "Dryer off"
    p.line(x, y, 52, state, "chip", AMBER if climate.drying or climate.target else INK_2, SURFACE)
    width = 32 + 26 + p.font("chip").measure("Dry")
    p.chip(RIGHT - 8 - width, y + 7, "Dry", lambda: ctx.app.push(Dry(number)), icon="sun", h=38, bg=SURFACE)


def _task(p: Painter, ctx: Context, y: float) -> None:
    """The Box's running or failed step, with Retry and Stop when it failed."""
    box = ctx.box
    if box.task is None or not box.task_text:
        return
    p.line(LEFT, y, 42, box.task_text, "body_semibold", PINK if box.task.paused else AMBER, BG,
           width=RIGHT - LEFT - 240)
    if box.task.paused:
        x = RIGHT - p.chip(RIGHT - 110, y, "Stop", ctx.do(ctx.controls.stop_flow), width=110) - 120
        p.chip(x, y, "Retry", ctx.do(ctx.controls.retry_flow), width=110)
