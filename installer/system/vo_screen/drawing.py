"""Frames as lists of drawing steps, drawn only where they changed.

Drawing a whole 800x480 frame in Python takes about 150 ms on the printers' Cortex-A35 cores, while recording what a
frame draws takes a few. So a frame is first recorded as steps (Recorder, which stands in for touch_canvas.Canvas while
the screens draw), and then drawn by redraw() only where its steps differ from the frame on the panel. A frame whose
steps are all the same draws nothing.

Where steps differ, the area to draw again grows until it holds every step that touches it in full, so each step is
drawn whole and in order over everything under it, as in a full drawing: a rounded box blends its corners with the
pixel under its corner, which a step outside the area may have drawn. The area is drawn into a scratch canvas and copied
over, so the result is the same, byte for byte, as drawing the whole frame.
"""
from __future__ import annotations

from collections import Counter
from typing import Iterable, List, NamedTuple, Optional, Tuple

from installer.runtime.touch_canvas import BG, Assets, Canvas, Font

Box = Tuple[int, int, int, int]  # left, top, right, bottom; right and bottom exclusive
# Above this share of the screen, the whole frame is drawn instead.
FULL_SHARE = 0.6


class Step(NamedTuple):
    method: str  # the touch_canvas.Canvas method
    args: tuple
    box: Optional[Box]  # what it can touch, or None for nothing


class Recorder:
    """What the screens draw on: the parts of touch_canvas.Canvas they use, recording each call as a Step."""

    def __init__(self, assets: Assets, width: int, height: int):
        self.assets, self.width, self.height = assets, width, height
        self.steps: List[Step] = []

    def font(self, name: str) -> Font:
        return self.assets.fonts[name]

    def fill(self, x: float, y: float, w: float, h: float, color) -> None:
        self._add("fill", (x, y, w, h, tuple(color)), _rounded_box(x, y, w, h))

    def round_rect(self, x: float, y: float, w: float, h: float, radius: int, fill, border=None,
                   gradient: Optional[tuple] = None) -> None:
        self._add("round_rect", (x, y, w, h, radius, tuple(fill), _color(border), _gradient(gradient)),
                  _rounded_box(x, y, w, h))

    def sprite(self, name: str, x: float, y: float) -> None:
        sprite = self.assets.sprites[name]
        left, top = round(x), round(y)
        self._add("sprite", (name, x, y), (left, top, left + sprite.width, top + sprite.height))

    def mask(self, name: str, x: float, y: float, color, bg) -> None:
        mask = self.assets.masks[name]
        left, top = round(x), round(y)
        self._add("mask", (name, x, y, tuple(color), tuple(bg)), (left, top, left + mask.width, top + mask.height))

    def text(self, x: float, baseline: float, text: str, font, color, bg, spacing: float = 0.0) -> float:
        if isinstance(font, str):
            font = self.font(font)
        advance, box = text_box(x, baseline, text, font, spacing)
        self._add("text", (x, baseline, text, font, tuple(color), tuple(bg), spacing), box)
        return advance

    def _add(self, method: str, args: tuple, box: Optional[Box]) -> None:
        if box is not None and (box[2] <= box[0] or box[3] <= box[1]):
            box = None
        self.steps.append(Step(method, args, box))


def _color(color) -> Optional[tuple]:
    return None if color is None else tuple(color)


def _gradient(gradient) -> Optional[tuple]:
    return None if gradient is None else (tuple(gradient[0]), tuple(gradient[1]))


def _rounded_box(x: float, y: float, w: float, h: float) -> Box:
    """The pixels fill and round_rect cover, rounded as they round them."""
    return round(x), round(y), round(x + w), round(y + h)


def text_box(x: float, baseline: float, text: str, font: Font, spacing: float = 0.0) -> Tuple[float, Optional[Box]]:
    """Canvas.text's advance, and the box of the glyphs it places, found as it places them."""
    pen, previous = x, None
    left = top = right = bottom = None
    base = round(baseline)
    for char in text:
        if previous is not None:
            pen += font.kerning.get(previous + char, 0.0)
        glyph = font.glyph(char)
        if glyph.width and glyph.height:
            gx = round(pen) + glyph.left
            gy = base + glyph.top
            left = gx if left is None else min(left, gx)
            right = gx + glyph.width if right is None else max(right, gx + glyph.width)
            top = gy if top is None else min(top, gy)
            bottom = gy + glyph.height if bottom is None else max(bottom, gy + glyph.height)
        pen += glyph.advance + spacing
        previous = char
    return pen - x, None if left is None else (left, top, right, bottom)


def draw(steps: Iterable[Step], canvas: Canvas) -> None:
    for step in steps:
        getattr(canvas, step.method)(*step.args)


def full_frame(steps: List[Step], assets: Assets, width: int, height: int) -> Canvas:
    canvas = Canvas(width, height, BG, assets)
    draw(steps, canvas)
    return canvas


def redraw(canvas: Canvas, before: List[Step], after: List[Step]) -> List[Box]:
    """Bring `canvas`, which shows `before`, to `after`; the boxes drawn again, none when nothing changed."""
    if before == after:
        return []
    if Counter(before) == Counter(after):  # the same steps in another order
        return _draw_all(canvas, after)
    removed, added = Counter(before) - Counter(after), Counter(after) - Counter(before)
    changed = [step.box for step in (*removed.elements(), *added.elements()) if step.box is not None]
    if not changed:
        return []
    areas = _grow(changed, after)
    screen = (0, 0, canvas.width, canvas.height)
    areas = [_intersection(area, screen) for area in areas]
    areas = [area for area in areas if area is not None]
    if sum((r - l) * (b - t) for l, t, r, b in areas) > FULL_SHARE * canvas.width * canvas.height:
        return _draw_all(canvas, after)
    scratch = Canvas(canvas.width, canvas.height, BG, canvas.assets)
    draw((step for step in after if step.box is not None and any(_touches(step.box, area) for area in areas)),
         scratch)
    stride = canvas.width * 3
    for left, top, right, bottom in areas:
        for row in range(top, bottom):
            start, end = row * stride + left * 3, row * stride + right * 3
            canvas.pixels[start:end] = scratch.pixels[start:end]
    return areas


def _draw_all(canvas: Canvas, steps: List[Step]) -> List[Box]:
    canvas.pixels[:] = full_frame(steps, canvas.assets, canvas.width, canvas.height).pixels
    return [(0, 0, canvas.width, canvas.height)]


def _grow(areas: List[Box], steps: List[Step]) -> List[Box]:
    """The areas, merged where they meet, each grown until every step touching it lies inside it."""
    areas = _merged(areas)
    while True:
        grown = []
        for area in areas:
            for step in steps:
                if step.box is not None and _touches(step.box, area):
                    area = _union(area, step.box)
            grown.append(area)
        grown = _merged(grown)
        if grown == areas:
            return areas
        areas = grown


def _merged(areas: List[Box]) -> List[Box]:
    merged: List[Box] = []
    for area in sorted(areas):
        for index, other in enumerate(merged):
            if _touches(area, other):
                merged[index] = _union(area, other)
                break
        else:
            merged.append(area)
    if len(merged) < len(areas):
        return _merged(merged)
    return merged


def _touches(a: Box, b: Box) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _union(a: Box, b: Box) -> Box:
    return min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])


def _intersection(a: Box, b: Box) -> Optional[Box]:
    box = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return box if box[2] > box[0] and box[3] > box[1] else None
