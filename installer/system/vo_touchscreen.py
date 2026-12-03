#!/usr/bin/env python3
"""Valve Oil touchscreen prototype built on touch_canvas.py and touch_ui.py.

Matches openspec/changes/add-valve-oil-touchscreen/screens.html (800x480, 80 px left rail,
Montserrat glyphs from touch-ui.bin) with zero third-party dependencies so the exact same
code runs locally in a browser simulator (--web) and directly on the printer's framebuffer.

Examples:
    # Local browser simulator with built-in demo states:
    python3 -m installer.system.vo_touchscreen --web 8766 --demo

    # Local browser simulator connected to ui/dev/fake-moonraker.mjs:
    python3 -m installer.system.vo_touchscreen --web 8766 --moonraker http://127.0.0.1:7125

    # Live printer framebuffer + Goodix touch (on the Max 4 / Plus 5 / Smart 5):
    python3 -m installer.system.vo_touchscreen --moonraker http://127.0.0.1:7125
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import math
import os
import select
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from installer.runtime import touch_ui, update_screen  # noqa: E402
from installer.runtime.touch_canvas import (  # noqa: E402
    AMBER,
    AMBER_2,
    BG,
    BUTTON_LINE,
    CRIMSON,
    GREEN,
    HEIGHT,
    INK,
    INK_2,
    INK_3,
    LINE,
    PINK,
    PRIMARY_INK,
    SURFACE,
    SURFACE_2,
    WIDTH,
    Canvas,
    encode_png,
    load_assets,
    mix,
    wrap,
)

# Extra colors from screens.html
RAIL = (0x09, 0x0C, 0x11)
AMBER_TINT = mix(AMBER, BG, 0.14)
AMBER_TINT_RAIL = mix(AMBER, RAIL, 0.14)
AMBER_BORDER = mix(AMBER, SURFACE, 0.55)
CRIMSON_TINT = mix(CRIMSON, BG, 0.30)
BLUE = (0x6F, 0xB3, 0xF2)
THUMB_BG = (0x1B, 0x22, 0x2D)

RAIL_W = 80
MAIN_X = RAIL_W + 20
MAIN_W = WIDTH - RAIL_W - 40
MAIN_R = WIDTH - 20
TOP_Y = 12
TOP_H = 40
BODY_Y = 62
BOTTOM_Y = 406
BOTTOM_H = 58
CANCEL_HOLD_SECONDS = 1.5

COVERAGE_GAMMA = 0.6


# ---- Drawing primitives (pure Python, cached) ------------------------------------------------------------------------

@lru_cache(maxsize=256)
def _color_tables(color: tuple, bg: tuple) -> tuple[bytes, bytes, bytes]:
    alphas = [(a / 255.0) ** COVERAGE_GAMMA for a in range(256)]
    return tuple(bytes(round(b + (c - b) * alpha) for alpha in alphas) for c, b in zip(color, bg))


def _blend_px(canvas: Canvas, x: int, y: int, color: tuple, alpha: float) -> None:
    if alpha <= 0.0 or not (0 <= x < canvas.width and 0 <= y < canvas.height):
        return
    at = (y * canvas.width + x) * 3
    if alpha >= 1.0:
        canvas.pixels[at:at + 3] = bytes(color)
        return
    u0, u1, u2 = canvas.pixels[at], canvas.pixels[at + 1], canvas.pixels[at + 2]
    inv = 1.0 - alpha
    canvas.pixels[at] = round(color[0] * alpha + u0 * inv)
    canvas.pixels[at + 1] = round(color[1] * alpha + u1 * inv)
    canvas.pixels[at + 2] = round(color[2] * alpha + u2 * inv)


def _baseline(top: float, line_height: float, font) -> float:
    return top + (line_height - font.line_height) / 2.0 + font.ascent


def _parse_hex_color(value: str, fallback: tuple = (0x6F, 0x7A, 0x88)) -> tuple:
    text = str(value or "").strip().lstrip("#")
    if len(text) == 6:
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError:
            pass
    return fallback


@lru_cache(maxsize=4)
def _rail_mark_rgb() -> tuple[int, int, bytes]:
    sprite = load_assets().sprites["mark"]
    out = bytearray(sprite.rgb)
    bg0, bg1, bg2 = BG
    r0, r1, r2 = RAIL
    for idx in range(0, len(out), 3):
        if abs(out[idx] - bg0) <= 2 and abs(out[idx + 1] - bg1) <= 2 and abs(out[idx + 2] - bg2) <= 2:
            out[idx] = r0
            out[idx + 1] = r1
            out[idx + 2] = r2
    return sprite.width, sprite.height, bytes(out)


@lru_cache(maxsize=128)
def _render_scaled_text_rgb(text: str, style: str, scale_x10: int, color: tuple, bg: tuple) -> tuple[int, int, bytes]:
    font = load_assets().fonts[style]
    scale = scale_x10 / 10.0
    placed, pen, prev = [], 0.0, None
    for ch in text:
        if prev is not None:
            pen += font.kerning.get(prev + ch, 0.0)
        glyph = font.glyph(ch)
        if glyph.width and glyph.height:
            placed.append((round(pen) + glyph.left, glyph))
        pen += glyph.advance
        prev = ch
    if not placed:
        return 0, 0, b""
    left = min(gx for gx, _ in placed)
    right = max(gx + g.width for gx, g in placed)
    top = min(g.top for _, g in placed)
    bottom = max(g.top + g.height for _, g in placed)
    sw, sh = right - left, bottom - top
    src = bytearray(sw * sh)
    for gx, g in placed:
        col = gx - left
        for row in range(g.height):
            s_off = row * g.width
            d_off = (g.top - top + row) * sw + col
            for k in range(g.width):
                val = g.mask[s_off + k]
                if val > src[d_off + k]:
                    src[d_off + k] = val

    nw, nh = max(1, round(sw * scale)), max(1, round(sh * scale))
    dst = bytearray(nw * nh)
    inv_s = 1.0 / scale
    for dy in range(nh):
        sy = (dy + 0.5) * inv_s - 0.5
        y0 = max(0, min(sh - 1, int(math.floor(sy))))
        y1 = min(sh - 1, y0 + 1)
        fy = max(0.0, min(1.0, sy - y0))
        row0 = y0 * sw
        row1 = y1 * sw
        drow = dy * nw
        for dx in range(nw):
            sx = (dx + 0.5) * inv_s - 0.5
            x0 = max(0, min(sw - 1, int(math.floor(sx))))
            x1 = min(sw - 1, x0 + 1)
            fx = max(0.0, min(1.0, sx - x0))
            v00 = src[row0 + x0]
            v10 = src[row0 + x1]
            v01 = src[row1 + x0]
            v11 = src[row1 + x1]
            v0 = v00 + (v10 - v00) * fx
            v1 = v01 + (v11 - v01) * fx
            dst[drow + dx] = round(v0 + (v1 - v0) * fy)

    rt, gt, bt = _color_tables(color, bg)
    rgb = bytearray(nw * nh * 3)
    rgb[0::3] = dst.translate(rt)
    rgb[1::3] = dst.translate(gt)
    rgb[2::3] = dst.translate(bt)
    return nw, nh, bytes(rgb)


def draw_scaled_text(canvas: Canvas, x: int, y_top: int, text: str, style: str, target_px: float,
                     color: tuple, bg: tuple) -> tuple[int, int]:
    base_px = load_assets().fonts[style].size
    scale_x10 = max(5, round((target_px / base_px) * 10))
    w, h, rgb = _render_scaled_text_rgb(text, style, scale_x10, tuple(color), tuple(bg))
    if w and h:
        canvas.blit(x, y_top, w, h, rgb)
    return w, h


def draw_line(canvas: Canvas, x0: float, y0: float, x1: float, y1: float, color: tuple, width: float = 2.0) -> None:
    dx, dy = x1 - x0, y1 - y0
    seg_len_sq = dx * dx + dy * dy
    half = width * 0.5
    pad = int(math.ceil(half + 1.5))
    min_x = max(0, int(math.floor(min(x0, x1))) - pad)
    max_x = min(canvas.width - 1, int(math.ceil(max(x0, x1))) + pad)
    min_y = max(0, int(math.floor(min(y0, y1))) - pad)
    max_y = min(canvas.height - 1, int(math.ceil(max(y0, y1))) + pad)
    for py in range(min_y, max_y + 1):
        for px in range(min_x, max_x + 1):
            if seg_len_sq <= 1e-6:
                dist = math.hypot(px - x0, py - y0)
            else:
                t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / seg_len_sq))
                dist = math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))
            alpha = max(0.0, min(1.0, half + 0.6 - dist))
            if alpha > 0.0:
                _blend_px(canvas, px, py, color, alpha)


def draw_circle(canvas: Canvas, cx: float, cy: float, radius: float, fill: tuple | None,
                border: tuple | None = None, border_w: float = 1.6, dashed: bool = False) -> None:
    pad = int(math.ceil(radius + border_w + 2))
    min_x = max(0, int(cx) - pad)
    max_x = min(canvas.width - 1, int(cx) + pad)
    min_y = max(0, int(cy) - pad)
    max_y = min(canvas.height - 1, int(cy) + pad)
    inner_r = radius - border_w
    for py in range(min_y, max_y + 1):
        dy = py - cy
        for px in range(min_x, max_x + 1):
            dx = px - cx
            dist = math.hypot(dx, dy)
            if dist > radius + 1.0:
                continue
            if fill is not None and dist <= radius + 0.6:
                a_fill = max(0.0, min(1.0, radius + 0.5 - dist))
                _blend_px(canvas, px, py, fill, a_fill)
            if border is not None and inner_r - 1.0 <= dist <= radius + 1.0:
                if dashed:
                    ang = math.atan2(dy, dx) + math.pi
                    if int(ang * 8 / math.pi) % 2 == 1:
                        continue
                edge = min(radius + 0.5 - dist, dist - (inner_r - 0.5))
                a_border = max(0.0, min(1.0, edge))
                if a_border > 0.0:
                    _blend_px(canvas, px, py, border, a_border)


@lru_cache(maxsize=24)
def _progress_ring_rgb(size: int, pct_int: int, bg: tuple) -> bytes:
    c = Canvas(size, size, bg)
    cx = cy = size / 2.0
    r_mid = size * 0.44
    half_w = size * 0.036
    r_in = r_mid - half_w
    r_out = r_mid + half_w
    sweep = (max(0, min(100, pct_int)) / 100.0) * 2.0 * math.pi
    cap0 = (cx, cy - r_mid)
    cap1 = (cx + r_mid * math.sin(sweep), cy - r_mid * math.cos(sweep))

    for py in range(size):
        dy = py - cy
        for px in range(size):
            dx = px - cx
            dist = math.hypot(dx, dy)
            if dist < r_in - 1.5 or dist > r_out + 1.5:
                continue
            band = max(0.0, min(1.0, half_w + 0.6 - abs(dist - r_mid)))
            if band <= 0.0:
                continue
            _blend_px(c, px, py, SURFACE_2, band)
            if sweep > 0.0:
                ang = math.atan2(dx, -dy)
                if ang < 0.0:
                    ang += 2.0 * math.pi
                if ang <= sweep:
                    _blend_px(c, px, py, AMBER, band)
                else:
                    d0 = math.hypot(px - cap0[0], py - cap0[1])
                    d1 = math.hypot(px - cap1[0], py - cap1[1])
                    cap_a = max(0.0, min(1.0, half_w + 0.6 - min(d0, d1)))
                    if cap_a > 0.0:
                        _blend_px(c, px, py, AMBER, cap_a)

    # Inner circular thumbnail plate
    inner_r = size * 0.355
    draw_circle(c, cx, cy, inner_r, THUMB_BG, border=LINE, border_w=1.5)
    # Stylized isometric cube preview in center
    s = size * 0.14
    top_c = mix(INK, (0x3A, 0x45, 0x55), 0.35)
    left_c = (0x3D, 0x49, 0x59)
    right_c = (0x25, 0x2E, 0x3B)
    # Draw simple layered prism bars for clean geometric part silhouette
    c.round_rect(cx - s, cy - s * 0.8, s * 2, s * 1.5, 8, left_c, LINE)
    c.round_rect(cx - s * 0.6, cy - s * 1.25, s * 1.2, s * 0.7, 6, top_c, LINE)
    c.fill(cx + 1, cy - s * 0.5, s * 0.9, s * 1.15, right_c)
    return bytes(c.pixels)


@lru_cache(maxsize=64)
def _spool_rgb(radius: int, color: tuple | None, bg: tuple) -> tuple[int, bytes]:
    box = radius * 2 + 6
    tmp = Canvas(box, box, bg)
    _draw_spool_raw(tmp, box // 2, box // 2, radius, color, bg)
    return box, bytes(tmp.pixels)


def draw_spool(canvas: Canvas, cx: int, cy: int, radius: int, color: tuple | None, bg: tuple = SURFACE) -> None:
    box, rgb = _spool_rgb(radius, tuple(color) if color is not None else None, tuple(bg))
    canvas.blit(cx - box // 2, cy - box // 2, box, box, rgb)


def _draw_spool_raw(canvas: Canvas, cx: int, cy: int, radius: int, color: tuple | None, bg: tuple = SURFACE) -> None:
    if color is None:
        draw_circle(canvas, cx, cy, radius, None, border=BUTTON_LINE, border_w=2.0, dashed=True)
        draw_circle(canvas, cx, cy, radius * 0.42, bg, border=BUTTON_LINE, border_w=1.6)
        return
    draw_circle(canvas, cx, cy, radius, color, border=mix(INK, color, 0.25), border_w=1.6)
    draw_circle(canvas, cx, cy, radius * 0.72, None, border=mix((0, 0, 0), color, 0.22), border_w=1.5)
    draw_circle(canvas, cx, cy, radius * 0.43, SURFACE, border=BUTTON_LINE, border_w=1.8)
    draw_circle(canvas, cx, cy, radius * 0.14, BG)


@lru_cache(maxsize=64)
def _icon_pixels(name: str, size_int: int) -> tuple[tuple[int, int, int], ...]:
    box = size_int + 8
    tmp = Canvas(box, box, (0, 0, 0))
    _draw_icon_raw(tmp, name, box / 2.0, box / 2.0, float(size_int), (255, 255, 255))
    half = box // 2
    px = tmp.pixels
    pts = []
    for y in range(box):
        row = y * box * 3
        for x in range(box):
            v = px[row + x * 3]
            if v:
                pts.append((x - half, y - half, v))
    return tuple(pts)


def draw_icon(canvas: Canvas, name: str, cx: float, cy: float, size: float, color: tuple) -> None:
    icx, icy = round(cx), round(cy)
    c0, c1, c2 = color
    cw, ch, px = canvas.width, canvas.height, canvas.pixels
    for dx, dy, v in _icon_pixels(name, round(size)):
        x, y = icx + dx, icy + dy
        if 0 <= x < cw and 0 <= y < ch:
            at = (y * cw + x) * 3
            if v == 255:
                px[at] = c0
                px[at + 1] = c1
                px[at + 2] = c2
            else:
                inv = 255 - v
                px[at] = (c0 * v + px[at] * inv) // 255
                px[at + 1] = (c1 * v + px[at + 1] * inv) // 255
                px[at + 2] = (c2 * v + px[at + 2] * inv) // 255


def _draw_icon_raw(canvas: Canvas, name: str, cx: float, cy: float, size: float, color: tuple) -> None:
    s = size / 24.0
    ox, oy = cx - size / 2.0, cy - size / 2.0

    def pt(x, y):
        return (ox + x * s, oy + y * s)

    def seg(x0, y0, x1, y1, w=2.0):
        draw_line(canvas, ox + x0 * s, oy + y0 * s, ox + x1 * s, oy + y1 * s, color, max(1.5, w * s))

    if name == "home":
        seg(3, 11.5, 12, 3.5)
        seg(12, 3.5, 21, 11.5)
        seg(5.5, 10, 5.5, 19.5)
        seg(18.5, 10, 18.5, 19.5)
        seg(5.5, 19.5, 18.5, 19.5)
        seg(10, 19.5, 10, 14)
        seg(14, 19.5, 14, 14)
        seg(10, 14, 14, 14)
    elif name == "files":
        seg(3.5, 6, 9, 6)
        seg(9, 6, 11, 8.5)
        seg(11, 8.5, 20.5, 8.5)
        seg(20.5, 8.5, 20.5, 18.5)
        seg(20.5, 18.5, 3.5, 18.5)
        seg(3.5, 18.5, 3.5, 6)
    elif name == "box":
        for bx, by in ((4, 4), (13.5, 4), (4, 13.5), (13.5, 13.5)):
            seg(bx, by, bx + 6.5, by, 1.8)
            seg(bx + 6.5, by, bx + 6.5, by + 6.5, 1.8)
            seg(bx + 6.5, by + 6.5, bx, by + 6.5, 1.8)
            seg(bx, by + 6.5, bx, by, 1.8)
    elif name == "move":
        seg(12, 3.5, 12, 20.5)
        seg(3.5, 12, 20.5, 12)
        seg(12, 3.5, 9, 6.5)
        seg(12, 3.5, 15, 6.5)
        seg(12, 20.5, 9, 17.5)
        seg(12, 20.5, 15, 17.5)
        seg(3.5, 12, 6.5, 9)
        seg(3.5, 12, 6.5, 15)
        seg(20.5, 12, 17.5, 9)
        seg(20.5, 12, 17.5, 15)
    elif name == "gear":
        seg(4, 7.5, 12.5, 7.5)
        seg(19, 7.5, 20.5, 7.5)
        seg(4, 16.5, 5.5, 16.5)
        seg(11.5, 16.5, 20.5, 16.5)
        draw_circle(canvas, *pt(15.8, 7.5), 2.8 * s, None, border=color, border_w=max(1.5, 2.0 * s))
        draw_circle(canvas, *pt(8.5, 16.5), 2.8 * s, None, border=color, border_w=max(1.5, 2.0 * s))
    elif name == "nozzle":
        seg(7.5, 4, 16.5, 4)
        seg(7.5, 4, 7.5, 10.5)
        seg(16.5, 4, 16.5, 10.5)
        seg(7.5, 10.5, 10.5, 14.5)
        seg(16.5, 10.5, 13.5, 14.5)
        seg(10.5, 14.5, 13.5, 14.5)
        seg(12, 16.5, 12, 20)
    elif name == "bed":
        seg(3.5, 16.5, 20.5, 16.5)
        seg(6.5, 16.5, 6.5, 19.5)
        seg(17.5, 16.5, 17.5, 19.5)
        for wx in (7.5, 12, 16.5):
            seg(wx, 12.5, wx + 1.2, 9.5, 1.7)
            seg(wx + 1.2, 9.5, wx, 6.5, 1.7)
    elif name == "chamber":
        seg(4, 4, 20, 4)
        seg(20, 4, 20, 20)
        seg(20, 20, 4, 20)
        seg(4, 20, 4, 4)
        for wx in (9.5, 14.5):
            seg(wx, 15.5, wx + 1, 12, 1.7)
            seg(wx + 1, 12, wx, 8.5, 1.7)
    elif name == "pause":
        seg(8.5, 5.5, 8.5, 18.5, 2.6)
        seg(15.5, 5.5, 15.5, 18.5, 2.6)
    elif name == "play":
        seg(7.5, 5, 7.5, 19, 2.2)
        seg(7.5, 5, 18.5, 12, 2.2)
        seg(7.5, 19, 18.5, 12, 2.2)
    elif name == "stop":
        seg(6, 6, 18, 6, 2.1)
        seg(18, 6, 18, 18, 2.1)
        seg(18, 18, 6, 18, 2.1)
        seg(6, 18, 6, 6, 2.1)
    elif name == "tune":
        seg(6, 4.5, 6, 9.5)
        seg(6, 14.5, 6, 19.5)
        seg(12, 4.5, 12, 6.5)
        seg(12, 11.5, 12, 19.5)
        seg(18, 4.5, 18, 12.5)
        seg(18, 17.5, 18, 19.5)
        draw_circle(canvas, *pt(6, 12), 2.2 * s, None, border=color, border_w=max(1.5, 1.8 * s))
        draw_circle(canvas, *pt(12, 9), 2.2 * s, None, border=color, border_w=max(1.5, 1.8 * s))
        draw_circle(canvas, *pt(18, 15), 2.2 * s, None, border=color, border_w=max(1.5, 1.8 * s))
    elif name == "drop":
        seg(12, 4, 7, 12.5, 2.0)
        seg(12, 4, 17, 12.5, 2.0)
        draw_circle(canvas, *pt(12, 14), 5.2 * s, None, border=color, border_w=max(1.5, 1.9 * s))
    elif name == "light":
        draw_circle(canvas, *pt(12, 10), 5.2 * s, None, border=color, border_w=max(1.5, 1.9 * s))
        seg(9.5, 17.5, 14.5, 17.5)
        seg(10.5, 20.5, 13.5, 20.5)
    elif name == "refresh":
        draw_circle(canvas, *pt(12, 12), 6.8 * s, None, border=color, border_w=max(1.5, 1.9 * s))
        seg(17.5, 5.5, 19, 10)
        seg(14.5, 10, 19, 10)
    elif name == "left":
        seg(15, 5.5, 8.5, 12, 2.2)
        seg(8.5, 12, 15, 18.5, 2.2)
    elif name == "wifi":
        draw_circle(canvas, *pt(12, 18.5), 1.4 * s, color)
        seg(8.5, 15, 12, 13.5, 1.8)
        seg(12, 13.5, 15.5, 15, 1.8)
        seg(5.5, 11.8, 12, 9.5, 1.8)
        seg(12, 9.5, 18.5, 11.8, 1.8)
        seg(3, 8.5, 12, 5.5, 1.8)
        seg(12, 5.5, 21, 8.5, 1.8)
    elif name == "warn":
        draw_circle(canvas, *pt(12, 12), 9.0 * s, None, border=color, border_w=max(1.8, 2.2 * s))
        seg(12, 7, 12, 13.2, 2.4)
        draw_circle(canvas, *pt(12, 16.5), 1.4 * s, color)


# ---- Printer state model ---------------------------------------------------------------------------------------------

@dataclass
class BoxSlot:
    box: int
    slot: int
    material: str = ""
    color_name: str = ""
    color_hex: str = ""
    loaded: bool = False
    active: bool = False


@dataclass
class PrinterState:
    connected: bool = False
    klippy_state: str = "ready"
    state_message: str = "Printer is ready"
    ip_address: str = "192.168.50.12"

    nozzle: float = 24.0
    nozzle_target: float = 0.0
    bed: float = 23.0
    bed_target: float = 0.0
    chamber: float = 26.0
    chamber_target: float = 0.0

    part_fan: int = 0
    aux_fan: int = 0
    exhaust_fan: int = 0
    light_on: bool = False

    speed_pct: int = 100
    flow_pct: int = 100
    z_offset: float = 0.0

    print_state: str = "standby"  # standby, printing, paused, complete, cancelled, error
    filename: str = ""
    progress: float = 0.0
    print_duration: float = 0.0
    total_duration: float = 0.0
    estimated_time: float = 0.0
    current_layer: int = 0
    total_layers: int = 0

    last_print_name: str = "cable_clip_x8.gcode"
    last_print_meta: str = "1h 12m · 38 g"

    box_temps: dict = field(default_factory=lambda: {1: (31, 14), 2: (29, 16)})
    slots: list[BoxSlot] = field(default_factory=list)
    files: list[dict] = field(default_factory=list)


def _demo_slots() -> list[BoxSlot]:
    return [
        BoxSlot(1, 1, "PETG", "Black", "#23272E", loaded=True, active=False),
        BoxSlot(1, 2, "PETG", "Blue", "#2F7FD8", loaded=True, active=True),
        BoxSlot(1, 3, "PETG", "Orange", "#F2803A", loaded=True, active=False),
        BoxSlot(1, 4, "", "", "", loaded=False, active=False),
        BoxSlot(2, 1, "PLA", "White", "#ECECEC", loaded=True, active=False),
        BoxSlot(2, 2, "PLA", "Green", "#3FA66B", loaded=True, active=False),
        BoxSlot(2, 3, "PLA", "Red", "#D8433F", loaded=True, active=False),
        BoxSlot(2, 4, "PLA", "Gray", "#8A9099", loaded=True, active=False),
    ]


def _demo_files() -> list[dict]:
    return [
        {"path": "cable_clip_x8.gcode", "meta": "1h 12m · 38 g", "date": "Today 09:20", "color": "#2F7FD8"},
        {"path": "headphone_stand.3mf", "meta": "4h 51m · 212 g", "date": "Yesterday", "color": "#23272E"},
        {"path": "drawer_organizer_3x2.gcode", "meta": "2h 38m · 96 g", "date": "10 Nov", "color": "#ECECEC"},
        {"path": "benchy_calibration.gcode", "meta": "38m · 12 g", "date": "8 Nov", "color": "#3FA66B"},
    ]


def make_demo_state(scenario: str) -> PrinterState:
    st = PrinterState(connected=True, slots=_demo_slots(), files=_demo_files())
    if scenario == "printing":
        st.print_state = "printing"
        st.filename = "headphone_stand.3mf"
        st.progress = 0.47
        st.print_duration = 8160
        st.estimated_time = 17460
        st.current_layer = 128
        st.total_layers = 272
        st.nozzle, st.nozzle_target = 250.0, 250.0
        st.bed, st.bed_target = 60.0, 60.0
        st.chamber, st.chamber_target = 45.0, 45.0
        st.part_fan, st.aux_fan, st.exhaust_fan = 80, 40, 60
        st.light_on = True
        st.z_offset = 0.020
        st.slots[0].active = True
        st.slots[1].active = False
    elif scenario == "paused":
        st = make_demo_state("printing")
        st.print_state = "paused"
        st.nozzle = 248.0
    elif scenario == "error":
        st.klippy_state = "shutdown"
        st.state_message = "MCU 'mcu' shutdown: Timer too close\nCheck motor wiring and host load, then run Firmware restart."
        st.print_state = "error"
    return st


# ---- Pure-stdlib Moonraker WebSocket JSON-RPC client -----------------------------------------------------------------

class MoonrakerClient:
    """Minimal RFC 6455 WebSocket JSON-RPC client for Moonraker (no third-party modules)."""

    WANT_OBJECTS = (
        "extruder",
        "heater_bed",
        "heater_generic chamber",
        "print_stats",
        "virtual_sdcard",
        "display_status",
        "gcode_move",
        "fan",
        "fan_generic auxiliary_cooling_fan",
        "fan_generic cooling_filter_fan",
        "output_pin caselight",
        "save_variables",
        "box_extras",
    )

    def __init__(self, url: str, on_update):
        parsed = urllib.parse.urlparse(url if "://" in url else f"http://{url}")
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if parsed.scheme == "https" else 7125)
        self.on_update = on_update
        self._stop = threading.Event()
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._next_id = 1
        self._pending: dict[int, str] = {}
        self._thread = threading.Thread(target=self._run, name="moonraker-ws", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    def _ws_send(self, payload: bytes, opcode: int = 0x1) -> None:
        sock = self._sock
        if sock is None:
            return
        mask = os.urandom(4)
        length = len(payload)
        header = bytearray([0x80 | opcode])
        if length < 126:
            header.append(0x80 | length)
        elif length < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", length))
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            sock.sendall(bytes(header) + mask + masked)

    def call(self, method: str, params: dict | None = None) -> int | None:
        if self._sock is None:
            return None
        req_id = self._next_id
        self._next_id += 1
        self._pending[req_id] = method
        msg = {"jsonrpc": "2.0", "method": method, "id": req_id}
        if params is not None:
            msg["params"] = params
        try:
            self._ws_send(json.dumps(msg).encode("utf-8"))
        except OSError:
            return None
        return req_id

    def run_gcode(self, script: str) -> None:
        self.call("printer.gcode.script", {"script": script})

    def _recv_exact(self, sock: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("websocket closed")
            buf.extend(chunk)
        return bytes(buf)

    def _recv_frame(self, sock: socket.socket) -> tuple[int, bytes]:
        acc = bytearray()
        final_op = 0
        while True:
            b0, b1 = self._recv_exact(sock, 2)
            fin = b0 & 0x80
            op = b0 & 0x0F
            masked = b1 & 0x80
            length = b1 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._recv_exact(sock, 2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._recv_exact(sock, 8))
            mask = self._recv_exact(sock, 4) if masked else None
            data = self._recv_exact(sock, length)
            if mask:
                data = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
            if op == 0x9:  # ping
                self._ws_send(data, opcode=0xA)
                continue
            if op == 0xA:  # pong
                continue
            if op == 0x8:  # close
                raise ConnectionError("websocket closed by peer")
            if op != 0:
                final_op = op
            acc.extend(data)
            if fin:
                return final_op, bytes(acc)

    def _connect(self) -> socket.socket:
        sock = socket.create_connection((self.host, self.port), timeout=5.0)
        sock.settimeout(30.0)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET /websocket HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)
        resp = bytearray()
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(1024)
            if not chunk:
                raise ConnectionError("handshake closed")
            resp.extend(chunk)
        status_line = resp.split(b"\r\n", 1)[0]
        if b"101" not in status_line:
            raise ConnectionError(f"unexpected handshake: {status_line!r}")
        return sock

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sock = self._connect()
                self._sock = sock
                self._pending.clear()
                self.on_update("connected", {"host": self.host})
                self.call("printer.info")
                self.call("printer.objects.list")
                self.call("server.files.list", {"root": "gcodes"})
                self.call("server.history.list", {"limit": 1})
                while not self._stop.is_set():
                    op, raw = self._recv_frame(sock)
                    if op != 0x1:
                        continue
                    msg = json.loads(raw.decode("utf-8", errors="replace"))
                    self._handle_message(msg)
            except Exception:
                self._sock = None
                self.on_update("disconnected", {})
                if not self._stop.wait(2.0):
                    continue

    def _handle_message(self, msg: dict) -> None:
        if "method" in msg:
            method = msg["method"]
            params = msg.get("params") or []
            if method == "notify_status_update" and params:
                self.on_update("status", params[0])
            elif method in ("notify_klippy_ready", "notify_klippy_shutdown", "notify_klippy_disconnected"):
                self.call("printer.info")
                if method == "notify_klippy_ready":
                    self.call("printer.objects.list")
            return
        req_id = msg.get("id")
        method = self._pending.pop(req_id, None)
        if not method or "result" not in msg:
            return
        result = msg["result"]
        if method == "printer.info":
            self.on_update("info", result)
        elif method == "printer.objects.list":
            available = set(result.get("objects") or [])
            sub = {obj: None for obj in self.WANT_OBJECTS if obj in available}
            if sub:
                self.call("printer.objects.subscribe", {"objects": sub})
        elif method == "printer.objects.subscribe":
            self.on_update("status", result.get("status") or {})
        elif method == "server.files.list":
            self.on_update("files", result)
        elif method == "server.history.list":
            self.on_update("history", result)


# ---- Formatting helpers ----------------------------------------------------------------------------------------------

def _fmt_duration(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    hrs, rem = divmod(sec, 3600)
    mins = rem // 60
    if hrs:
        return f"{hrs}h {mins:02d}m"
    return f"{max(1, mins)}m" if sec > 0 else "0m"


def _fmt_eta(remaining_seconds: float) -> str:
    done = time.localtime(time.time() + max(0.0, remaining_seconds))
    return time.strftime("%H:%M", done)


def _process_rss_mb() -> float:
    try:
        statm = Path("/proc/self/statm").read_text(encoding="ascii").split()
        pages = int(statm[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except Exception:
        return 0.0


# ---- Touchscreen App -------------------------------------------------------------------------------------------------

class TouchscreenApp:
    NAV_ITEMS = (
        ("home", "home", "Home"),
        ("files", "files", "Files"),
        ("box", "box", "Box"),
        ("control", "move", "Control"),
        ("settings", "gear", "Settings"),
    )

    def __init__(self, *, demo: bool = False, moonraker_url: str | None = None, scenario: str = "idle"):
        self.assets = load_assets()
        self.lock = threading.RLock()
        self.demo = demo
        self.demo_scenario = scenario
        self.moonraker_url = moonraker_url or "http://127.0.0.1:7125"

        self.state = make_demo_state(scenario) if demo else PrinterState(slots=_demo_slots())
        self.tab = "home"
        self.subscreen: str | None = None  # None, "tune", "file_confirm"
        self.selected_file: dict | None = None
        self.selected_box: int = 1
        self.z_step: float = 0.005
        self.temp_step: int = 5
        self.toast: str = ""
        self.toast_until: float = 0.0

        self.buttons: dict[str, list[tuple[int, int, int, int]]] = {}
        self.pressed_button: str | None = None
        self.hold_start: float | None = None
        self.hold_fired: bool = False

        self.canvas: Canvas = Canvas(WIDTH, HEIGHT, BG, self.assets)
        self.prev_pixels: bytes | None = None
        self.frame_seq: int = 0
        self.dirty: bool = True

        # Live Task 2.1 benchmark stats
        self.last_compose_ms: float = 0.0
        self.last_diff_ms: float = 0.0
        self.last_fb_ms: float = 0.0
        self.last_dirty_rects: int = 0
        self.last_dirty_pct: float = 0.0

        self.client: MoonrakerClient | None = None
        if not demo:
            self.client = MoonrakerClient(self.moonraker_url, self._on_moonraker_event)
            self.client.start()

        self.render_now()

    def _set_toast(self, message: str, seconds: float = 2.5) -> None:
        self.toast = message
        self.toast_until = time.monotonic() + seconds
        self.dirty = True

    def set_demo_scenario(self, scenario: str) -> None:
        with self.lock:
            self.demo_scenario = scenario
            self.state = make_demo_state(scenario)
            self.subscreen = None
            self.tab = "home"
            self.pressed_button = None
            self.hold_start = None
            self.dirty = True
            self.render_now()

    def _visible_snapshot(self) -> tuple:
        st = self.state
        return (
            st.connected, st.klippy_state, st.print_state, st.filename,
            round(st.nozzle), round(st.nozzle_target), round(st.bed), round(st.bed_target),
            round(st.chamber), round(st.chamber_target),
            round(st.progress * 100), st.current_layer, st.total_layers,
            st.part_fan, st.aux_fan, st.exhaust_fan, st.light_on,
            st.speed_pct, st.flow_pct, round(st.z_offset, 3),
        )

    def _on_moonraker_event(self, kind: str, data: dict) -> None:
        with self.lock:
            st = self.state
            before = self._visible_snapshot() if kind == "status" else None
            if kind == "connected":
                st.connected = True
                st.ip_address = data.get("host") or st.ip_address
            elif kind == "disconnected":
                st.connected = False
            elif kind == "info":
                st.klippy_state = str(data.get("state") or "ready")
                st.state_message = str(data.get("state_message") or "")
            elif kind == "status":
                self._merge_status(data)
            elif kind == "files" and isinstance(data, list):
                items = sorted(data, key=lambda f: f.get("modified", 0), reverse=True)[:12]
                st.files = [
                    {
                        "path": item.get("path", ""),
                        "meta": f"{round(item.get('size', 0) / 1048576, 1)} MB",
                        "date": time.strftime("%d %b %H:%M", time.localtime(item.get("modified", 0))),
                        "color": "#2F7FD8",
                    }
                    for item in items
                ]
            elif kind == "history":
                jobs = data.get("jobs") or []
                if jobs:
                    job = jobs[0]
                    st.last_print_name = str(job.get("filename") or st.last_print_name)
                    dur = _fmt_duration(float(job.get("print_duration") or 0))
                    st.last_print_meta = f"{dur} · {job.get('status', 'done')}"
            if kind != "status" or self._visible_snapshot() != before:
                self.dirty = True

    def _merge_status(self, data: dict) -> None:
        st = self.state
        if "extruder" in data:
            ex = data["extruder"]
            if "temperature" in ex:
                st.nozzle = float(ex["temperature"])
            if "target" in ex:
                st.nozzle_target = float(ex["target"])
        if "heater_bed" in data:
            hb = data["heater_bed"]
            if "temperature" in hb:
                st.bed = float(hb["temperature"])
            if "target" in hb:
                st.bed_target = float(hb["target"])
        if "heater_generic chamber" in data:
            ch = data["heater_generic chamber"]
            if "temperature" in ch:
                st.chamber = float(ch["temperature"])
            if "target" in ch:
                st.chamber_target = float(ch["target"])
        if "print_stats" in data:
            ps = data["print_stats"]
            if "state" in ps:
                st.print_state = str(ps["state"])
            if "filename" in ps:
                st.filename = str(ps["filename"] or "")
            if "print_duration" in ps:
                st.print_duration = float(ps["print_duration"] or 0.0)
            if "total_duration" in ps:
                st.total_duration = float(ps["total_duration"] or 0.0)
            info = ps.get("info") or {}
            if info.get("current_layer") is not None:
                st.current_layer = int(info["current_layer"] or 0)
            if info.get("total_layer") is not None:
                st.total_layers = int(info["total_layer"] or 0)
        if "virtual_sdcard" in data and "progress" in data["virtual_sdcard"]:
            st.progress = float(data["virtual_sdcard"]["progress"] or 0.0)
        if "display_status" in data and "progress" in data["display_status"]:
            st.progress = float(data["display_status"]["progress"] or st.progress)
        if "gcode_move" in data:
            gm = data["gcode_move"]
            if "speed_factor" in gm:
                st.speed_pct = round(float(gm["speed_factor"]) * 100)
            if "extrude_factor" in gm:
                st.flow_pct = round(float(gm["extrude_factor"]) * 100)
            homing = gm.get("homing_origin")
            if isinstance(homing, list) and len(homing) >= 3:
                st.z_offset = float(homing[2])
        if "fan" in data and "speed" in data["fan"]:
            st.part_fan = round(float(data["fan"]["speed"]) * 100)
        if "fan_generic auxiliary_cooling_fan" in data and "speed" in data["fan_generic auxiliary_cooling_fan"]:
            st.aux_fan = round(float(data["fan_generic auxiliary_cooling_fan"]["speed"]) * 100)
        if "fan_generic cooling_filter_fan" in data and "speed" in data["fan_generic cooling_filter_fan"]:
            st.exhaust_fan = round(float(data["fan_generic cooling_filter_fan"]["speed"]) * 100)
        if "output_pin caselight" in data and "value" in data["output_pin caselight"]:
            st.light_on = float(data["output_pin caselight"]["value"]) > 0.01

    def _gcode(self, script: str) -> None:
        if self.client is not None:
            self.client.run_gcode(script)

    def _btn(self, btn_id: str, x: float, y: float, w: float, h: float) -> None:
        self.buttons.setdefault(btn_id, []).append((round(x), round(y), round(w), round(h)))

    def _active_screen(self) -> str:
        if self.state.klippy_state in ("shutdown", "error"):
            return "klipper_error"
        if self.tab == "home":
            if self.subscreen == "tune":
                return "tune"
            if self.state.print_state in ("printing", "paused"):
                return "printing"
            return "home"
        if self.tab == "files" and self.subscreen == "file_confirm" and self.selected_file:
            return "file_confirm"
        return self.tab

    # ---- Touch handling ----

    def handle_touch(self, action: str, x: int, y: int) -> None:
        with self.lock:
            target = touch_ui.hit(self.buttons, x, y)
            if action == "press":
                self.pressed_button = target
                self.hold_fired = False
                if target == "cancel":
                    self.hold_start = time.monotonic()
                    self.dirty = True
                else:
                    self.hold_start = None
            elif action == "release":
                was_pressed = self.pressed_button
                was_hold = self.hold_start is not None
                fired = self.hold_fired
                self.pressed_button = None
                self.hold_start = None
                self.hold_fired = False
                if was_hold:
                    if not fired:
                        self._set_toast("Hold Cancel for 1.5s to stop print")
                    self.dirty = True
                    return
                if was_pressed is not None and target == was_pressed:
                    self._on_tap(was_pressed)
                    self.dirty = True

    def tick(self) -> None:
        with self.lock:
            now = time.monotonic()
            if self.toast and now >= self.toast_until:
                self.toast = ""
                self.dirty = True
            if self.pressed_button == "cancel" and self.hold_start is not None and not self.hold_fired:
                elapsed = now - self.hold_start
                self.dirty = True
                if elapsed >= CANCEL_HOLD_SECONDS:
                    self.hold_fired = True
                    self.hold_start = None
                    self._trigger_cancel()

    def _trigger_cancel(self) -> None:
        if self.demo:
            self.state.print_state = "standby"
            self.state.nozzle_target = 0
            self.state.bed_target = 0
            self.state.chamber_target = 0
            self._set_toast("Print cancelled")
        elif self.client is not None:
            self.client.call("printer.print.cancel")
            self._set_toast("Cancelling print…")

    def _on_tap(self, btn_id: str) -> None:
        st = self.state
        if btn_id.startswith("nav:"):
            self.tab = btn_id.split(":", 1)[1]
            self.subscreen = None
            return
        if btn_id == "back":
            self.subscreen = None
            return
        if btn_id == "firmware_restart":
            if self.demo:
                self.state = make_demo_state("idle")
                self._set_toast("Klipper restarted")
            elif self.client is not None:
                self.client.call("printer.firmware_restart")
                self._set_toast("Restarting firmware…")
            return
        if btn_id == "home:preheat":
            if st.bed_target > 0 or st.nozzle_target > 0:
                st.nozzle_target = st.bed_target = st.chamber_target = 0.0
                self._gcode("TURN_OFF_HEATERS")
                self._set_toast("Heaters turned off")
            else:
                st.nozzle_target, st.bed_target = 210.0, 60.0
                self._gcode("M140 S60\nM104 S210")
                self._set_toast("Preheating PLA (210° / 60°)")
            return
        if btn_id == "home:load":
            self.tab = "box"
            return
        if btn_id == "home:home_all":
            self._gcode("G28")
            self._set_toast("Homing all axes (G28)")
            return
        if btn_id == "home:light":
            st.light_on = not st.light_on
            self._gcode(f"SET_PIN PIN=caselight VALUE={1 if st.light_on else 0}")
            return
        if btn_id == "home:reprint":
            self.selected_file = {"path": st.last_print_name, "meta": st.last_print_meta, "color": "#2F7FD8"}
            self.tab = "files"
            self.subscreen = "file_confirm"
            return
        if btn_id == "home:temps":
            self.tab = "control"
            return
        if btn_id == "home:box":
            self.tab = "box"
            return
        if btn_id == "print:pause":
            if st.print_state == "paused":
                if self.demo:
                    st.print_state = "printing"
                elif self.client:
                    self.client.call("printer.print.resume")
                self._set_toast("Resuming print")
            else:
                if self.demo:
                    st.print_state = "paused"
                elif self.client:
                    self.client.call("printer.print.pause")
                self._set_toast("Pausing print")
            return
        if btn_id == "print:tune":
            self.subscreen = "tune"
            return
        if btn_id.startswith("tune:"):
            _, key, sign = btn_id.split(":")
            d = 1 if sign == "+" else -1
            if key == "nozzle":
                st.nozzle_target = max(0.0, min(350.0, st.nozzle_target + d * self.temp_step))
                self._gcode(f"M104 S{int(st.nozzle_target)}")
            elif key == "bed":
                st.bed_target = max(0.0, min(120.0, st.bed_target + d * self.temp_step))
                self._gcode(f"M140 S{int(st.bed_target)}")
            elif key == "chamber":
                st.chamber_target = max(0.0, min(65.0, st.chamber_target + d * self.temp_step))
                self._gcode(f"M141 S{int(st.chamber_target)}")
            elif key == "speed":
                st.speed_pct = max(20, min(200, st.speed_pct + d * 5))
                self._gcode(f"M220 S{st.speed_pct}")
            elif key == "flow":
                st.flow_pct = max(50, min(150, st.flow_pct + d * 2))
                self._gcode(f"M221 S{st.flow_pct}")
            elif key == "z":
                st.z_offset = round(st.z_offset + d * self.z_step, 3)
                self._gcode(f"SET_GCODE_OFFSET Z_ADJUST={d * self.z_step:+.3f} MOVE=1")
            elif key == "part":
                st.part_fan = max(0, min(100, st.part_fan + d * 10))
                self._gcode(f"M106 S{round(st.part_fan * 2.55)}")
            elif key == "aux":
                st.aux_fan = max(0, min(100, st.aux_fan + d * 10))
                self._gcode(f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={st.aux_fan / 100.0:.2f}")
            elif key == "exhaust":
                st.exhaust_fan = max(0, min(100, st.exhaust_fan + d * 10))
                self._gcode(f"SET_FAN_SPEED FAN=cooling_filter_fan SPEED={st.exhaust_fan / 100.0:.2f}")
            return
        if btn_id.startswith("zstep:"):
            self.z_step = float(btn_id.split(":")[1])
            return
        if btn_id.startswith("tstep:"):
            self.temp_step = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("file:") and btn_id != "file:start":
            idx = int(btn_id.split(":")[1])
            if 0 <= idx < len(st.files):
                self.selected_file = st.files[idx]
                self.subscreen = "file_confirm"
            return
        if btn_id == "file:start" and self.selected_file:
            fname = self.selected_file["path"]
            if self.demo:
                self.state = make_demo_state("printing")
                self.state.filename = fname
                self.state.progress = 0.05
                self.state.current_layer = 1
            elif self.client:
                self.client.call("printer.print.start", {"filename": fname})
            self.tab = "home"
            self.subscreen = None
            self._set_toast(f"Starting {fname}")
            return
        if btn_id.startswith("boxtab:"):
            self.selected_box = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("ctrl:home:"):
            axis = btn_id.split(":")[2]
            if axis == "all":
                self._gcode("G28")
                self._set_toast("Homing X, Y, Z")
            elif axis == "z":
                self._gcode("G28 X Y\nG28 Z")
                self._set_toast("Homing X, Y then Z")
            else:
                self._gcode(f"G28 {axis.upper()}")
                self._set_toast(f"Homing {axis.upper()}")
            return
        if btn_id == "ctrl:z_up":
            self._gcode("G90\nG1 Z10 F900")
            self._set_toast("Moving bed up (Z 10 mm)")
            return
        if btn_id == "ctrl:z_down":
            self._gcode("G90\nG1 Z380 F900")
            self._set_toast("Moving bed down (max Z - 10 mm)")
            return
        if btn_id.startswith("demo:"):
            self.set_demo_scenario(btn_id.split(":")[1])
            return

    # ---- Screen composition ----

    def render_now(self, panel: touch_ui.Panel | None = None) -> list[tuple[int, int, int, int]]:
        with self.lock:
            t0 = time.perf_counter()
            self.buttons = {}
            c = Canvas(WIDTH, HEIGHT, BG, self.assets)
            screen = self._active_screen()
            if screen == "klipper_error":
                self._draw_klipper_error(c)
            else:
                self._draw_rail(c, self.tab)
                if screen == "home":
                    self._draw_home(c)
                elif screen == "printing":
                    self._draw_printing(c)
                elif screen == "tune":
                    self._draw_tune(c)
                elif screen == "files":
                    self._draw_files(c)
                elif screen == "file_confirm":
                    self._draw_file_confirm(c)
                elif screen == "box":
                    self._draw_box(c)
                elif screen == "control":
                    self._draw_control(c)
                elif screen == "settings":
                    self._draw_settings(c)
                if self.toast:
                    self._draw_toast(c, self.toast)
            t1 = time.perf_counter()

            new_bytes = bytes(c.pixels)
            if self.prev_pixels is None:
                rects = [(0, 0, WIDTH, HEIGHT)]
            else:
                rects = touch_ui.changed_rectangles(self.prev_pixels, new_bytes)
            t2 = time.perf_counter()

            if panel is not None and rects:
                for rx, ry, rw, rh in rects:
                    panel.write(c, rx, ry, rw, rh)
            t3 = time.perf_counter()

            self.canvas = c
            self.prev_pixels = new_bytes
            self.dirty = False
            if rects:
                self.frame_seq += 1
                self.last_compose_ms = (t1 - t0) * 1000.0
                self.last_diff_ms = (t2 - t1) * 1000.0
                self.last_fb_ms = (t3 - t2) * 1000.0
                self.last_dirty_rects = len(rects)
                dirty_px = sum(rw * rh for _, _, rw, rh in rects)
                self.last_dirty_pct = (dirty_px / (WIDTH * HEIGHT)) * 100.0
            return rects

    def _draw_rail(self, c: Canvas, active: str) -> None:
        c.fill(0, 0, RAIL_W, HEIGHT, RAIL)
        c.fill(RAIL_W - 1, 0, 1, HEIGHT, LINE)
        mw, mh, mrgb = _rail_mark_rgb()
        c.blit((RAIL_W - mw) // 2, 12, mw, mh, mrgb)
        label_font = c.font("button_note")
        for idx, (tab_id, icon_name, label) in enumerate(self.NAV_ITEMS):
            y = 66 + idx * 78
            is_on = tab_id == active
            bg = AMBER_TINT_RAIL if is_on else RAIL
            fg = AMBER if is_on else INK_3
            if is_on:
                c.round_rect(7, y, 66, 66, 14, AMBER_TINT_RAIL)
            draw_icon(c, icon_name, 40, y + 25, 24, fg)
            tw = label_font.measure(label)
            c.text(40 - tw / 2.0, _baseline(y + 44, 18, label_font), label, label_font, fg, bg)
            self._btn(f"nav:{tab_id}", 4, y, 72, 68)

    def _draw_topbar(self, c: Canvas, title: str, *, back: bool = False, show_temps: bool = False,
                     right_text: str = "") -> None:
        x = MAIN_X
        if back:
            c.round_rect(x, TOP_Y, 42, 40, 11, SURFACE_2, BUTTON_LINE)
            draw_icon(c, "left", x + 21, TOP_Y + 20, 20, INK)
            self._btn("back", x - 4, TOP_Y - 4, 50, 48)
            x += 54

        # Right side: clock + wifi + optional mini temps or IP
        clock_str = time.strftime("%H:%M")
        clock_font = c.font("hdr_tnum")
        rx = float(MAIN_R)
        cw = clock_font.measure(clock_str)
        rx -= cw
        c.text(rx, _baseline(TOP_Y, TOP_H, clock_font), clock_str, clock_font, INK_2, BG)
        rx -= 28
        draw_icon(c, "wifi", rx + 9, TOP_Y + 20, 17, INK_2 if self.state.connected else CRIMSON)
        rx -= 10

        if show_temps:
            st = self.state
            mini_font = c.font("small")
            items = (
                ("chamber", f"{round(st.chamber)}°", st.chamber_target > 0),
                ("bed", f"{round(st.bed)}°", st.bed_target > 0),
                ("nozzle", f"{round(st.nozzle)}°", st.nozzle_target > 0),
            )
            for icon, val, hot in items:
                vw = mini_font.measure(val)
                rx -= vw
                c.text(rx, _baseline(TOP_Y, TOP_H, mini_font), val, mini_font, AMBER if hot else INK_2, BG)
                rx -= 20
                draw_icon(c, icon, rx + 9, TOP_Y + 20, 16, AMBER if hot else INK_3)
                rx -= 12
        elif right_text:
            rf = c.font("small")
            rw = rf.measure(right_text)
            rx -= rw + 6
            c.text(rx, _baseline(TOP_Y, TOP_H, rf), right_text, rf, INK_2, BG)

        if title:
            tf = c.font("title_small")
            c.text(x, _baseline(TOP_Y, TOP_H, tf), title, tf, INK, BG, clip=rx - 12)

    def _draw_button(self, c: Canvas, btn_id: str, x: float, y: float, w: float, h: float, label: str, *,
                     icon: str | None = None, kind: str = "default", sub: str = "", fill_ratio: float = 0.0) -> None:
        if kind == "primary":
            fill, border, fg = AMBER, AMBER, PRIMARY_INK
        elif kind == "danger":
            fill, border, fg = BG, CRIMSON, PINK
        elif kind == "active":
            fill, border, fg = AMBER_TINT, AMBER, AMBER
        else:
            fill, border, fg = SURFACE_2, BUTTON_LINE, INK

        c.round_rect(x, y, w, h, 13, fill, border)
        if fill_ratio > 0.01:
            fw = max(14, round((w - 2) * min(1.0, fill_ratio)))
            c.round_rect(x + 1, y + 1, fw, h - 2, 12, CRIMSON_TINT)
            bg_for_text = CRIMSON_TINT if fill_ratio > 0.45 else fill
        else:
            bg_for_text = fill

        font = c.font("body_semibold")
        sub_font = c.font("button_note")
        label_w = font.measure(label)
        sub_w = (6 + sub_font.measure(sub)) if sub else 0
        icon_w = 28 if icon else 0
        total_w = icon_w + label_w + sub_w
        sx = x + (w - total_w) / 2.0
        if icon:
            draw_icon(c, icon, sx + 10, y + h / 2.0, 20, fg)
            sx += icon_w
        c.text(sx, _baseline(y, h, font), label, font, fg, bg_for_text)
        if sub:
            c.text(sx + label_w + 6, _baseline(y + 1, h, sub_font), sub, sub_font,
                   mix(fg, bg_for_text, 0.75), bg_for_text)
        self._btn(btn_id, x, y, w, h)

    def _draw_home(self, c: Canvas) -> None:
        st = self.state
        ip_label = st.ip_address if st.connected else "Connecting…"
        self._draw_topbar(c, "", right_text=ip_label)

        # Row 1: 3 temperature cards
        card_w = (MAIN_W - 24) / 3.0
        cards = (
            ("nozzle", "Nozzle", st.nozzle, st.nozzle_target),
            ("bed", "Bed", st.bed, st.bed_target),
            ("chamber", "Chamber", st.chamber, st.chamber_target),
        )
        lab_f = c.font("small")
        deg_f = c.font("body_semibold")
        for i, (icon, name, cur, tgt) in enumerate(cards):
            cx = MAIN_X + i * (card_w + 12)
            cy = BODY_Y
            hot = tgt > 0
            c.round_rect(cx, cy, card_w, 114, 14, SURFACE, AMBER_BORDER if hot else LINE)
            draw_icon(c, icon, cx + 23, cy + 23, 18, AMBER if hot else INK_2)
            c.text(cx + 38, _baseline(cy + 12, 22, lab_f), name, lab_f, INK_2, SURFACE)
            val_str = str(round(cur))
            vw, _ = draw_scaled_text(c, round(cx + 14), cy + 40, val_str, "title", 38.0, INK, SURFACE)
            c.text(cx + 18 + vw, _baseline(cy + 56, 22, deg_f), "°C", deg_f, INK_3, SURFACE)
            tgt_str = f"Target {round(tgt)} °C" if hot else "Off"
            c.text(cx + 14, _baseline(cy + 85, 20, lab_f), tgt_str, lab_f, AMBER if hot else INK_3, SURFACE)
            self._btn("home:temps", cx, cy, card_w, 114)

        # Row 2: Loaded spool + Last print
        row2_y = BODY_Y + 126
        loaded_w = 296
        last_w = MAIN_W - loaded_w - 12
        active_slot = next((s for s in st.slots if s.active), None)

        c.round_rect(MAIN_X, row2_y, loaded_w, 104, 14, SURFACE, LINE)
        sp_col = _parse_hex_color(active_slot.color_hex) if active_slot and active_slot.loaded else None
        draw_spool(c, MAIN_X + 46, row2_y + 52, 30, sp_col, SURFACE)
        dim_f = c.font("button_note")
        mat_f = c.font("body_bold")
        sub_f = c.font("small")
        c.text(MAIN_X + 88, _baseline(row2_y + 15, 18, dim_f), "LOADED", dim_f, INK_3, SURFACE)
        if active_slot and active_slot.loaded:
            mw = c.text(MAIN_X + 88, _baseline(row2_y + 38, 26, mat_f), active_slot.material, mat_f, INK, SURFACE)
            if active_slot.color_name:
                c.text(MAIN_X + 94 + mw, _baseline(row2_y + 38, 26, c.font("body")), active_slot.color_name,
                       c.font("body"), INK_2, SURFACE, clip=MAIN_X + loaded_w - 12)
            c.text(MAIN_X + 88, _baseline(row2_y + 68, 22, sub_f),
                   f"Box {active_slot.box} · Slot {active_slot.slot}", sub_f, INK_2, SURFACE)
        else:
            c.text(MAIN_X + 88, _baseline(row2_y + 38, 26, mat_f), "External", mat_f, INK, SURFACE)
            c.text(MAIN_X + 88, _baseline(row2_y + 68, 22, sub_f), "No Box slot loaded", sub_f, INK_2, SURFACE)
        self._btn("home:box", MAIN_X, row2_y, loaded_w, 104)

        last_x = MAIN_X + loaded_w + 12
        c.round_rect(last_x, row2_y, last_w, 104, 14, SURFACE, LINE)
        c.round_rect(last_x + 12, row2_y + 19, 66, 66, 12, THUMB_BG, LINE)
        draw_circle(c, last_x + 45, row2_y + 52, 18, (0x2F, 0x7F, 0xD8), border=LINE, border_w=1.5)
        tx = last_x + 90
        c.text(tx, _baseline(row2_y + 15, 18, dim_f), "LAST PRINT", dim_f, INK_3, SURFACE)
        c.text(tx, _baseline(row2_y + 38, 26, c.font("body_semibold")), st.last_print_name,
               c.font("body_semibold"), INK, SURFACE, clip=last_x + last_w - 74)
        c.text(tx, _baseline(row2_y + 68, 22, sub_f), st.last_print_meta, sub_f, INK_2, SURFACE,
               clip=last_x + last_w - 74)
        rx = last_x + last_w - 64
        c.round_rect(rx, row2_y + 25, 52, 52, 13, AMBER_TINT, AMBER)
        draw_icon(c, "refresh", rx + 26, row2_y + 51, 22, AMBER)
        self._btn("home:reprint", last_x, row2_y, last_w, 104)

        # Row 3: Box 1 / Box 2 summary strip
        row3_y = row2_y + 116
        c.round_rect(MAIN_X, row3_y, MAIN_W, 54, 14, SURFACE, LINE)
        bx = MAIN_X + 14
        bx += c.text(bx, _baseline(row3_y, 54, dim_f), "BOX 1", dim_f, INK_3, SURFACE) + 12
        for slot in [s for s in st.slots if s.box == 1][:4]:
            col = _parse_hex_color(slot.color_hex) if slot.loaded else None
            draw_circle(c, bx + 11, row3_y + 27, 11, col, border=BUTTON_LINE if col is None else mix(INK, col, 0.25),
                        border_w=1.8, dashed=(col is None))
            bx += 30
        b1_temp, b1_hum = st.box_temps.get(1, (31, 14))
        c.text(bx + 6, _baseline(row3_y, 54, sub_f), f"{b1_temp} °C · {b1_hum}% humidity", sub_f, INK_2, SURFACE)

        box2 = [s for s in st.slots if s.box == 2][:4]
        if box2:
            b2_x = MAIN_R - 14 - 4 * 30 - 54
            b2_x += c.text(b2_x, _baseline(row3_y, 54, dim_f), "BOX 2", dim_f, INK_3, SURFACE) + 12
            for slot in box2:
                col = _parse_hex_color(slot.color_hex) if slot.loaded else None
                draw_circle(c, b2_x + 11, row3_y + 27, 11, col,
                            border=BUTTON_LINE if col is None else mix(INK, col, 0.25),
                            border_w=1.8, dashed=(col is None))
                b2_x += 30
        self._btn("home:box", MAIN_X, row3_y, MAIN_W, 54)

        # Row 4: 4 quick action buttons
        bw = (MAIN_W - 36) / 4.0
        preheat_on = st.bed_target > 0 or st.nozzle_target > 0
        self._draw_button(c, "home:preheat", MAIN_X, BOTTOM_Y, bw, BOTTOM_H,
                          "Cooldown" if preheat_on else "Preheat", icon="bed",
                          kind="active" if preheat_on else "default")
        self._draw_button(c, "home:load", MAIN_X + bw + 12, BOTTOM_Y, bw, BOTTOM_H, "Load", icon="drop")
        self._draw_button(c, "home:home_all", MAIN_X + (bw + 12) * 2, BOTTOM_Y, bw, BOTTOM_H, "Home all", icon="home")
        self._draw_button(c, "home:light", MAIN_X + (bw + 12) * 3, BOTTOM_Y, bw, BOTTOM_H, "Light", icon="light",
                          kind="active" if st.light_on else "default")

    def _draw_printing(self, c: Canvas) -> None:
        st = self.state
        title = st.filename or "Printing"
        if st.print_state == "paused":
            title = f"Paused · {title}"
        self._draw_topbar(c, title, show_temps=True)

        pct = max(0, min(100, round(st.progress * 100)))
        ring_size = 208
        ring_rgb = _progress_ring_rgb(ring_size, pct, BG)
        c.blit(MAIN_X + 6, BODY_Y + 40, ring_size, ring_size, ring_rgb)

        rx = MAIN_X + 238
        pw, _ = draw_scaled_text(c, rx, BODY_Y + 52, str(pct), "title", 64.0, INK, BG)
        pct_f = c.font("title")
        c.text(rx + pw + 4, _baseline(BODY_Y + 78, 36, pct_f), "%", pct_f, INK_3, BG)

        if st.estimated_time > st.print_duration:
            rem = st.estimated_time - st.print_duration
        elif st.progress > 0.01 and st.print_duration > 0:
            rem = st.print_duration * (1.0 - st.progress) / st.progress
        else:
            rem = 0.0
        body_f = c.font("body_semibold")
        body_r = c.font("body")
        time_left = f"{_fmt_duration(rem)} left" if rem > 0 else f"Elapsed {_fmt_duration(st.print_duration)}"
        w_left = c.text(rx, _baseline(BODY_Y + 132, 26, body_f), time_left, body_f, INK, BG)
        if rem > 0:
            c.text(rx + w_left, _baseline(BODY_Y + 132, 26, body_r), f" · done at {_fmt_eta(rem)}", body_r, INK_2, BG)

        layer_text = (f"Layer {st.current_layer} of {st.total_layers} · {st.speed_pct}% speed"
                      if st.total_layers else f"{st.speed_pct}% speed · {st.flow_pct}% flow")
        c.text(rx, _baseline(BODY_Y + 164, 24, c.font("note")), layer_text, c.font("note"), INK_2, BG)

        # Feeding filament chip
        active = next((s for s in st.slots if s.active), None)
        chip_text = (f"{active.material} {active.color_name} · Slot {active.slot}".strip()
                     if active and active.loaded else "External spool")
        chip_f = c.font("chip")
        chip_w = min(MAIN_R - rx, 48 + chip_f.measure(chip_text))
        chip_y = BODY_Y + 202
        c.round_rect(rx, chip_y, chip_w, 42, 21, SURFACE_2, BUTTON_LINE)
        swatch_col = _parse_hex_color(active.color_hex) if active and active.loaded else INK_3
        draw_circle(c, rx + 21, chip_y + 21, 9, swatch_col, border=mix(INK, swatch_col, 0.3), border_w=1.5)
        c.text(rx + 38, _baseline(chip_y, 42, chip_f), chip_text, chip_f, INK, SURFACE_2, clip=rx + chip_w - 12)

        # Bottom 3 controls
        bw = (MAIN_W - 24) / 3.0
        is_paused = st.print_state == "paused"
        self._draw_button(c, "print:pause", MAIN_X, BOTTOM_Y, bw, BOTTOM_H,
                          "Resume" if is_paused else "Pause",
                          icon="play" if is_paused else "pause",
                          kind="primary" if is_paused else "default")
        self._draw_button(c, "print:tune", MAIN_X + bw + 12, BOTTOM_Y, bw, BOTTOM_H, "Tune", icon="tune")
        hold_ratio = 0.0
        if self.pressed_button == "cancel" and self.hold_start is not None:
            hold_ratio = min(1.0, (time.monotonic() - self.hold_start) / CANCEL_HOLD_SECONDS)
        self._draw_button(c, "cancel", MAIN_X + (bw + 12) * 2, BOTTOM_Y, bw, BOTTOM_H,
                          "Cancel", icon="stop", kind="danger", sub="hold", fill_ratio=hold_ratio)

    def _draw_tune(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Tune", back=True)
        rows = (
            (
                ("nozzle", "nozzle", "Nozzle", f"{round(st.nozzle_target)}°", f"now {round(st.nozzle)}°", True),
                ("bed", "bed", "Bed", f"{round(st.bed_target)}°", f"now {round(st.bed)}°", True),
                ("chamber", "chamber", "Chamber", f"{round(st.chamber_target)}°", f"now {round(st.chamber)}°", True),
            ),
            (
                ("speed", "tune", "Speed", f"{st.speed_pct}%", "", False),
                ("flow", "drop", "Flow", f"{st.flow_pct}%", "", False),
                ("z", "move", "Z offset", f"{st.z_offset:+.3f}", "", False),
            ),
            (
                ("part", "fan", "Part fan", f"{st.part_fan}%", "", False),
                ("aux", "fan", "Aux fan", f"{st.aux_fan}%", "", False),
                ("exhaust", "fan", "Exhaust", f"{st.exhaust_fan}%", "", False),
            ),
        )
        tile_w = (MAIN_W - 20) / 3.0
        tile_h = 98
        lab_f = c.font("small")
        val_f = c.font("title_small")
        pm_f = c.font("title")
        for r_idx, row in enumerate(rows):
            ty = BODY_Y + r_idx * (tile_h + 10)
            for c_idx, (key, icon, label, val, now_s, is_temp) in enumerate(row):
                tx = MAIN_X + c_idx * (tile_w + 10)
                c.round_rect(tx, ty, tile_w, tile_h, 14, SURFACE, AMBER_BORDER if is_temp else LINE)
                c.text(tx + 12, _baseline(ty + 8, 22, lab_f), label, lab_f, INK_2, SURFACE)
                if now_s:
                    nw = lab_f.measure(now_s)
                    c.text(tx + tile_w - 12 - nw, _baseline(ty + 8, 22, lab_f), now_s, lab_f, INK_3, SURFACE)
                # Minus / Value / Plus
                by = ty + 38
                c.round_rect(tx + 10, by, 46, 46, 12, SURFACE_2, BUTTON_LINE)
                c.text(tx + 33 - pm_f.measure("–") / 2, _baseline(by, 46, pm_f), "–", pm_f, INK, SURFACE_2)
                self._btn(f"tune:{key}:-", tx + 8, by - 2, 50, 50)

                c.round_rect(tx + tile_w - 56, by, 46, 46, 12, SURFACE_2, BUTTON_LINE)
                c.text(tx + tile_w - 33 - pm_f.measure("+") / 2, _baseline(by, 46, pm_f), "+", pm_f, INK, SURFACE_2)
                self._btn(f"tune:{key}:+", tx + tile_w - 58, by - 2, 50, 50)

                vw = val_f.measure(val)
                c.text(tx + tile_w / 2 - vw / 2, _baseline(by, 46, val_f), val, val_f,
                       AMBER if is_temp else INK, SURFACE)

        # Bottom step selectors
        sy = 414
        nf = c.font("small")
        cx = float(MAIN_X)
        cx += c.text(cx, _baseline(sy, 42, nf), "Z step", nf, INK_2, BG) + 10
        for step in (0.005, 0.01, 0.05):
            lbl = f"{step:g}"
            on = abs(self.z_step - step) < 1e-6
            cw = max(56, nf.measure(lbl) + 26)
            c.round_rect(cx, sy, cw, 40, 20, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(cx + cw / 2 - nf.measure(lbl) / 2, _baseline(sy, 40, nf), lbl, nf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"zstep:{step}", cx, sy, cw, 40)
            cx += cw + 8

        rx = float(MAIN_R)
        for step in (1, 5):
            lbl = f"{step}°"
            on = self.temp_step == step
            cw = 56
            rx -= cw
            c.round_rect(rx, sy, cw, 40, 20, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(rx + cw / 2 - nf.measure(lbl) / 2, _baseline(sy, 40, nf), lbl, nf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"tstep:{step}", rx, sy, cw, 40)
            rx -= 8
        t_lbl = "Temp step"
        c.text(rx - nf.measure(t_lbl) - 4, _baseline(sy, 42, nf), t_lbl, nf, INK_2, BG)

    def _draw_files(self, c: Canvas) -> None:
        self._draw_topbar(c, "Files")
        files = self.state.files[:4]
        card_h = max(92, len(files) * 92)
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, min(370, card_h), 14, SURFACE, LINE)
        if not files:
            c.text(MAIN_X + 20, _baseline(BODY_Y + 24, 30, c.font("body")), "No G-code files found.",
                   c.font("body"), INK_2, SURFACE)
            return
        name_f = c.font("body_semibold")
        meta_f = c.font("small")
        for idx, item in enumerate(files):
            ry = BODY_Y + idx * 92
            if idx:
                c.fill(MAIN_X + 12, ry, MAIN_W - 24, 1, LINE)
            c.round_rect(MAIN_X + 14, ry + 12, 68, 68, 12, THUMB_BG, LINE)
            draw_circle(c, MAIN_X + 48, ry + 46, 17, _parse_hex_color(item.get("color", "#2F7FD8")), border=LINE)
            c.text(MAIN_X + 98, _baseline(ry + 16, 28, name_f), item["path"], name_f, INK, SURFACE,
                   clip=MAIN_R - 135)
            c.text(MAIN_X + 98, _baseline(ry + 48, 24, meta_f), item.get("meta", ""), meta_f, INK_2, SURFACE)
            date_s = item.get("date", "")
            dw = meta_f.measure(date_s)
            c.text(MAIN_R - 36 - dw, _baseline(ry, 92, meta_f), date_s, meta_f, INK_3, SURFACE)
            c.text(MAIN_R - 22, _baseline(ry, 92, name_f), "›", name_f, INK_3, SURFACE)
            self._btn(f"file:{idx}", MAIN_X, ry, MAIN_W, 92)

    def _draw_file_confirm(self, c: Canvas) -> None:
        item = self.selected_file or {"path": "", "meta": ""}
        self._draw_topbar(c, item["path"], back=True)
        c.round_rect(MAIN_X, BODY_Y + 8, 170, 170, 14, THUMB_BG, LINE)
        draw_circle(c, MAIN_X + 85, BODY_Y + 93, 44, _parse_hex_color(item.get("color", "#2F7FD8")), border=LINE)
        tx = MAIN_X + 190
        c.text(tx, _baseline(BODY_Y + 12, 26, c.font("body_semibold")), item.get("meta", ""),
               c.font("body_semibold"), INK_2, BG)
        c.round_rect(tx, BODY_Y + 50, MAIN_R - tx, 128, 14, SURFACE, LINE)
        c.text(tx + 16, _baseline(BODY_Y + 66, 26, c.font("body")), "Bed mesh: Adaptive", c.font("body"), INK, SURFACE)
        c.text(tx + 16, _baseline(BODY_Y + 102, 26, c.font("body")), "Matches current Box / spool setup",
               c.font("body"), INK_2, SURFACE)
        self._draw_button(c, "back", MAIN_X, BOTTOM_Y, 160, BOTTOM_H, "Back")
        self._draw_button(c, "file:start", MAIN_X + 174, BOTTOM_Y, MAIN_W - 174, BOTTOM_H,
                          "Start print", icon="play", kind="primary")

    def _draw_box(self, c: Canvas) -> None:
        self._draw_topbar(c, "QIDI Box")
        # Box 1 / Box 2 tabs
        boxes = sorted({s.box for s in self.state.slots}) or [1]
        if self.selected_box not in boxes:
            self.selected_box = boxes[0]
        if len(boxes) > 1:
            tx = MAIN_X
            for b in boxes:
                on = b == self.selected_box
                c.round_rect(tx, BODY_Y, 120, 38, 10, SURFACE_2 if on else SURFACE,
                             BUTTON_LINE if on else LINE)
                lbl = f"Box {b}"
                f = c.font("chip")
                c.text(tx + 60 - f.measure(lbl) / 2, _baseline(BODY_Y, 38, f), lbl, f,
                       INK if on else INK_2, SURFACE_2 if on else SURFACE)
                self._btn(f"boxtab:{b}", tx, BODY_Y, 120, 38)
                tx += 130
            cards_y = BODY_Y + 52
        else:
            cards_y = BODY_Y

        slots = [s for s in self.state.slots if s.box == self.selected_box][:4]
        sw = (MAIN_W - 36) / 4.0
        sh = 236
        for idx, slot in enumerate(slots):
            sx = MAIN_X + idx * (sw + 12)
            c.round_rect(sx, cards_y, sw, sh, 14, SURFACE, AMBER if slot.active else LINE)
            c.text(sx + 12, _baseline(cards_y + 10, 20, c.font("button_note")), str(slot.slot),
                   c.font("button_note"), INK_3, SURFACE)
            col = _parse_hex_color(slot.color_hex) if slot.loaded else None
            draw_spool(c, round(sx + sw / 2), cards_y + 84, 38, col, SURFACE)
            mat = slot.material if slot.loaded else "Empty"
            mf = c.font("body_bold")
            c.text(sx + sw / 2 - mf.measure(mat) / 2, _baseline(cards_y + 138, 26, mf), mat, mf,
                   INK if slot.loaded else INK_3, SURFACE)
            sub = slot.color_name if slot.loaded else "No spool"
            sf = c.font("small")
            c.text(sx + sw / 2 - sf.measure(sub) / 2, _baseline(cards_y + 168, 22, sf), sub, sf, INK_2, SURFACE)
            status = "LOADED" if slot.active else ("READY" if slot.loaded else "")
            if status:
                stf = c.font("button_note")
                c.text(sx + sw / 2 - stf.measure(status) / 2, _baseline(cards_y + 200, 20, stf),
                       status, stf, AMBER if slot.active else INK_3, SURFACE)

        bt, bh = self.state.box_temps.get(self.selected_box, (31, 14))
        bar_y = cards_y + sh + 16
        c.round_rect(MAIN_X, bar_y, MAIN_W, 56, 14, SURFACE, LINE)
        c.text(MAIN_X + 18, _baseline(bar_y, 56, c.font("body")),
               f"Box {self.selected_box}: {bt} °C  ·  {bh}% humidity  ·  Dryer off",
               c.font("body"), INK_2, SURFACE)

    def _draw_control(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Control")
        # Row 1: Heaters quick adjust
        tile_w = (MAIN_W - 20) / 3.0
        heaters = (
            ("nozzle", "Nozzle", st.nozzle, st.nozzle_target),
            ("bed", "Bed", st.bed, st.bed_target),
            ("chamber", "Chamber", st.chamber, st.chamber_target),
        )
        lab_f = c.font("small")
        val_f = c.font("title_small")
        pm_f = c.font("title")
        for i, (key, name, cur, tgt) in enumerate(heaters):
            tx = MAIN_X + i * (tile_w + 10)
            c.round_rect(tx, BODY_Y, tile_w, 108, 14, SURFACE, AMBER_BORDER if tgt > 0 else LINE)
            c.text(tx + 12, _baseline(BODY_Y + 10, 22, lab_f), f"{name} ({round(cur)}°)", lab_f, INK_2, SURFACE)
            by = BODY_Y + 46
            c.round_rect(tx + 10, by, 46, 46, 12, SURFACE_2, BUTTON_LINE)
            c.text(tx + 33 - pm_f.measure("–") / 2, _baseline(by, 46, pm_f), "–", pm_f, INK, SURFACE_2)
            self._btn(f"tune:{key}:-", tx + 8, by - 2, 50, 50)
            c.round_rect(tx + tile_w - 56, by, 46, 46, 12, SURFACE_2, BUTTON_LINE)
            c.text(tx + tile_w - 33 - pm_f.measure("+") / 2, _baseline(by, 46, pm_f), "+", pm_f, INK, SURFACE_2)
            self._btn(f"tune:{key}:+", tx + tile_w - 58, by - 2, 50, 50)
            val = f"{round(tgt)}°" if tgt > 0 else "Off"
            c.text(tx + tile_w / 2 - val_f.measure(val) / 2, _baseline(by, 46, val_f),
                   val, val_f, AMBER if tgt > 0 else INK_3, SURFACE)

        # Row 2: Per-axis homing
        hy = BODY_Y + 126
        c.text(MAIN_X, _baseline(hy, 20, c.font("button_note")), "HOMING", c.font("button_note"), INK_3, BG)
        bw = (MAIN_W - 36) / 4.0
        for i, (axis, label) in enumerate((("x", "Home X"), ("y", "Home Y"), ("z", "Home Z"), ("all", "Home all"))):
            self._draw_button(c, f"ctrl:home:{axis}", MAIN_X + i * (bw + 12), hy + 26, bw, 58, label,
                              kind="primary" if axis == "all" else "default")

        # Row 3: Bed Z travel (spec: Up = toward nozzle, Down = max Z - 10 mm)
        zy = hy + 104
        c.text(MAIN_X, _baseline(zy, 20, c.font("button_note")), "BED TRAVEL", c.font("button_note"), INK_3, BG)
        zw = (MAIN_W - 12) / 2.0
        self._draw_button(c, "ctrl:z_up", MAIN_X, zy + 26, zw, 58, "Bed all the way up (Z 10)")
        self._draw_button(c, "ctrl:z_down", MAIN_X + zw + 12, zy + 26, zw, 58, "Bed all the way down")

    def _draw_settings(self, c: Canvas) -> None:
        self._draw_topbar(c, "Settings")
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 212, 14, SURFACE, LINE)
        rows = (
            ("Mode", "Local Demo" if self.demo else f"Moonraker ({self.moonraker_url})"),
            ("Last compose", f"{self.last_compose_ms:.1f} ms  (diff {self.last_diff_ms:.1f} ms, fb {self.last_fb_ms:.1f} ms)"),
            ("Dirty region", f"{self.last_dirty_rects} rect(s) · {self.last_dirty_pct:.1f}% of screen"),
            ("Process RSS", f"{_process_rss_mb():.1f} MiB"),
        )
        bf = c.font("body")
        for idx, (k, v) in enumerate(rows):
            ry = BODY_Y + 12 + idx * 48
            if idx:
                c.fill(MAIN_X + 16, ry - 6, MAIN_W - 32, 1, LINE)
            c.text(MAIN_X + 18, _baseline(ry, 36, bf), k, bf, INK_2, SURFACE)
            c.text(MAIN_X + 200, _baseline(ry, 36, bf), v, bf, INK, SURFACE, clip=MAIN_R - 18)

        if self.demo:
            dy = BODY_Y + 232
            c.text(MAIN_X, _baseline(dy, 20, c.font("button_note")), "DEMO SCENARIO", c.font("button_note"), INK_3, BG)
            bw = (MAIN_W - 36) / 4.0
            for i, (sc, lbl) in enumerate((("idle", "Idle"), ("printing", "Printing"), ("paused", "Paused"), ("error", "Klipper error"))):
                self._draw_button(c, f"demo:{sc}", MAIN_X + i * (bw + 12), dy + 28, bw, 56, lbl,
                                  kind="active" if self.demo_scenario == sc else "default")

    def _draw_klipper_error(self, c: Canvas) -> None:
        c.fill(0, 0, WIDTH, HEIGHT, BG)
        draw_icon(c, "warn", 56, 56, 38, PINK)
        c.text(88, _baseline(36, 40, c.font("title")), "Klipper stopped", c.font("title"), INK, BG)
        c.round_rect(36, 104, WIDTH - 72, 260, 14, SURFACE, CRIMSON)
        bf = c.font("body")
        lines = wrap([(self.state.state_message or "Klipper reported an error.", bf, INK, 0.0)], WIDTH - 112)
        for i, line in enumerate(lines[:7]):
            y = 128 + i * 28
            for offset, text, font, color, spacing in line:
                c.text(56 + offset, _baseline(y, 26, font), text, font, color, SURFACE, spacing)
        self._draw_button(c, "firmware_restart", 36, 392, WIDTH - 72, 62, "Firmware restart", kind="primary")

    def _draw_toast(self, c: Canvas, text: str) -> None:
        f = c.font("chip")
        tw = min(MAIN_W - 40, f.measure(text) + 34)
        tx = MAIN_X + (MAIN_W - tw) / 2.0
        ty = BOTTOM_Y - 48
        c.round_rect(tx, ty, tw, 38, 19, SURFACE_2, AMBER)
        c.text(tx + tw / 2 - f.measure(text) / 2, _baseline(ty, 38, f), text, f, AMBER, SURFACE_2,
               clip=tx + tw - 12)


# ---- Local browser simulator (--web) ---------------------------------------------------------------------------------

SIMULATOR_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Valve Oil Touchscreen Simulator (800×480)</title>
<style>
  * { box-sizing: border-box; user-select: none; -webkit-user-select: none; }
  body { margin: 0; background: #05070a; color: #f0f0f0; font-family: system-ui, -apple-system, sans-serif;
         display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: 100vh; gap: 14px; }
  .bar { width: 800px; display: flex; align-items: center; gap: 10px; font-size: 13px; color: #a3adba; flex-wrap: wrap; }
  .pill { background: #161c25; border: 1px solid #2b3440; border-radius: 8px; padding: 5px 10px; }
  button { background: #1d2530; border: 1px solid #3a4553; color: #f0f0f0; border-radius: 8px; padding: 6px 11px;
           cursor: pointer; font-weight: 600; font-size: 13px; }
  button:hover { border-color: #f2b05a; color: #f2b05a; }
  button.on { background: rgba(242,176,90,0.16); border-color: #f2b05a; color: #f2b05a; }
  .bezel { padding: 14px; background: #11161f; border: 1px solid #2b3440; border-radius: 16px;
           box-shadow: 0 24px 60px rgba(0,0,0,0.65); }
  #screen { width: 800px; height: 480px; display: block; border-radius: 4px; cursor: pointer; touch-action: none; }
</style>
</head>
<body>
  <div class="bar">
    <strong style="color:#f2b05a">Valve Oil Touchscreen (800×480)</strong>
    <span class="pill" id="stats">Loading…</span>
    <span style="flex:1"></span>
    <span id="demo-bar" style="display:none;gap:6px">
      <button onclick="setDemo('idle')">Idle</button>
      <button onclick="setDemo('printing')">Printing</button>
      <button onclick="setDemo('paused')">Paused</button>
      <button onclick="setDemo('error')">Klipper Stop</button>
    </span>
  </div>
  <div class="bezel">
    <img id="screen" src="/frame.png" width="800" height="480" draggable="false" alt="Touchscreen canvas">
  </div>
<script>
const img = document.getElementById('screen');
const stats = document.getElementById('stats');
const demoBar = document.getElementById('demo-bar');
let lastSeq = -1;
let down = false;

function coords(e) {
  const r = img.getBoundingClientRect();
  return {
    x: Math.max(0, Math.min(799, Math.round((e.clientX - r.left) * 800 / r.width))),
    y: Math.max(0, Math.min(479, Math.round((e.clientY - r.top) * 480 / r.height))),
  };
}
async function sendTouch(action, e) {
  const pt = coords(e);
  await fetch('/touch', { method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ action, x: pt.x, y: pt.y }) });
  poll();
}
img.addEventListener('pointerdown', (e) => { e.preventDefault(); down = true; img.setPointerCapture(e.pointerId); sendTouch('press', e); });
img.addEventListener('pointerup', (e) => { if (!down) return; down = false; sendTouch('release', e); });
img.addEventListener('pointercancel', (e) => { if (!down) return; down = false; sendTouch('release', e); });

async function setDemo(scenario) {
  await fetch('/demo', { method: 'POST', headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ scenario }) });
  poll();
}
async function poll() {
  try {
    const r = await fetch('/state');
    const s = await r.json();
    if (s.demo) demoBar.style.display = 'inline-flex';
    stats.textContent = `compose ${s.compose_ms.toFixed(1)} ms · diff ${s.diff_ms.toFixed(1)} ms · ` +
                        `dirty ${s.dirty_pct.toFixed(1)}% (${s.dirty_rects}) · RSS ${s.rss_mb.toFixed(1)} MiB`;
    if (s.seq !== lastSeq) {
      lastSeq = s.seq;
      img.src = `/frame.png?seq=${s.seq}`;
    }
  } catch (_) {}
}
setInterval(poll, 100);
poll();
</script>
</body>
</html>
"""


