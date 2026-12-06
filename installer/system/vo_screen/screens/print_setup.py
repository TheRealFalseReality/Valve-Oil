"""Before a print (ui/src/components/PrintDialog.tsx): the file's print time and filaments, each filament matched to a
loaded Box slot of its type (nearest color first, then the operator's picks), Use QIDI Box, the bed mesh, and Start
print. Choosing the mesh for this print waits on the choose-mesh-and-polar-cooler-per-print change; until then the
saved choice is shown and nothing is written. Valve Oil UI's print dialog offers no timelapse or polar cooler choice,
so neither does this screen.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple

from installer.runtime.touch_canvas import AMBER, BG, GREEN, INK, INK_2, INK_3, LINE, SURFACE

from .. import box as qidi_box
from ..app import Context, Screen
from ..fmt import display_name, duration, grams
from ..hooks import CHOOSE_MESH_PER_PRINT
from ..ui import LEFT, RIGHT, Painter
from . import common
from .slot_choice import SlotChoice

INFO_X = LEFT + 166


class PrintSetup(Screen):
    nav = "files"
    temps = False

    def __init__(self, filename: str):
        self.filename = filename
        self.mapping: Optional[Dict[int, Optional[int]]] = None  # tool -> slot, once matched

    def title(self, ctx: Context) -> str:
        return display_name(self.filename)

    def meta(self, ctx: Context) -> Mapping:
        """The file's metadata; rescanned once when it doesn't name the tools it uses (PrintDialog's rescan)."""
        meta = common.file_meta(ctx, self.filename)
        if meta and ctx.box is not None and not qidi_box.file_tools(meta)[1]:
            rescanned = ctx.fetch(f"metascan:{self.filename}", "server.files.metascan", {"filename": self.filename})
            if isinstance(rescanned, Mapping):
                return rescanned
        return meta

    def tools(self, ctx: Context) -> Tuple[Tuple[qidi_box.FileTool, ...], bool]:
        return qidi_box.file_tools(self.meta(ctx))

    def draw(self, p: Painter, ctx: Context) -> None:
        meta = self.meta(ctx)
        colors = common.file_colors(meta)
        common.file_picture(p, LEFT, 62, 150, colors[0] if colors else None)
        info = [part for part in (duration(meta.get("estimated_time")) if meta.get("estimated_time") else "",
                                  grams(meta.get("filament_weight_total")),
                                  f"{meta['layer_height']} mm layers" if meta.get("layer_height") else "") if part]
        x = INFO_X
        if info:
            p.icon("clock", 18, x, 70, INK_2, BG)
            p.line(x + 26, 62, 34, "  ·  ".join(info), "chip", INK_2, BG)
        y = 104
        box = ctx.box
        uses_box = box is not None and box.box_count > 0 and box.enabled
        if box is not None and box.box_count > 0:
            p.chip(x, y, "Use QIDI Box", ctx.do(ctx.controls.use_box, not box.enabled), on=box.enabled,
                   icon="check" if box.enabled else None)
            y += 54
        if meta:
            self._match(ctx, uses_box)
            y = self._filaments(p, ctx, x, y, uses_box)
        _mesh(p, ctx, LEFT, max(y + 10, 222))
        problem = self._problem(ctx, uses_box)
        if problem:
            p.line(LEFT, common.BOTTOM_Y - 34, 30, problem, "chip", AMBER, BG, width=RIGHT - LEFT)
        tools, named = self.tools(ctx)
        start = None if problem or not meta else ctx.do(ctx.controls.start_print, self.filename, tools, named,
                                                        dict(self.mapping or {}), box)
        common.bottom_row(p, [("Delete", lambda: _ask_delete(ctx, self.filename), "small", None),
                              ("Start print", start, "primary", "play")])

    def _match(self, ctx: Context, uses_box: bool) -> None:
        """Match once per file, when the slots can be read; the operator's picks win after that."""
        if self.mapping is None and uses_box and (ctx.box.lists.legacy is not None or ctx.box.lists.database
                                                  or ctx.box.has_controller):
            self.mapping = qidi_box.match_slots(self.tools(ctx)[0], ctx.box.slots)

    def _filaments(self, p: Painter, ctx: Context, x: float, y: float, uses_box: bool) -> float:
        tools, _ = self.tools(ctx)
        shown = tools[:3]
        height = 46 * len(shown) + 4
        p.card(x, y, RIGHT - x, height)
        for index, tool in enumerate(shown):
            row = y + 2 + index * 46
            if index:
                p.c.fill(x + 14, row, RIGHT - x - 28, 1, LINE)
            p.line(x + 14, row, 46, f"Filament {tool.tool + 1}", "chip", INK_2, SURFACE)
            p.swatch(qidi_box.rgb(tool.color), 22, x + 112, row + 12, SURFACE)
            p.line(x + 144, row, 46, tool.type or "?", "body_semibold", INK, SURFACE, width=120)
            self._slot(p, ctx, tool, RIGHT - 14, row, uses_box)
        return y + height

    def _slot(self, p: Painter, ctx: Context, tool: qidi_box.FileTool, right: float, row: float,
              uses_box: bool) -> None:
        if not uses_box:
            p.line(right, row, 46, "External spool", "chip", INK_3, SURFACE, align="right")
            return
        slot = ctx.box.slot((self.mapping or {}).get(tool.tool))
        choose = None if ctx.box.mapping_locked else (lambda: ctx.app.push(SlotChoice(self, tool)))
        if slot is not None:
            p.icon("check", 18, right - 18, row + 14, GREEN, SURFACE)
            p.line(right - 26, row, 46, f"Slot {slot.label}", "chip", GREEN, SURFACE, align="right")
        else:
            options = qidi_box.slots_for_tool(tool, ctx.box.slots)
            text = "Choose a slot" if options else (f"No {tool.type} loaded" if tool.type else "No match loaded")
            p.line(right, row, 46, text, "chip", AMBER, SURFACE, align="right")
        p.tap(right - 220, row, 220, 46, choose)

    def _problem(self, ctx: Context, uses_box: bool) -> str:
        """Why Start print is off, as the print dialog says it."""
        if ctx.job.active:
            return "A print is running. Start this one after it finishes."
        box = ctx.box
        if uses_box:
            tools, named = self.tools(ctx)
            missing = [tool for tool in tools if (self.mapping or {}).get(tool.tool) is None]
            if missing and (named or len(missing) == len(tools)):
                return ("Choose a Box slot for every filament, or turn off the QIDI Box to print from the external "
                        "spool.")
        elif box is not None and box.toolhead_filament is False:
            return "No filament is detected at the toolhead. Load the external spool before printing."
        return ""


def _ask_delete(ctx: Context, filename: str) -> None:
    def delete() -> None:
        ctx.controls.delete_file(ctx.state, filename)
        ctx.app.back()

    ctx.app.confirm("Delete this file?", f"{display_name(filename)} is removed from the printer.", "Delete", delete)


def _mesh(p: Painter, ctx: Context, x: float, y: float) -> None:
    """The bed mesh this print uses: Valve Oil's print-start setting, shown; choosing for one print waits on its
    hook."""
    variables = ctx.state.status.get("save_variables", {}).get("variables") or {}
    saved = str(variables.get("vo_start_bed_mesh_profile") or "")
    profiles = sorted(name for name in (ctx.state.status.get("bed_mesh", {}).get("profiles") or {})
                      if name != "kamp")
    p.overline(x, y, "Bed mesh")
    items: List[Tuple[str, Optional[object], bool]] = [("Adaptive", None, not saved)]
    items += [(f"Saved: {name}", None, name == saved) for name in profiles]
    if saved and saved not in profiles:
        items.append((f"Saved: {saved}", None, True))
    p.chips(x, y + 24, items)
    if not CHOOSE_MESH_PER_PRINT.available:
        p.line(x, y + 70, 24, CHOOSE_MESH_PER_PRINT.note, "footer", INK_3, BG, width=RIGHT - x)
