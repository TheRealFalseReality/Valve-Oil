"""Set a slot: material, brand, and filament from QIDI's filament list, and a color, or read the spool's tag
(ui/src/components/box/FilamentDialog.tsx and FilamentPicker.tsx). The lists are the ones Valve Oil UI edits; the
save is the one Valve Oil UI sends, so VO UI shows the same filament for the slot."""
from __future__ import annotations

from collections import Counter
from typing import Callable, List, Optional, Sequence, Tuple

from installer.runtime.touch_canvas import AMBER, BG, INK_2, INK_3

from .. import box as qidi_box
from ..app import Context, Screen
from ..ui import LEFT, RIGHT, Painter
from . import common

# FilamentPicker.tsx FILAMENT_PALETTE.
PALETTE = (
    "#8B1E2B", "#E5484D", "#FF6F61", "#FF7A1A", "#B87333", "#8B5A3C", "#D4A82A", "#F5C542", "#C7D93A", "#556B2F",
    "#39FF14", "#30A46C", "#1E7F5C", "#2EC4B6", "#0E4D64", "#4CC9F0", "#2F6BFF", "#2E3A8C", "#7B5CE5", "#B24BD6",
    "#E5007E", "#E46FA8", "#F2A1A1", "#FFD6A5", "#FFF3B0", "#CDEAC0", "#A0E7D0", "#BDE0FE", "#A2B9FF", "#C9B6FF",
    "#E7C6FF", "#FFC8DD", "#F4E9D0", "#E8D9B5", "#C9A27A", "#4A2F1F", "#FFFFFF", "#F2EFE8", "#C8CCD2", "#8A8F98",
    "#5A6068", "#33373D", "#000000",
)
SWATCH, SWATCH_GAP, PER_ROW = 36, 8, 15
CHIP_HEIGHT = 38


def by_count(values: Sequence[str]) -> List[str]:
    """FilamentPicker's byCount: the most common first, then the rest alphabetically."""
    counts = Counter(value for value in values if value)
    return sorted(counts, key=lambda value: (-counts[value], value))


