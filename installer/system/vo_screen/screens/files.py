"""Files: the printer's G-code files, newest first, with their print time, weight, and filaments. A file opens its
pre-print screen.

The list is read once with server.files.list when the screen opens, and again when Moonraker reports a change, at
most once a second (issue #489). Metadata is read only for the rows shown.
"""
from __future__ import annotations

import re
from typing import Any, List, Mapping

from installer.runtime.touch_canvas import BG, INK, INK_2, INK_3, LINE, SURFACE

from .. import box as qidi_box
from ..app import Context, Screen
from ..fmt import day, display_name, duration, grams
from ..session import Failed
from ..ui import LEFT, RIGHT, Painter
from . import common
from .print_setup import PrintSetup

PRINTABLE = re.compile(r"\.(gcode|g|gco|gcode\.3mf)$", re.IGNORECASE)  # files.ts useFiles
ROWS, ROW_HEIGHT = 4, 80


def printable(listing: Any) -> List[Mapping[str, Any]]:
    """The files a print can start from, newest first."""
    files = [entry for entry in listing if isinstance(entry, Mapping) and isinstance(entry.get("path"), str)
             and PRINTABLE.search(entry["path"]) and not entry["path"].startswith(".")] \
        if isinstance(listing, list) else []
    return sorted(files, key=lambda entry: -float(entry.get("modified") or 0))


class Files(Screen):
    nav = "files"
    temps = False

    def __init__(self):
        self.page = 0

    def title(self, ctx: Context) -> str:
        return "Files"

    def draw(self, p: Painter, ctx: Context) -> None:
        listing = ctx.fetch("files", "server.files.list", {"root": "gcodes"})
        files = printable(listing)
        if listing is None or isinstance(listing, Failed) or not files:
            text = ("Loading…" if listing is None else "The file list couldn't be read." if isinstance(listing, Failed)
                    else "No files yet. Send a file from your slicer.")
            p.line(LEFT, 70, 30, text, "body", INK_2, BG)
            return
        pages = (len(files) + ROWS - 1) // ROWS
        self.page = min(self.page, pages - 1)
        shown = files[self.page * ROWS:(self.page + 1) * ROWS]
        p.card(LEFT, 62, RIGHT - LEFT, ROW_HEIGHT * len(shown) + 2)
        for index, entry in enumerate(shown):
            y = 63 + index * ROW_HEIGHT
            if index:
                p.c.fill(LEFT + 12, y, RIGHT - LEFT - 24, 1, LINE)
            _row(p, ctx, entry, y)
        first = self.page * ROWS + 1
        common.bottom_row(p, [("Newer", self._turn(-1) if self.page > 0 else None, "small", "up"),
                              ("Older", self._turn(1) if self.page < pages - 1 else None, "small", "down")],
                          right=LEFT + 312)
        p.line(RIGHT, common.BOTTOM_Y, 58, f"{first}–{first + len(shown) - 1} of {len(files)}", "chip", INK_2, BG,
               align="right")

    def _turn(self, step: int):
        def turn() -> None:
            self.page += step
        return turn


def _row(p: Painter, ctx: Context, entry: Mapping[str, Any], y: float) -> None:
    path = entry["path"]
    meta = common.file_meta(ctx, path)
    colors = common.file_colors(meta)
    common.file_picture(p, LEFT + 12, y + 9, 60, colors[0] if colors else None)
    x = LEFT + 86
    p.line(x, y + 12, 26, display_name(path), "detail_now", INK, SURFACE, width=RIGHT - x - 150)
    details = [part for part in (duration(meta.get("estimated_time")) if meta.get("estimated_time") else "",
                                 grams(meta.get("filament_weight_total"))) if part]
    left = x + p.line(x, y + 42, 24, " · ".join(details), "chip", INK_2, SURFACE) + (10 if details else 0)
    for color in colors[:6]:
        p.swatch(qidi_box.rgb(color), 16, left, y + 46, SURFACE)
        left += 20
    p.line(RIGHT - 40, y, ROW_HEIGHT, day(float(entry.get("modified") or 0), ctx.now), "chip", INK_3, SURFACE,
           align="right")
    p.icon("chev", 24, RIGHT - 34, y + (ROW_HEIGHT - 24) / 2, INK_3, SURFACE)
    p.tap(LEFT, y, RIGHT - LEFT, ROW_HEIGHT, lambda: ctx.app.push(PrintSetup(path)))