def run_web_simulator(app: TouchscreenApp, host: str, port: int) -> None:
    def ticker():
        last_min = time.strftime("%H:%M")
        while True:
            time.sleep(0.05)
            cur_min = time.strftime("%H:%M")
            if cur_min != last_min:
                last_min = cur_min
                with app.lock:
                    app.dirty = True
            app.tick()
            if app.dirty:
                app.render_now()

    threading.Thread(target=ticker, name="ui-ticker", daemon=True).start()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send(self, code: int, ctype: str, body: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/":
                self._send(200, "text/html; charset=utf-8", SIMULATOR_HTML.encode("utf-8"))
            elif path == "/frame.png":
                with app.lock:
                    png = encode_png(WIDTH, HEIGHT, bytes(app.canvas.pixels))
                self._send(200, "image/png", png)
            elif path == "/state":
                with app.lock:
                    payload = {
                        "seq": app.frame_seq,
                        "compose_ms": app.last_compose_ms,
                        "diff_ms": app.last_diff_ms,
                        "dirty_rects": app.last_dirty_rects,
                        "dirty_pct": app.last_dirty_pct,
                        "rss_mb": _process_rss_mb(),
                        "demo": app.demo,
                        "scenario": app.demo_scenario,
                    }
                self._send(200, "application/json", json.dumps(payload).encode("utf-8"))
            else:
                self._send(404, "text/plain", b"not found")

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            path = urllib.parse.urlparse(self.path).path
            if path == "/touch":
                app.handle_touch(str(body.get("action")), int(body.get("x", 0)), int(body.get("y", 0)))
                app.render_now()
                self._send(200, "application/json", b'{"ok":true}')
            elif path == "/demo" and app.demo:
                app.set_demo_scenario(str(body.get("scenario") or "idle"))
                self._send(200, "application/json", b'{"ok":true}')
            else:
                self._send(404, "text/plain", b"not found")

    server = http.server.ThreadingHTTPServer((host, port), Handler)
    print(f"Valve Oil touchscreen simulator listening on http://{host}:{port} "
          f"({'demo: ' + app.demo_scenario if app.demo else 'moonraker: ' + app.moonraker_url})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ---- Printer framebuffer loop ----------------------------------------------------------------------------------------

def run_framebuffer(app: TouchscreenApp, device: str) -> None:
    panel = touch_ui.Panel.open(device)
    try:
        update_screen.light(lambda cmd: subprocess.run(cmd, check=False, capture_output=True))
    except Exception:
        pass
    touch = None
    path = touch_ui.find_touchscreen()
    if path is not None:
        try:
            touch = touch_ui.Touch(path, panel.geometry)
        except OSError as exc:
            print(f"Warning: touchscreen input unavailable ({exc})", file=sys.stderr)
    try:
        app.prev_pixels = None
        app.render_now(panel)
        last_min = time.strftime("%H:%M")
        while True:
            timeout = 0.05 if app.pressed_button == "cancel" else 0.25
            if touch is not None:
                ready, _, _ = select.select([touch.fd], [], [], timeout)
                if ready:
                    for action, x, y in touch.events():
                        app.handle_touch(action, x, y)
            else:
                time.sleep(timeout)
            cur_min = time.strftime("%H:%M")
            if cur_min != last_min:
                last_min = cur_min
                with app.lock:
                    app.dirty = True
            app.tick()
            if app.dirty:
                app.render_now(panel)
    except KeyboardInterrupt:
        pass
    finally:
        if touch is not None:
            touch.close()
        panel.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Valve Oil touchscreen app prototype.")
    parser.add_argument("--web", type=int, metavar="PORT", help="Run local browser simulator on PORT (e.g. 8766)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address for --web (default 127.0.0.1)")
    parser.add_argument("--demo", action="store_true", help="Use built-in simulated printer states")
    parser.add_argument("--scenario", default="idle", choices=("idle", "printing", "paused", "error"),
                        help="Starting demo scenario when --demo is set")
    parser.add_argument("--moonraker", default="http://127.0.0.1:7125",
                        help="Moonraker HTTP base URL (default http://127.0.0.1:7125)")
    parser.add_argument("--fb", default=update_screen.FRAMEBUFFER, help="Framebuffer device when running on printer")
    args = parser.parse_args(argv)

    app = TouchscreenApp(demo=args.demo, moonraker_url=args.moonraker, scenario=args.scenario)
    try:
        if args.web:
            run_web_simulator(app, args.host, args.web)
        else:
            run_framebuffer(app, args.fb)
    finally:
        if app.client is not None:
            app.client.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
