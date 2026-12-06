"""Parts several screens draw: the bottom row, heater cards, filament labels, the segmented switch, and a file's
picture."""
from __future__ import annotations

from typing import Any, List, Mapping, Optional, Sequence, Tuple

from installer.runtime.touch_canvas import AMBER, BG, BUTTON_LINE, INK, INK_2, INK_3, LINE, SURFACE, SURFACE_2, wrap

from .. import box as qidi_box
from ..app import Context
from ..printer import Heater
from ..ui import HEIGHT, LEFT, RIGHT, Action, Painter, hot_border

BOTTOM_Y = HEIGHT - 16 - 58  # the bottom row's top
GAP = 12


def bottom_row(p: Painter, buttons: Sequence[Tuple[str, Optional[Action], str, Optional[str]]], *,
               left: float = LEFT, right: float = RIGHT, note: str = "") -> None:
    """Buttons (label, action, kind, icon) sharing the bottom row; a kind with "small" keeps to 150 px."""
    small = [button for button in buttons if "small" in button[2]]
    free = right - left - GAP * (len(buttons) - 1) - 150 * len(small)
    grow = max(1, len(buttons) - len(small))
    x = left
    for label, action, kind, icon in buttons:
        width = 150 if "small" in kind else free / grow
        p.button(x, BOTTOM_Y, width, 58, label, action, kind=kind.replace("small", "").strip() or "normal",
                 icon=icon, note=note if kind == "danger" else "")
        x += width + GAP


def heater_card(p: Painter, ctx: Context, heater: Heater, x: float, y: float, w: float, h: float,
                action: Optional[Action]) -> None:
    """A heater's temperature, large, with its target under it, as screens.html's temperature cards."""
    status = ctx.state.status.get(heater.obj, {})
    target = float(status.get("target") or 0)
    temperature = status.get("temperature")
    border = hot_border() if target > 0 else LINE
    p.card(x, y, w, h, border=border)
    p.icon(heater.icon, 18, x + 14, y + 13, INK_2, SURFACE)
    p.line(x + 40, y + 10, 24, heater.label, "chip", INK_2, SURFACE)
    value = f"{round(temperature)}" if isinstance(temperature, (int, float)) else "—"
    advance = p.line(x + 14, y + 34, 46, value, "vo_temp", INK, SURFACE)
    p.line(x + 16 + advance, y + 42, 36, "°C", "body_semibold", INK_3, SURFACE)
    p.line(x + 14, y + h - 32, 22, f"Target {round(target)} °C" if target > 0 else "Off", "chip",
           AMBER if target > 0 else INK_3, SURFACE)
    p.tap(x, y, w, h, action)


def slot_name(slot: Optional[qidi_box.Slot]) -> str:
    """What a slot holds, as its card names it: the filament's name, else its type."""
    if slot is None:
        return "Nothing loaded"
    return slot.name or slot.type or "Not set"


def where(slot: qidi_box.Slot) -> str:
    """Box 1 · Slot 1A, or External spool."""
    if slot.index == qidi_box.EXTERNAL_SLOT:
        return "External spool"
    return f"Box {slot.index // 4 + 1} · Slot {slot.label}"


def segmented(p: Painter, right: float, items: Sequence[Tuple[str, Action, bool]]) -> float:
    """A segmented switch in the top bar, ending at `right`; where it starts."""
    font = p.font("chip")
    widths = [32 + font.measure(label) for label, _, _ in items]
    width = sum(widths) + 3 * (len(items) + 1)
    x = right - width
    p.c.round_rect(x, 12, width, 42, 12, SURFACE, LINE)
    left = x + 3
    for (label, action, on), item_width in zip(items, widths):
        fill = SURFACE_2 if on else SURFACE
        if on:
            p.c.round_rect(left, 15, item_width, 36, 9, SURFACE_2, BUTTON_LINE)
        p.line(left + item_width / 2, 15, 36, label, "chip", INK if on else INK_2, fill, align="center")
        p.tap(left, 12, item_width, 42, action)
        left += item_width + 3
    return x - 12


def file_picture(p: Painter, x: float, y: float, size: float, color: Optional[str]) -> None:
    """Where a file's preview goes: the file icon over its first filament's color. Slicer previews aren't decoded on
    the printer."""
    p.card(x, y, size, size, fill=SURFACE_2, radius=12)
    icon = 24 if size < 120 else 26
    p.icon("files", icon, x + (size - icon) / 2, y + (size - icon) / 2 - (8 if color else 0), INK_3, SURFACE_2)
    if color:
        p.swatch(qidi_box.rgb(color), 16, x + (size - 16) / 2, y + size / 2 + 10, SURFACE_2)


def paragraph(p: Painter, x: float, top: float, width: float, text: str, style: str = "body", color=INK_2,
              bg=BG, line_height: float = 25.0, lines: int = 4) -> float:
    """Wrapped text from `top`; where it ends."""
    laid = wrap([(text, p.font(style), color, 0.0)], width)[:lines]
    for index, line in enumerate(laid):
        for offset, piece, font, piece_color, spacing in line:
            p.c.text(x + offset, top + index * line_height + line_height * 0.72, piece, font, piece_color, bg,
                     spacing)
    return top + len(laid) * line_height


def file_meta(ctx: Context, path: str) -> Mapping[str, Any]:
    """A file's metadata from Moonraker; empty until it arrives."""
    meta = ctx.fetch(f"meta:{path}", "server.files.metadata", {"filename": path})
    return meta if isinstance(meta, Mapping) else {}


def file_colors(meta: Mapping[str, Any]) -> List[str]:
    """The file's filament colors, from QIDI's Moonraker (preset_colours) or upstream's (filament_colors)."""
    for key in ("preset_colours", "filament_colors", "extruder_colors"):
        value = meta.get(key)
        items = value.split(";") if isinstance(value, str) else value if isinstance(value, list) else None
        if items is not None:
            return [color for color in (qidi_box.normalize_color(item) for item in items) if color]
    return []
