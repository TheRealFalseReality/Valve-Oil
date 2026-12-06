"""Before a print (ui/src/components/PrintDialog.tsx): the file's print time and filaments, each filament matched to a
loaded Box slot of its type (nearest color first, then the operator's picks), Use QIDI Box, the bed mesh and, where a
polar cooler is known to be attached, the polar cooler for this print only (print_choice), and Start print.
"""
from __future__ import annotations

from typing import Dict, List, Mapping, Optional, Tuple, Union

from installer.runtime.touch_canvas import AMBER, BG, GREEN, INK, INK_2, INK_3, LINE, SURFACE

from .. import box as qidi_box
from .. import print_choice
from ..app import Context, Screen
from ..fmt import display_name, duration, grams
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
        # The operator's changes; anything not changed follows the printer's settings as they are at the start.
        self.changes: Dict[str, Union[str, bool]] = {}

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
        start_choice = self._defaults(ctx, meta)
        chosen = self._chosen(start_choice)
        toggles = x
        if box is not None and box.box_count > 0:
            toggles += p.chip(x, y, "Use QIDI Box", ctx.do(ctx.controls.use_box, not box.enabled), on=box.enabled,
                              icon="check" if box.enabled else None) + 8
        if chosen.polar_cooler is not None:
            toggles += p.chip(toggles, y, "Polar cooler", lambda: self._choose("polar_cooler", not chosen.polar_cooler),
                              on=chosen.polar_cooler, icon="check" if chosen.polar_cooler else None) + 8
        if toggles > x:
            y += 54
        if meta:
            self._match(ctx, uses_box)
            y = self._filaments(p, ctx, x, y, uses_box)
        self._mesh(p, ctx, LEFT, max(y + 10, 222), chosen)
        problem = self._problem(ctx, uses_box)
        if problem:
            p.line(LEFT, common.BOTTOM_Y - 34, 30, problem, "chip", AMBER, BG, width=RIGHT - LEFT)
        tools, named = self.tools(ctx)
        choice = print_choice.command(self.filename, chosen, start_choice)
        start = None if problem or not meta else ctx.do(ctx.controls.start_print, self.filename, tools, named,
                                                        dict(self.mapping or {}), box, choice)
        common.bottom_row(p, [("Delete", lambda: _ask_delete(ctx, self.filename), "small", None),
                              ("Start print", start, "primary", "play")])

    def _defaults(self, ctx: Context, meta: Mapping) -> print_choice.PrintChoice:
        variables = ctx.state.status.get("save_variables", {}).get("variables") or {}
        offered = print_choice.polar_cooler_offered(ctx.state.model.objects, variables)
        return print_choice.defaults(variables, offered, meta.get("slicer") if meta else None)

    def _chosen(self, start: print_choice.PrintChoice) -> print_choice.PrintChoice:
        mesh = self.changes.get("mesh", start.mesh)
        cooler = self.changes.get("polar_cooler", start.polar_cooler) if start.polar_cooler is not None else None
        return print_choice.PrintChoice(str(mesh), None if cooler is None else bool(cooler))

    def _choose(self, key: str, value: Union[str, bool]) -> None:
        self.changes[key] = value  # a tap redraws the screen

    def _mesh(self, p: Painter, ctx: Context, x: float, y: float, chosen: print_choice.PrintChoice) -> None:
        """The bed mesh for this print: a fresh mesh of the print's area, or a saved mesh loaded."""
        profiles = sorted(name for name in (ctx.state.status.get("bed_mesh", {}).get("profiles") or {})
                          if name != "kamp")
        p.overline(x, y, "Bed mesh")
        items: List[Tuple[str, Optional[object], bool]] = [
            ("Measure the print's area", lambda: self._choose("mesh", ""), not chosen.mesh)]
        items += [(f"Load {name}", (lambda name=name: self._choose("mesh", name)), name == chosen.mesh)
                  for name in profiles]
        if chosen.mesh and chosen.mesh not in profiles:
            items.append((f"Load {chosen.mesh} (not saved)", None, True))
        p.chips(x, y + 24, items)
        p.line(x, y + 70, 24, "For this print only. Later prints, and prints started from a slicer, use the "
               "printer's settings.", "footer", INK_3, BG, width=RIGHT - x)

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
