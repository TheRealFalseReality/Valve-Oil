"""Drawing the VO screen's parts with touch_canvas: text that fits, icons, cards, buttons, chips, and steppers, in the
look of openspec/changes/add-valve-oil-touchscreen/screens.html and the USB installer's screens.

A Painter draws onto one frame's canvas and records each button's rectangle with the action a tap runs. A button
without an action is drawn disabled and records nothing.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from installer.runtime.touch_canvas import (AMBER, AMBER_2, BG, BUTTON_LINE, CRIMSON, INK, INK_3, LINE,
                                            PINK, PRIMARY_INK, SURFACE, SURFACE_2, Canvas, Font, mix)

WIDTH, HEIGHT = 800, 480
RAIL = 80  # the navigation rail's width
LEFT, RIGHT = RAIL + 20, WIDTH - 20  # the main area's edges
TOP = 62  # below the top bar
BOTTOM = HEIGHT - 16  # the bottom row's lower edge
ROW = 58  # a bottom row's height
AMBER_TINT = mix(AMBER, BG, 0.14)
INNER_DISC = {40: 36, 26: 22, 22: 18, 18: 16, 16: 12}  # a dark swatch's disc inside its lighter edge
BLUE = (0x6F, 0xB3, 0xF2)

Action = Callable[[], None]
Rect = Tuple[int, int, int, int]


@dataclass(frozen=True)
class Target:
    rect: Rect
    action: Action


def rect(x: float, y: float, w: float, h: float) -> Rect:
    left, top = round(x), round(y)
    return left, top, round(x + w) - left, round(y + h) - top


class Painter:
    def __init__(self, canvas: Canvas):
        self.c = canvas
        self.targets: List[Target] = []

    def tap(self, x: float, y: float, w: float, h: float, action: Optional[Action]) -> None:
        if action is not None:
            self.targets.append(Target(rect(x, y, w, h), action))

    def font(self, style: str) -> Font:
        return self.c.font(style)

    # ---- text ----

    def fit(self, text: str, style: str, width: float) -> str:
        """`text`, cut with an ellipsis to `width` px."""
        font = self.font(style)
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def text(self, x: float, baseline: float, text: str, style: str, color, bg, width: Optional[float] = None,
             spacing: float = 0.0) -> float:
        """Text with its pen at (x, baseline), cut to `width`; its advance."""
        if width is not None:
            text = self.fit(text, style, width)
        return self.c.text(x, baseline, text, style, color, bg, spacing)

    def line(self, x: float, top: float, height: float, text: str, style: str, color, bg, *,
             width: Optional[float] = None, align: str = "left", spacing: float = 0.0) -> float:
        """Text centered in a line box `height` tall at `top`, left-aligned at x, centered on x, or right-aligned
        to x; its width."""
        font = self.font(style)
        if width is not None:
            text = self.fit(text, style, width)
        advance = font.measure(text, spacing)
        left = x if align == "left" else x - advance / 2 if align == "center" else x - advance
        self.c.text(left, top + (height - font.line_height) / 2 + font.ascent, text, font, color, bg, spacing)
        return advance

    def overline(self, x: float, top: float, text: str, bg=BG) -> None:
        """A section's small capital heading."""
        self.line(x, top, 18, text.upper(), "vo_overline", INK_3, bg, spacing=13 * 0.04)

    # ---- shapes ----

    def icon(self, name: str, size: int, x: float, y: float, color, bg) -> None:
        self.c.mask(f"{name}_{size}", x, y, color, bg)

    def card(self, x: float, y: float, w: float, h: float, *, fill=SURFACE, border=LINE, radius: int = 14) -> None:
        self.c.round_rect(x, y, w, h, radius, fill, border)

    def swatch(self, color: Optional[Tuple[int, int, int]], size: int, x: float, y: float, bg) -> None:
        """A filament's color as a disc, with a lighter edge when it is too dark to see on the screen; a dashed
        ring when it has none."""
        if color is None:
            self.c.mask(f"ring_{size}" if f"ring_{size}" in self.c.assets.masks else f"disc_{size}", x, y,
                        BUTTON_LINE, bg)
            return
        inner = INNER_DISC.get(size)
        if inner is None or not _dark(color):
            self.c.mask(f"disc_{size}", x, y, color, bg)
            return
        edge = mix(INK, color, 0.25)
        self.c.mask(f"disc_{size}", x, y, edge, bg)
        self.c.mask(f"disc_{inner}", x + (size - inner) / 2, y + (size - inner) / 2, color, edge)

    def bar(self, x: float, y: float, w: float, h: int, fraction: float) -> None:
        self.c.round_rect(x, y, w, h, h // 2, SURFACE_2)
        filled = w * min(1.0, max(0.0, fraction))
        if filled >= h:
            self.c.round_rect(x, y, filled, h, h // 2, AMBER, gradient=(AMBER_2, AMBER))

    # ---- controls ----

    def button(self, x: float, y: float, w: float, h: float, label: str, action: Optional[Action], *,
               kind: str = "normal", icon: Optional[str] = None, note: str = "", bg=BG,
               style: str = "vo_button") -> None:
        """A button: "normal", "primary" (amber), or "danger" (crimson outline). Without an action it is drawn
        disabled."""
        enabled = action is not None
        if not enabled:
            fill, edge, ink = SURFACE, LINE, INK_3
        elif kind == "primary":
            fill, edge, ink = AMBER, AMBER, PRIMARY_INK
        elif kind == "danger":
            fill, edge, ink = bg, CRIMSON, PINK
        else:
            fill, edge, ink = SURFACE_2, BUTTON_LINE, INK
        self.c.round_rect(x, y, w, h, 13, fill, edge)
        font, note_font = self.font(style), self.font("button_note")
        label = self.fit(label, style, w - 16 - (33 if icon else 0))
        content = font.measure(label) + (24 + 9 if icon else 0)
        if note:
            content += 6 + note_font.measure(note)
        left = x + (w - content) / 2
        if icon:
            self.icon(icon, 24, left, y + (h - 24) / 2, ink, fill)
            left += 24 + 9
        left += self.line(left, y, h, label, style, ink, fill)
        if note:
            self.line(left + 6, y + 1, h, note, "button_note", mix(ink, fill, 0.8), fill)
        self.tap(x, y, w, h, action)

    def square(self, x: float, y: float, w: float, h: float, icon: str, size: int, action: Optional[Action], *,
               bg=SURFACE) -> None:
        """A square icon button, as screens.html's .pm."""
        enabled = action is not None
        fill = SURFACE_2 if enabled else bg
        self.c.round_rect(x, y, w, h, 13 if w > 46 else 11, fill, BUTTON_LINE if enabled else LINE)
        self.icon(icon, size, x + (w - size) / 2, y + (h - size) / 2, INK if enabled else INK_3, fill)
        self.tap(x, y, w, h, action)

    def chip(self, x: float, y: float, label: str, action: Optional[Action], *, on: bool = False,
             icon: Optional[str] = None, note: str = "", h: int = 42, bg=BG, width: Optional[float] = None) -> float:
        """A rounded chip; its width."""
        font = self.font("chip")
        w = width if width is not None else 32 + font.measure(label) + (26 if icon else 0) + (
            6 + font.measure(note) if note else 0)
        enabled = action is not None
        fill, edge = (AMBER_TINT, AMBER) if on else (SURFACE_2, BUTTON_LINE)
        ink = AMBER if on else INK if enabled else INK_3
        if not enabled and not on:
            fill, edge = bg, LINE
        self.c.round_rect(x, y, w, h, h // 2, fill, edge)
        left = x + 16 if width is None else x + (w - font.measure(label) - (26 if icon else 0)) / 2
        if icon:
            self.icon(icon, 18, left, y + (h - 18) / 2, ink, fill)
            left += 26
        left += self.line(left, y, h, label, "chip", ink, fill)
        if note:
            self.line(left + 6, y, h, note, "chip", INK_3 if not on else ink, fill)
        self.tap(x, y, w, h, action)
        return w

    def chips(self, x: float, y: float, items: Sequence[Tuple[str, Optional[Action], bool]], *, right: float = RIGHT,
              gap: int = 8, bg=BG) -> float:
        """Chips left to right while they fit; where the last one ends."""
        for label, action, on in items:
            width = 32 + self.font("chip").measure(label)
            if x + width > right:
                break
            x += self.chip(x, y, label, action, on=on, bg=bg) + gap
        return x - gap

    def stepper(self, x: float, y: float, w: float, h: int, value: str, unit: str, lower: Optional[Action],
                raise_: Optional[Action], *, style: str = "vo_value", color=INK, bg=SURFACE) -> None:
        """− value +, with the buttons square at each end."""
        self.square(x, y, h, h, "minus", 24, lower, bg=bg)
        self.square(x + w - h, y, h, h, "plus", 24, raise_, bg=bg)
        unit_font = self.font("chip")
        room = w - 2 * h - 12
        if self.font(style).measure(value) + (2 + unit_font.measure(unit) if unit else 0) > room:
            style = "body_bold"  # a long value, such as a Z offset, in a smaller size
        font = self.font(style)
        total = font.measure(value) + (2 + unit_font.measure(unit) if unit else 0)
        left = x + (w - total) / 2
        left += self.line(left, y, h, value, style, color, bg)
        if unit:
            self.line(left + 2, y + 3, h, unit, "chip", INK_3, bg)


def _dark(color: Tuple[int, int, int]) -> bool:
    """qidiColorNearBackground on the dark theme: a color too dark to see without an outline."""
    red, green, blue = color
    return (red * 299 + green * 587 + blue * 114) / 255000 < 0.25


def hot_border() -> tuple:
    """A card's border while its heater is on, as screens.html's .temp.hot."""
    return mix(AMBER, SURFACE, 0.55)

