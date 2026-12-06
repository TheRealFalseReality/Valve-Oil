"""The Box slot one of a file's filaments prints from: the loaded slots of its type, as the print dialog lists them.
A slot already chosen for another filament can be chosen again; tapping the chosen slot clears it."""
from __future__ import annotations

from typing import TYPE_CHECKING

from installer.runtime.touch_canvas import AMBER, BG, INK, INK_2, LINE, SURFACE

from .. import box as qidi_box
from ..app import Context, Screen
from ..ui import LEFT, RIGHT, Painter
from . import common

if TYPE_CHECKING:
    from .print_setup import PrintSetup

ROW_HEIGHT = 58


class SlotChoice(Screen):
    nav = "files"
    temps = False

    def __init__(self, setup: "PrintSetup", tool: qidi_box.FileTool):
        self.setup, self.tool = setup, tool

    def title(self, ctx: Context) -> str:
        return f"Slot for filament {self.tool.tool + 1}"

    def draw(self, p: Painter, ctx: Context) -> None:
        tool = self.tool
        p.swatch(qidi_box.rgb(tool.color), 22, LEFT, 66, BG)
        p.line(LEFT + 32, 62, 30, f"{tool.type or 'Any filament'} in the file", "body", INK_2, BG)
        options = qidi_box.slots_for_tool(tool, ctx.box.slots)[:5]
        if not options:
            text = f"No {tool.type} filament is loaded in the Box." if tool.type else \
                "No matching filament is loaded in the Box."
            p.line(LEFT, 104, 30, text, "body", INK_2, BG)
            return
        chosen = (self.setup.mapping or {}).get(tool.tool)
        p.card(LEFT, 102, RIGHT - LEFT, ROW_HEIGHT * len(options) + 2)
        for index, slot in enumerate(options):
            y = 103 + index * ROW_HEIGHT
            if index:
                p.c.fill(LEFT + 14, y, RIGHT - LEFT - 28, 1, LINE)
            p.swatch(qidi_box.rgb(slot.color), 26, LEFT + 16, y + 16, SURFACE)
            p.line(LEFT + 56, y, ROW_HEIGHT, f"Slot {slot.label}", "body_bold", INK, SURFACE)
            p.line(LEFT + 150, y, ROW_HEIGHT, " · ".join(part for part in (common.slot_name(slot), slot.vendor or "")
                                                         if part), "body", INK_2, SURFACE, width=RIGHT - LEFT - 220)
            if slot.index == chosen:
                p.icon("check", 24, RIGHT - 44, y + 17, AMBER, SURFACE)
            p.tap(LEFT, y, RIGHT - LEFT, ROW_HEIGHT, self._pick(ctx, slot.index, slot.index == chosen))

    def _pick(self, ctx: Context, index: int, chosen: bool):
        def pick() -> None:
            mapping = dict(self.setup.mapping or {})
            mapping[self.tool.tool] = None if chosen else index
            self.setup.mapping = mapping
            ctx.app.back()
        return pick