class SlotSetup(Screen):
    nav = "box"
    temps = False

    def __init__(self, index: int):
        self.index = index
        self.filament: Optional[str] = None
        self.vendor: Optional[str] = None  # earlier firmware's vendor ID
        self.color: Optional[str] = None
        self.started = False
        self.pages = {"material": 0, "brand": 0, "filament": 0, "color": 0}

    def title(self, ctx: Context) -> str:
        if self.index == qidi_box.EXTERNAL_SLOT:
            return "External spool"
        return f"Box {self.index // 4 + 1} · Slot {qidi_box.slot_label(self.index)}"

    def draw(self, p: Painter, ctx: Context) -> None:
        box = ctx.box
        slot = box.slot(self.index) if box is not None else None
        if slot is None:
            return
        database = box.lists.database if box.has_controller else None
        if not self.started:
            self.started = True
            self.filament = slot.filament_id
            self.color = slot.color
            saved = (ctx.state.status.get("save_variables", {}).get("variables") or {}).get(
                f"vendor_slot{self.index}")
            self.vendor = str(saved) if saved is not None else None
        if database:
            y = self._database(p, database)
            palette = PALETTE
        elif box.lists.legacy is not None:
            y = self._legacy(p, box.lists.legacy)
            palette = tuple(dict.fromkeys(color for color in (qidi_box.normalize_color(value) for value in
                                                              box.lists.legacy.get("colordict", {}).values()) if color))
        else:
            p.line(LEFT, 70, 30, "The filament list couldn't be read yet.", "body", INK_2, BG)
            return
        self._colors(p, y, palette)
        actions = qidi_box.slot_actions(box, slot)
        buttons = []
        if self.index != qidi_box.EXTERNAL_SLOT:
            buttons.append(("Read the spool’s tag", self._read_tag(ctx, slot) if actions.rfid else None, "normal",
                            "tag"))
        save = None if box.busy or self.filament is None else self._save(ctx, slot)
        buttons.append(("Save", save, "primary", None))
        common.bottom_row(p, buttons)

    # ---- 01.01.07.01's filament database: material, then brand, then the filament ----

    def _database(self, p: Painter, database: Sequence[qidi_box.Filament]) -> float:
        current = next((entry for entry in database if entry.id == self.filament), None)
        types = by_count([entry.type for entry in database])
        kind = current.type if current else (types[0] if types else "")
        vendors = by_count([entry.vendor for entry in database if entry.type == kind])
        if "QIDI" in vendors:  # QIDI's own filaments first, as the touchscreen lists them
            vendors = ["QIDI"] + [vendor for vendor in vendors if vendor != "QIDI"]
        vendor = current.vendor if current else None
        y = self._row(p, 62, "Material", "material", types, kind, lambda chosen: self._pick_type(database, chosen))
        y = self._row(p, y, "Brand", "brand", vendors, vendor, lambda chosen: self._pick_vendor(database, kind, chosen))
        same = [entry for entry in database if entry.type == kind and entry.vendor == vendor]
        if len(same) > 1:
            names = {entry.id: _short(entry) for entry in same}
            y = self._row(p, y, "Filament", "filament", [entry.id for entry in same], self.filament,
                          lambda chosen: setattr(self, "filament", chosen), names.get)
        return y

    def _pick_type(self, database: Sequence[qidi_box.Filament], kind: str) -> None:
        """Changing the material keeps the brand when it makes that material, else QIDI's, Generic, or the first."""
        current = next((entry for entry in database if entry.id == self.filament), None)
        same = [entry for entry in database if entry.type == kind]
        for wanted in (current.vendor if current else None, "QIDI", "Generic"):
            match = next((entry for entry in same if entry.vendor == wanted), None)
            if match:
                self.filament = match.id
                return
        if same:
            self.filament = same[0].id

    def _pick_vendor(self, database: Sequence[qidi_box.Filament], kind: str, vendor: str) -> None:
        match = next((entry for entry in database if entry.type == kind and entry.vendor == vendor), None)
        if match:
            self.filament = match.id

    # ---- earlier firmware's numbered filaments and vendors ----

    def _legacy(self, p: Painter, legacy) -> float:
        filaments = [(key[4:], entry["filament"]) for key, entry in legacy.items()
                     if key.startswith("fila") and key[4:].isdigit() and entry.get("filament")]
        names = dict(filaments)
        vendors = legacy.get("vendor_list", {})
        y = self._row(p, 62, "Filament", "filament", [key for key, _ in filaments], self.filament,
                      lambda chosen: setattr(self, "filament", chosen), names.get)
        return self._row(p, y, "Brand", "brand", [key for key in vendors if key.isdigit()], self.vendor,
                         lambda chosen: setattr(self, "vendor", chosen), vendors.get)

    # ---- rows ----

    def _row(self, p: Painter, y: float, label: str, page_key: str, options: List[str], value: Optional[str],
             pick: Callable[[str], None], name: Callable[[str], Optional[str]] = lambda option: option) -> float:
        """A row of chips that fit, the chosen one on, with More for the next ones."""
        p.overline(LEFT, y, label)
        font = p.font("chip")
        more = 32 + font.measure("More")
        pages = _pages([name(option) or option for option in options], font, RIGHT - LEFT - more - 8)
        page = self.pages[page_key] % max(1, len(pages))
        x = LEFT
        for index in pages[page] if pages else ():
            option = options[index]
            x += p.chip(x, y + 20, name(option) or option, (lambda chosen: lambda: pick(chosen))(option),
                        on=option == value, h=CHIP_HEIGHT) + 8
        if len(pages) > 1:
            p.chip(x, y + 20, "More", lambda: self.pages.__setitem__(page_key, page + 1), h=CHIP_HEIGHT)
        return y + 20 + CHIP_HEIGHT + 10

    def _colors(self, p: Painter, y: float, palette: Sequence[str]) -> None:
        p.overline(LEFT, y, "Color")
        per_page = PER_ROW * 2 - 1
        page = self.pages["color"] % max(1, (len(palette) + per_page - 1) // per_page)
        shown = palette[page * per_page:(page + 1) * per_page]
        for position, color in enumerate(shown):
            row, column = divmod(position, PER_ROW)
            x, top = LEFT + column * (SWATCH + SWATCH_GAP), y + 22 + row * (SWATCH + SWATCH_GAP)
            if color.upper() == (self.color or "").upper():
                p.c.mask("disc_40", x - 2, top - 2, AMBER, BG)
                p.c.mask("disc_36", x, top, BG, AMBER)
                p.swatch(qidi_box.rgb(color), 26, x + 5, top + 5, BG)
            else:
                p.swatch(qidi_box.rgb(color), SWATCH, x, top, BG)
            p.tap(x - 3, top - 3, SWATCH + 6, SWATCH + 6, (lambda chosen: lambda: setattr(self, "color", chosen))(
                color))
        if len(palette) > per_page:
            x, top = LEFT + (PER_ROW - 1) * (SWATCH + SWATCH_GAP), y + 22 + SWATCH + SWATCH_GAP
            p.c.mask("ring_40", x - 2, top - 2, INK_3, BG)
            p.icon("chev", 24, x + 6, top + 6, INK_2, BG)
            p.tap(x - 3, top - 3, SWATCH + 6, SWATCH + 6, lambda: self.pages.__setitem__("color", page + 1))

    # ---- actions ----

    def _save(self, ctx: Context, slot: qidi_box.Slot):
        def save() -> None:
            ctx.controls.set_filament(ctx.state, ctx.box, slot, self.filament, self.color, self.vendor)
            ctx.app.back()
        return lambda: ctx.app.act(save)

    def _read_tag(self, ctx: Context, slot: qidi_box.Slot):
        def read() -> None:
            ctx.controls.read_tag(ctx.state, ctx.box, slot)
            ctx.app.back()
        return lambda: ctx.app.act(read)


def _short(entry: qidi_box.Filament) -> str:
    """FilamentPicker's shortName: the filament's name without its brand."""
    prefix = f"{entry.vendor} "
    return entry.name[len(prefix):] if entry.vendor and entry.name.startswith(prefix) else entry.name


def _pages(labels: Sequence[str], font, width: float) -> List[Tuple[int, ...]]:
    """The chips' indexes, split into rows that fit `width`."""
    pages: List[Tuple[int, ...]] = []
    row: List[int] = []
    used = 0.0
    for index, label in enumerate(labels):
        chip = 32 + font.measure(label) + 8
        if row and used + chip > width:
            pages.append(tuple(row))
            row, used = [], 0.0
        row.append(index)
        used += chip
    if row:
        pages.append(tuple(row))
    return pages
