#!/usr/bin/env python3
"""Valve Oil live touchscreen app built on touch_canvas.py and touch_ui.py.

Matches openspec/changes/add-valve-oil-touchscreen/screens.html (800x480, 80 px left rail,
Montserrat glyphs from touch-ui.bin) so the exact same code runs locally in a browser
simulator (--web) and directly on the printer's framebuffer (/dev/fb0).

Examples:
    # Local browser simulator pointed at your live printer (or fake-moonraker on localhost:7125):
    python3 -m installer.system.vo_touchscreen --web 8766 --moonraker http://192.168.50.12:7125

    # Live printer framebuffer + Goodix touch (use moonraker-env Python for Pillow thumbnails):
    sudo /home/qidi/moonraker-env/bin/python3 -m installer.system.vo_touchscreen
"""
from __future__ import annotations

import argparse
import base64
import http.server
import io
import json
import math
import os
import queue
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

try:
    from PIL import Image, ImageChops, ImageDraw
except ImportError:
    Image = None
    ImageChops = None
    ImageDraw = None

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from installer.runtime import touch_ui, update_screen  # noqa: E402
from installer.runtime.touch_canvas import (  # noqa: E402
    AMBER,
    BG,
    BUTTON_LINE,
    CRIMSON,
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

# Palette additions from screens.html
@lru_cache(maxsize=256)
def _round_rect_corner_table(
    radius: int,
    fill: tuple[int, int, int],
    edge: tuple[int, int, int],
    has_border: bool,
) -> tuple[tuple[int, tuple[tuple[int, bytes | None, float, float, float, float], ...]], ...]:
    """Precomputed anti-aliased corner spans & pixel blends for FastCanvas.round_rect."""
    fr, fg, fb = fill
    er, eg, eb = edge
    r = float(radius)
    rows = []
    for dy in range(radius):
        oy = r - (dy + 0.5)
        solid_inset = radius
        aa = []
        for dx in range(radius):
            ox = r - (dx + 0.5)
            d = math.hypot(ox, oy)
            outer = r + 0.5 - d
            if outer <= 0.0:
                continue
            if outer > 1.0:
                outer = 1.0
            if has_border:
                inner = (r - 0.5) - d
                if inner < 0.0:
                    inner = 0.0
                elif inner > 1.0:
                    inner = 1.0
                if inner >= 1.0:
                    solid_inset = dx
                    break
                ec = outer - inner
            else:
                if outer >= 1.0:
                    solid_inset = dx
                    break
                inner = outer
                ec = 0.0
            sr = fr * inner + er * ec
            sg = fg * inner + eg * ec
            sb = fb * inner + eb * ec
            if outer >= 0.999:
                col3 = bytes((
                    max(0, min(255, int(sr + 0.5))),
                    max(0, min(255, int(sg + 0.5))),
                    max(0, min(255, int(sb + 0.5))),
                ))
                aa.append((dx, col3, 0.0, 0.0, 0.0, 0.0))
            else:
                aa.append((dx, None, sr, sg, sb, 1.0 - outer))
        rows.append((solid_inset, tuple(aa)))
    return tuple(rows)


class FastCanvas(Canvas):
    """Canvas with cached corner geometry for responsive ARM framebuffer redraws."""

    def round_rect(
        self,
        x: float,
        y: float,
        w: float,
        h: float,
        radius: int,
        fill,
        border=None,
        gradient: tuple | None = None,
    ) -> None:
        if gradient is not None:
            super().round_rect(x, y, w, h, radius, fill, border, gradient)
            return
        x0, y0 = round(x), round(y)
        x1, y1 = round(x + w), round(y + h)
        width, height = x1 - x0, y1 - y0
        if width <= 0 or height <= 0:
            return
        radius = max(0, min(int(radius), width // 2, height // 2))
        has_border = border is not None
        edge = border if has_border else fill
        fill_b = bytes(fill)
        edge_b = bytes(edge)
        fill_row = fill_b * width
        edge_row = edge_b * width if has_border else fill_row
        if has_border:
            mid_row = (edge_b + fill_row[3:-3] + edge_b) if width > 2 else edge_row
        else:
            mid_row = fill_row

        px = self.pixels
        sw, sh = self.width, self.height
        stride = sw * 3

        if radius == 0:
            left = max(x0, 0)
            right = min(x1, sw)
            if right <= left:
                return
            src_a = (left - x0) * 3
            src_b = (right - x0) * 3
            for row in range(height):
                yy = y0 + row
                if 0 <= yy < sh:
                    src = edge_row if (has_border and (row == 0 or row == height - 1)) else mid_row
                    off = yy * stride + left * 3
                    px[off:off + (src_b - src_a)] = src[src_a:src_b]
            return

        # Middle rows (no corner clipping)
        mid_top = max(y0 + radius, 0)
        mid_bot = min(y1 - radius, sh)
        if mid_bot > mid_top:
            left = max(x0, 0)
            right = min(x1, sw)
            if right > left:
                src_slice = mid_row[(left - x0) * 3:(right - x0) * 3]
                span = len(src_slice)
                off = mid_top * stride + left * 3
                for _ in range(mid_bot - mid_top):
                    px[off:off + span] = src_slice
                    off += stride

        # Top & bottom rounded corner bands
        table = _round_rect_corner_table(radius, tuple(fill), tuple(edge), has_border)
        for dy, (inset, aa_list) in enumerate(table):
            row_src = edge_row if (has_border and dy == 0) else fill_row
            sl = max(x0 + inset, 0)
            sr = min(x1 - inset, sw)
            has_span = sr > sl
            span_bytes = row_src[:(sr - sl) * 3] if has_span else b""
            span_len = len(span_bytes)

            for yy in (y0 + dy, y1 - 1 - dy):
                if not 0 <= yy < sh:
                    continue
                row_off = yy * stride
                if has_span:
                    off = row_off + sl * 3
                    px[off:off + span_len] = span_bytes
                for dx, col3, r_s, g_s, b_s, inv in aa_list:
                    lx = x0 + dx
                    rx = x1 - 1 - dx
                    if 0 <= lx < sw:
                        o = row_off + lx * 3
                        if col3 is not None:
                            px[o:o + 3] = col3
                        else:
                            px[o] = int(r_s + px[o] * inv + 0.5)
                            px[o + 1] = int(g_s + px[o + 1] * inv + 0.5)
                            px[o + 2] = int(b_s + px[o + 2] * inv + 0.5)
                    if rx != lx and 0 <= rx < sw:
                        o = row_off + rx * 3
                        if col3 is not None:
                            px[o:o + 3] = col3
                        else:
                            px[o] = int(r_s + px[o] * inv + 0.5)
                            px[o + 1] = int(g_s + px[o + 1] * inv + 0.5)
                            px[o + 2] = int(b_s + px[o + 2] * inv + 0.5)


RAIL = (0x09, 0x0C, 0x11)
ACCENT_FILL = AMBER
AMBER_TINT = mix(AMBER, BG, 0.14)
AMBER_TINT_RAIL = mix(AMBER, RAIL, 0.14)
AMBER_BORDER = mix(AMBER, SURFACE, 0.55)

_DEFAULT_AMBER = AMBER
_DEFAULT_ACCENT_FILL = ACCENT_FILL
_DEFAULT_AMBER_TINT = AMBER_TINT
_DEFAULT_AMBER_TINT_RAIL = AMBER_TINT_RAIL
_DEFAULT_AMBER_BORDER = AMBER_BORDER
_DEFAULT_PRIMARY_INK = PRIMARY_INK

_IDENTITY_DARK_BGS = (
    (0x0B, 0x0F, 0x15),
    (0x0D, 0x11, 0x17),
    (0x16, 0x1C, 0x25),
    (0x1D, 0x25, 0x30),
    (0x25, 0x30, 0x40),
)
_IDENTITY_DARK_INK = (0x14, 0x10, 0x0A)
_IDENTITY_WHITE = (0xFF, 0xFF, 0xFF)
_IDENTITY_BLACK = (0x00, 0x00, 0x00)
_IDENTITY_ICON_MAX_BYTES = 64 * 1024


def _identity_norm_hex(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    v = value.strip().lower()
    if re.fullmatch(r"#[0-9a-f]{6}", v):
        return v
    if re.fullmatch(r"#[0-9a-f]{3}", v):
        return f"#{v[1]*2}{v[2]*2}{v[3]*2}"
    return None


def _rgb_to_hsl(rgb: tuple[float, float, float]) -> tuple[float, float, float]:
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2.0
    d = mx - mn
    if d == 0.0:
        return (0.0, 0.0, l)
    s = d / (1.0 - abs(2.0 * l - 1.0))
    if mx == r:
        h = ((g - b) / d + 6.0) % 6.0
    elif mx == g:
        h = (b - r) / d + 2.0
    else:
        h = (r - g) / d + 4.0
    return (h * 60.0, s, l)


def _hsl_to_rgb(hsl: tuple[float, float, float]) -> tuple[int, int, int]:
    h, s, l = hsl
    c = (1.0 - abs(2.0 * l - 1.0)) * s
    x = c * (1.0 - abs(((h / 60.0) % 2.0) - 1.0))
    m = l - c / 2.0
    if h < 60.0:
        r, g, b = c, x, 0.0
    elif h < 120.0:
        r, g, b = x, c, 0.0
    elif h < 180.0:
        r, g, b = 0.0, c, x
    elif h < 240.0:
        r, g, b = 0.0, x, c
    elif h < 300.0:
        r, g, b = x, 0.0, c
    else:
        r, g, b = c, 0.0, x
    return (
        max(0, min(255, round((r + m) * 255.0))),
        max(0, min(255, round((g + m) * 255.0))),
        max(0, min(255, round((b + m) * 255.0))),
    )


def _rel_luminance(rgb: tuple[int, int, int]) -> float:
    vals = []
    for v in rgb:
        s = v / 255.0
        vals.append(s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4)
    return 0.2126 * vals[0] + 0.7152 * vals[1] + 0.0722 * vals[2]


def _wcag_contrast(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    la, lb = _rel_luminance(a), _rel_luminance(b)
    hi, lo = (la, lb) if la >= lb else (lb, la)
    return (hi + 0.05) / (lo + 0.05)


def _identity_dark_palette(color_hex: str | None) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
    """Port of Valve Oil UI identity.ts accentVars(color, 'dark').
    Returns (accent_fill, accent_ink, accent_tint, accent_tint_rail, accent_border, on_accent)."""
    norm = _identity_norm_hex(color_hex)
    if not norm:
        return (
            _DEFAULT_ACCENT_FILL,
            _DEFAULT_AMBER,
            _DEFAULT_AMBER_TINT,
            _DEFAULT_AMBER_TINT_RAIL,
            _DEFAULT_AMBER_BORDER,
            _DEFAULT_PRIMARY_INK,
        )
    c = (int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16))
    h, s, l = _rgb_to_hsl(c)
    behind = list(_IDENTITY_DARK_BGS) + [mix(c, bg, 0.14) for bg in _IDENTITY_DARK_BGS]

    def reads(t: float) -> bool:
        cand = _hsl_to_rgb((h, s, l + (1.0 - l) * t))
        return all(_wcag_contrast(cand, bg) >= 4.5 for bg in behind)

    if reads(0.0):
        hi = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(24):
            mid = (lo + hi) * 0.5
            if reads(mid):
                hi = mid
            else:
                lo = mid
    accent_ink = _hsl_to_rgb((h, s, l + (1.0 - l) * hi))
    best_on = _IDENTITY_DARK_INK if _wcag_contrast(c, _IDENTITY_DARK_INK) >= _wcag_contrast(c, _IDENTITY_WHITE) else _IDENTITY_WHITE
    on_accent = best_on if _wcag_contrast(c, best_on) >= 4.5 else _IDENTITY_BLACK
    return (
        c,
        accent_ink,
        mix(c, BG, 0.14),
        mix(c, RAIL, 0.14),
        mix(c, SURFACE, 0.55),
        on_accent,
    )


def _apply_identity_palette(color_hex: str | None) -> None:
    global AMBER, ACCENT_FILL, AMBER_TINT, AMBER_TINT_RAIL, AMBER_BORDER, PRIMARY_INK
    ACCENT_FILL, AMBER, AMBER_TINT, AMBER_TINT_RAIL, AMBER_BORDER, PRIMARY_INK = _identity_dark_palette(color_hex)
    for fn_name in ("_round_rect_corner_table", "_progress_ring_rgb", "_rail_mark_rgb"):
        fn = globals().get(fn_name)
        if fn is not None and hasattr(fn, "cache_clear"):
            fn.cache_clear()


def _read_local_package_version() -> str:
    for candidate in (
        REPO_ROOT / "installer" / "package.yaml",
        Path("/home/qidi/valve-oil/installer/package.yaml"),
    ):
        try:
            raw = candidate.read_text(encoding="utf-8")
            m = re.search(r'^\s*version:\s*["\']?([^"\'\s#]+)', raw, flags=re.MULTILINE)
            if m:
                return m.group(1).strip()
        except OSError:
            pass
    return ""


def _short_version(ver: str) -> str:
    v = (ver or "").strip()
    if "+sideload." in v:
        return v.split("+sideload.", 1)[0] + "+dev"
    return v


def _is_valid_svg_icon(svg: object) -> bool:
    if not isinstance(svg, str):
        return False
    if len(svg.encode("utf-8")) > _IDENTITY_ICON_MAX_BYTES:
        return False
    if "<!ENTITY" in svg.upper():
        return False
    body = svg.lstrip("\ufeff")
    body = re.sub(r"^\s*<\?xml[^>]*\?>", "", body)
    body = re.sub(r"^(\s*<!--[\s\S]*?-->)+", "", body)
    body = re.sub(r"^\s*<!DOCTYPE\s+svg[^>\[]*>", "", body, flags=re.IGNORECASE)
    body = re.sub(r"^(\s*<!--[\s\S]*?-->)+", "", body)
    body = body.strip()
    return bool(re.match(r"^<svg[\s>/]", body) and re.search(r"(?:</svg\s*>|/>)\s*$", body))


_SVG_NAMED_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "orange": (255, 165, 0), "purple": (128, 0, 128), "pink": (255, 192, 203),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255), "teal": (0, 128, 128),
    "gray": (128, 128, 128), "grey": (128, 128, 128), "silver": (192, 192, 192),
    "gold": (255, 215, 0), "amber": (242, 176, 90), "lime": (0, 255, 0),
    "navy": (0, 0, 128), "maroon": (128, 0, 0), "olive": (128, 128, 0),
    "coral": (255, 127, 80), "crimson": (220, 20, 60), "indigo": (75, 0, 130),
    "violet": (238, 130, 238), "brown": (165, 42, 42), "slategray": (112, 128, 144),
    "darkgray": (169, 169, 169), "lightgray": (211, 211, 211),
}


def _svg_parse_color(raw: str | None, current: tuple[int, int, int]) -> tuple[int, int, int, int] | None:
    if not raw:
        return None
    s = raw.strip().lower()
    if not s or s in ("none", "transparent") or s.startswith("url("):
        return None
    if s == "currentcolor":
        return (*current, 255)
    if s in _SVG_NAMED_COLORS:
        return (*_SVG_NAMED_COLORS[s], 255)
    if s.startswith("#"):
        hx = s[1:]
        if len(hx) == 3 and all(ch in "0123456789abcdef" for ch in hx):
            return (int(hx[0]*2, 16), int(hx[1]*2, 16), int(hx[2]*2, 16), 255)
        if len(hx) == 6 and all(ch in "0123456789abcdef" for ch in hx):
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 255)
        if len(hx) == 8 and all(ch in "0123456789abcdef" for ch in hx):
            return (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), int(hx[6:8], 16))
    m = re.match(r"rgba?\(\s*([\d.]+%?)\s*[,\s]\s*([\d.]+%?)\s*[,\s]\s*([\d.]+%?)(?:\s*[,/]\s*([\d.]+%?))?\s*\)", s)
    if m:
        def _ch(v: str) -> int:
            return max(0, min(255, round(float(v[:-1]) * 2.55))) if v.endswith("%") else max(0, min(255, round(float(v))))
        a = 255
        if m.group(4):
            av = m.group(4)
            a = max(0, min(255, round(float(av[:-1]) * 2.55))) if av.endswith("%") else max(0, min(255, round(float(av) * 255.0)))
        return (_ch(m.group(1)), _ch(m.group(2)), _ch(m.group(3)), a)
    return None


def _svg_num(val: str | None, default: float = 0.0) -> float:
    if not val:
        return default
    m = re.match(r"\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)", str(val))
    return float(m.group(1)) if m else default


def _svg_mat_mul(m1: tuple[float, ...], m2: tuple[float, ...]) -> tuple[float, ...]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _svg_parse_transform(tstr: str | None) -> tuple[float, ...]:
    mat = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not tstr:
        return mat
    for name, args_s in re.findall(r"([a-zA-Z]+)\s*\(([^)]*)\)", tstr):
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", args_s)]
        op = None
        if name == "translate" and nums:
            op = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif name == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            op = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and nums:
            ang = math.radians(nums[0])
            ca, sa = math.cos(ang), math.sin(ang)
            rot = (ca, sa, -sa, ca, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                op = _svg_mat_mul(_svg_mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), rot), (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                op = rot
        elif name == "matrix" and len(nums) >= 6:
            op = tuple(nums[:6])
        if op is not None:
            mat = _svg_mat_mul(mat, op)
    return mat


def _svg_arc_points(x1: float, y1: float, rx: float, ry: float, phi_deg: float,
                    large_arc: int, sweep: int, x2: float, y2: float) -> list[tuple[float, float]]:
    if rx == 0 or ry == 0 or (abs(x1 - x2) < 1e-9 and abs(y1 - y2) < 1e-9):
        return [(x2, y2)]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi_deg % 360.0)
    cp, sp = math.cos(phi), math.sin(phi)
    dx2, dy2 = (x1 - x2) * 0.5, (y1 - y2) * 0.5
    x1p = cp * dx2 + sp * dy2
    y1p = -sp * dx2 + cp * dy2
    lam = (x1p * x1p) / (rx * rx) + (y1p * y1p) / (ry * ry)
    if lam > 1.0:
        s = math.sqrt(lam)
        rx *= s
        ry *= s
    num = max(0.0, rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p)
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = math.sqrt(num / den) if den > 1e-12 else 0.0
    if large_arc == sweep:
        coef = -coef
    cxp = coef * (rx * y1p / ry)
    cyp = coef * (-ry * x1p / rx)
    cx = cp * cxp - sp * cyp + (x1 + x2) * 0.5
    cy = sp * cxp + cp * cyp + (y1 + y2) * 0.5

    def _ang(ux: float, uy: float, vx: float, vy: float) -> float:
        dot = ux * vx + uy * vy
        mag = math.hypot(ux, uy) * math.hypot(vx, vy)
        val = max(-1.0, min(1.0, dot / mag)) if mag > 1e-12 else 1.0
        a = math.acos(val)
        return -a if (ux * vy - uy * vx) < 0 else a

    vx1, vy1 = (x1p - cxp) / rx, (y1p - cyp) / ry
    vx2, vy2 = (-x1p - cxp) / rx, (-y1p - cyp) / ry
    theta1 = _ang(1.0, 0.0, vx1, vy1)
    dtheta = _ang(vx1, vy1, vx2, vy2)
    if not sweep and dtheta > 0:
        dtheta -= 2.0 * math.pi
    elif sweep and dtheta < 0:
        dtheta += 2.0 * math.pi
    steps = max(4, min(32, int(abs(dtheta) / (math.pi / 12.0)) + 2))
    pts = []
    for i in range(1, steps + 1):
        t = theta1 + dtheta * (i / steps)
        ct, st = math.cos(t), math.sin(t)
        pts.append((cp * rx * ct - sp * ry * st + cx, sp * rx * ct + cp * ry * st + cy))
    return pts


def _svg_parse_path(d: str) -> list[tuple[list[tuple[float, float]], bool]]:
    tokens = re.findall(r"[MmZzLlHhVvCcSsQqTtAa]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", d)
    subpaths: list[tuple[list[tuple[float, float]], bool]] = []
    cur: list[tuple[float, float]] = []
    cx = cy = sx = sy = 0.0
    last_ctrl = None
    last_cmd = ""
    i = 0
    cmd = ""
    while i < len(tokens):
        tok = tokens[i]
        if tok.isalpha():
            cmd = tok
            i += 1
            if cmd in ("Z", "z"):
                if cur:
                    subpaths.append((cur, True))
                    cur = []
                cx, cy = sx, sy
                last_ctrl = None
                last_cmd = cmd
                continue
        if not cmd:
            break
        rel = cmd.islower()
        up = cmd.upper()

        def _f() -> float:
            nonlocal i
            v = float(tokens[i])
            i += 1
            return v

        try:
            if up == "M":
                x, y = _f(), _f()
                if rel:
                    x, y = cx + x, cy + y
                if cur:
                    subpaths.append((cur, False))
                cur = [(x, y)]
                cx = sx = x
                cy = sy = y
                last_ctrl = None
                cmd = "l" if rel else "L"
            elif up == "L":
                x, y = _f(), _f()
                if rel:
                    x, y = cx + x, cy + y
                cur.append((x, y))
                cx, cy = x, y
                last_ctrl = None
            elif up == "H":
                x = _f()
                if rel:
                    x += cx
                cur.append((x, cy))
                cx = x
                last_ctrl = None
            elif up == "V":
                y = _f()
                if rel:
                    y += cy
                cur.append((cx, y))
                cy = y
                last_ctrl = None
            elif up == "C":
                x1, y1, x2, y2, x, y = _f(), _f(), _f(), _f(), _f(), _f()
                if rel:
                    x1, y1, x2, y2, x, y = cx + x1, cy + y1, cx + x2, cy + y2, cx + x, cy + y
                for k in range(1, 13):
                    t = k / 12.0
                    mt = 1.0 - t
                    cur.append((
                        mt**3 * cx + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x,
                        mt**3 * cy + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y,
                    ))
                last_ctrl = (x2, y2)
                cx, cy = x, y
            elif up == "S":
                x2, y2, x, y = _f(), _f(), _f(), _f()
                if rel:
                    x2, y2, x, y = cx + x2, cy + y2, cx + x, cy + y
                if last_cmd in ("C", "c", "S", "s") and last_ctrl is not None:
                    x1, y1 = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
                else:
                    x1, y1 = cx, cy
                for k in range(1, 13):
                    t = k / 12.0
                    mt = 1.0 - t
                    cur.append((
                        mt**3 * cx + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x,
                        mt**3 * cy + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y,
                    ))
                last_ctrl = (x2, y2)
                cx, cy = x, y
            elif up == "Q":
                x1, y1, x, y = _f(), _f(), _f(), _f()
                if rel:
                    x1, y1, x, y = cx + x1, cy + y1, cx + x, cy + y
                for k in range(1, 11):
                    t = k / 10.0
                    mt = 1.0 - t
                    cur.append((
                        mt * mt * cx + 2 * mt * t * x1 + t * t * x,
                        mt * mt * cy + 2 * mt * t * y1 + t * t * y,
                    ))
                last_ctrl = (x1, y1)
                cx, cy = x, y
            elif up == "T":
                x, y = _f(), _f()
                if rel:
                    x, y = cx + x, cy + y
                if last_cmd in ("Q", "q", "T", "t") and last_ctrl is not None:
                    x1, y1 = 2 * cx - last_ctrl[0], 2 * cy - last_ctrl[1]
                else:
                    x1, y1 = cx, cy
                for k in range(1, 11):
                    t = k / 10.0
                    mt = 1.0 - t
                    cur.append((
                        mt * mt * cx + 2 * mt * t * x1 + t * t * x,
                        mt * mt * cy + 2 * mt * t * y1 + t * t * y,
                    ))
                last_ctrl = (x1, y1)
                cx, cy = x, y
            elif up == "A":
                rx, ry, rot, la, sw, x, y = _f(), _f(), _f(), int(_f()), int(_f()), _f(), _f()
                if rel:
                    x, y = cx + x, cy + y
                cur.extend(_svg_arc_points(cx, cy, rx, ry, rot, la, sw, x, y))
                cx, cy = x, y
                last_ctrl = None
            else:
                break
        except (IndexError, ValueError):
            break
        last_cmd = cmd
    if cur:
        subpaths.append((cur, False))
    return subpaths


@lru_cache(maxsize=12)
def _render_svg_icon_rgb(svg_text: str, max_w: int, max_h: int, bg: tuple[int, int, int]) -> tuple[int, int, bytes] | None:
    if Image is None or ImageDraw is None or not _is_valid_svg_icon(svg_text):
        return None
    try:
        root = ET.fromstring(svg_text.lstrip("\ufeff"))
    except Exception:
        return None
    if root.tag.split("}")[-1].lower() != "svg":
        return None

    vb = root.attrib.get("viewBox") or root.attrib.get("viewbox")
    if vb:
        nums = [float(x) for x in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", vb)]
        vx, vy, vw, vh = nums[:4] if len(nums) >= 4 else (0.0, 0.0, 24.0, 24.0)
    else:
        vx, vy = 0.0, 0.0
        vw = _svg_num(root.attrib.get("width"), 24.0)
        vh = _svg_num(root.attrib.get("height"), 24.0)
    if vw <= 0.0 or vh <= 0.0:
        return None

    # Parse simple CSS <style> rules (e.g. .cls-1 { fill: #fff; })
    css_rules: dict[str, dict[str, str]] = {}
    for el in root.iter():
        if el.tag.split("}")[-1].lower() == "style" and el.text:
            for sel_grp, body in re.findall(r"([^{]+)\{([^}]*)\}", el.text):
                props = {}
                for decl in body.split(";"):
                    if ":" in decl:
                        k, v = decl.split(":", 1)
                        props[k.strip().lower()] = v.strip()
                for sel in sel_grp.split(","):
                    sel = sel.strip()
                    if sel:
                        css_rules.setdefault(sel, {}).update(props)

    ss = 4
    fit = min(max_w / vw, max_h / vh)
    out_w = max(8, min(max_w, round(vw * fit)))
    out_h = max(8, min(max_h, round(vh * fit)))
    hi_w, hi_h = out_w * ss, out_h * ss
    scale = min(hi_w / vw, hi_h / vh)
    ox = (hi_w - vw * scale) * 0.5 - vx * scale
    oy = (hi_h - vh * scale) * 0.5 - vy * scale
    base_mat = (scale, 0.0, 0.0, scale, ox, oy)

    img = Image.new("RGBA", (hi_w, hi_h), (*bg, 255))
    drew_any = False

    def _collect_style(el, inherited: dict[str, str]) -> dict[str, str]:
        st = dict(inherited)
        tag = el.tag.split("}")[-1].lower()
        if tag in css_rules:
            st.update(css_rules[tag])
        for cls in (el.attrib.get("class") or "").split():
            if f".{cls}" in css_rules:
                st.update(css_rules[f".{cls}"])
        eid = el.attrib.get("id")
        if eid and f"#{eid}" in css_rules:
            st.update(css_rules[f"#{eid}"])
        for k in ("fill", "stroke", "stroke-width", "opacity", "fill-opacity", "stroke-opacity", "color", "display"):
            if k in el.attrib:
                st[k] = el.attrib[k]
        inline = el.attrib.get("style") or ""
        for decl in inline.split(";"):
            if ":" in decl:
                k, v = decl.split(":", 1)
                st[k.strip().lower()] = v.strip()
        return st

    def _xform(pt: tuple[float, float], mat: tuple[float, ...]) -> tuple[float, float]:
        return (mat[0] * pt[0] + mat[2] * pt[1] + mat[4], mat[1] * pt[0] + mat[3] * pt[1] + mat[5])

    def _draw_shapes(subpaths: list[tuple[list[tuple[float, float]], bool]], mat: tuple[float, ...], st: dict[str, str]) -> None:
        nonlocal img, drew_any
        if not subpaths:
            return
        cur_col_raw = _svg_parse_color(st.get("color"), ACCENT_FILL)
        cur_rgb = cur_col_raw[:3] if cur_col_raw else ACCENT_FILL
        op = max(0.0, min(1.0, _svg_num(st.get("opacity"), 1.0)))
        fill_col = _svg_parse_color(st.get("fill", "#000000"), cur_rgb)
        stroke_col = _svg_parse_color(st.get("stroke", "none"), cur_rgb)
        f_op = max(0.0, min(1.0, _svg_num(st.get("fill-opacity"), 1.0))) * op
        s_op = max(0.0, min(1.0, _svg_num(st.get("stroke-opacity"), 1.0))) * op
        sw_scale = math.sqrt(abs(mat[0] * mat[3] - mat[1] * mat[2]))
        sw = max(1, round(_svg_num(st.get("stroke-width"), 1.0) * sw_scale))

        mapped = [([_xform(pt, mat) for pt in pts], closed) for pts, closed in subpaths if len(pts) >= 2]
        if not mapped:
            return

        if fill_col is not None and f_op > 0.01:
            fa = max(1, min(255, round(fill_col[3] * f_op)))
            polys = [pts for pts, _ in mapped if len(pts) >= 3]
            if polys:
                drew_any = True
                if len(polys) == 1 or ImageChops is None:
                    layer = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
                    ld = ImageDraw.Draw(layer)
                    for pts in polys:
                        ld.polygon(pts, fill=(fill_col[0], fill_col[1], fill_col[2], fa))
                    img = Image.alpha_composite(img, layer)
                else:
                    mask = Image.new("L", (hi_w, hi_h), 0)
                    for pts in polys:
                        sub_m = Image.new("L", (hi_w, hi_h), 0)
                        ImageDraw.Draw(sub_m).polygon(pts, fill=255)
                        mask = ImageChops.difference(mask, sub_m)
                    if fa < 255:
                        mask = mask.point(lambda v: (v * fa) // 255)
                    solid = Image.new("RGBA", (hi_w, hi_h), (fill_col[0], fill_col[1], fill_col[2], 255))
                    solid.putalpha(mask)
                    img = Image.alpha_composite(img, solid)

        if stroke_col is not None and s_op > 0.01:
            sa = max(1, min(255, round(stroke_col[3] * s_op)))
            layer = Image.new("RGBA", (hi_w, hi_h), (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            drew_any = True
            for pts, closed in mapped:
                seq = pts + [pts[0]] if closed else pts
                ld.line(seq, fill=(stroke_col[0], stroke_col[1], stroke_col[2], sa), width=sw, joint="curve")
            img = Image.alpha_composite(img, layer)

    def _walk(el, mat: tuple[float, ...], inherited: dict[str, str]) -> None:
        tag = el.tag.split("}")[-1].lower()
        if tag in ("defs", "style", "script", "title", "desc", "metadata", "clippath", "mask"):
            return
        st = _collect_style(el, inherited)
        if st.get("display", "").strip().lower() == "none":
            return
        cur_mat = _svg_mat_mul(mat, _svg_parse_transform(el.attrib.get("transform")))

        if tag in ("svg", "g", "a"):
            for child in el:
                _walk(child, cur_mat, st)
            return

        subpaths: list[tuple[list[tuple[float, float]], bool]] = []
        if tag == "path":
            subpaths = _svg_parse_path(el.attrib.get("d") or "")
        elif tag == "rect":
            x, y = _svg_num(el.attrib.get("x")), _svg_num(el.attrib.get("y"))
            w, h = _svg_num(el.attrib.get("width")), _svg_num(el.attrib.get("height"))
            rx = min(w * 0.5, _svg_num(el.attrib.get("rx"), _svg_num(el.attrib.get("ry"))))
            ry = min(h * 0.5, _svg_num(el.attrib.get("ry"), rx))
            if w > 0 and h > 0:
                if rx > 0 and ry > 0:
                    d_str = (
                        f"M {x+rx} {y} H {x+w-rx} A {rx} {ry} 0 0 1 {x+w} {y+ry} "
                        f"V {y+h-ry} A {rx} {ry} 0 0 1 {x+w-rx} {y+h} "
                        f"H {x+rx} A {rx} {ry} 0 0 1 {x} {y+h-ry} "
                        f"V {y+ry} A {rx} {ry} 0 0 1 {x+rx} {y} Z"
                    )
                    subpaths = _svg_parse_path(d_str)
                else:
                    subpaths = [([(x, y), (x + w, y), (x + w, y + h), (x, y + h)], True)]
        elif tag in ("circle", "ellipse"):
            cx, cy = _svg_num(el.attrib.get("cx")), _svg_num(el.attrib.get("cy"))
            rx = _svg_num(el.attrib.get("r")) if tag == "circle" else _svg_num(el.attrib.get("rx"))
            ry = rx if tag == "circle" else _svg_num(el.attrib.get("ry"))
            if rx > 0 and ry > 0:
                pts = [(cx + rx * math.cos(2 * math.pi * k / 36), cy + ry * math.sin(2 * math.pi * k / 36)) for k in range(36)]
                subpaths = [(pts, True)]
        elif tag in ("polygon", "polyline"):
            nums = [float(v) for v in re.findall(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", el.attrib.get("points") or "")]
            pts = [(nums[k], nums[k + 1]) for k in range(0, len(nums) - 1, 2)]
            if len(pts) >= 2:
                subpaths = [(pts, tag == "polygon")]
        elif tag == "line":
            subpaths = [([(_svg_num(el.attrib.get("x1")), _svg_num(el.attrib.get("y1"))),
                          (_svg_num(el.attrib.get("x2")), _svg_num(el.attrib.get("y2")))], False)]
        _draw_shapes(subpaths, cur_mat, st)

    _walk(root, base_mat, {"fill": "#000000", "stroke": "none", "stroke-width": "1"})
    if not drew_any:
        return None
    final = img.convert("RGB").resize((out_w, out_h), Image.Resampling.LANCZOS)
    return out_w, out_h, final.tobytes()
CRIMSON_TINT = mix(CRIMSON, BG, 0.30)
BLUE = (0x6F, 0xB3, 0xF2)
BLUE_BORDER = mix(BLUE, SURFACE_2, 0.50)
GREEN = (0x3F, 0xA6, 0x6B)
GREEN_TINT = mix(GREEN, BG, 0.14)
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
KLIPPY_FAULT_STATES = frozenset({"shutdown", "error"})
TOUCH_RELEASE_SLOP = 24
COVERAGE_GAMMA = 0.6

EXTERNAL_SLOT = 16
FILAMENT_DB_PATH = "qidi_filament_config/filament-0.4.json"

HEAT_PRESETS = (
    ("PLA", 210, 60, 0),
    ("PETG", 250, 80, 0),
    ("ABS", 260, 100, 50),
    ("ASA", 260, 100, 55),
    ("PA-CF", 290, 100, 55),
)

CORE_MATERIALS = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC")
PREFERRED_BRANDS = ("QIDI", "Polymaker", "Overture", "Bambu", "Elegoo", "eSUN", "Generic")

# 3-row color palette matching 11-slot in screens.html
COLOR_ROWS = (
    ("#FFFFFF", "#ECECEC", "#BFC3C9", "#8A9099", "#5B6169", "#23272E", "#060606", "#8B5A3C", "#C49A6C", "#E8D8B0", "#F5E6C8", "#D4AF37", "#B87333"),
    ("#D8433F", "#F2803A", "#F2C94C", "#C6D94A", "#3FA66B", "#1E7F5C", "#2BB3A3", "#4FC3F7", "#2F7FD8", "#2B3A8C", "#7A5AD8", "#B04FC7", "#E06FA8"),
    ("#7A1E2A", "#F4A7A0", "#FFD6A5", "#FFF3B0", "#CDEAC0", "#A8E6CF", "#B9E5F2", "#A0C4FF", "#BDB2FF", "#E4C1F9", "#FFC6E0", "#556B2F"),
)


# ---- Drawing primitives (cached for ARM speed) -----------------------------------------------------------------------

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


def _truncate(font, text: str, max_w: float) -> str:
    if font.measure(text) <= max_w:
        return text
    ell = "…"
    out = text
    while out and font.measure(out + ell) > max_w:
        out = out[:-1]
    return (out + ell) if out else ell


def _baseline(top: float, line_height: float, font) -> float:
    return top + (line_height - font.line_height) / 2.0 + font.ascent


def _parse_hex_color(value: object, fallback: tuple = (0x6F, 0x7A, 0x88)) -> tuple:
    if isinstance(value, (list, tuple)) and value:
        value = value[0]
    text = str(value or "").strip().lstrip("#")
    if len(text) == 6:
        try:
            return (int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16))
        except ValueError:
            pass
    return fallback


def _normalize_hex(value: object) -> str:
    if isinstance(value, (list, tuple)) and value:
        value = value[0]
    m = re.match(r"^#?([0-9a-fA-F]{6})$", str(value or "").strip())
    return f"#{m.group(1).upper()}" if m else ""


@lru_cache(maxsize=4)
@lru_cache(maxsize=8)
def _rail_mark_rgb(accent_hex: str | None = None) -> tuple[int, int, bytes]:
    sprite = load_assets().sprites["mark"]
    out = bytearray(sprite.rgb)
    bg0, bg1, bg2 = BG
    r0, r1, r2 = RAIL
    norm = _identity_norm_hex(accent_hex)
    tgt_hsl = None
    if norm:
        ac = (int(norm[1:3], 16), int(norm[3:5], 16), int(norm[5:7], 16))
        tgt_hsl = _rgb_to_hsl(ac)
    for idx in range(0, len(out), 3):
        pr, pg, pb = out[idx], out[idx + 1], out[idx + 2]
        if abs(pr - bg0) <= 2 and abs(pg - bg1) <= 2 and abs(pb - bg2) <= 2:
            out[idx] = r0
            out[idx + 1] = r1
            out[idx + 2] = r2
        elif tgt_hsl is not None and pr > 110 and pr > pg > pb:
            ph, ps, pl = _rgb_to_hsl((pr, pg, pb))
            if 18.0 <= ph <= 56.0 and ps >= 0.30:
                th, ts, tl = tgt_hsl
                new_l = max(0.08, min(0.92, tl * (pl / 0.65)))
                nr, ng, nb = _hsl_to_rgb((th, max(ts, 0.25) * min(1.0, ps / 0.70), new_l))
                out[idx], out[idx + 1], out[idx + 2] = nr, ng, nb
    return sprite.width, sprite.height, bytes(out)


@lru_cache(maxsize=192)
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


@lru_cache(maxsize=256)
def _swatch_rgb(radius: int, fill: tuple | None, border: tuple | None, bg: tuple, dashed: bool,
                selected: bool) -> tuple[int, bytes]:
    extra = 12 if selected else 6
    box = radius * 2 + extra
    tmp = Canvas(box, box, bg)
    mid = box / 2.0
    if selected:
        draw_circle(tmp, mid, mid, float(radius) + 4.5, None, border=AMBER, border_w=2.4)
    draw_circle(tmp, mid, mid, float(radius), fill, border=border, border_w=1.8, dashed=dashed)
    return box, bytes(tmp.pixels)


def draw_swatch(canvas: Canvas, cx: int, cy: int, radius: int, color: tuple | None, bg: tuple = SURFACE,
                *, selected: bool = False) -> None:
    if color is None:
        box, rgb = _swatch_rgb(radius, None, BUTTON_LINE, tuple(bg), True, selected)
    else:
        box, rgb = _swatch_rgb(radius, tuple(color), mix(INK, color, 0.25), tuple(bg), False, selected)
    canvas.blit(cx - box // 2, cy - box // 2, box, box, rgb)


@lru_cache(maxsize=96)
def _spool_rgb(radius: int, color: tuple | None, bg: tuple) -> tuple[int, bytes]:
    box = radius * 2 + 6
    tmp = Canvas(box, box, bg)
    cx = cy = box // 2
    if color is None:
        draw_circle(tmp, cx, cy, radius, None, border=BUTTON_LINE, border_w=2.0, dashed=True)
        draw_circle(tmp, cx, cy, radius * 0.42, bg, border=BUTTON_LINE, border_w=1.6)
    else:
        draw_circle(tmp, cx, cy, radius, color, border=mix(INK, color, 0.25), border_w=1.6)
        draw_circle(tmp, cx, cy, radius * 0.72, None, border=mix((0, 0, 0), color, 0.22), border_w=1.5)
        draw_circle(tmp, cx, cy, radius * 0.43, SURFACE, border=BUTTON_LINE, border_w=1.8)
        draw_circle(tmp, cx, cy, radius * 0.14, BG)
    return box, bytes(tmp.pixels)


def draw_spool(canvas: Canvas, cx: int, cy: int, radius: int, color: tuple | None, bg: tuple = SURFACE) -> None:
    box, rgb = _spool_rgb(radius, tuple(color) if color is not None else None, tuple(bg))
    canvas.blit(cx - box // 2, cy - box // 2, box, box, rgb)


@lru_cache(maxsize=4)
def _jog_pad_rgb(size: int, bg: tuple) -> bytes:
    c = Canvas(size, size, bg)
    mid = size / 2.0
    draw_circle(c, mid, mid, mid - 2, SURFACE, border=LINE, border_w=1.6)
    draw_circle(c, mid, mid, 40.0, SURFACE_2, border=BUTTON_LINE, border_w=1.6)
    return bytes(c.pixels)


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

    inner_r = size * 0.355
    draw_circle(c, cx, cy, inner_r, THUMB_BG, border=LINE, border_w=1.5)
    return bytes(c.pixels)


@lru_cache(maxsize=64)
def _fallback_thumb_rgb(size: int, accent: tuple, bg: tuple, circular: bool) -> bytes:
    c = Canvas(size, size, bg)
    if circular:
        draw_circle(c, size / 2.0, size / 2.0, size / 2.0 - 1.5, THUMB_BG, border=LINE, border_w=1.4)
    else:
        c.round_rect(0, 0, size, size, 12, THUMB_BG, LINE)
    cx = cy = size / 2.0
    s = size * 0.22
    top_c = mix(INK, accent, 0.26)
    side_c = mix((0, 0, 0), accent, 0.30)
    c.round_rect(cx - s, cy - s * 0.55, s * 2.0, s * 1.4, 6, accent)
    c.round_rect(cx - s * 0.65, cy - s * 1.05, s * 1.3, s * 0.62, 5, top_c)
    c.fill(cx + 1, cy - s * 0.45, s * 0.85, s * 1.1, side_c)
    return bytes(c.pixels)


@lru_cache(maxsize=96)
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
    elif name == "fan":
        draw_circle(canvas, *pt(12, 12), 2.4 * s, None, border=color, border_w=max(1.5, 1.9 * s))
        for ang in (0, 90, 180, 270):
            rad = math.radians(ang)
            x1, y1 = 12 + math.cos(rad) * 3.0, 12 + math.sin(rad) * 3.0
            x2, y2 = 12 + math.cos(rad + 0.35) * 8.2, 12 + math.sin(rad + 0.35) * 8.2
            x3, y3 = 12 + math.cos(rad - 0.30) * 7.5, 12 + math.sin(rad - 0.30) * 7.5
            seg(x1, y1, x2, y2, 1.8)
            seg(x2, y2, x3, y3, 1.8)
            seg(x3, y3, x1, y1, 1.8)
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
    elif name == "right":
        seg(9, 5.5, 15.5, 12, 2.2)
        seg(15.5, 12, 9, 18.5, 2.2)
    elif name == "up":
        seg(5.5, 15, 12, 8.5, 2.2)
        seg(12, 8.5, 18.5, 15, 2.2)
    elif name == "down":
        seg(5.5, 9, 12, 15.5, 2.2)
        seg(12, 15.5, 18.5, 9, 2.2)
    elif name == "tag":
        seg(4, 11.5, 4, 4.5, 1.9)
        seg(4, 4.5, 11, 4.5, 1.9)
        seg(11, 4.5, 20, 13.5, 1.9)
        seg(20, 13.5, 13, 20.5, 1.9)
        seg(13, 20.5, 4, 11.5, 1.9)
        draw_circle(canvas, *pt(8.2, 8.2), 1.3 * s, color)
    elif name == "sun":
        draw_circle(canvas, *pt(12, 12), 4.0 * s, None, border=color, border_w=max(1.5, 1.9 * s))
        for ang in range(0, 360, 45):
            rad = math.radians(ang)
            seg(12 + math.cos(rad) * 6.5, 12 + math.sin(rad) * 6.5,
                12 + math.cos(rad) * 9.2, 12 + math.sin(rad) * 9.2, 1.8)
    elif name == "edit":
        seg(4.5, 19.5, 8.5, 18.5, 1.9)
        seg(4.5, 19.5, 5.5, 15.5, 1.9)
        seg(5.5, 15.5, 15.5, 5.5, 1.9)
        seg(8.5, 18.5, 18.5, 8.5, 1.9)
        seg(15.5, 5.5, 18.5, 8.5, 1.9)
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
    elif name == "clock":
        draw_circle(canvas, *pt(12, 12), 8.8 * s, None, border=color, border_w=max(1.6, 2.0 * s))
        seg(12, 7.2, 12, 12.2, 1.9)
        seg(12, 12.2, 15.8, 14.2, 1.9)
    elif name == "mesh":
        seg(3, 8, 12, 4, 1.8)
        seg(12, 4, 21, 8, 1.8)
        seg(21, 8, 12, 12, 1.8)
        seg(12, 12, 3, 8, 1.8)
        seg(3, 12, 12, 16, 1.8)
        seg(12, 16, 21, 12, 1.8)
        seg(3, 16, 12, 20, 1.8)
        seg(12, 20, 21, 16, 1.8)
    elif name == "cam":
        seg(3.5, 7.5, 15.5, 7.5, 1.8)
        seg(15.5, 7.5, 15.5, 16.5, 1.8)
        seg(15.5, 16.5, 3.5, 16.5, 1.8)
        seg(3.5, 16.5, 3.5, 7.5, 1.8)
        seg(15.5, 10.5, 20.5, 8.0, 1.8)
        seg(20.5, 8.0, 20.5, 16.0, 1.8)
        seg(20.5, 16.0, 15.5, 13.5, 1.8)
    elif name == "check":
        seg(4.5, 12.5, 9.5, 17.5, 2.2)
        seg(9.5, 17.5, 19.5, 7.0, 2.2)


# ---- Printer state model ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class FilamentEntry:
    id: str
    name: str
    type: str
    vendor: str


@dataclass
class BoxSlot:
    index: int          # 0..15 for Box 1-4, 16 for external
    box: int            # 1..4, 0 for external
    slot: int           # 1..4, 0 for external
    filament_id: str = ""
    material: str = ""
    brand: str = ""
    name: str = ""
    color_hex: str = ""
    present: bool = False
    status: str = "empty"  # loaded, hub, ready, empty, reading
    rfid: bool = False
    reading: bool = False


@dataclass
class FileEntry:
    path: str
    size: int = 0
    modified: float = 0.0
    estimated_time: float = 0.0
    filament_weight: float = 0.0
    layer_height: float = 0.0
    colors: list[str] = field(default_factory=list)
    filament_types: list[str] = field(default_factory=list)
    referenced_tools: list[int] = field(default_factory=list)
    used_tools_named: bool = False
    meta_loaded: bool = False


@dataclass
class PrinterState:
    connected: bool = False
    klippy_state: str = "ready"
    state_message: str = ""
    ip_address: str = ""

    nozzle: float = 0.0
    nozzle_target: float = 0.0
    bed: float = 0.0
    bed_target: float = 0.0
    chamber: float = 0.0
    chamber_target: float = 0.0

    part_fan: int = 0
    aux_fan: int = 0
    exhaust_fan: int = 0
    light_on: bool = False

    homed_axes: str = ""
    pos: list[float] = field(default_factory=lambda: [0.0, 0.0, 0.0])
    axis_max: list[float] = field(default_factory=lambda: [390.0, 390.0, 340.0])

    speed_pct: int = 100
    flow_pct: int = 100
    z_offset: float = 0.0

    print_state: str = "standby"
    filename: str = ""
    progress: float = 0.0
    print_duration: float = 0.0
    status_message: str = ""
    print_message: str = ""
    filament_used_mm: float = 0.0
    current_tool: int | None = None
    print_started_at: float = 0.0
    completed_at: float = 0.0
    completed_bed_temp: float = 0.0
    total_duration: float = 0.0
    estimated_time: float = 0.0
    current_layer: int = 0
    total_layers: int = 0

    last_print_name: str = ""
    last_print_meta: str = ""

    has_controller: bool = False
    can_cold: bool = False
    box_busy: bool = False
    box_count: int = 0
    loaded_slot: int | None = None
    hub_slot: int | None = None
    box_temps: dict = field(default_factory=dict)  # box_num -> (temp, humidity, target, drying)
    slots: list[BoxSlot] = field(default_factory=list)
    toolhead_filament: bool = False
    enable_box: bool = True
    tool_map: dict[int, int] = field(default_factory=dict)
    has_polar_cooler: bool = False
    polar_cooler_enabled: bool = False
    has_timelapse: bool = False
    timelapse_enabled: bool = False
    start_bed_mesh_profile: str = ""
    active_bed_mesh: str = ""
    bed_meshes: dict[str, tuple[float, int, int]] = field(default_factory=dict)
    files: list[FileEntry] = field(default_factory=list)
    filament_db: list[FilamentEntry] = field(default_factory=list)


# ---- Background metadata, thumbnails & filament database fetcher -----------------------------------------------------

SLEEP_LOGO_COLORS = (
    (0xF0, 0xF0, 0xF0),  # white
    (0xF2, 0xB0, 0x5A),  # amber
    (0x62, 0xC2, 0x8E),  # green
    (0x6F, 0xB3, 0xF2),  # blue
    (0xF0, 0x8A, 0x97),  # rose
)
SLEEP_DIM_PCT = 12
SLEEP_FRAME_SECONDS = 0.08
PREFS_PATH = Path.home() / ".vo_touchscreen_prefs.json"


class Backlight:
    """Best-effort Linux sysfs backlight helper (/sys/class/backlight/*)."""

    def __init__(self) -> None:
        self.dir: Path | None = None
        self.max_brightness: int = 255
        base = Path("/sys/class/backlight")
        if base.is_dir():
            cand = base / "backlight"
            if not (cand / "brightness").exists():
                cand = next((d for d in sorted(base.iterdir()) if (d / "brightness").exists()), None)
            if cand is not None and (cand / "brightness").exists():
                self.dir = cand
                try:
                    self.max_brightness = max(1, int((cand / "max_brightness").read_text().strip()))
                except (OSError, ValueError):
                    self.max_brightness = 255

    def read_percent(self, default: int = 80) -> int:
        if self.dir is None:
            return default
        try:
            cur = int((self.dir / "brightness").read_text().strip())
            return max(10, min(100, round(cur * 100.0 / self.max_brightness)))
        except (OSError, ValueError):
            return default

    def set_percent(self, pct: int) -> None:
        if self.dir is None:
            return
        clamped = max(0, min(100, int(pct)))
        raw = 0 if clamped == 0 else max(1, round(self.max_brightness * clamped / 100.0))
        try:
            (self.dir / "brightness").write_text(f"{raw}\n", encoding="utf-8")
        except OSError:
            pass


@lru_cache(maxsize=8)
def _sleep_logo_rgb(color_idx: int) -> tuple[int, int, bytes]:
    """Render the full Valve Oil logo (248x84) onto BG with wordmark tinted to SLEEP_LOGO_COLORS[color_idx]."""
    w, h = 248, 84
    word_col = SLEEP_LOGO_COLORS[color_idx % len(SLEEP_LOGO_COLORS)]
    if Image is not None and ImageDraw is not None:
        ss = 2
        bw, bh = w * ss, h * ss
        img = Image.new("RGB", (bw, bh), BG)
        d = ImageDraw.Draw(img)
        sx = bw / 1440.0
        sy = bh / 490.0

        def pt(x: float, y: float, ox: float = 0.0, oy: float = 0.0) -> tuple[float, float]:
            return ((x + ox - 20.0) * sx, (y + oy) * sy)

        def poly(pts, fill, ox: float = 0.0, oy: float = 0.0) -> None:
            d.polygon([pt(px, py, ox, oy) for px, py in pts], fill=fill)

        def oval(x0: float, y0: float, x1: float, y1: float, fill, outline=None, width: int = 1) -> None:
            d.ellipse([pt(x0, y0), pt(x1, y1)], fill=fill, outline=outline, width=width)

        def rect(x0: float, y0: float, x1: float, y1: float, fill, ox: float = 0.0, oy: float = 0.0, outline=None, width: int = 1) -> None:
            d.rectangle([pt(x0, y0, ox, oy), pt(x1, y1, ox, oy)], fill=fill, outline=outline, width=width)

        white = (0xF0, 0xF0, 0xF0)
        amber = (0xF2, 0xB0, 0x5A)
        amber_d = (0xE3, 0x9A, 0x3E)
        red_d = (0xA9, 0x3C, 0x4B)
        red_l = (0xC8, 0x4A, 0x5A)

        rect(50, 150, 250, 340, white)
        oval(50, 308, 250, 372, white)
        d.line([pt(52, 198), pt(150, 214), pt(248, 198)], fill=amber, width=3)
        d.line([pt(52, 308), pt(150, 324), pt(248, 308)], fill=amber, width=3)
        oval(50, 118, 250, 182, amber, outline=BG, width=2)
        oval(116, 139, 184, 161, amber_d)
        rect(136, 70, 164, 152, white, outline=BG, width=2)
        rect(88, 34, 212, 72, red_d)
        oval(88, 53, 212, 91, red_d)
        oval(88, 15, 212, 53, red_l, outline=BG, width=2)
        oval(120, 416, 180, 472, amber)
        poly([(150, 392), (178, 434), (122, 434)], amber)

        ox, oy = 370.0, 15.0
        poly([(0, 0), (68, 0), (105, 128), (142, 0), (210, 0), (145, 200), (65, 200)], word_col, ox, oy)
        poly([(297, 0), (385, 0), (448, 200), (234, 200)], word_col, ox, oy)
        poly([(341, 72), (381, 170), (301, 170)], red_l, ox, oy)
        poly([(472, 0), (538, 0), (538, 140), (642, 140), (642, 200), (472, 200)], word_col, ox, oy)
        poly([(666, 0), (734, 0), (771, 128), (808, 0), (876, 0), (811, 200), (731, 200)], word_col, ox, oy)
        poly([(900, 0), (1070, 0), (1070, 50), (966, 50), (966, 77), (1056, 77),
              (1056, 123), (966, 123), (966, 150), (1070, 150), (1070, 200), (900, 200)], word_col, ox, oy)

        ox, oy = 370.0, 255.0
        oval(ox + 0, oy + 58, ox + 176, oy + 206, word_col)
        poly([(88, 0), (168, 108), (8, 108)], word_col, ox, oy)
        oval(ox + 50, oy + 102, ox + 126, oy + 170, amber)
        poly([(88, 78), (122, 128), (54, 128)], amber, ox, oy)
        rect(200, 0, 266, 200, word_col, ox, oy)
        poly([(290, 0), (356, 0), (356, 140), (460, 140), (460, 200), (290, 200)], word_col, ox, oy)

        resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS", Image.BICUBIC)
        small = img.resize((w, h), resample)
        return w, h, small.tobytes()

    c = Canvas(w, h, BG, load_assets())
    mw, mh, mrgb = _rail_mark_rgb()
    c.blit(10, (h - mh) // 2, mw, mh, mrgb)
    draw_scaled_text(c, 48, 8, "VALVE", "title", 32.0, word_col, BG)
    draw_scaled_text(c, 48, 44, "OIL", "title", 32.0, word_col, BG)
    return w, h, bytes(c.pixels)


class MoonrakerFetcher:
    """Fetches file metadata, slicer thumbnails (Pillow), and filament-0.4.json off the UI thread."""

    def __init__(self, base_url: str, on_metadata, on_thumb_ready, on_filament_db):
        self.base_url = base_url.rstrip("/")
        self.on_metadata = on_metadata
        self.on_thumb_ready = on_thumb_ready
        self.on_filament_db = on_filament_db
        self._lock = threading.Lock()
        self._images: dict[str, object] = {}
        self._scaled: dict[tuple, bytes] = {}
        self._queued: set[str] = set()
        self._q: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._db_loaded = False
        self._thread = threading.Thread(target=self._worker, name="mr-fetch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put("")

    def request_file(self, filename: str) -> None:
        if not filename:
            return
        with self._lock:
            if filename in self._queued:
                return
            self._queued.add(filename)
        self._q.put(f"file:{filename}")

    def request_filament_db(self, force: bool = False) -> None:
        if self._db_loaded and not force:
            return
        self._q.put("db:")

    def get_rgb(self, filename: str, size: int, bg: tuple, *, circular: bool = False) -> bytes | None:
        if Image is None or not filename:
            return None
        key = (filename, size, tuple(bg), circular)
        with self._lock:
            cached = self._scaled.get(key)
            if cached is not None:
                return cached
            img = self._images.get(filename)
        if img is None:
            return None
        rgb = self._render_thumb(img, size, bg, circular)
        with self._lock:
            if len(self._scaled) > 96:
                self._scaled.clear()
            self._scaled[key] = rgb
        return rgb

    def _render_thumb(self, src_img, size: int, bg: tuple, circular: bool) -> bytes:
        resampling = getattr(Image, "Resampling", Image).LANCZOS
        pad = max(4, round(size * 0.08))
        inner = max(8, size - pad * 2)
        thumb = src_img.copy()
        thumb.thumbnail((inner, inner), resampling)
        plate = Image.new("RGBA", (size, size), (*THUMB_BG, 255))
        ox = (size - thumb.width) // 2
        oy = (size - thumb.height) // 2
        plate.alpha_composite(thumb, (ox, oy))

        mask = Image.new("L", (size, size), 0)
        draw = ImageDraw.Draw(mask)
        if circular:
            draw.ellipse((1, 1, size - 2, size - 2), fill=255)
        else:
            draw.rounded_rectangle((1, 1, size - 2, size - 2), radius=12, fill=255)

        out = Image.new("RGBA", (size, size), (*bg, 255))
        out.paste(plate, (0, 0), mask)
        border_draw = ImageDraw.Draw(out)
        if circular:
            border_draw.ellipse((1, 1, size - 2, size - 2), outline=(*LINE, 255), width=2)
        else:
            border_draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=12, outline=(*LINE, 255), width=1)
        return out.convert("RGB").tobytes()

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._q.get(timeout=0.5)
            except queue.Empty:
                continue
            if not job or self._stop.is_set():
                continue
            try:
                if job == "db:":
                    self._load_filament_db()
                elif job.startswith("file:"):
                    self._load_file(job[5:])
            except Exception:
                with self._lock:
                    self._queued.discard(job)
                    if isinstance(job, str) and job.startswith("file:"):
                        self._queued.discard(job[5:])
                continue

    def _load_filament_db(self) -> None:
        url = f"{self.base_url}/server/files/config/{FILAMENT_DB_PATH}"
        req = urllib.request.Request(url, headers={"Cache-Control": "no-store"})
        with urllib.request.urlopen(req, timeout=4.0) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="replace"))
        if not isinstance(raw, dict):
            return
        entries: list[FilamentEntry] = []
        for display_name, entry in raw.items():
            if not isinstance(entry, dict):
                continue
            fid = str(entry.get("filament_id") or "").strip()
            if not re.match(r"^[A-Z]+\d+$", fid):
                continue
            ftype = str(entry.get("type") or "").strip()
            vendor = str(entry.get("filament_vendor") or "").strip() or "Generic"
            # Strip leading vendor from display_name for cleaner short label
            short_name = str(display_name).strip()
            if vendor and short_name.lower().startswith(vendor.lower() + " "):
                short_name = short_name[len(vendor) + 1:].strip()
            entries.append(FilamentEntry(id=fid, name=short_name or ftype or fid, type=ftype, vendor=vendor))
        if entries:
            self._db_loaded = True
            self.on_filament_db(entries)

    def _load_file(self, filename: str) -> None:
        url = f"{self.base_url}/server/files/metadata?filename={urllib.parse.quote(filename, safe='')}"
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        meta = data.get("result") if isinstance(data, dict) else None
        if not meta:
            return
        self.on_metadata(filename, meta)
        thumbs = meta.get("thumbnails") or []
        if Image is not None and thumbs:
            sorted_t = sorted(thumbs, key=lambda t: int(t.get("width") or 0), reverse=True)
            small = [t for t in sorted_t if int(t.get("width") or 0) <= 400]
            large = [t for t in sorted_t if int(t.get("width") or 0) > 400]
            parent = filename.rsplit("/", 1)[0] if "/" in filename else ""
            for pick in small + large:
                rel = str(pick.get("relative_path") or "").lstrip("/")
                if not rel:
                    continue
                joined = f"{parent}/{rel}" if parent and not rel.startswith(f"{parent}/") else rel
                t_url = f"{self.base_url}/server/files/gcodes/{urllib.parse.quote(joined, safe='/')}"
                try:
                    with urllib.request.urlopen(t_url, timeout=4.0) as resp:
                        raw = resp.read()
                    if not raw:
                        continue
                    img = Image.open(io.BytesIO(raw)).convert("RGBA")
                except Exception:
                    continue
                with self._lock:
                    if len(self._images) >= 24:
                        self._images.pop(next(iter(self._images)), None)
                    self._images[filename] = img
                self.on_thumb_ready(filename)
                break


# ---- Pure-stdlib Moonraker WebSocket JSON-RPC client -----------------------------------------------------------------

class MoonrakerClient:
    """Minimal RFC 6455 WebSocket JSON-RPC client for Moonraker."""

    BASE_OBJECTS = {
        "toolhead",
        "gcode_move",
        "extruder",
        "heater_bed",
        "print_stats",
        "virtual_sdcard",
        "display_status",
        "bed_mesh",
        "fan",
        "save_variables",
        "box_extras",
        "multi_color_controller",
        "vo_bed_soak",
        "vo_box_rfid",
    }
    PREFIX_OBJECTS = (
        "heater_generic ",
        "aht20_f ",
        "fan_generic ",
        "output_pin ",
        "filament_switch_sensor ",
        "box_stepper ",
    )

    def __init__(self, url: str, on_update):
        parsed = urllib.parse.urlparse(url if "://" in url else f"http://{url}")
        self.host = parsed.hostname or "127.0.0.1"
        self.port = parsed.port or (443 if parsed.scheme == "https" else 7125)
        self.base_url = f"http://{self.host}:{self.port}"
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
            if op == 0x9:
                self._ws_send(data, opcode=0xA)
                continue
            if op == 0xA:
                continue
            if op == 0x8:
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
            elif method == "notify_gcode_response" and params:
                self.on_update("gcode_response", str(params[0]))
            elif method in ("notify_klippy_ready", "notify_klippy_shutdown", "notify_klippy_disconnected"):
                self.call("printer.info")
                if method == "notify_klippy_ready":
                    self.call("printer.objects.list")
            elif method == "notify_filelist_changed":
                self.call("server.files.list", {"root": "gcodes"})
            elif method == "notify_timelapse_event" and params and isinstance(params[0], dict):
                if params[0].get("action") == "newsetting":
                    self.on_update("timelapse", params[0])
            return
        req_id = msg.get("id")
        method = self._pending.pop(req_id, None)
        if not method:
            return
        if "error" in msg and isinstance(msg["error"], dict):
            err_msg = str(msg["error"].get("message") or "Moonraker request failed").strip()
            self.on_update("rpc_error", {"req_id": req_id, "method": method, "message": err_msg})
            return
        if "result" not in msg:
            return
        result = msg["result"]
        if method == "printer.info":
            self.on_update("info", result)
        elif method == "printer.objects.list":
            available = result.get("objects") or []
            self.on_update("objects", available)
            sub = {}
            for obj in available:
                if obj in self.BASE_OBJECTS or obj.startswith(self.PREFIX_OBJECTS):
                    sub[obj] = None
            if sub:
                self.call("printer.objects.subscribe", {"objects": sub})
        elif method == "printer.objects.subscribe":
            self.on_update("status", result.get("status") or {})
        elif method == "printer.gcode.script":
            self.on_update("gcode_done", {"req_id": req_id, "ok": True})
        elif method == "server.files.list":
            self.on_update("files", result)
        elif method == "server.history.list":
            self.on_update("history", result)
        elif method in ("machine.timelapse.get_settings", "machine.timelapse.post_settings"):
            self.on_update("timelapse", result)
        elif method == "printer.print.start":
            self.on_update("print_started", req_id)


# ---- Formatting & system helpers -------------------------------------------------------------------------------------

def _local_ip(fallback: str = "127.0.0.1") -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return fallback


def _slot_num(value: object) -> int | None:
    m = re.match(r"^slot(\d+)$", str(value or ""))
    return int(m.group(1)) if m else None


def _fmt_duration(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    hrs, rem = divmod(sec, 3600)
    mins = rem // 60
    if hrs:
        return f"{hrs}h {mins:02d}m"
    return f"{max(1, mins)}m" if sec > 0 else "0m"


def _fmt_eta(remaining_seconds: float) -> str:
    return time.strftime("%H:%M", time.localtime(time.time() + max(0.0, remaining_seconds)))


def _fmt_date(ts: float) -> str:
    if not ts:
        return ""
    now = time.localtime()
    lt = time.localtime(ts)
    if (lt.tm_year, lt.tm_yday) == (now.tm_year, now.tm_yday):
        return time.strftime("Today %H:%M", lt)
    if lt.tm_year == now.tm_year and lt.tm_yday == now.tm_yday - 1:
        return "Yesterday"
    return time.strftime("%d %b", lt)


def _fmt_file_meta(entry: FileEntry) -> str:
    parts = []
    if entry.estimated_time > 0:
        parts.append(_fmt_duration(entry.estimated_time))
    if entry.filament_weight > 0:
        parts.append(f"{round(entry.filament_weight)} g")
    if not parts and entry.size > 0:
        parts.append(f"{entry.size / 1048576:.1f} MB")
    return " · ".join(parts)


def _process_rss_mb() -> float:
    try:
        statm = Path("/proc/self/statm").read_text(encoding="ascii").split()
        return int(statm[1]) * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except Exception:
        return 0.0


def _hit_with_slop(buttons: dict, x: int, y: int, slop: int = 0) -> str | None:
    for btn_id, rects in buttons.items():
        for left, top, width, height in rects:
            if left - slop <= x < left + width + slop and top - slop <= y < top + height + slop:
                return btn_id
    return None


def _point_near_button(buttons: dict, btn_id: str, x: int, y: int, slop: int) -> bool:
    for left, top, width, height in buttons.get(btn_id, ()):
        if left - slop <= x < left + width + slop and top - slop <= y < top + height + slop:
            return True
    return False


# ---- Touchscreen App -------------------------------------------------------------------------------------------------

class TouchscreenApp:
    NAV_ITEMS = (
        ("home", "home", "Home"),
        ("files", "files", "Files"),
        ("box", "box", "Box"),
        ("control", "move", "Control"),
        ("settings", "gear", "Settings"),
    )

    def __init__(self, *, moonraker_url: str = "http://127.0.0.1:7125"):
        self.assets = load_assets()
        self.lock = threading.RLock()
        self.moonraker_url = moonraker_url

        self.state = PrinterState(ip_address=_local_ip())
        self.raw_status: dict = {}

        self.tab = "home"
        self.subscreen: str | None = None  # None, "tune", "preheat", "file_confirm", "slot_edit", "box_dry", "settings_about"
        self.temp_presets: list[dict] = []
        self.preheat_aux_fan: int = 75
        self.preheat_exhaust_fan: int = 0
        self.ext_cleared: bool = False
        self.sys_timezone: str = "UTC"
        self.sys_ntp_server: str = ""
        self.sys_ntp_synced: bool = False
        self.wifi_ssid: str = ""
        self.wifi_signal: str = ""
        self.wifi_iface: str = ""
        self.wifi_networks: list[tuple[str, str, bool]] = []
        self.wifi_note: str = ""
        self.vo_settings_page: int = 0
        self.bed_mesh_page: int = 0
        self.webcams: list[dict] = []
        self.webcams_loaded: bool = False
        self.sleep_light_off: bool = True
        self.shaper_axis: str = "all"
        self.calib_modal: dict | None = None
        self._calib_last_tick: float = 0.0
        self.mesh_setup_modal: dict | None = None
        self.bed_soak_runs: list[dict] = []
        self.bed_soak_runs_loaded: bool = False
        self.preheat_page: int = 0
        self.preheat_edit_mode: bool = False
        self.preset_editor_modal: dict | None = None
        self.kbd_modal: dict | None = None
        self.rfid_write_modal: dict | None = None
        self.vo_settings_tab: str = "guards"  # guards, updates, rollback
        self.vo_status: dict | None = None
        self.vo_status_error: str = ""
        self._vo_status_fetching: bool = False
        self._vo_status_last_poll: float = 0.0
        self.vo_ui_version: str = ""
        self.vo_touchscreen_version: str = _read_local_package_version()
        self.vo_action_busy: str = ""
        self.vo_undo_opt: bool = True
        self.vo_action_modal: dict | None = None
        self.printer_name: str = ""
        self.identity_color: str | None = None
        self.identity_icon_svg: str | None = None
        self._identity_last_poll: float = 0.0
        self._identity_fetching: bool = False
        self.runout_selected_slot: int | None = None
        self.runout_box_page: int = 0
        self.done_dismissed_key: tuple[str, int] | None = None
        self._last_printing_slot: int | None = None
        self._last_printing_tool: int | None = None
        self._last_printing_tool_map: dict[int, int] = {}
        self.backlight = Backlight()
        self.screen_brightness_pct: int = self.backlight.read_percent(80)
        self.sleep_timeout_min: int = 5  # 0 = Never
        self._load_display_prefs()
        self.backlight.set_percent(self.screen_brightness_pct)
        self.asleep: bool = False
        self._wake_swallow: bool = False
        self._last_activity: float = time.monotonic()
        self._sleep_last_step: float = 0.0
        self.sleep_x: float = 150.0
        self.sleep_y: float = 70.0
        self.sleep_dx: float = 2.0
        self.sleep_dy: float = 1.5
        self.sleep_color_idx: int = 0
        self.control_tab = "move"          # move, heat, fans
        self.files_source = "printer"      # printer, folders, usb
        self.files_folder: str = ""
        self.files_page = 0
        self._usb_present: bool = False
        self._usb_last_check: float = 0.0
        self.selected_file: FileEntry | None = None
        self.selected_box: int | str = 1   # 1..4 or "ext"
        self.selected_slot_index: int = 0
        self.jog_step: float = 10.0
        self.z_step: float = 0.005
        self.temp_step: int = 5

        # Slot editor state (11-slot)
        self.edit_slot_index: int = 0
        self.edit_type: str = "PLA"
        self.edit_vendor: str = "QIDI"
        self.edit_filament_id: str = ""
        self.edit_color: str = "#ECECEC"
        self.edit_more_mat: bool = False
        self.edit_brand_page: int = 0

        # Box dryer state
        self.dry_box_num: int = 1
        self.dry_temp: int = 55
        self.dry_hours: int = 4

        # Before-a-print setup state (04-print-setup / 04b-mesh-pick)
        self.print_mapping: dict[int, int | None] = {}
        self.print_mapping_manual: bool = False
        self.print_use_box: bool = True
        self.print_fil_offset: int = 0
        self._fil_card_rect: tuple[int, int, int, int] | None = None
        self._touch_press_pos: tuple[int, int] | None = None
        self._fil_drag_last_y: int = 0
        self._fil_dragged: bool = False
        self.print_pick_tool: int = 0
        self.print_slot_box_tab: int = 1
        self.print_mesh_mode: str = "adaptive"  # "adaptive", "full", "saved"
        self.print_mesh_profile: str = ""
        self.mesh_pick_page: int = 0
        self._mesh_mode_synced: bool = False
        self._pending_start_req_id: int | None = None
        self._pending_print_req_id: int | None = None
        self._pending_start_filename: str = ""

        self.toast: str = ""
        self.toast_until: float = 0.0

        self.buttons: dict[str, list[tuple[int, int, int, int]]] = {}
        self.pressed_button: str | None = None
        self.hold_start: float | None = None
        self.hold_fired: bool = False

        self.canvas: Canvas = FastCanvas(WIDTH, HEIGHT, BG, self.assets)
        self.prev_pixels: bytes | None = None
        self.frame_seq: int = 0
        self.dirty: bool = True

        self.last_compose_ms: float = 0.0
        self.last_diff_ms: float = 0.0
        self.last_fb_ms: float = 0.0
        self.last_dirty_rects: int = 0
        self.last_dirty_pct: float = 0.0

        self.client = MoonrakerClient(self.moonraker_url, self._on_moonraker_event)
        self.fetcher = MoonrakerFetcher(
            self.client.base_url,
            self._on_file_metadata,
            self._on_thumb_ready,
            self._on_filament_db,
        )
        self.client.start()
        self.render_now()

    def stop(self) -> None:
        self.client.stop()
        self.fetcher.stop()

    def _set_toast(self, message: str, seconds: float = 2.6) -> None:
        self.toast = message
        self.toast_until = time.monotonic() + seconds
        self.dirty = True

    # ---- Moonraker event merging ----

    def _visible_snapshot(self) -> tuple:
        st = self.state
        slots_key = tuple((s.index, s.filament_id, s.material, s.brand, s.color_hex, s.present, s.status, s.rfid)
                          for s in st.slots)
        box_key = tuple((k, round(v[0]), round(v[1]), round(v[2]), v[3]) for k, v in sorted(st.box_temps.items()))
        return (
            st.connected, st.klippy_state, st.print_state, st.filename,
            round(st.nozzle), round(st.nozzle_target), round(st.bed), round(st.bed_target),
            round(st.chamber), round(st.chamber_target),
            round(st.progress * 100), st.current_layer, st.total_layers,
            st.part_fan, st.aux_fan, st.exhaust_fan, st.light_on,
            st.speed_pct, st.flow_pct, round(st.z_offset, 3),
            st.homed_axes, tuple(round(p, 1) for p in st.pos),
            st.box_count, st.loaded_slot, st.hub_slot, st.box_busy,
            slots_key, box_key, st.toolhead_filament,
            st.enable_box, st.has_polar_cooler, st.polar_cooler_enabled,
            st.has_timelapse, st.timelapse_enabled,
            st.start_bed_mesh_profile, st.active_bed_mesh,
            tuple(sorted((k, round(v[0], 3), v[1], v[2]) for k, v in st.bed_meshes.items())),
        )

    def _on_moonraker_event(self, kind: str, data) -> None:
        with self.lock:
            st = self.state
            before = self._visible_snapshot() if kind == "status" else None
            if kind == "gcode_response":
                self._on_calib_gcode_line(str(data or ""))
                return
            if kind == "gcode_done":
                got_id = data.get("req_id") if isinstance(data, dict) else data
                self._on_calib_gcode_done(True, data if isinstance(data, dict) else {})
                if self._pending_start_req_id is not None and got_id == self._pending_start_req_id:
                    fname = self._pending_start_filename
                    self._pending_start_req_id = None
                    if fname:
                        self._pending_print_req_id = self.client.call("printer.print.start", {"filename": fname})
                return
            if kind == "rpc_error" and isinstance(data, dict) and data.get("method") == "printer.gcode.script":
                if self.calib_modal and self.calib_modal.get("state") == "running":
                    self._on_calib_gcode_done(False, data)
            if kind == "connected":
                st.connected = True
                self._refresh_presets_async()
                self._refresh_identity_async()
                self._refresh_vo_status_async()
                host = data.get("host") or ""
                st.ip_address = _local_ip() if host in ("127.0.0.1", "localhost", "") else host
                self.fetcher.request_filament_db()
                self.client.call("machine.timelapse.get_settings")
            elif kind == "disconnected":
                st.connected = False
            elif kind == "info":
                st.klippy_state = str(data.get("state") or "ready")
                st.state_message = str(data.get("state_message") or "")
            elif kind == "objects" and isinstance(data, list):
                lower = {str(o).lower() for o in data}
                st.has_controller = "multi_color_controller" in lower
                st.can_cold = "gcode_macro vo_cut_filament" in lower
                st.has_polar_cooler = "output_pin polar_cooler" in lower
                self.fetcher.request_filament_db()
                self.client.call("machine.timelapse.get_settings")
            elif kind == "timelapse" and isinstance(data, dict):
                st.has_timelapse = True
                if "enabled" in data:
                    st.timelapse_enabled = bool(data["enabled"])
            elif kind == "print_started":
                if self._pending_print_req_id is not None and data == self._pending_print_req_id:
                    self._pending_print_req_id = None
                    fname = self._pending_start_filename
                    self._pending_start_filename = ""
                    self.tab = "home"
                    self.subscreen = None
                    if fname:
                        self._set_toast(f"Starting {fname.split('/')[-1]}")
            elif kind == "rpc_error" and isinstance(data, dict):
                err_msg = str(data.get("message") or "Moonraker request failed").strip()
                req_id = data.get("req_id")
                if req_id is not None and req_id in (self._pending_start_req_id, self._pending_print_req_id):
                    self._pending_start_req_id = None
                    self._pending_print_req_id = None
                    self._pending_start_filename = ""
                self._set_toast(err_msg, 3.8)
            elif kind == "status" and isinstance(data, dict):
                self._merge_status(data)
            elif kind == "files" and isinstance(data, list):
                existing = {f.path: f for f in st.files}
                items = sorted(data, key=lambda f: float(f.get("modified") or 0.0), reverse=True)
                out = []
                for item in items:
                    path = str(item.get("path") or "")
                    if not path:
                        continue
                    prev = existing.get(path)
                    mod = float(item.get("modified") or 0.0)
                    if prev is not None and abs(prev.modified - mod) < 1.0:
                        out.append(prev)
                    else:
                        out.append(FileEntry(path=path, size=int(item.get("size") or 0), modified=mod))
                st.files = out
                for entry in st.files[:12]:
                    if not entry.meta_loaded:
                        self.fetcher.request_file(entry.path)
            elif kind == "history" and isinstance(data, dict):
                jobs = data.get("jobs") or []
                if jobs:
                    job = jobs[0]
                    st.last_print_name = str(job.get("filename") or st.last_print_name)
                    dur = _fmt_duration(float(job.get("print_duration") or 0))
                    st.last_print_meta = f"{dur} · {job.get('status', 'done')}"
                    if st.last_print_name:
                        self.fetcher.request_file(st.last_print_name)

            if kind != "status" or self._visible_snapshot() != before:
                self.dirty = True

    def _on_filament_db(self, entries: list[FilamentEntry]) -> None:
        with self.lock:
            self.state.filament_db = entries
            self.dirty = True

    def _on_file_metadata(self, filename: str, meta: dict) -> None:
        with self.lock:
            est = float(meta.get("estimated_time") or 0.0)
            weight = float(meta.get("filament_weight_total") or 0.0)
            lh = float(meta.get("layer_height") or 0.0)
            raw_colors = meta.get("preset_colours") or meta.get("filament_colors") or meta.get("extruder_colors") or []
            colors = [c for c in (_normalize_hex(x) for x in raw_colors) if c][:16]
            raw_types = meta.get("filament_type")
            if isinstance(raw_types, str):
                ftypes = [x.strip() for x in raw_types.split(";") if x.strip()]
            elif isinstance(raw_types, list):
                ftypes = [str(x).strip() for x in raw_types if str(x).strip()]
            else:
                ftypes = []
            raw_tools = meta.get("used_extruders")
            if not isinstance(raw_tools, list) or not raw_tools:
                raw_tools = meta.get("referenced_tools")
            ref_tools: list[int] = []
            if isinstance(raw_tools, list):
                for item in raw_tools:
                    try:
                        t_idx = int(item)
                        if 0 <= t_idx < 16 and t_idx not in ref_tools:
                            ref_tools.append(t_idx)
                    except (TypeError, ValueError):
                        pass
            named = len(ref_tools) > 0
            for entry in self.state.files:
                if entry.path == filename:
                    entry.estimated_time = est
                    entry.filament_weight = weight
                    entry.layer_height = lh
                    entry.colors = colors
                    entry.filament_types = ftypes
                    entry.referenced_tools = ref_tools
                    entry.used_tools_named = named
                    entry.meta_loaded = True
            if self.selected_file and self.selected_file.path == filename:
                self.selected_file.estimated_time = est
                self.selected_file.filament_weight = weight
                self.selected_file.layer_height = lh
                self.selected_file.colors = colors
                self.selected_file.filament_types = ftypes
                self.selected_file.referenced_tools = ref_tools
                self.selected_file.used_tools_named = named
                self.selected_file.meta_loaded = True
                if not self.print_mapping_manual:
                    self._auto_match_print_slots()
            if self.state.filename == filename and est > 0:
                self.state.estimated_time = est
            if self.state.last_print_name == filename and (est > 0 or weight > 0):
                parts = []
                if est > 0:
                    parts.append(_fmt_duration(est))
                if weight > 0:
                    parts.append(f"{round(weight)} g")
                if parts:
                    self.state.last_print_meta = " · ".join(parts)
            self.dirty = True

    def _on_thumb_ready(self, filename: str) -> None:
        with self.lock:
            self.dirty = True

    def _merge_status(self, data: dict) -> None:
        st = self.state
        for k, v in data.items():
            if isinstance(v, dict) and isinstance(self.raw_status.get(k), dict):
                self.raw_status[k] = {**self.raw_status[k], **v}
            else:
                self.raw_status[k] = v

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
        if "toolhead" in data:
            th = data["toolhead"]
            if "homed_axes" in th:
                st.homed_axes = str(th["homed_axes"] or "").lower()
            if isinstance(th.get("position"), list) and len(th["position"]) >= 3:
                st.pos = [float(th["position"][0]), float(th["position"][1]), float(th["position"][2])]
            if isinstance(th.get("axis_maximum"), list) and len(th["axis_maximum"]) >= 3:
                st.axis_max = [float(th["axis_maximum"][0]), float(th["axis_maximum"][1]), float(th["axis_maximum"][2])]
        if "gcode_move" in data:
            gm = data["gcode_move"]
            if isinstance(gm.get("gcode_position"), list) and len(gm["gcode_position"]) >= 3:
                st.pos = [float(gm["gcode_position"][0]), float(gm["gcode_position"][1]), float(gm["gcode_position"][2])]
            if "speed_factor" in gm:
                st.speed_pct = round(float(gm["speed_factor"]) * 100)
            if "extrude_factor" in gm:
                st.flow_pct = round(float(gm["extrude_factor"]) * 100)
            homing = gm.get("homing_origin")
            if isinstance(homing, list) and len(homing) >= 3:
                st.z_offset = float(homing[2])
        if "print_stats" in data:
            ps = data["print_stats"]
            prev_state = st.print_state
            if "state" in ps:
                st.print_state = str(ps["state"])
                if st.print_state == "printing" and prev_state != "printing":
                    st.print_started_at = time.monotonic()
                    self.done_dismissed_key = None
                    self.runout_selected_slot = None
                    self.runout_box_page = 0
                elif st.print_state == "paused" and prev_state != "paused":
                    self.runout_selected_slot = None
                    self.runout_box_page = 0
                    self._wake()
                elif st.print_state == "complete" and prev_state != "complete":
                    st.completed_at = time.monotonic()
                    st.completed_bed_temp = st.bed
                    self._wake()
                elif st.print_state not in ("printing", "paused"):
                    st.print_started_at = 0.0
            if "filename" in ps:
                fn = str(ps["filename"] or "")
                if fn != st.filename:
                    st.filename = fn
                    if fn:
                        self.fetcher.request_file(fn)
            if "print_duration" in ps:
                st.print_duration = float(ps["print_duration"] or 0.0)
            if "total_duration" in ps:
                st.total_duration = float(ps["total_duration"] or 0.0)
            if "filament_used" in ps:
                st.filament_used_mm = float(ps["filament_used"] or 0.0)
            if "message" in ps:
                st.print_message = str(ps["message"] or "").strip()
            info = ps.get("info") or {}
            if info.get("current_layer") is not None:
                st.current_layer = int(info["current_layer"] or 0)
            if info.get("total_layer") is not None:
                st.total_layers = int(info["total_layer"] or 0)
        if "virtual_sdcard" in data and "progress" in data["virtual_sdcard"]:
            st.progress = float(data["virtual_sdcard"]["progress"] or 0.0)
        if "display_status" in data and isinstance(data["display_status"], dict):
            ds = data["display_status"]
            if "progress" in ds:
                st.progress = float(ds["progress"] or st.progress)
            if "message" in ds:
                st.status_message = str(ds["message"] or "").strip()
        if "fan" in data and "speed" in data["fan"]:
            st.part_fan = round(float(data["fan"]["speed"]) * 100)
        if "fan_generic auxiliary_cooling_fan" in data and "speed" in data["fan_generic auxiliary_cooling_fan"]:
            st.aux_fan = round(float(data["fan_generic auxiliary_cooling_fan"]["speed"]) * 100)
        if "fan_generic cooling_filter_fan" in data and "speed" in data["fan_generic cooling_filter_fan"]:
            st.exhaust_fan = round(float(data["fan_generic cooling_filter_fan"]["speed"]) * 100)
        if "output_pin caselight" in data and "value" in data["output_pin caselight"]:
            st.light_on = float(data["output_pin caselight"]["value"]) > 0.01
        if "bed_mesh" in data and isinstance(data["bed_mesh"], dict):
            bm = self.raw_status.get("bed_mesh") or {}
            if "profile_name" in bm:
                st.active_bed_mesh = str(bm.get("profile_name") or "")
            profiles = bm.get("profiles")
            if isinstance(profiles, dict):
                parsed_meshes: dict[str, tuple[float, int, int]] = {}
                for mname, mdata in profiles.items():
                    if not isinstance(mdata, dict):
                        continue
                    pts = mdata.get("points")
                    if isinstance(pts, list) and pts:
                        flat = [float(z) for row in pts if isinstance(row, list) for z in row]
                        if flat:
                            rng = max(flat) - min(flat)
                            rows = len(pts)
                            cols = len(pts[0]) if isinstance(pts[0], list) else 0
                            parsed_meshes[str(mname)] = (rng, rows, cols)
                        else:
                            parsed_meshes[str(mname)] = (0.0, 0, 0)
                    else:
                        parsed_meshes[str(mname)] = (0.0, 0, 0)
                st.bed_meshes = parsed_meshes

        variables = (self.raw_status.get("save_variables") or {}).get("variables") or {}
        if "enable_box" in variables:
            try:
                st.enable_box = int(variables.get("enable_box") or 0) == 1
            except (TypeError, ValueError):
                pass
        if "enable_polar_cooler" in variables:
            try:
                st.polar_cooler_enabled = int(variables.get("enable_polar_cooler") or 0) == 1
            except (TypeError, ValueError):
                pass
        if "vo_start_bed_mesh_profile" in variables:
            prof = str(variables.get("vo_start_bed_mesh_profile") or "").strip()
            st.start_bed_mesh_profile = prof
            if not self._mesh_mode_synced:
                self._mesh_mode_synced = True
                if prof:
                    self.print_mesh_mode = "saved"
                    self.print_mesh_profile = prof
                else:
                    self.print_mesh_mode = "adaptive"
                    self.print_mesh_profile = ""
        tmap: dict[int, int] = {}
        for t in range(16):
            snum = _slot_num(variables.get(f"value_t{t}"))
            if snum is not None:
                tmap[t] = snum
        st.tool_map = tmap
        raw_ext = variables.get("extrude_state")
        try:
            st.current_tool = int(raw_ext) if raw_ext is not None and str(raw_ext).strip() != "" else None
        except (TypeError, ValueError):
            st.current_tool = None

        self._rebuild_box_state()
        if st.print_state == "printing":
            if st.loaded_slot is not None:
                self._last_printing_slot = st.loaded_slot
            if st.current_tool is not None:
                self._last_printing_tool = st.current_tool
            if st.tool_map:
                self._last_printing_tool_map = dict(st.tool_map)

    def _rebuild_box_state(self) -> None:
        """Exact port of Valve Oil UI's qidi-box.ts and qidi-box-task.ts."""
        raw = self.raw_status
        st = self.state
        variables = (raw.get("save_variables") or {}).get("variables") or {}
        box_extras = raw.get("box_extras") or {}
        mcc = raw.get("multi_color_controller") or {}
        boxes_list = box_extras.get("boxes") if isinstance(box_extras.get("boxes"), list) else []

        if mcc:
            st.has_controller = True
        task = mcc.get("task") if isinstance(mcc, dict) else None
        task_active = bool(isinstance(task, dict) and (task.get("flow_id") is not None or task.get("current_step")))
        st.box_busy = bool(box_extras.get("box_button_state")) or task_active

        try:
            bcount = int(variables.get("box_count") or 0)
        except (TypeError, ValueError):
            bcount = 0
        bcount = max(0, min(4, bcount))
        st.box_count = bcount

        th_sensor = raw.get("filament_switch_sensor filament_switch_sensor") or {}
        st.toolhead_filament = th_sensor.get("filament_detected") is True

        # Box climate (aht20_f + heater_generic + box_extras.dry_state)
        temps = {}
        for b in range(1, bcount + 1):
            aht = raw.get(f"aht20_f heater_box{b}") or {}
            htr = raw.get(f"heater_generic heater_box{b}") or {}
            bex = boxes_list[b - 1] if (b - 1) < len(boxes_list) and isinstance(boxes_list[b - 1], dict) else {}
            t_val = float(aht.get("temperature") or htr.get("temperature") or bex.get("aht20_temp") or 0.0)
            h_val = float(aht.get("humidity") or bex.get("aht20_humidity") or 0.0)
            tgt = float(htr.get("target") or bex.get("box_target_temp") or 0.0)
            drying = bool(bex.get("dry_state"))
            temps[b] = (t_val, h_val, tgt, drying)
        st.box_temps = temps

        # First pass: build raw slot presence from box_stepper slotN (runout_button == 0)
        raw_slots: list[BoxSlot] = []
        present_indexes: list[int] = []
        for idx in range(bcount * 4):
            b_idx, s_idx = divmod(idx, 4)
            stepper = raw.get(f"box_stepper slot{idx}")
            bex = boxes_list[b_idx] if b_idx < len(boxes_list) and isinstance(boxes_list[b_idx], dict) else {}
            if isinstance(stepper, dict) and "runout_button" in stepper:
                present = stepper["runout_button"] == 0
                reading = stepper.get("rfid_state") == 1
            else:
                present = bex.get(f"box_inserted_{s_idx}") == 1
                reading = False
            if present:
                present_indexes.append(idx)

            info = None
            infos = bex.get("filament_info")
            if isinstance(infos, list):
                info = next((x for x in infos if isinstance(x, dict) and x.get("index") == s_idx), None)
                if info is None and s_idx < len(infos) and isinstance(infos[s_idx], dict):
                    info = infos[s_idx]
            info = info or {}
            fid = str(info.get("filament_id") or variables.get(f"filament_slot{idx}") or "").strip()
            ftype = str(info.get("filament_type") or "").strip()
            name = str(info.get("filament_str") or "").strip()
            brand = str(info.get("vendor_str") or "").strip()
            color_hex = _normalize_hex(info.get("color_rgb_str") or variables.get(f"color_slot{idx}"))
            rfid = bool(info.get("info_from_rfid"))
            if info.get("read_rfid_state") == 1:
                reading = True

            mat = ftype or (name if name and name.lower() != "unknown" else "")
            if not mat and name.lower() == "unknown":
                mat = "Unknown"
            raw_slots.append(BoxSlot(
                index=idx,
                box=b_idx + 1,
                slot=s_idx + 1,
                filament_id=fid,
                material=mat,
                brand=brand,
                name=name,
                color_hex=color_hex,
                present=present,
                status="ready" if present else "empty",
                rfid=rfid,
                reading=reading,
            ))

        # Hub sensor & loaded_slot (exact port of qidiBoxHubSlot / qidiBoxLoadedSlot)
        mcc_box = mcc.get("box") if isinstance(mcc, dict) and isinstance(mcc.get("box"), dict) else {}
        hub_sensor = mcc_box.get("b_endstop_state")

        named = []
        for k in ("vo_box_hub_slot", "last_load_slot"):
            n = _slot_num(variables.get(k))
            if n is not None and n in present_indexes and n not in named:
                named.append(n)
        if named:
            hub_pick = named[0] if len(named) == 1 else None
        else:
            hub_pick = present_indexes[0] if len(present_indexes) == 1 else None

        if bcount == 0:
            loaded_slot = EXTERNAL_SLOT if st.toolhead_filament else None
        else:
            sync = str(variables.get("slot_sync") or "")
            sync_num = _slot_num(sync)
            if sync_num is not None:
                loaded_slot = sync_num
            elif sync == "slot-1" and st.toolhead_filament:
                loaded_slot = hub_pick if hub_sensor == 0 else EXTERNAL_SLOT
            else:
                loaded_slot = None

        if hub_sensor != 0:
            hub_slot = None
        elif loaded_slot is not None and loaded_slot != EXTERNAL_SLOT:
            hub_slot = loaded_slot
        else:
            hub_slot = hub_pick

        st.loaded_slot = loaded_slot
        st.hub_slot = hub_slot

        for sl in raw_slots:
            if sl.reading:
                sl.status = "reading"
            elif loaded_slot == sl.index:
                sl.status = "loaded"
            elif hub_sensor == 0 and hub_slot == sl.index:
                sl.status = "hub"
            else:
                sl.status = "ready" if sl.present else "empty"

        # External spool (slot 16)
        ext_info = ((mcc.get("extra") or {}).get("filament_info") or {}) if isinstance(mcc, dict) else {}
        ext_fid = str(ext_info.get("filament_id") or variables.get("filament_slot16") or "").strip()
        ext_type = str(ext_info.get("filament_type") or "").strip()
        ext_brand = str(ext_info.get("vendor_str") or "").strip()
        ext_name = str(ext_info.get("filament_str") or "").strip()
        ext_color = _normalize_hex(ext_info.get("color_rgb_str") or variables.get("color_slot16"))
        raw_slots.append(BoxSlot(
            index=EXTERNAL_SLOT,
            box=0,
            slot=0,
            filament_id=ext_fid,
            material=ext_type or ext_name,
            brand=ext_brand,
            name=ext_name,
            color_hex=ext_color,
            present=True,
            status="loaded" if loaded_slot == EXTERNAL_SLOT else ("ready" if st.toolhead_filament else "empty"),
            rfid=False,
            reading=False,
        ))
        st.slots = raw_slots

    def _gcode(self, script: str) -> None:
        self.client.run_gcode(script)

    def _btn(self, btn_id: str, x: float, y: float, w: float, h: float) -> None:
        self.buttons.setdefault(btn_id, []).append((round(x), round(y), round(w), round(h)))

    def _load_display_prefs(self) -> None:
        try:
            data = json.loads(PREFS_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if isinstance(data, dict):
            b = data.get("brightness_pct")
            if isinstance(b, int) and 10 <= b <= 100:
                self.screen_brightness_pct = b
            s = data.get("sleep_timeout_min")
            if isinstance(s, int) and s in (0, 2, 5, 10, 30):
                self.sleep_timeout_min = s
            sl = data.get("sleep_light_off")
            if isinstance(sl, bool):
                self.sleep_light_off = sl

    def _save_display_prefs(self) -> None:
        try:
            PREFS_PATH.write_text(
                json.dumps({
                    "brightness_pct": self.screen_brightness_pct,
                    "sleep_timeout_min": self.sleep_timeout_min,
                    "sleep_light_off": self.sleep_light_off,
                }) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def _enter_sleep(self) -> None:
        if self.asleep:
            return
        self.asleep = True
        self.pressed_button = None
        self.hold_start = None
        self.hold_fired = False
        self._sleep_last_step = time.monotonic()
        self.backlight.set_percent(min(SLEEP_DIM_PCT, self.screen_brightness_pct))
        if self.sleep_light_off and self.state.print_state not in ("printing", "paused") and self.state.light_on:
            self._gcode("SET_PIN PIN=caselight VALUE=0")
        self.dirty = True

    def _wake(self) -> None:
        self._last_activity = time.monotonic()
        if not self.asleep:
            return
        self.asleep = False
        self.backlight.set_percent(self.screen_brightness_pct)
        self.dirty = True

    def _can_auto_sleep(self) -> bool:
        if self.sleep_timeout_min <= 0:
            return False
        if self.pressed_button is not None or self.hold_start is not None:
            return False
        if self.state.klippy_state in KLIPPY_FAULT_STATES:
            return False
        if self._is_starting_print() or self._is_runout_pause():
            return False
        if (
            self.mesh_setup_modal is not None
            or self.preset_editor_modal is not None
            or self.kbd_modal is not None
            or self.rfid_write_modal is not None
            or self.vo_action_modal is not None
        ):
            return False
        if self.calib_modal and self.calib_modal.get("state") == "running":
            return False
        return True

    def _active_screen(self) -> str:
        if self.state.klippy_state in KLIPPY_FAULT_STATES:
            return "klipper_error"
        if self.asleep:
            return "sleep"
        if self.tab == "home":
            if self.subscreen in ("tune", "preheat"):
                return self.subscreen
            if self.state.print_state in ("printing", "paused"):
                if self._is_starting_print():
                    return "starting"
                if self.state.print_state == "paused" and self._is_runout_pause():
                    return "runout"
                return "printing"
            if self._is_print_finished():
                return "done"
            return "home"
        if self.tab == "files" and self.subscreen in ("file_confirm", "mesh_pick", "print_slot_pick") and self.selected_file:
            return self.subscreen
        if self.tab == "box" and self.subscreen in ("slot_edit", "box_dry"):
            return self.subscreen
        if self.tab == "settings" and self.subscreen in (
            "settings_about", "settings_screen", "settings_wifi",
            "settings_valve_oil", "settings_bed_mesh", "settings_input_shaper",
            "settings_load_cell", "settings_camera",
        ):
            return self.subscreen
        return self.tab

    # ---- Before-a-print helpers (04-print-setup / 04b-mesh-pick) ----

    def _file_tools(self, entry: FileEntry) -> list[dict]:
        tools = list(entry.referenced_tools)
        if not tools:
            count = max(len(entry.filament_types), len(entry.colors), 1)
            tools = list(range(min(count, 16)))
        out = []
        for idx, t in enumerate(tools):
            ftype = ""
            if t < len(entry.filament_types):
                ftype = entry.filament_types[t]
            elif idx < len(entry.filament_types):
                ftype = entry.filament_types[idx]
            col = ""
            if t < len(entry.colors):
                col = entry.colors[t]
            elif idx < len(entry.colors):
                col = entry.colors[idx]
            out.append({"tool": t, "type": ftype, "color": col})
        return out

    def _used_colors_and_materials(self, entry: FileEntry) -> tuple[list[str], list[str]]:
        if not entry.meta_loaded:
            return [], []
        tools = self._file_tools(entry)
        colors = [item["color"] for item in tools if item["color"]]
        mats: list[str] = []
        for item in tools:
            m = item["type"].strip()
            if m and m not in mats:
                mats.append(m)
        return colors, mats

    def _open_print_setup(self, entry: FileEntry) -> None:
        st = self.state
        self.selected_file = entry
        self.subscreen = "file_confirm"
        self.print_fil_offset = 0
        self.print_mapping_manual = False
        self.print_use_box = st.box_count > 0 and st.enable_box
        if st.start_bed_mesh_profile:
            self.print_mesh_mode = "saved"
            self.print_mesh_profile = st.start_bed_mesh_profile
        elif self.print_mesh_mode == "saved" and not self.print_mesh_profile:
            self.print_mesh_mode = "adaptive"
        self._auto_match_print_slots()
        if not entry.meta_loaded:
            self.fetcher.request_file(entry.path)
        self.client.call("machine.timelapse.get_settings")

    def _slot_match_quality(self, item: dict, slot: BoxSlot) -> str:
        """Return 'exact' (material + color match), 'material' (type only), or 'mismatch'."""
        def _mat_base(m: str) -> str:
            return re.split(r"[\s\-_/]+", m.strip().upper())[0] if m.strip() else ""

        want_type = (item.get("type") or "").strip().upper()
        slot_mat = (slot.material or "").strip().upper()
        if want_type:
            if slot_mat != want_type and (not _mat_base(want_type) or _mat_base(slot_mat) != _mat_base(want_type)):
                return "mismatch"
        want_hex = item.get("color") or ""
        if want_hex and slot.color_hex:
            dist = math.dist(_parse_hex_color(want_hex), _parse_hex_color(slot.color_hex))
            if dist > 75.0:
                return "material"
        return "exact"

    def _auto_match_print_slots(self) -> None:
        """Port of Valve Oil UI's matchQidiBoxSlots: unused same-material slots sorted by RGB distance."""
        entry = self.selected_file
        if not entry:
            return
        st = self.state
        tools = self._file_tools(entry)
        if st.box_count == 0 or not self.print_use_box:
            self.print_mapping = {item["tool"]: EXTERNAL_SLOT for item in tools}
            return

        present_slots = [s for s in st.slots if s.index < st.box_count * 4 and s.present]
        used: set[int] = set()
        mapping: dict[int, int | None] = {}

        def _mat_base(m: str) -> str:
            return re.split(r"[\s\-_/]+", m.strip().upper())[0] if m.strip() else ""

        for item in tools:
            t = item["tool"]
            want_type = item["type"].strip().upper()
            want_base = _mat_base(want_type)
            want_rgb = _parse_hex_color(item["color"]) if item["color"] else None

            candidates = []
            for s in present_slots:
                if s.index in used:
                    continue
                s_mat = (s.material or "").strip().upper()
                s_base = _mat_base(s_mat)
                if want_type:
                    if s_mat == want_type:
                        mat_rank = 0
                    elif want_base and s_base == want_base:
                        mat_rank = 1
                    else:
                        continue
                else:
                    mat_rank = 0
                if want_rgb is not None and s.color_hex:
                    s_rgb = _parse_hex_color(s.color_hex)
                    dist_sq = sum((a - b) * (a - b) for a, b in zip(want_rgb, s_rgb))
                else:
                    dist_sq = 10**9
                tie = (0 if st.tool_map.get(t) == s.index else 1, 0 if st.loaded_slot == s.index else 1, s.index)
                candidates.append((mat_rank, dist_sq, tie, s.index))

            candidates.sort()
            best_idx = candidates[0][3] if candidates else None
            if best_idx is not None:
                used.add(best_idx)
            mapping[t] = best_idx

        self.print_mapping = mapping

    def _save_mesh_choice(self, mode: str, profile: str = "") -> None:
        self.print_mesh_mode = mode
        if mode == "saved" and profile:
            self.print_mesh_profile = profile
            self.state.start_bed_mesh_profile = profile
            val = json.dumps(profile).replace("'", "")
            self._gcode(f"SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='{val}'")
        else:
            self.print_mesh_profile = ""
            self.state.start_bed_mesh_profile = ""
            self._gcode("SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='\"\"'")

    def _ext_spool_loaded(self) -> bool:
        if self.ext_cleared:
            return False
        ext = next((s for s in self.state.slots if s.index == EXTERNAL_SLOT), None)
        if ext is not None:
            return bool(ext.present)
        return self.state.toolhead_filament

    def _start_selected_print(self) -> None:
        st = self.state
        if not self.selected_file:
            return
        if st.print_state in ("printing", "paused"):
            self._set_toast("A print is already running")
            return
        drying = [b for b, (_, _, _, is_dry) in sorted(st.box_temps.items()) if is_dry]
        if drying:
            who = f"Box {drying[0]} is" if len(drying) == 1 else f"Boxes {', '.join(str(b) for b in drying)} are"
            self._set_toast(f"{who} drying — stop drying before starting a print", 3.6)
            return

        fname = self.selected_file.path
        tools = self._file_tools(self.selected_file)
        use_external = (st.box_count == 0) or (not self.print_use_box) or any(
            self.print_mapping.get(item["tool"]) == EXTERNAL_SLOT for item in tools
        )

        if use_external:
            if not self._ext_spool_loaded():
                self._set_toast("External spool is empty — load filament first", 3.4)
                return
        else:
            mapped_any = False
            for item in tools:
                t = item["tool"]
                slot_idx = self.print_mapping.get(t)
                if slot_idx is None:
                    if self.selected_file.used_tools_named:
                        self._set_toast(f"Pick a Box slot for Filament {t + 1}", 3.0)
                        return
                    continue
                mapped_any = True
                slot = next((s for s in st.slots if s.index == slot_idx), None)
                if slot is None or not slot.present:
                    self._set_toast(f"Slot {slot_idx + 1} is empty", 3.0)
                    return
            if not mapped_any:
                self._set_toast("Pick at least one Box slot", 3.0)
                return

        lines: list[str] = []
        if st.box_count > 0:
            if use_external:
                lines.append("SAVE_VARIABLE VARIABLE=enable_box VALUE=0")
                for item in tools:
                    t = item["tool"]
                    slot_idx = self.print_mapping.get(t)
                    if slot_idx is not None:
                        lines.append(f"SAVE_VARIABLE VARIABLE=value_t{t} VALUE='\"slot{slot_idx}\"'")
            else:
                lines.append("SAVE_VARIABLE VARIABLE=enable_box VALUE=1")
                for item in tools:
                    t = item["tool"]
                    slot_idx = self.print_mapping.get(t)
                    if slot_idx is not None:
                        lines.append(f"SAVE_VARIABLE VARIABLE=value_t{t} VALUE='\"slot{slot_idx}\"'")

        if self.print_mesh_mode == "saved" and self.print_mesh_profile:
            val = json.dumps(self.print_mesh_profile).replace("'", "")
            lines.append(f"SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='{val}'")
        else:
            lines.append("SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='\"\"'")

        if st.has_polar_cooler:
            lines.append(f"SAVE_VARIABLE VARIABLE=enable_polar_cooler VALUE={1 if st.polar_cooler_enabled else 0}")

        self._pending_start_filename = fname
        if lines:
            req_id = self.client.call("printer.gcode.script", {"script": "\n".join(lines)})
            if req_id is not None:
                self._pending_start_req_id = req_id
                self._pending_print_req_id = None
            else:
                self._pending_print_req_id = self.client.call("printer.print.start", {"filename": fname})
        else:
            self._pending_print_req_id = self.client.call("printer.print.start", {"filename": fname})
        self._set_toast(f"Sending {fname.split('/')[-1]}…", 1.8)

    # ---- Slot Editor helpers ----

    def _default_preheat_presets(self) -> list[dict]:
        ch = self._chamber_heater_name()
        return [
            {
                "id": "default-pla", "name": "PLA",
                "values": {
                    "extruder": {"value": 210, "type": "heater", "active": True},
                    "heater_bed": {"value": 60, "type": "heater", "active": True},
                },
            },
            {
                "id": "default-petg", "name": "PETG",
                "values": {
                    "extruder": {"value": 250, "type": "heater", "active": True},
                    "heater_bed": {"value": 80, "type": "heater", "active": True},
                },
            },
            {
                "id": "default-abs", "name": "ABS",
                "values": {
                    "extruder": {"value": 260, "type": "heater", "active": True},
                    "heater_bed": {"value": 100, "type": "heater", "active": True},
                    ch: {"value": 50, "type": "heater", "active": True},
                },
                "gcode": "SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0.75",
            },
            {
                "id": "default-asa", "name": "ASA Heat Soak",
                "values": {
                    "heater_bed": {"value": 100, "type": "heater", "active": True},
                    ch: {"value": 60, "type": "heater", "active": True},
                },
                "gcode": "SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0.75",
            },
        ]

    def _effective_preheat_presets(self) -> list[dict]:
        return self.temp_presets if self.temp_presets else self._default_preheat_presets()

    @staticmethod
    def _preset_value_lookup(values: dict, *keys: str) -> dict | None:
        if not isinstance(values, dict):
            return None
        for k in keys:
            if k in values and isinstance(values[k], dict):
                return values[k]
        # Fallback: match by short name (last space-separated token)
        wanted = set(keys)
        for k, v in values.items():
            if isinstance(v, dict) and str(k).split()[-1] in wanted:
                return v
        return None

    @staticmethod
    def _preset_aux_pct(preset: dict) -> int:
        gc = str(preset.get("gcode") or "")
        m = re.search(r"SET_FAN_SPEED\s+FAN=auxiliary_cooling_fan\s+SPEED=([\d.]+)", gc, re.IGNORECASE)
        if m:
            try:
                return max(0, min(100, round(float(m.group(1)) * 100)))
            except ValueError:
                pass
        return 0

    def _vo_status_api_base(self) -> str:
        parsed = urllib.parse.urlparse(self.moonraker_url)
        host = parsed.hostname or "127.0.0.1"
        if host in ("127.0.0.1", "localhost"):
            return "http://127.0.0.1:7133/api"
        return f"http://{host}/vo-status/api"

    def _is_local_printer(self) -> bool:
        parsed = urllib.parse.urlparse(self.moonraker_url)
        return (parsed.hostname or "") in ("127.0.0.1", "localhost")

    def _vo_status_request(self, path: str, method: str = "GET", body: dict | None = None, timeout: float = 5.0) -> dict:
        url = self._vo_status_api_base().rstrip("/") + path
        headers = {"Accept": "application/json"}
        data = None
        if method == "POST":
            headers["X-Valve-Oil"] = "status"
            headers["Content-Type"] = "application/json"
            data = json.dumps(body if body is not None else {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw.strip() else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            msg = f"HTTP {exc.code}"
            try:
                payload = json.loads(err_body)
                if isinstance(payload, dict) and payload.get("error"):
                    msg = str(payload["error"])
            except Exception:
                pass
            raise RuntimeError(msg) from exc

    def _read_ui_version(self) -> str:
        if self._is_local_printer():
            for path in (
                Path("/home/qidi/vo-valve-oil-ui/version.json"),
                Path("/var/www/vo-valve-oil-ui/version.json"),
            ):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, dict) and data.get("version"):
                        return str(data["version"]).strip()
                except Exception:
                    pass
        parsed = urllib.parse.urlparse(self.moonraker_url)
        host = parsed.hostname or "127.0.0.1"
        for url in (f"http://{host}/valve-oil/version.json", f"http://{host}/version.json"):
            try:
                with urllib.request.urlopen(url, timeout=2.5) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if isinstance(data, dict) and data.get("version"):
                    return str(data["version"]).strip()
            except Exception:
                pass
        return ""

    def _refresh_vo_status_async(self, *, notify: bool = False) -> None:
        if self._vo_status_fetching:
            return
        self._vo_status_fetching = True

        def _run():
            try:
                status = self._vo_status_request("/status", "GET", timeout=4.0)
                ui_ver = self._read_ui_version()
                with self.lock:
                    self.vo_status = status if isinstance(status, dict) else None
                    self.vo_status_error = ""
                    if ui_ver:
                        self.vo_ui_version = ui_ver
                    if not self.vo_touchscreen_version and isinstance(self.vo_status, dict):
                        rel = self.vo_status.get("release") or {}
                        if isinstance(rel, dict) and rel.get("installed"):
                            self.vo_touchscreen_version = str(rel["installed"])
                    if notify:
                        pending = (self.vo_status or {}).get("pending") or []
                        if pending:
                            ver = pending[0].get("version") or "available"
                            self._set_toast(f"Update available: {ver}", 3.0)
                        else:
                            self._set_toast("Valve Oil is up to date", 2.5)
                    self.dirty = True
            except Exception as exc:
                with self.lock:
                    self.vo_status_error = str(exc) or "Status service unavailable"
                    if notify:
                        self._set_toast(f"Update check failed: {self.vo_status_error}", 3.5)
                    self.dirty = True
            finally:
                self._vo_status_fetching = False

        threading.Thread(target=_run, name="vo-status-fetch", daemon=True).start()

    def _vo_post_auto_update_async(self, body: dict, label: str) -> None:
        if self.vo_action_busy:
            return
        self.vo_action_busy = label
        self.dirty = True

        def _run():
            try:
                status = self._vo_status_request("/auto-update", "POST", body=body, timeout=6.0)
                with self.lock:
                    if isinstance(status, dict) and status:
                        self.vo_status = status
                    self.vo_status_error = ""
                    self._set_toast(label, 2.5)
            except Exception as exc:
                with self.lock:
                    self._set_toast(f"Failed: {exc}", 3.6)
            finally:
                with self.lock:
                    self.vo_action_busy = ""
                    self.dirty = True

        threading.Thread(target=_run, name="vo-auto-update", daemon=True).start()

    def _vo_check_updates_async(self) -> None:
        if self.vo_action_busy:
            return
        self.vo_action_busy = "Checking for updates…"
        self._set_toast("Checking for updates…", 2.4)
        self.dirty = True

        def _run():
            try:
                auto_on = bool(((self.vo_status or {}).get("auto_update") or {}).get("enabled"))
                if self._is_local_printer() and os.geteuid() == 0 and not auto_on:
                    subprocess.run(
                        ["systemctl", "start", "vo-auto-update.service"],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=35,
                        check=False,
                    )
                status = self._vo_status_request("/status", "GET", timeout=5.0)
                ui_ver = self._read_ui_version()
                with self.lock:
                    self.vo_status = status if isinstance(status, dict) else self.vo_status
                    self.vo_status_error = ""
                    if ui_ver:
                        self.vo_ui_version = ui_ver
                    pending = (self.vo_status or {}).get("pending") or []
                    if pending:
                        ver = pending[0].get("version") or "new release"
                        self._set_toast(f"Update available: {ver}", 3.2)
                    else:
                        self._set_toast("Up to date", 2.6)
            except Exception as exc:
                with self.lock:
                    self._set_toast(f"Check failed: {exc}", 3.6)
            finally:
                with self.lock:
                    self.vo_action_busy = ""
                    self.dirty = True

        threading.Thread(target=_run, name="vo-check-updates", daemon=True).start()

    def _vo_start_update_now_async(self) -> None:
        self.vo_action_modal = None
        if self.vo_action_busy:
            return
        self.vo_action_busy = "Starting Valve Oil update…"
        self._set_toast("Starting Valve Oil update…", 3.0)
        self.dirty = True

        def _run():
            try:
                resp = self._vo_status_request("/update-now", "POST", body={}, timeout=8.0)
                with self.lock:
                    job = resp.get("job") if isinstance(resp, dict) else None
                    if isinstance(self.vo_status, dict) and isinstance(job, dict):
                        self.vo_status["job"] = job
                    self._set_toast("Valve Oil update started — do not power off", 4.0)
            except Exception as exc:
                with self.lock:
                    self._set_toast(str(exc), 4.0)
            finally:
                with self.lock:
                    self.vo_action_busy = ""
                    self._vo_status_last_poll = 0.0
                    self.dirty = True

        threading.Thread(target=_run, name="vo-update-now", daemon=True).start()

    def _vo_rollback_touchscreen_async(self) -> None:
        self.vo_action_modal = None
        if not self._is_local_printer() or os.geteuid() != 0:
            self._set_toast("Screen rollback runs only on the printer", 3.2)
            return
        self.vo_action_busy = "Restoring stock QIDI touchscreen…"
        self._set_toast("Switching back to stock QIDI touchscreen…", 4.0)
        self.dirty = True

        def _run():
            script = (
                "sleep 1; "
                "systemctl disable --now vo-touchscreen.service 2>/dev/null || true; "
                "rm -f /etc/systemd/system/qidi-client.service.d/vo-touchscreen-disabled.conf; "
                "systemctl daemon-reload; "
                "systemctl unmask qidi-client.service 2>/dev/null || true; "
                "systemctl enable --now qidi-client.service"
            )
            try:
                subprocess.Popen(
                    [
                        "systemd-run", "--no-block", "--collect",
                        "--unit=vo-touchscreen-rollback",
                        "/bin/sh", "-c", script,
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception as exc:
                with self.lock:
                    self.vo_action_busy = ""
                    self._set_toast(f"Rollback failed: {exc}", 4.0)
                    self.dirty = True

        threading.Thread(target=_run, name="vo-screen-rollback", daemon=True).start()

    def _vo_uninstall_full_async(self) -> None:
        self.vo_action_modal = None
        keep_opt = not self.vo_undo_opt
        if self.vo_action_busy:
            return
        self.vo_action_busy = "Starting Valve Oil uninstall…"
        self._set_toast("Starting Valve Oil uninstall…", 3.5)
        self.dirty = True

        def _run():
            try:
                resp = self._vo_status_request(
                    "/uninstall", "POST",
                    body={"keep_system_optimizations": keep_opt},
                    timeout=8.0,
                )
                with self.lock:
                    job = resp.get("job") if isinstance(resp, dict) else None
                    if isinstance(self.vo_status, dict) and isinstance(job, dict):
                        self.vo_status["job"] = job
                    self._set_toast("Valve Oil uninstall started — do not power off", 4.5)
                if self._is_local_printer() and os.geteuid() == 0:
                    # Also restore stock QIDI screen once vo-status finishes or removes itself
                    restore_sh = (
                        "for i in $(seq 1 90); do "
                        "  systemctl is-active --quiet vo-status.service || break; "
                        "  sleep 2; "
                        "done; "
                        "systemctl disable --now vo-touchscreen.service 2>/dev/null || true; "
                        "rm -f /etc/systemd/system/qidi-client.service.d/vo-touchscreen-disabled.conf; "
                        "systemctl daemon-reload; "
                        "systemctl unmask qidi-client.service 2>/dev/null || true; "
                        "systemctl enable --now qidi-client.service"
                    )
                    subprocess.Popen(
                        [
                            "systemd-run", "--no-block", "--collect",
                            "--unit=vo-touchscreen-post-uninstall",
                            "/bin/sh", "-c", restore_sh,
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
            except Exception as exc:
                with self.lock:
                    self._set_toast(str(exc), 4.2)
            finally:
                with self.lock:
                    self.vo_action_busy = ""
                    self._vo_status_last_poll = 0.0
                    self.dirty = True

        threading.Thread(target=_run, name="vo-uninstall", daemon=True).start()

    def _refresh_identity_async(self) -> None:
        if self._identity_fetching:
            return
        self._identity_fetching = True
        base = self.moonraker_url.rstrip("/")

        def _get_db(ns: str, key: str):
            url = f"{base}/server/database/item?namespace={urllib.parse.quote(ns)}&key={urllib.parse.quote(key)}"
            try:
                with urllib.request.urlopen(url, timeout=3) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                return payload.get("result", {}).get("value")
            except Exception:
                return None

        def _run():
            try:
                raw_name = _get_db("fluidd", "uiSettings.general.instanceName")
                name = str(raw_name).strip() if isinstance(raw_name, str) else ""

                ident = _get_db("valve_oil_ui", "identity")
                if isinstance(ident, dict):
                    raw_col = ident.get("color")
                    raw_ico = ident.get("icon")
                else:
                    raw_col = _get_db("valve_oil_ui", "identity.color")
                    raw_ico = _get_db("valve_oil_ui", "identity.icon")

                norm_col = _identity_norm_hex(raw_col)
                valid_svg = raw_ico if _is_valid_svg_icon(raw_ico) else None

                with self.lock:
                    changed = (
                        name != self.printer_name
                        or norm_col != self.identity_color
                        or valid_svg != self.identity_icon_svg
                    )
                    if changed:
                        color_changed = (norm_col != self.identity_color)
                        self.printer_name = name
                        self.identity_color = norm_col
                        self.identity_icon_svg = valid_svg
                        if color_changed:
                            _apply_identity_palette(norm_col)
                            self._kbd_cache.clear()
                        self.dirty = True
            finally:
                self._identity_fetching = False

        threading.Thread(target=_run, name="identity-fetch", daemon=True).start()

    def _refresh_presets_async(self, *, notify: bool = False) -> None:
        base = self.moonraker_url.rstrip("/")
        def _run():
            found: list[dict] | None = None
            try:
                url = f"{base}/server/database/item?namespace=fluidd&key=uiSettings.dashboard.tempPresets"
                with urllib.request.urlopen(url, timeout=3.0) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                val = (payload.get("result") or {}).get("value")
                if isinstance(val, list):
                    found = [x for x in val if isinstance(x, dict) and x.get("name")]
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    found = []
            except Exception:
                pass
            with self.lock:
                if found is not None:
                    self.temp_presets = found
                    if notify:
                        msg = f"Synced {len(found)} Valve Oil UI preset(s)" if found else "No presets saved in Valve Oil UI yet"
                        self._set_toast(msg)
                    self.dirty = True
                elif notify:
                    self._set_toast("Couldn't reach Moonraker preset database", 3.0)
        threading.Thread(target=_run, name="preset-fetch", daemon=True).start()

    def _save_presets_async(self, presets: list[dict], ok_msg: str) -> None:
        base = self.moonraker_url.rstrip("/")
        payload = json.dumps({
            "namespace": "fluidd",
            "key": "uiSettings.dashboard.tempPresets",
            "value": presets,
        }).encode("utf-8")
        def _run():
            try:
                req = urllib.request.Request(
                    f"{base}/server/database/item",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=4.0) as resp:
                    resp.read()
                with self.lock:
                    self._set_toast(ok_msg)
            except Exception as exc:
                with self.lock:
                    self._set_toast(f"Failed to save preset: {exc}", 3.2)
        threading.Thread(target=_run, name="preset-save", daemon=True).start()

    def _open_preset_editor(self, preset: dict | None, *, edit_index: int | None = None) -> None:
        ch_name = self._chamber_heater_name()
        if preset is None:
            self.preset_editor_modal = {
                "edit_index": None,
                "id": f"vo-{int(time.time() * 1000)}",
                "name": f"Custom {len(self.temp_presets) + 1}",
                "nozzle": 210, "nozzle_on": True,
                "bed": 60, "bed_on": True,
                "chamber": 0, "chamber_on": False,
                "aux_fan": 0,
                "extra_values": {},
                "other_gcode": "",
            }
        else:
            vals = preset.get("values") or {}
            nz = self._preset_value_lookup(vals, "extruder")
            bd = self._preset_value_lookup(vals, "heater_bed")
            ch = self._preset_value_lookup(vals, ch_name, "chamber", f"heater_generic {ch_name}", "heater_generic chamber")
            extra_vals = {}
            if isinstance(vals, dict):
                for k, v in vals.items():
                    short = str(k).split()[-1]
                    if short not in ("extruder", "heater_bed", ch_name, "chamber"):
                        extra_vals[k] = v
            raw_gc = str(preset.get("gcode") or "")
            other_lines = [
                ln for ln in raw_gc.splitlines()
                if not re.match(r"^\s*SET_FAN_SPEED\s+FAN=auxiliary_cooling_fan\b", ln, re.IGNORECASE)
            ]
            self.preset_editor_modal = {
                "edit_index": edit_index,
                "id": preset.get("id") or f"vo-{int(time.time() * 1000)}",
                "name": str(preset.get("name") or "Preset"),
                "nozzle": round(float(nz.get("value") or 0)) if nz else 0,
                "nozzle_on": bool(nz and nz.get("active")),
                "bed": round(float(bd.get("value") or 0)) if bd else 0,
                "bed_on": bool(bd and bd.get("active")),
                "chamber": round(float(ch.get("value") or 0)) if ch else 0,
                "chamber_on": bool(ch and ch.get("active")),
                "aux_fan": self._preset_aux_pct(preset),
                "extra_values": extra_vals,
                "other_gcode": "\n".join(other_lines).strip(),
            }
        self.dirty = True

    def _save_preset_from_editor(self) -> None:
        ed = self.preset_editor_modal
        if not ed:
            return
        name = str(ed.get("name") or "").strip() or f"Custom {len(self.temp_presets) + 1}"
        ch_name = self._chamber_heater_name()
        values: dict[str, dict] = {
            "extruder": {"value": int(ed["nozzle"]), "type": "heater", "active": bool(ed["nozzle_on"])},
            "heater_bed": {"value": int(ed["bed"]), "type": "heater", "active": bool(ed["bed_on"])},
            ch_name: {"value": int(ed["chamber"]), "type": "heater", "active": bool(ed["chamber_on"])},
        }
        for k, v in (ed.get("extra_values") or {}).items():
            values[k] = v
        gc_lines = []
        if ed.get("other_gcode"):
            gc_lines.append(str(ed["other_gcode"]).strip())
        aux_pct = int(ed.get("aux_fan") or 0)
        if aux_pct > 0:
            gc_lines.append(f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={aux_pct / 100.0:.2f}")
        new_preset: dict = {
            "id": ed["id"],
            "name": name,
            "values": values,
        }
        if gc_lines:
            new_preset["gcode"] = "\n".join(gc_lines)

        updated = list(self.temp_presets)
        eidx = ed.get("edit_index")
        if isinstance(eidx, int) and 0 <= eidx < len(updated):
            updated[eidx] = new_preset
        else:
            updated.append(new_preset)
        self.temp_presets = updated
        self.preset_editor_modal = None
        self.preheat_edit_mode = False
        self._save_presets_async(updated, f"Saved '{name}' to Valve Oil UI presets")

    def _delete_preset_from_editor(self) -> None:
        ed = self.preset_editor_modal
        if not ed:
            return
        eidx = ed.get("edit_index")
        if not isinstance(eidx, int) or not (0 <= eidx < len(self.temp_presets)):
            self.preset_editor_modal = None
            return
        name = str(self.temp_presets[eidx].get("name") or "Preset")
        updated = [x for i, x in enumerate(self.temp_presets) if i != eidx]
        self.temp_presets = updated
        self.preset_editor_modal = None
        if not updated:
            self.preheat_edit_mode = False
        self._save_presets_async(updated, f"Deleted preset '{name}'")

    def _open_keyboard(self, target: str, title: str, initial: str = "", *, max_len: int = 28) -> None:
        self.kbd_modal = {
            "target": target,
            "title": title,
            "text": initial[:max_len],
            "shift": True,
            "max_len": max_len,
        }
        self.dirty = True

    def _on_kbd_done(self, target: str, value: str) -> None:
        if target == "preset_name" and self.preset_editor_modal is not None:
            if value:
                self.preset_editor_modal["name"] = value
        self.dirty = True

    def _apply_preheat_preset(self, preset: dict) -> None:
        cmds: list[str] = []
        values = preset.get("values") or {}
        if isinstance(values, dict):
            for key, cfg in values.items():
                if not isinstance(cfg, dict) or not cfg.get("active"):
                    continue
                try:
                    target = int(round(float(cfg.get("value") or 0)))
                except (TypeError, ValueError):
                    continue
                short = str(key).split()[-1]
                vtype = str(cfg.get("type") or "")
                if vtype == "fan" or str(key).startswith("temperature_fan "):
                    cmds.append(f"SET_TEMPERATURE_FAN_TARGET TEMPERATURE_FAN={short} TARGET={target}")
                else:
                    cmds.append(f"SET_HEATER_TEMPERATURE HEATER={short} TARGET={target}")
        extra = str(preset.get("gcode") or "").strip()
        if extra:
            cmds.append(extra)
        preset_has_aux = bool(re.search(r"SET_FAN_SPEED\s+FAN=auxiliary_cooling_fan\b", extra, re.IGNORECASE))
        aux_pct = self._preset_aux_pct(preset) if preset_has_aux else self.preheat_aux_fan
        if not preset_has_aux and self.preheat_aux_fan > 0:
            cmds.append(f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={self.preheat_aux_fan / 100.0:.2f}")
        if self.preheat_exhaust_fan > 0:
            cmds.append(f"SET_FAN_SPEED FAN=cooling_filter_fan SPEED={self.preheat_exhaust_fan / 100.0:.2f}")
        if cmds:
            self._gcode("\n".join(cmds))
        name = str(preset.get("name") or "Preset")
        fan_note = f" · Aux {aux_pct}%" if aux_pct > 0 else ""
        self._set_toast(f"Preheating {name}{fan_note}")
        self.subscreen = None

    def _refresh_clock_info(self) -> None:
        try:
            out = subprocess.run(["timedatectl", "status"], check=False, capture_output=True, text=True, timeout=2).stdout
            for line in out.splitlines():
                line = line.strip()
                if line.startswith("Time zone:"):
                    self.sys_timezone = line.split(":", 1)[1].strip().split()[0]
                elif line.startswith("System clock synchronized:"):
                    self.sys_ntp_synced = "yes" in line.lower()
            ts = subprocess.run(["timedatectl", "timesync-status"], check=False, capture_output=True, text=True, timeout=2).stdout
            for line in ts.splitlines():
                if line.strip().startswith("Server:"):
                    self.sys_ntp_server = line.split(":", 1)[1].strip()
                    break
        except Exception:
            self.sys_timezone = time.tzname[0] if time.tzname else "UTC"

    def _set_timezone(self, tz: str) -> None:
        res = subprocess.run(["timedatectl", "set-timezone", tz], check=False, capture_output=True, text=True, timeout=4)
        if res.returncode == 0:
            os.environ["TZ"] = tz
            if hasattr(time, "tzset"):
                time.tzset()
            self.sys_timezone = tz
            self._set_toast(f"Timezone set to {tz}")
        else:
            self._set_toast("Could not set timezone (needs root/timedatectl)")

    def _open_slot_editor(self, slot_index: int) -> None:
        self.edit_slot_index = slot_index
        self.edit_more_mat = False
        self.edit_brand_page = 0
        slot = next((s for s in self.state.slots if s.index == slot_index), None)
        db = self.state.filament_db

        # Seed from current slot if it matches a known entry in filament-0.4.json
        entry = next((e for e in db if slot and e.id == slot.filament_id), None)
        if entry is not None:
            self.edit_type = entry.type or "PLA"
            self.edit_vendor = entry.vendor
            self.edit_filament_id = entry.id
        else:
            self.edit_type = (slot.material if slot and slot.material and slot.material != "Unknown" else "PLA")
            self.edit_vendor = (slot.brand if slot and slot.brand else "")
            self.edit_filament_id = ""
            self._sync_editor_selection()

        self.edit_color = (slot.color_hex if slot and slot.color_hex else "#ECECEC")
        self.subscreen = "slot_edit"

    def _available_materials(self) -> tuple[list[str], list[str]]:
        db_types = {e.type for e in self.state.filament_db if e.type}
        core = [m for m in CORE_MATERIALS if not db_types or m in db_types]
        extra = sorted(t for t in db_types if t not in CORE_MATERIALS)
        return core or list(CORE_MATERIALS), extra

    def _vendors_for_type(self, mat_type: str) -> list[str]:
        found = {e.vendor for e in self.state.filament_db if e.type.upper() == mat_type.upper() and e.vendor}
        if not found:
            return list(PREFERRED_BRANDS[:5])
        ordered = [b for b in PREFERRED_BRANDS if b in found]
        rest = sorted(v for v in found if v not in ordered)
        return ordered + rest

    def _profiles_for_selection(self) -> list[FilamentEntry]:
        return [
            e for e in self.state.filament_db
            if e.type.upper() == self.edit_type.upper() and e.vendor.lower() == self.edit_vendor.lower()
        ]

    def _sync_editor_selection(self) -> None:
        vendors = self._vendors_for_type(self.edit_type)
        if self.edit_vendor not in vendors and vendors:
            self.edit_vendor = vendors[0]
        profiles = self._profiles_for_selection()
        if profiles:
            if not any(p.id == self.edit_filament_id for p in profiles):
                self.edit_filament_id = profiles[0].id
        else:
            self.edit_filament_id = ""

    def _dry_blocker(self, box_num: int) -> str | None:
        st = self.state
        if st.print_state in ("printing", "paused"):
            return "Can't dry while a print is running"
        if st.box_busy:
            return "Wait for the QIDI Box to finish"
        indexes = {(box_num - 1) * 4 + i for i in range(4)}
        fed = [s for s in st.slots if s.index in indexes and s.present]
        if fed or st.loaded_slot in indexes or st.hub_slot in indexes:
            return f"Empty all Box {box_num} slots before drying"
        return None

    # ---- Touch handling ----

    def _step_print_fil_offset(self, delta: int) -> bool:
        if not self.selected_file:
            return False
        tools = self._file_tools(self.selected_file)
        max_off = max(0, len(tools) - 3)
        nxt = max(0, min(max_off, self.print_fil_offset + delta))
        if nxt != self.print_fil_offset:
            self.print_fil_offset = nxt
            return True
        return False

    def _in_fil_card(self, x: int, y: int) -> bool:
        if self._active_screen() != "file_confirm" or self._fil_card_rect is None:
            return False
        rx, ry, rw, rh = self._fil_card_rect
        return rx <= x <= rx + rw and ry <= y <= ry + rh

    def handle_touch(self, action: str, x: int, y: int) -> None:
        with self.lock:
            self._last_activity = time.monotonic()
            if self.asleep:
                if action == "press":
                    self._wake()
                    self._wake_swallow = True
                elif action == "release":
                    self._wake_swallow = False
                return
            if self._wake_swallow:
                if action == "release":
                    self._wake_swallow = False
                return
            if action == "press":
                self._touch_press_pos = (x, y)
                self._fil_drag_last_y = y
                self._fil_dragged = False
                target = _hit_with_slop(self.buttons, x, y, slop=0) or _hit_with_slop(self.buttons, x, y, slop=6)
                self.pressed_button = target
                self.hold_fired = False
                if target in ("cancel", "file_delete"):
                    self.hold_start = time.monotonic()
                else:
                    self.hold_start = None
                if target in ("cancel", "file_delete"):
                    self.dirty = True
            elif action == "move":
                if self._touch_press_pos is not None and self._in_fil_card(*self._touch_press_pos):
                    dy = y - self._fil_drag_last_y
                    if abs(dy) >= 28:
                        steps = int(abs(dy) // 28)
                        delta = steps if dy < 0 else -steps
                        self._fil_drag_last_y = y
                        self._fil_dragged = True
                        self.pressed_button = None
                        self._step_print_fil_offset(delta)
                        self.dirty = True
            elif action == "release":
                press_pos = self._touch_press_pos
                dragged = self._fil_dragged
                self._touch_press_pos = None
                self._fil_dragged = False
                was_pressed = self.pressed_button
                was_hold = self.hold_start is not None
                fired = self.hold_fired
                self.pressed_button = None
                self.hold_start = None
                self.hold_fired = False
                if dragged:
                    self.dirty = True
                    return
                if press_pos is not None and self._in_fil_card(*press_pos):
                    dy = y - press_pos[1]
                    if abs(dy) >= 22:
                        steps = max(1, round(abs(dy) / 34.0))
                        delta = steps if dy < 0 else -steps
                        self._step_print_fil_offset(delta)
                        self.dirty = True
                        return
                if was_hold:
                    if not fired:
                        if was_pressed == "file_delete":
                            self._set_toast("Hold Delete for 1.5s to remove file")
                        else:
                            self._set_toast("Hold Cancel for 1.5s to stop print")
                    self.dirty = True
                    return
                if was_pressed is not None:
                    if _point_near_button(self.buttons, was_pressed, x, y, TOUCH_RELEASE_SLOP):
                        self._on_tap(was_pressed)
                    self.dirty = True

    def tick(self) -> None:
        with self.lock:
            now = time.monotonic()
            if self.toast and now >= self.toast_until:
                self.toast = ""
                self.dirty = True
            if self.pressed_button in ("cancel", "file_delete") and self.hold_start is not None and not self.hold_fired:
                elapsed = now - self.hold_start
                self.dirty = True
                if elapsed >= CANCEL_HOLD_SECONDS:
                    btn = self.pressed_button
                    self.hold_fired = True
                    self.hold_start = None
                    if btn == "cancel":
                        self.client.call("printer.print.cancel")
                        self._set_toast("Cancelling print…")
                    elif btn == "file_delete" and self.selected_file:
                        fname = self.selected_file.path
                        if self.state.print_state in ("printing", "paused") and self.state.filename == fname:
                            self._set_toast("Can't delete file while printing")
                        else:
                            self.client.call("server.files.delete_file", {"path": f"gcodes/{fname}"})
                            self.client.call("server.files.list", {"root": "gcodes"})
                            self.selected_file = None
                            self.subscreen = None
                            self._set_toast(f"Deleted {fname.split('/')[-1]}")
            if self.asleep:
                if self.state.klippy_state in KLIPPY_FAULT_STATES or self._is_runout_pause():
                    self._wake()
                elif (now - self._sleep_last_step) >= SLEEP_FRAME_SECONDS:
                    self._sleep_last_step = now
                    lw, lh, _ = _sleep_logo_rgb(self.sleep_color_idx)
                    max_x = float(WIDTH - lw - 4)
                    max_y = float(HEIGHT - 122 - lh)
                    self.sleep_x += self.sleep_dx
                    self.sleep_y += self.sleep_dy
                    hit = False
                    if self.sleep_x <= 4.0 or self.sleep_x >= max_x:
                        self.sleep_dx = -self.sleep_dx
                        self.sleep_x = max(4.0, min(max_x, self.sleep_x))
                        hit = True
                    if self.sleep_y <= 6.0 or self.sleep_y >= max_y:
                        self.sleep_dy = -self.sleep_dy
                        self.sleep_y = max(6.0, min(max_y, self.sleep_y))
                        hit = True
                    if hit:
                        self.sleep_color_idx = (self.sleep_color_idx + 1) % len(SLEEP_LOGO_COLORS)
                    self.dirty = True
            elif self._can_auto_sleep() and (now - self._last_activity) >= (self.sleep_timeout_min * 60.0):
                self._enter_sleep()
            if self.calib_modal and self.calib_modal.get("state") == "running":
                self._tick_calib_workflow(now)
                if (now - self._calib_last_tick) >= 1.0:
                    self._calib_last_tick = now
                    self.dirty = True
            if self.state.connected and (now - self._identity_last_poll) >= 15.0:
                self._identity_last_poll = now
                self._refresh_identity_async()
            vo_job_active = bool(
                self.vo_status
                and isinstance(self.vo_status.get("job"), dict)
                and self.vo_status["job"].get("state") == "running"
            )
            on_vo_screen = (
                self.tab == "settings"
                and self.subscreen in ("settings_valve_oil", "settings_about")
            )
            if (on_vo_screen or vo_job_active) and (now - self._vo_status_last_poll) >= (3.0 if vo_job_active else 8.0):
                self._vo_status_last_poll = now
                self._refresh_vo_status_async()
            if self.tab == "files" and (now - self._usb_last_check) >= 2.0:
                prev_usb = self._usb_present
                now_usb = self._has_usb_storage(force=True)
                if now_usb != prev_usb:
                    if not now_usb and self.files_source == "usb":
                        self.files_source = "printer"
                        self.files_page = 0
                    self.dirty = True

    def _has_usb_storage(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and (now - self._usb_last_check) < 2.0:
            return self._usb_present
        self._usb_last_check = now
        present = any(f.path.upper().startswith("USB/") for f in self.state.files)
        if not present and ("127.0.0.1" in self.moonraker_url or "localhost" in self.moonraker_url):
            try:
                with open("/proc/mounts", "r", encoding="utf-8", errors="ignore") as mf:
                    for line in mf:
                        parts = line.split()
                        if len(parts) < 2:
                            continue
                        dev, mnt = parts[0], parts[1].lower()
                        if dev.startswith("/dev/sd") and any(
                            tok in mnt for tok in ("/usb", "/udisk", "/media/", "/mnt/", "/gcodes/")
                        ):
                            present = True
                            break
            except OSError:
                pass
        self._usb_present = present
        return present

    def _filtered_files(self) -> list[FileEntry]:
        if self.files_source == "usb":
            return [f for f in self.state.files if f.path.upper().startswith("USB/")]
        return [f for f in self.state.files if not f.path.upper().startswith("USB/")]

    def _folder_items(self) -> list[tuple]:
        prefix = f"{self.files_folder}/" if self.files_folder else ""
        dirs: dict[str, dict] = {}
        direct_files: list[FileEntry] = []
        for entry in self.state.files:
            if entry.path.upper().startswith("USB/"):
                continue
            if prefix:
                if not entry.path.startswith(prefix):
                    continue
                rel = entry.path[len(prefix):]
            else:
                rel = entry.path
            if not rel:
                continue
            if "/" in rel:
                child, rest = rel.split("/", 1)
                if not child or child.startswith("."):
                    continue
                info = dirs.get(child)
                if info is None:
                    info = {
                        "full_path": f"{prefix}{child}",
                        "name": child,
                        "files": 0,
                        "subdirs": set(),
                        "modified": 0.0,
                    }
                    dirs[child] = info
                info["files"] += 1
                if entry.modified > info["modified"]:
                    info["modified"] = entry.modified
                if "/" in rest:
                    sub = rest.split("/", 1)[0]
                    if sub and not sub.startswith("."):
                        info["subdirs"].add(sub)
            else:
                direct_files.append(entry)

        dir_items = [
            ("dir", d["full_path"], d["name"], d["files"], len(d["subdirs"]), d["modified"])
            for d in sorted(dirs.values(), key=lambda x: x["name"].lower())
        ]
        if not self.files_folder:
            return dir_items
        direct_files.sort(key=lambda e: e.modified, reverse=True)
        file_items = [("file", e) for e in direct_files]
        return dir_items + file_items

    def _visible_file_items(self) -> list[tuple]:
        if self.files_source == "folders":
            return self._folder_items()
        return [("file", e) for e in self._filtered_files()]

    def _prefetch_files_page(self) -> None:
        items = self._visible_file_items()
        start = self.files_page * 4
        for item in items[start:start + 4]:
            if item[0] == "file":
                entry = item[1]
                if not entry.meta_loaded:
                    self.fetcher.request_file(entry.path)

    def _on_tap(self, btn_id: str) -> None:
        st = self.state
        if btn_id.startswith("nav:"):
            self.tab = btn_id.split(":", 1)[1]
            self.subscreen = None
            return
        if btn_id == "back":
            if self.subscreen in ("mesh_pick", "print_slot_pick"):
                self.subscreen = "file_confirm"
            else:
                self.subscreen = None
            return
        if btn_id == "firmware_restart":
            self.client.call("printer.firmware_restart")
            self._set_toast("Restarting firmware…")
            return

        # Home actions
        if btn_id == "home:preheat":
            if st.bed_target > 0 or st.nozzle_target > 0 or st.chamber_target > 0:
                self._gcode("TURN_OFF_HEATERS")
                self._set_toast("Heaters turned off")
            else:
                self.preheat_page = 0
                self._refresh_presets_async()
                self.subscreen = "preheat"
            return
        if btn_id.startswith("preheat_aux:"):
            self.preheat_aux_fan = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("preheat_exh:"):
            self.preheat_exhaust_fan = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("box_edit_slot:"):
            idx = int(btn_id.split(":")[1])
            self.selected_slot_index = idx
            if idx == EXTERNAL_SLOT:
                self.ext_cleared = False
            self._open_slot_editor(idx)
            return
        if btn_id == "box:ext_clear":
            self.ext_cleared = not self.ext_cleared
            self._set_toast("External spool set to Empty" if self.ext_cleared else "External spool set to Loaded")
            return
        if btn_id.startswith("dry_preset:"):
            _, t_str, h_str = btn_id.split(":")
            self.dry_temp = int(t_str)
            self.dry_hours = int(h_str)
            return
        if btn_id == "settings:about":
            self._refresh_vo_status_async()
            self.subscreen = "settings_about"
            return
        if btn_id == "settings:screen":
            self._refresh_clock_info()
            self.subscreen = "settings_screen"
            return
        if btn_id.startswith("set_tz:"):
            self._set_timezone(btn_id.split(":", 1)[1])
            return
        if btn_id.startswith("set_bright:"):
            pct = int(btn_id.split(":", 1)[1])
            self.screen_brightness_pct = max(10, min(100, pct))
            self.backlight.set_percent(self.screen_brightness_pct)
            self._save_display_prefs()
            return
        if btn_id.startswith("set_sleep:"):
            mins = int(btn_id.split(":", 1)[1])
            self.sleep_timeout_min = mins
            self._save_display_prefs()
            return
        if btn_id == "screen:sleep_now":
            self._enter_sleep()
            return
        if btn_id == "screen:toggle_sleep_light":
            self.sleep_light_off = not self.sleep_light_off
            self._save_display_prefs()
            self._set_toast("Chamber light will turn off on idle sleep" if self.sleep_light_off else "Chamber light stays on during sleep")
            return
        if btn_id == "calib_modal:ok":
            self.calib_modal = None
            return
        if btn_id == "calib_modal:skip_soak":
            m = self.calib_modal
            if m and m.get("state") == "running" and m.get("phase") == "soaking":
                self._launch_bed_mesh_probe_phase(m, note="Skipped remaining soak timer.")
            return
        if btn_id == "calib_modal:stop":
            self._abort_calib_workflow()
            return
        # On-screen keyboard modal handlers
        if self.kbd_modal is not None:
            if btn_id == "kbd:cancel":
                self.kbd_modal = None
                return
            if btn_id == "kbd:done":
                km = self.kbd_modal
                self.kbd_modal = None
                self._on_kbd_done(km.get("target", ""), km.get("text", "").strip())
                return
            if btn_id == "kbd:shift":
                self.kbd_modal["shift"] = not self.kbd_modal.get("shift", False)
                return
            if btn_id == "kbd:del":
                self.kbd_modal["text"] = self.kbd_modal.get("text", "")[:-1]
                return
            if btn_id == "kbd:clear":
                self.kbd_modal["text"] = ""
                return
            if btn_id == "kbd:space":
                cur = self.kbd_modal.get("text", "")
                if len(cur) < int(self.kbd_modal.get("max_len", 28)):
                    self.kbd_modal["text"] = cur + " "
                return
            if btn_id.startswith("kbd:ch:"):
                ch = btn_id[7:]
                cur = self.kbd_modal.get("text", "")
                if len(cur) < int(self.kbd_modal.get("max_len", 28)):
                    if self.kbd_modal.get("shift"):
                        ch = ch.upper()
                    self.kbd_modal["text"] = cur + ch
                return
            return

        # Preheat presets & Preset Editor handlers
        if btn_id == "preheat:sync":
            self._refresh_presets_async(notify=True)
            return
        if btn_id == "preheat:new":
            self._open_preset_editor(None)
            return
        if btn_id.startswith("preheat:page:"):
            self.preheat_page = max(0, self.preheat_page + int(btn_id.split(":")[2]))
            return
        if btn_id.startswith("preheat_edit:"):
            idx = int(btn_id.split(":")[1])
            presets = self._effective_preheat_presets()
            if 0 <= idx < len(presets):
                is_saved = bool(self.temp_presets)
                self._open_preset_editor(presets[idx], edit_index=idx if is_saved else None)
            return
        if btn_id.startswith("preheat_run:"):
            idx = int(btn_id.split(":")[1])
            presets = self._effective_preheat_presets()
            if 0 <= idx < len(presets):
                self._apply_preheat_preset(presets[idx])
            return
        if btn_id == "preset_ed:close":
            self.preset_editor_modal = None
            return
        if btn_id == "preset_ed:type_name":
            if self.preset_editor_modal is not None:
                self._open_keyboard("preset_name", "Preset name", str(self.preset_editor_modal.get("name") or ""), max_len=24)
            return
        if btn_id.startswith("preset_ed:qname:"):
            if self.preset_editor_modal is not None:
                qname = btn_id.split(":", 2)[2]
                self.preset_editor_modal["name"] = qname
                defaults = {
                    "PLA": (210, True, 60, True, 0, False, 0),
                    "PETG": (250, True, 80, True, 0, False, 0),
                    "ABS": (260, True, 100, True, 50, True, 75),
                    "ASA": (260, True, 100, True, 60, True, 75),
                    "PA-CF": (290, True, 100, True, 55, True, 75),
                    "Heat Soak": (0, False, 100, True, 60, True, 75),
                }
                if self.preset_editor_modal.get("edit_index") is None and qname in defaults:
                    nz, nza, bd, bda, ch, cha, aux = defaults[qname]
                    self.preset_editor_modal.update({
                        "nozzle": nz, "nozzle_on": nza,
                        "bed": bd, "bed_on": bda,
                        "chamber": ch, "chamber_on": cha,
                        "aux_fan": aux,
                    })
            return
        if btn_id.startswith("preset_ed:toggle:"):
            if self.preset_editor_modal is not None:
                h = btn_id.split(":")[2]
                key_on = f"{h}_on"
                now_on = not bool(self.preset_editor_modal.get(key_on))
                self.preset_editor_modal[key_on] = now_on
                if now_on and int(self.preset_editor_modal.get(h, 0)) <= 0:
                    self.preset_editor_modal[h] = {"nozzle": 210, "bed": 60, "chamber": 50}.get(h, 60)
            return
        if btn_id.startswith("preset_ed:step:"):
            if self.preset_editor_modal is not None:
                _, _, h, delta_s = btn_id.split(":")
                delta = int(delta_s)
                limits = {"nozzle": (0, 350, 200), "bed": (0, 120, 60), "chamber": (0, 65, 45)}
                lo, hi, start_v = limits[h]
                cur = int(self.preset_editor_modal.get(h, 0))
                if not self.preset_editor_modal.get(f"{h}_on"):
                    self.preset_editor_modal[f"{h}_on"] = True
                    cur = start_v if cur <= 0 else cur
                else:
                    cur = max(lo, min(hi, cur + delta))
                self.preset_editor_modal[h] = cur
            return
        if btn_id.startswith("preset_ed:aux:"):
            if self.preset_editor_modal is not None:
                self.preset_editor_modal["aux_fan"] = int(btn_id.split(":")[2])
            return
        if btn_id == "preset_ed:save":
            self._save_preset_from_editor()
            return
        if btn_id == "preset_ed:delete":
            self._delete_preset_from_editor()
            return
        if btn_id == "edit_rfid_write":
            self._open_rfid_write_modal()
            return
        if btn_id == "rfid_write:cancel":
            self.rfid_write_modal = None
            return
        if btn_id == "rfid_write:confirm":
            self._execute_rfid_write()
            return
        if btn_id == "home:fans":
            self.tab = "control"
            self.control_tab = "fans"
            self.subscreen = None
            return
        if btn_id == "fans:all_off":
            self._gcode(
                "M106 S0\n"
                "SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0\n"
                "SET_FAN_SPEED FAN=cooling_filter_fan SPEED=0"
            )
            self._set_toast("All fans turned off")
            return
        if btn_id.startswith("tune_off:"):
            key = btn_id.split(":", 1)[1]
            if key == "nozzle":
                self._gcode("SET_HEATER_TEMPERATURE HEATER=extruder TARGET=0")
                self._set_toast("Nozzle heater off")
            elif key == "bed":
                self._gcode("SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0")
                self._set_toast("Bed heater off")
            elif key == "chamber":
                self._gcode(f"SET_HEATER_TEMPERATURE HEATER={self._chamber_heater_name()} TARGET=0")
                self._set_toast("Chamber heater off")
            elif key == "part":
                self._gcode("M106 S0")
                self._set_toast("Part cooling fan off")
            elif key == "aux":
                self._gcode("SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0")
                self._set_toast("Auxiliary fan off")
            elif key == "exhaust":
                self._gcode("SET_FAN_SPEED FAN=cooling_filter_fan SPEED=0")
                self._set_toast("Exhaust fan off")
            return

        if btn_id == "mesh_setup:close":
            self.mesh_setup_modal = None
            return
        if btn_id.startswith("mesh_setup:preset:"):
            parts = btn_id.split(":")
            if self.mesh_setup_modal and len(parts) == 4:
                self._set_mesh_setup_temps(int(parts[2]), int(parts[3]))
            return
        if btn_id.startswith("mesh_setup:bed:"):
            if self.mesh_setup_modal:
                delta = int(btn_id.split(":")[2])
                nb = max(0, min(120, int(self.mesh_setup_modal["bed"]) + delta))
                self._set_mesh_setup_temps(nb, int(self.mesh_setup_modal["chamber"]))
            return
        if btn_id.startswith("mesh_setup:chamber:"):
            if self.mesh_setup_modal:
                delta = int(btn_id.split(":")[2])
                nc = max(0, min(65, int(self.mesh_setup_modal["chamber"]) + delta))
                self._set_mesh_setup_temps(int(self.mesh_setup_modal["bed"]), nc)
            return
        if btn_id.startswith("mesh_setup:aux:"):
            if self.mesh_setup_modal:
                delta = int(btn_id.split(":")[2])
                na = max(0, min(100, int(self.mesh_setup_modal.get("aux_fan", 0)) + delta))
                self.mesh_setup_modal["aux_fan"] = na
                self.mesh_setup_modal["aux_manual"] = True
            return
        if btn_id.startswith("mesh_setup:mode:"):
            if self.mesh_setup_modal:
                mode = btn_id.split(":")[2]
                if self.mesh_setup_modal["bed"] <= 0 and mode != "none":
                    self._set_toast("Set a bed temperature above 0 °C to use heat soak", 2.5)
                elif mode == "movement" and "vo_bed_soak" not in self.raw_status:
                    self._set_toast("vo_bed_soak is not loaded on this printer", 2.8)
                else:
                    self.mesh_setup_modal["mode"] = mode
            return
        if btn_id.startswith("mesh_setup:soak_min:"):
            if self.mesh_setup_modal:
                delta = int(btn_id.split(":")[2])
                cur_m = int(self.mesh_setup_modal["soak_min"])
                self.mesh_setup_modal["soak_min"] = max(2, min(90, cur_m + delta))
                self.mesh_setup_modal["mode"] = "timed"
            return
        if btn_id == "mesh_setup:start":
            if self.mesh_setup_modal:
                cfg = dict(self.mesh_setup_modal)
                self.mesh_setup_modal = None
                self._start_bed_mesh_workflow(cfg)
            return
        if btn_id == "calib_modal:save":
            self.calib_modal = None
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes before SAVE_CONFIG", 3.2)
                return
            self._gcode("SAVE_CONFIG")
            self._set_toast("Saving config & restarting Klipper…", 3.6)
            return
        if btn_id == "settings:wifi":
            self._refresh_wifi_info(scan=False)
            self.subscreen = "settings_wifi"
            return
        if btn_id == "settings:valve_oil":
            self.vo_settings_page = 0
            self.vo_settings_tab = "guards"
            self._refresh_vo_status_async()
            self.subscreen = "settings_valve_oil"
            return
        if btn_id == "settings:bed_mesh":
            self.bed_mesh_page = 0
            self._refresh_bed_soak_runs_async()
            self.subscreen = "settings_bed_mesh"
            return
        if btn_id == "settings:input_shaper":
            self.subscreen = "settings_input_shaper"
            return
        if btn_id == "settings:load_cell":
            self.subscreen = "settings_load_cell"
            return
        if btn_id == "settings:camera":
            self._refresh_webcams_async()
            self.subscreen = "settings_camera"
            return
        if btn_id == "wifi:refresh":
            self._refresh_wifi_info(scan=True)
            self._set_toast("Scanning Wi-Fi networks…", 2.0)
            return
        if btn_id.startswith("vo_set:toggle:"):
            var = btn_id.split(":", 2)[2]
            default = var in (
                "vo_keep_loaded_between_prints", "vo_homing_guard",
                "vo_step_loss_monitor", "vo_box_humidity_warning", "vo_resonance_sweep",
            )
            cur = self._vo_var_bool(var, default)
            nxt = 0 if cur else 1
            self._gcode(f"SAVE_VARIABLE VARIABLE={var} VALUE={nxt}")
            svv = self.raw_status.setdefault("save_variables", {}).setdefault("variables", {})
            svv[var] = nxt
            self._set_toast(f"{var.replace('vo_', '').replace('_', ' ').title()}: {'On' if nxt else 'Off'}")
            return
        if btn_id.startswith("vo_set:page:"):
            delta = int(btn_id.split(":")[2])
            self.vo_settings_page = max(0, min(1, self.vo_settings_page + delta))
            return
        if btn_id.startswith("vo_tab:"):
            self.vo_settings_tab = btn_id.split(":", 1)[1]
            if self.vo_settings_tab in ("updates", "rollback"):
                self._refresh_vo_status_async()
            return
        if btn_id == "vo_upd:auto":
            cur = bool(((self.vo_status or {}).get("auto_update") or {}).get("enabled"))
            nxt = not cur
            self._vo_post_auto_update_async({"enabled": nxt}, f"Auto-update: {'On' if nxt else 'Off'}")
            return
        if btn_id == "vo_upd:dev":
            cur = bool(((self.vo_status or {}).get("auto_update") or {}).get("experimental"))
            nxt = not cur
            self._vo_post_auto_update_async({"experimental": nxt}, f"Dev channel: {'On' if nxt else 'Off'}")
            return
        if btn_id == "vo_upd:check":
            self._vo_check_updates_async()
            return
        if btn_id == "vo_upd:run":
            upd = (self.vo_status or {}).get("update_now") or {}
            if not upd.get("allowed", False):
                blocked = upd.get("blocked_by") or []
                reason = "; ".join(str(b.get("message") or "") for b in blocked if b.get("message")) or "Update currently blocked"
                self._set_toast(reason, 3.6)
                return
            self.vo_action_modal = {"kind": "update_now"}
            return
        if btn_id == "vo_rb:screen":
            if self._is_print_busy():
                self._set_toast("Finish or cancel the active print before switching screens", 3.4)
                return
            self.vo_action_modal = {"kind": "rollback_screen"}
            return
        if btn_id == "vo_rb:undo_opt":
            self.vo_undo_opt = not self.vo_undo_opt
            return
        if btn_id == "vo_rb:uninstall":
            un = (self.vo_status or {}).get("uninstall") or {}
            if not un.get("allowed", False):
                blocked = un.get("blocked_by") or []
                reason = "; ".join(str(b.get("message") or "") for b in blocked if b.get("message")) or "Uninstall currently blocked"
                self._set_toast(reason, 3.6)
                return
            self.vo_action_modal = {"kind": "uninstall_vo"}
            return
        if btn_id == "vo_modal:cancel":
            self.vo_action_modal = None
            return
        if btn_id == "vo_modal:confirm":
            kind = (self.vo_action_modal or {}).get("kind")
            if kind == "update_now":
                self._vo_start_update_now_async()
            elif kind == "rollback_screen":
                self._vo_rollback_touchscreen_async()
            elif kind == "uninstall_vo":
                self._vo_uninstall_full_async()
            return
        if btn_id.startswith("smesh:page:"):
            delta = int(btn_id.split(":")[2])
            max_p = max(0, (len(st.bed_meshes) - 1) // 4)
            self.bed_mesh_page = max(0, min(max_p, self.bed_mesh_page + delta))
            return
        if btn_id.startswith("smesh:load:"):
            name = btn_id.split(":", 2)[2]
            if self._is_print_busy():
                self._set_toast("Can't change bed mesh while printing", 3.0)
                return
            if st.active_bed_mesh == name:
                self._gcode("BED_MESH_CLEAR")
                st.active_bed_mesh = ""
                self._set_toast(f"Cleared active mesh ({name})")
            else:
                self._gcode(f"BED_MESH_PROFILE LOAD={name}")
                self._set_toast(f"Loading mesh {name}")
            return
        if btn_id.startswith("smesh:default:"):
            name = btn_id.split(":", 2)[2]
            svv = self.raw_status.setdefault("save_variables", {}).setdefault("variables", {})
            if name:
                if st.start_bed_mesh_profile == name:
                    self._set_toast(f"'{name}' is already the print-start default")
                    return
                self._gcode(f"SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='\"{name}\"'")
                svv["vo_start_bed_mesh_profile"] = name
                st.start_bed_mesh_profile = name
                self._set_toast(f"Print-start default set to saved mesh: {name}")
            else:
                if not st.start_bed_mesh_profile:
                    self._set_toast("Adaptive (KAMP) is already the print-start default")
                    return
                self._gcode("SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='\"\"'")
                svv["vo_start_bed_mesh_profile"] = ""
                st.start_bed_mesh_profile = ""
                self._set_toast("Print-start default set to Adaptive (KAMP)")
            return
        if btn_id == "smesh:calibrate":
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes to calibrate bed mesh", 3.2)
                return
            self._open_mesh_setup_modal()
            return
        if btn_id == "shaper:toggle_sweep":
            cur = self._vo_var_bool("vo_resonance_sweep", True)
            nxt = 0 if cur else 1
            self._gcode(f"SAVE_VARIABLE VARIABLE=vo_resonance_sweep VALUE={nxt}")
            svv = self.raw_status.setdefault("save_variables", {}).setdefault("variables", {})
            svv["vo_resonance_sweep"] = nxt
            self._set_toast(f"Sweeping resonance test: {'On' if nxt else 'Off'}")
            return
        if btn_id.startswith("shaper:pick:"):
            self.shaper_axis = btn_id.split(":")[2]
            return
        if btn_id == "shaper:calibrate":
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes to run Input Shaper", 3.2)
                return
            axis = self.shaper_axis
            if axis == "x":
                self._start_calib(
                    "shaper", "Input shaper (X axis)", "G28\nSHAPER_CALIBRATE AXIS=X",
                    est_sec=60.0, can_save=True, extra={"axis": "x"},
                )
            elif axis == "y":
                self._start_calib(
                    "shaper", "Input shaper (Y axis)", "G28\nSHAPER_CALIBRATE AXIS=Y",
                    est_sec=60.0, can_save=True, extra={"axis": "y"},
                )
            else:
                self._start_calib(
                    "shaper", "Input shaper (X & Y)", "G28\nSHAPER_CALIBRATE",
                    est_sec=120.0, can_save=True, extra={"axis": "all"},
                )
            return
        if btn_id == "lc:probe_acc":
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes to test probe accuracy", 3.2)
                return
            self._start_calib(
                "probe_acc", "Probe accuracy test", "VO_PROBE_ACCURACY_CENTER",
                est_sec=45.0, can_save=False, extra={"total_samples": 10},
            )
            return
        if btn_id == "lc:screws":
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes to check bed screws", 3.2)
                return
            self._start_calib(
                "screws", "Bed screws tilt check", "G28\nSCREWS_TILT_CALCULATE",
                est_sec=65.0, can_save=False, extra={"expected_pts": 4},
            )
            return
        if btn_id == "lc:home":
            if self._is_print_busy():
                self._set_toast("Can't home while a print is active", 3.0)
                return
            self._start_calib("home", "Homing all axes", "G28", est_sec=25.0, can_save=False)
            return
        if btn_id == "calib:save_config":
            if self._is_print_busy():
                self._set_toast("Wait until the print finishes before SAVE_CONFIG", 3.2)
                return
            self._gcode("SAVE_CONFIG")
            self._set_toast("Saving config & restarting Klipper…", 3.6)
            return
        if btn_id == "cam:timelapse":
            if not st.has_timelapse:
                self._set_toast("Moonraker Timelapse component is not installed", 3.0)
                return
            nxt = not st.timelapse_enabled
            st.timelapse_enabled = nxt
            self.client.call("machine.timelapse.post_settings", {"enabled": nxt})
            self._set_toast(f"Timelapse {'enabled' if nxt else 'disabled'}")
            return
        if btn_id == "cam:refresh":
            self._refresh_webcams_async()
            self._set_toast("Refreshing cameras…", 2.0)
            return
        if btn_id in ("home:load", "home:box"):
            self.tab = "box"
            self.subscreen = None
            return
        if btn_id == "home:home_all":
            self._gcode("G28")
            self._set_toast("Homing all axes (G28)")
            return
        if btn_id == "home:light":
            val = 0 if st.light_on else 1
            self._gcode(f"SET_PIN PIN=caselight VALUE={val}")
            return
        if btn_id == "home:reprint" and st.last_print_name:
            match = next((f for f in st.files if f.path == st.last_print_name), None)
            entry = match or FileEntry(path=st.last_print_name)
            self.tab = "files"
            self._open_print_setup(entry)
            return
        if btn_id == "home:temps":
            self.tab = "control"
            self.control_tab = "heat"
            return

        # Printing / Tune / Runout / Finished actions
        if btn_id == "print:pause":
            if st.print_state == "paused":
                self.client.call("printer.print.resume")
                self._set_toast("Resuming print")
            else:
                self.client.call("printer.print.pause")
                self._set_toast("Pausing print")
            return
        if btn_id.startswith("runout:pick:"):
            idx = int(btn_id.split(":")[2])
            slot = next((s for s in st.slots if s.index == idx), None)
            if slot is None or not slot.present:
                self._set_toast(f"Box {idx // 4 + 1} slot {idx % 4 + 1} is empty")
                return
            self.runout_selected_slot = idx
            return
        if btn_id.startswith("runout:box_page:"):
            delta = int(btn_id.split(":")[2])
            max_page = max(0, (st.box_count - 1) // 2)
            self.runout_box_page = max(0, min(max_page, self.runout_box_page + delta))
            return
        if btn_id == "runout:refill":
            rslot = self._runout_slot_index()
            if rslot is None or rslot == EXTERNAL_SLOT:
                if st.toolhead_filament:
                    self.client.call("printer.print.resume")
                    self._set_toast("Resuming print…")
                else:
                    self._set_toast("Push a new spool into the toolhead, then continue", 3.2)
                return
            slot = next((s for s in st.slots if s.index == rslot), None)
            if slot and slot.present:
                self.runout_selected_slot = rslot
                self._set_toast(f"Box {rslot // 4 + 1} slot {rslot % 4 + 1} detected — tap Continue")
            else:
                self._set_toast(f"Insert a new spool into Box {rslot // 4 + 1} slot {rslot % 4 + 1}, then continue", 3.4)
            return
        if btn_id == "runout:continue":
            self._continue_from_runout()
            return
        if btn_id == "done:again":
            fname = st.filename or st.last_print_name
            if not fname:
                return
            entry = next((f for f in st.files if f.path == fname), None) or FileEntry(path=fname)
            self.done_dismissed_key = self._done_job_key()
            self._open_print_setup(entry)
            self.tab = "files"
            self.subscreen = "file_confirm"
            return
        if btn_id == "done:clear":
            self.done_dismissed_key = self._done_job_key()
            self._gcode("SDCARD_RESET_FILE")
            self.tab = "home"
            self.subscreen = None
            return
        if btn_id == "print:tune":
            self.subscreen = "tune"
            return
        if btn_id.startswith("tune:"):
            _, key, sign = btn_id.split(":")
            d = 1 if sign == "+" else -1
            if key == "nozzle":
                t = max(0, min(350, round(st.nozzle_target) + d * self.temp_step))
                self._gcode(f"M104 S{t}")
            elif key == "bed":
                t = max(0, min(120, round(st.bed_target) + d * self.temp_step))
                self._gcode(f"M140 S{t}")
            elif key == "chamber":
                t = max(0, min(65, round(st.chamber_target) + d * self.temp_step))
                self._gcode(f"M141 S{t}")
            elif key == "speed":
                v = max(20, min(200, st.speed_pct + d * 5))
                self._gcode(f"M220 S{v}")
            elif key == "flow":
                v = max(50, min(150, st.flow_pct + d * 2))
                self._gcode(f"M221 S{v}")
            elif key == "z":
                self._gcode(f"SET_GCODE_OFFSET Z_ADJUST={d * self.z_step:+.3f} MOVE=1")
            elif key == "part":
                v = max(0, min(100, st.part_fan + d * 10))
                self._gcode(f"M106 S{round(v * 2.55)}")
            elif key == "aux":
                v = max(0, min(100, st.aux_fan + d * 10))
                self._gcode(f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={v / 100.0:.2f}")
            elif key == "exhaust":
                v = max(0, min(100, st.exhaust_fan + d * 10))
                self._gcode(f"SET_FAN_SPEED FAN=cooling_filter_fan SPEED={v / 100.0:.2f}")
            return
        if btn_id.startswith("zstep:"):
            self.z_step = float(btn_id.split(":")[1])
            return
        if btn_id.startswith("tstep:"):
            self.temp_step = int(btn_id.split(":")[1])
            return

        # Files actions
        if btn_id.startswith("files_src:"):
            new_src = btn_id.split(":")[1]
            if new_src != self.files_source or new_src == "folders":
                if new_src != self.files_source:
                    self.files_folder = ""
                self.files_source = new_src
                self.files_page = 0
                self._prefetch_files_page()
            return
        if btn_id == "files_dir:up":
            if "/" in self.files_folder:
                self.files_folder = self.files_folder.rsplit("/", 1)[0]
            else:
                self.files_folder = ""
            self.files_page = 0
            self._prefetch_files_page()
            return
        if btn_id == "files_dir:root":
            self.files_folder = ""
            self.files_page = 0
            self._prefetch_files_page()
            return
        if btn_id.startswith("files_dir_open:"):
            idx = int(btn_id.split(":")[1])
            visible = self._visible_file_items()
            if 0 <= idx < len(visible) and visible[idx][0] == "dir":
                self.files_folder = visible[idx][1]
                self.files_page = 0
                self._prefetch_files_page()
            return
        if btn_id.startswith("files_page:"):
            delta = int(btn_id.split(":")[1])
            total = len(self._visible_file_items())
            max_page = max(0, (total - 1) // 4)
            self.files_page = max(0, min(max_page, self.files_page + delta))
            self._prefetch_files_page()
            return
        if btn_id.startswith("file_open:"):
            idx = int(btn_id.split(":")[1])
            visible = self._visible_file_items()
            if 0 <= idx < len(visible) and visible[idx][0] == "file":
                self._open_print_setup(visible[idx][1])
            return
        if btn_id == "file_start" and self.selected_file:
            self._start_selected_print()
            return
        if btn_id.startswith("print_fil_step:") and self.selected_file:
            delta = int(btn_id.split(":")[1])
            self._step_print_fil_offset(delta)
            return
        if btn_id.startswith("print_pick_tool:") and self.selected_file:
            self.print_pick_tool = int(btn_id.split(":")[1])
            cur_slot = self.print_mapping.get(self.print_pick_tool)
            if cur_slot is not None and 0 <= cur_slot < st.box_count * 4:
                self.print_slot_box_tab = (cur_slot // 4) + 1
            else:
                self.print_slot_box_tab = 1
            self.subscreen = "print_slot_pick"
            return
        if btn_id.startswith("print_slot_box:"):
            self.print_slot_box_tab = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("print_assign_slot:") and self.selected_file:
            slot_idx = int(btn_id.split(":")[1])
            self.print_mapping_manual = True
            self.print_mapping[self.print_pick_tool] = slot_idx
            if slot_idx == EXTERNAL_SLOT:
                self.print_use_box = False
            else:
                self.print_use_box = True
                for item in self._file_tools(self.selected_file):
                    t = item["tool"]
                    if t != self.print_pick_tool and self.print_mapping.get(t) == EXTERNAL_SLOT:
                        self.print_mapping[t] = None
            self.subscreen = "file_confirm"
            return
        if btn_id == "print_use_box" and self.selected_file and st.box_count > 0:
            self.print_use_box = not self.print_use_box
            self.print_mapping_manual = False
            self._auto_match_print_slots()
            return
        if btn_id == "print_mesh:adaptive":
            self._save_mesh_choice("adaptive")
            return
        if btn_id == "print_mesh:full":
            self._save_mesh_choice("full")
            return
        if btn_id == "print_mesh:pick":
            self.mesh_pick_page = 0
            self.subscreen = "mesh_pick"
            return
        if btn_id == "mesh_pick:adaptive":
            self._save_mesh_choice("adaptive")
            self.subscreen = "file_confirm"
            return
        if btn_id == "mesh_pick:full":
            self._save_mesh_choice("full")
            self.subscreen = "file_confirm"
            return
        if btn_id.startswith("mesh_pick_page:"):
            delta = int(btn_id.split(":")[1])
            max_p = max(0, (len(st.bed_meshes) - 1) // 4)
            self.mesh_pick_page = max(0, min(max_p, self.mesh_pick_page + delta))
            return
        if btn_id.startswith("mesh_pick_saved:"):
            mname = btn_id.split(":", 1)[1]
            self._save_mesh_choice("saved", mname)
            self.subscreen = "file_confirm"
            return
        if btn_id == "print_toggle:timelapse":
            if not st.has_timelapse:
                self._set_toast("Moonraker timelapse is not enabled")
                return
            new_val = not st.timelapse_enabled
            st.timelapse_enabled = new_val
            self.client.call("machine.timelapse.post_settings", {"enabled": new_val})
            return
        if btn_id == "print_toggle:polar":
            new_val = not st.polar_cooler_enabled
            st.polar_cooler_enabled = new_val
            self._gcode(f"SAVE_VARIABLE VARIABLE=enable_polar_cooler VALUE={1 if new_val else 0}")
            return

        # Box actions (real macros from box-model.ts)
        if btn_id.startswith("box_tab:"):
            val = btn_id.split(":")[1]
            self.selected_box = "ext" if val == "ext" else int(val)
            if self.selected_box == "ext":
                self.selected_slot_index = EXTERNAL_SLOT
            else:
                base = (int(self.selected_box) - 1) * 4
                if not (base <= self.selected_slot_index < base + 4):
                    self.selected_slot_index = base
            return
        if btn_id.startswith("box_slot:"):
            idx = int(btn_id.split(":")[1])
            slot = next((s for s in st.slots if s.index == idx), None)
            if self.selected_slot_index == idx or (slot is not None and not slot.present):
                self.selected_slot_index = idx
                self._open_slot_editor(idx)
            else:
                self.selected_slot_index = idx
            return
        if btn_id == "box:edit":
            self._open_slot_editor(self.selected_slot_index)
            return
        if btn_id == "box:load":
            idx = EXTERNAL_SLOT if self.selected_box == "ext" else self.selected_slot_index
            if st.box_busy or st.print_state == "printing":
                self._set_toast("Printer or Box is busy")
                return
            cmd = f"LOAD_FILAMENT_CONTROL SLOT={idx}" if st.has_controller else f"E_LOAD slot={idx}"
            self._gcode(cmd)
            lbl = "external spool" if idx == EXTERNAL_SLOT else f"slot {idx % 4 + 1}"
            self._set_toast(f"Loading {lbl}…")
            return
        if btn_id == "box:unload":
            if st.box_busy or st.print_state == "printing":
                self._set_toast("Printer or Box is busy")
                return
            if self.selected_box == "ext":
                idx = EXTERNAL_SLOT
            else:
                b_indexes = {(int(self.selected_box) - 1) * 4 + i for i in range(4)}
                if st.loaded_slot in b_indexes:
                    idx = st.loaded_slot
                elif st.hub_slot in b_indexes:
                    idx = st.hub_slot
                else:
                    idx = self.selected_slot_index
            cold = " COLD=1" if (st.can_cold and st.print_state != "paused" and idx != EXTERNAL_SLOT) else ""
            cmd = f"UNLOAD_FILAMENT_CONTROL SLOT={idx}{cold}" if st.has_controller else f"E_UNLOAD slot={idx}"
            self._gcode(cmd)
            lbl = "external spool" if idx == EXTERNAL_SLOT else f"slot {idx % 4 + 1}"
            self._set_toast(f"Unloading {lbl}…")
            return
        if btn_id == "box:dry":
            bnum = int(self.selected_box) if isinstance(self.selected_box, int) else 1
            _, _, tgt, drying = st.box_temps.get(bnum, (0.0, 0.0, 0.0, False))
            if drying or tgt > 0:
                self._gcode(f"BOX_STOP_DRYING BOX={bnum}")
                self._set_toast(f"Stopping Box {bnum} dryer")
                return
            blocker = self._dry_blocker(bnum)
            if blocker:
                self._set_toast(blocker, seconds=3.2)
                return
            self.dry_box_num = bnum
            self.subscreen = "box_dry"
            return

        # Dryer subscreen
        if btn_id.startswith("dry_temp:"):
            self.dry_temp = int(btn_id.split(":")[1])
            return
        if btn_id.startswith("dry_hours:"):
            self.dry_hours = int(btn_id.split(":")[1])
            return
        if btn_id == "dry_start":
            blocker = self._dry_blocker(self.dry_box_num)
            if blocker:
                self._set_toast(blocker, seconds=3.2)
                return
            self._gcode(f"BOX_START_DRYING BOX={self.dry_box_num} TEMP={self.dry_temp} TIME={self.dry_hours}")
            self.subscreen = None
            self._set_toast(f"Drying Box {self.dry_box_num} at {self.dry_temp} °C for {self.dry_hours}h")
            return

        # Slot editor actions (11-slot)
        if btn_id == "edit_mat_more":
            self.edit_more_mat = not self.edit_more_mat
            return
        if btn_id.startswith("edit_mat:"):
            self.edit_type = btn_id.split(":", 1)[1]
            self.edit_brand_page = 0
            self._sync_editor_selection()
            return
        if btn_id == "edit_brand_more":
            vendors = self._vendors_for_type(self.edit_type)
            pages = max(1, math.ceil(len(vendors) / 5))
            self.edit_brand_page = (self.edit_brand_page + 1) % pages
            return
        if btn_id.startswith("edit_brand:"):
            self.edit_vendor = btn_id.split(":", 1)[1]
            self._sync_editor_selection()
            return
        if btn_id == "edit_profile_next":
            profiles = self._profiles_for_selection()
            if len(profiles) > 1:
                cur_i = next((i for i, p in enumerate(profiles) if p.id == self.edit_filament_id), 0)
                self.edit_filament_id = profiles[(cur_i + 1) % len(profiles)].id
            return
        if btn_id.startswith("edit_color:"):
            self.edit_color = btn_id.split(":", 1)[1]
            return
        if btn_id == "edit_rfid":
            idx = self.edit_slot_index
            if idx == EXTERNAL_SLOT:
                return
            cmd = f"READ_RFID SLOT={idx}" if st.has_controller else f"RFID_READ SLOT=slot{idx}"
            self._gcode(cmd)
            self._set_toast(f"Reading RFID on Box {idx // 4 + 1} slot {idx % 4 + 1}…")
            return
        if btn_id == "edit_save":
            idx = self.edit_slot_index
            if not self.edit_filament_id:
                self._set_toast("Filament list not loaded yet")
                return
            hex_clean = self.edit_color.lstrip("#").upper()
            lines = [
                f"SAVE_VARIABLE VARIABLE=filament_slot{idx} VALUE='\"{self.edit_filament_id}\"'",
                f"SAVE_VARIABLE VARIABLE=color_slot{idx} VALUE=\"['{hex_clean}']\"",
            ]
            self._gcode("\n".join(lines))
            self.subscreen = None
            entry = next((e for e in st.filament_db if e.id == self.edit_filament_id), None)
            desc = f"{entry.vendor} {entry.name}" if entry else self.edit_filament_id
            loc = "External" if idx == EXTERNAL_SLOT else f"Box {idx // 4 + 1} · Slot {idx % 4 + 1}"
            self._set_toast(f"Saved {loc}: {desc}")
            return

        # Control actions (Move | Heat | Fans)
        if btn_id.startswith("ctrl_tab:"):
            self.control_tab = btn_id.split(":")[1]
            return
        if btn_id.startswith("jog_step:"):
            self.jog_step = float(btn_id.split(":")[1])
            return
        if btn_id.startswith("jog:"):
            _, axis, sign = btn_id.split(":")
            if axis not in st.homed_axes:
                self._set_toast(f"Home {axis.upper()} first")
                return
            delta = self.jog_step * (1 if sign == "+" else -1)
            feed = 900 if axis == "z" else 6000
            self._gcode(f"G91\nG1 {axis.upper()}{delta:+.3f} F{feed}\nG90")
            return
        if btn_id.startswith("ctrl_home:"):
            axis = btn_id.split(":")[1]
            if axis == "all":
                self._gcode("G28")
                self._set_toast("Homing X, Y, Z")
            elif axis == "z":
                if "x" not in st.homed_axes or "y" not in st.homed_axes:
                    self._gcode("G28 X Y\nG28 Z")
                    self._set_toast("Homing X, Y then Z")
                else:
                    self._gcode("G28 Z")
                    self._set_toast("Homing Z")
            else:
                self._gcode(f"G28 {axis.upper()}")
                self._set_toast(f"Homing {axis.upper()}")
            return
        if btn_id == "ctrl_z_up":
            if "z" not in st.homed_axes:
                self._set_toast("Home Z first")
                return
            self._gcode("G90\nG1 Z10 F900")
            self._set_toast("Bed up to Z 10 mm")
            return
        if btn_id == "ctrl_z_down":
            if "z" not in st.homed_axes:
                self._set_toast("Home Z first")
                return
            target_z = max(20.0, round(st.axis_max[2] - 10.0, 1))
            self._gcode(f"G90\nG1 Z{target_z:g} F900")
            self._set_toast(f"Bed down to Z {target_z:g} mm")
            return
        if btn_id == "motors_off":
            self._gcode("M84")
            self._set_toast("Motors turned off")
            return
        if btn_id.startswith("preset:"):
            name = btn_id.split(":")[1]
            for p_name, noz, bed, ch in HEAT_PRESETS:
                if p_name == name:
                    cmds = [f"M140 S{bed}", f"M104 S{noz}"]
                    if ch > 0:
                        cmds.append(f"M141 S{ch}")
                    self._gcode("\n".join(cmds))
                    self._set_toast(f"Heating {p_name} ({noz}° / {bed}°)")
                    return
        if btn_id == "cooldown":
            self._gcode("TURN_OFF_HEATERS")
            self._set_toast("Cooling down")
            return

    # ---- Screen composition ----

    def render_now(self, panel: touch_ui.Panel | None = None) -> list[tuple[int, int, int, int]]:
        with self.lock:
            t0 = time.perf_counter()
            self.buttons = {}
            c = FastCanvas(WIDTH, HEIGHT, BG, self.assets)
            screen = self._active_screen()
            if screen == "klipper_error":
                self._draw_klipper_error(c)
            elif screen == "sleep":
                self._draw_sleep(c)
            else:
                self._draw_rail(c, self.tab)
                if screen == "home":
                    self._draw_home(c)
                elif screen == "starting":
                    self._draw_starting(c)
                elif screen == "runout":
                    self._draw_runout(c)
                elif screen == "done":
                    self._draw_done(c)
                elif screen == "printing":
                    self._draw_printing(c)
                elif screen == "tune":
                    self._draw_tune(c)
                elif screen == "preheat":
                    self._draw_preheat(c)
                elif screen == "files":
                    self._draw_files(c)
                elif screen == "file_confirm":
                    self._draw_file_confirm(c)
                elif screen == "mesh_pick":
                    self._draw_mesh_pick(c)
                elif screen == "print_slot_pick":
                    self._draw_print_slot_pick(c)
                elif screen == "box":
                    self._draw_box(c)
                elif screen == "slot_edit":
                    self._draw_slot_edit(c)
                elif screen == "box_dry":
                    self._draw_box_dry(c)
                elif screen == "control":
                    self._draw_control(c)
                elif screen == "settings":
                    self._draw_settings(c)
                elif screen == "settings_about":
                    self._draw_settings_about(c)
                elif screen == "settings_screen":
                    self._draw_settings_screen(c)
                elif screen == "settings_wifi":
                    self._draw_settings_wifi(c)
                elif screen == "settings_valve_oil":
                    self._draw_settings_valve_oil(c)
                elif screen == "settings_bed_mesh":
                    self._draw_settings_bed_mesh(c)
                elif screen == "settings_input_shaper":
                    self._draw_settings_input_shaper(c)
                elif screen == "settings_load_cell":
                    self._draw_settings_load_cell(c)
                elif screen == "settings_camera":
                    self._draw_settings_camera(c)
                if self.kbd_modal:
                    self._draw_kbd_modal(c)
                elif self.preset_editor_modal:
                    self._draw_preset_editor_modal(c)
                elif self.rfid_write_modal:
                    self._draw_rfid_write_modal(c)
                elif self.vo_action_modal:
                    self._draw_vo_action_modal(c)
                elif self.mesh_setup_modal:
                    self._draw_mesh_setup_modal(c)
                elif self.calib_modal:
                    self._draw_calib_modal(c)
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

    def _draw_thumb(self, c: Canvas, x: int, y: int, size: int, filename: str, accent_hex: str,
                    bg: tuple, *, circular: bool = False) -> None:
        rgb = self.fetcher.get_rgb(filename, size, bg, circular=circular)
        if rgb is None:
            rgb = _fallback_thumb_rgb(size, _parse_hex_color(accent_hex, (0x2F, 0x7F, 0xD8)), tuple(bg), circular)
        c.blit(x, y, size, size, rgb)

    def _draw_rail(self, c: Canvas, active: str) -> None:
        c.fill(0, 0, RAIL_W, HEIGHT, RAIL)
        c.fill(RAIL_W - 1, 0, 1, HEIGHT, LINE)
        custom = _render_svg_icon_rgb(self.identity_icon_svg, 46, 42, RAIL) if self.identity_icon_svg else None
        if custom is not None:
            mw, mh, mrgb = custom
            c.blit((RAIL_W - mw) // 2, 11 + (42 - mh) // 2, mw, mh, mrgb)
        else:
            mw, mh, mrgb = _rail_mark_rgb(self.identity_color)
            c.blit((RAIL_W - mw) // 2, 12, mw, mh, mrgb)
        label_font = c.font("button_note")
        for idx, (tab_id, icon_name, label) in enumerate(self.NAV_ITEMS):
            y = 66 + idx * 78
            is_on = tab_id == active
            pressed = self.pressed_button == f"nav:{tab_id}"
            bg = AMBER_TINT_RAIL if (is_on or pressed) else RAIL
            fg = AMBER if is_on else (INK if pressed else INK_3)
            if is_on or pressed:
                c.round_rect(7, y, 66, 66, 14, bg)
            draw_icon(c, icon_name, 40, y + 25, 24, fg)
            tw = label_font.measure(label)
            c.text(40 - tw / 2.0, _baseline(y + 44, 18, label_font), label, label_font, fg, bg)
            self._btn(f"nav:{tab_id}", 4, y, 72, 68)

    def _draw_topbar(self, c: Canvas, title: str, *, back: bool = False, show_temps: bool = False,
                     right_text: str = "", segs: list[tuple[str, str, bool]] | None = None) -> None:
        x = MAIN_X
        if back:
            pressed = self.pressed_button == "back"
            c.round_rect(x, TOP_Y, 42, 40, 11, SURFACE_2, AMBER if pressed else BUTTON_LINE)
            draw_icon(c, "left", x + 21, TOP_Y + 20, 20, AMBER if pressed else INK)
            self._btn("back", x - 4, TOP_Y - 4, 50, 48)
            x += 54

        clock_str = time.strftime("%H:%M")
        clock_font = c.font("hdr_tnum")
        rx = float(MAIN_R)
        cw = clock_font.measure(clock_str)
        rx -= cw
        c.text(rx, _baseline(TOP_Y, TOP_H, clock_font), clock_str, clock_font, INK_2, BG)
        rx -= 26
        draw_icon(c, "wifi", rx + 8, TOP_Y + 20, 17, INK_2 if self.state.connected else CRIMSON)
        rx -= 10

        if segs:
            sf = c.font("chip")
            widths = [max(72, round(sf.measure(lbl) + 24)) for _, lbl, _ in segs]
            total_w = sum(widths) + 3 * (len(segs) - 1) + 6
            sx = rx - total_w - 4
            c.round_rect(sx, TOP_Y, total_w, 40, 12, SURFACE, LINE)
            cx = sx + 3
            for (btn_id, lbl, on), w in zip(segs, widths):
                bg = SURFACE_2 if on else SURFACE
                if on:
                    c.round_rect(cx, TOP_Y + 3, w, 34, 9, SURFACE_2, BUTTON_LINE)
                c.text(cx + w / 2 - sf.measure(lbl) / 2, _baseline(TOP_Y + 3, 34, sf), lbl, sf,
                       INK if on else INK_2, bg)
                self._btn(btn_id, cx, TOP_Y, w, 40)
                cx += w + 3
            rx = sx - 8
        elif show_temps:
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
                rx -= 10
        elif right_text:
            rf = c.font("small")
            rw = rf.measure(right_text)
            rx -= rw + 6
            c.text(rx, _baseline(TOP_Y, TOP_H, rf), right_text, rf, INK_2, BG)

        if title:
            tf = c.font("title_small")
            c.text(x, _baseline(TOP_Y, TOP_H, tf), title, tf, INK, BG, clip=rx - 10)

    def _draw_button(self, c: Canvas, btn_id: str, x: float, y: float, w: float, h: float, label: str, *,
                     icon: str | None = None, kind: str = "default", sub: str = "", fill_ratio: float = 0.0,
                     font_name: str = "body_semibold", stacked_sub: str = "") -> None:
        pressed = self.pressed_button == btn_id
        if kind == "primary":
            fill, border, fg = ACCENT_FILL, INK if pressed else ACCENT_FILL, PRIMARY_INK
        elif kind == "danger":
            fill, border, fg = BG, PINK if pressed else CRIMSON, PINK
        elif kind == "active":
            fill, border, fg = AMBER_TINT, INK if pressed else AMBER, AMBER
        else:
            fill, border, fg = SURFACE_2, AMBER if pressed else BUTTON_LINE, INK

        c.round_rect(x, y, w, h, 13, fill, border)
        if fill_ratio > 0.01:
            fw = max(14, round((w - 2) * min(1.0, fill_ratio)))
            c.round_rect(x + 1, y + 1, fw, h - 2, 12, CRIMSON_TINT)
            bg_for_text = CRIMSON_TINT if fill_ratio > 0.45 else fill
        else:
            bg_for_text = fill

        font = c.font(font_name)
        sub_font = c.font("button_note")
        if stacked_sub:
            lw = font.measure(label)
            sw = sub_font.measure(stacked_sub)
            c.text(x + (w - lw) / 2.0, _baseline(y + 6, h * 0.50, font), label, font, fg, bg_for_text)
            c.text(x + (w - sw) / 2.0, _baseline(y + h * 0.50, h * 0.42, sub_font), stacked_sub, sub_font,
                   INK_2 if kind != "primary" else PRIMARY_INK, bg_for_text)
        else:
            label_w = font.measure(label)
            sub_w = (6 + sub_font.measure(sub)) if sub else 0
            icon_w = 26 if icon else 0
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
        self._draw_topbar(c, self.printer_name, right_text=ip_label)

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
            c.round_rect(cx, cy, card_w, 108, 14, SURFACE, AMBER_BORDER if hot else LINE)
            draw_icon(c, icon, cx + 23, cy + 21, 18, AMBER if hot else INK_2)
            c.text(cx + 38, _baseline(cy + 10, 22, lab_f), name, lab_f, INK_2, SURFACE)
            val_str = str(round(cur))
            vw, _ = draw_scaled_text(c, round(cx + 14), cy + 36, val_str, "title", 38.0, INK, SURFACE)
            c.text(cx + 18 + vw, _baseline(cy + 52, 22, deg_f), "°C", deg_f, INK_3, SURFACE)
            tgt_str = f"Target {round(tgt)} °C" if hot else "Off"
            c.text(cx + 14, _baseline(cy + 81, 20, lab_f), tgt_str, lab_f, AMBER if hot else INK_3, SURFACE)
            self._btn("home:temps", cx, cy, card_w, 108)

        # Row 1b: Live idle fan speeds strip (aligned with temp cards; tap opens Control -> Fans)
        fan_y = BODY_Y + 116
        fan_h = 36
        fans = (
            ("Part fan", st.part_fan),
            ("Aux fan", st.aux_fan),
            ("Exhaust", st.exhaust_fan),
        )
        for i, (flbl, fpct) in enumerate(fans):
            fx = MAIN_X + i * (card_w + 12)
            fon = fpct > 0
            c.round_rect(fx, fan_y, card_w, fan_h, 11, SURFACE, AMBER_BORDER if fon else LINE)
            draw_icon(c, "fan", fx + 20, fan_y + fan_h / 2.0, 16, AMBER if fon else INK_3)
            c.text(fx + 35, _baseline(fan_y, fan_h, lab_f), flbl, lab_f, INK_2, SURFACE)
            vs = f"{fpct}%" if fon else "Off"
            vw = deg_f.measure(vs)
            c.text(fx + card_w - 14 - vw, _baseline(fan_y, fan_h, deg_f), vs, deg_f, AMBER if fon else INK_3, SURFACE)
            self._btn("home:fans", fx, fan_y, card_w, fan_h)

        row2_y = BODY_Y + 162
        loaded_w = 296
        last_w = MAIN_W - loaded_w - 12
        active_slot = next((s for s in st.slots if s.index == st.loaded_slot), None)

        c.round_rect(MAIN_X, row2_y, loaded_w, 100, 14, SURFACE, LINE)
        sp_col = _parse_hex_color(active_slot.color_hex) if active_slot and active_slot.color_hex else None
        draw_spool(c, MAIN_X + 46, row2_y + 50, 30, sp_col, SURFACE)
        dim_f = c.font("button_note")
        mat_f = c.font("body_bold")
        sub_f = c.font("small")
        c.text(MAIN_X + 88, _baseline(row2_y + 13, 18, dim_f), "LOADED", dim_f, INK_3, SURFACE)
        if active_slot is not None:
            mat = active_slot.material or "Filament"
            mw = c.text(MAIN_X + 88, _baseline(row2_y + 36, 26, mat_f), mat, mat_f, INK, SURFACE)
            if active_slot.brand:
                c.text(MAIN_X + 94 + mw, _baseline(row2_y + 36, 26, c.font("body")), active_slot.brand,
                       c.font("body"), INK_2, SURFACE, clip=MAIN_X + loaded_w - 12)
            loc = f"Box {active_slot.box} · Slot {active_slot.slot}" if active_slot.box else "External spool"
            c.text(MAIN_X + 88, _baseline(row2_y + 66, 22, sub_f), loc, sub_f, INK_2, SURFACE)
        else:
            c.text(MAIN_X + 88, _baseline(row2_y + 36, 26, mat_f), "No filament", mat_f, INK_2, SURFACE)
            c.text(MAIN_X + 88, _baseline(row2_y + 66, 22, sub_f), "Tap to open Box", sub_f, INK_3, SURFACE)
        self._btn("home:box", MAIN_X, row2_y, loaded_w, 100)

        last_x = MAIN_X + loaded_w + 12
        c.round_rect(last_x, row2_y, last_w, 100, 14, SURFACE, LINE)
        last_entry = next((f for f in st.files if f.path == st.last_print_name), None)
        last_colors = self._used_colors_and_materials(last_entry)[0] if last_entry else []
        accent = last_colors[0] if last_colors else "#2F7FD8"
        self._draw_thumb(c, last_x + 12, row2_y + 17, 66, st.last_print_name, accent, SURFACE)
        tx = last_x + 90
        c.text(tx, _baseline(row2_y + 13, 18, dim_f), "LAST PRINT", dim_f, INK_3, SURFACE)
        c.text(tx, _baseline(row2_y + 36, 26, c.font("body_semibold")), st.last_print_name or "No recent print",
               c.font("body_semibold"), INK, SURFACE, clip=last_x + last_w - 74)
        c.text(tx, _baseline(row2_y + 66, 22, sub_f), st.last_print_meta or "Choose a file in Files",
               sub_f, INK_2, SURFACE, clip=last_x + last_w - 74)
        rx = last_x + last_w - 64
        c.round_rect(rx, row2_y + 24, 52, 52, 13, AMBER_TINT, AMBER)
        draw_icon(c, "refresh", rx + 26, row2_y + 50, 22, AMBER)
        if st.last_print_name:
            self._btn("home:reprint", last_x, row2_y, last_w, 100)

        # Row 3: Box summary strip (dashed circle when empty)
        row3_y = row2_y + 110
        c.round_rect(MAIN_X, row3_y, MAIN_W, 54, 14, SURFACE, LINE)
        if st.box_count > 0:
            bx = MAIN_X + 14
            bx += c.text(bx, _baseline(row3_y, 54, dim_f), "BOX 1", dim_f, INK_3, SURFACE) + 12
            for slot in [s for s in st.slots if s.box == 1][:4]:
                col = _parse_hex_color(slot.color_hex) if (slot.present and slot.color_hex) else (INK_3 if slot.present else None)
                draw_swatch(c, round(bx + 11), row3_y + 27, 11, col, SURFACE)
                bx += 29
            t1, h1, _, _ = st.box_temps.get(1, (0.0, 0.0, 0.0, False))
            if t1 > 0 or h1 > 0:
                c.text(bx + 6, _baseline(row3_y, 54, sub_f), f"{round(t1)} °C · {round(h1)}% humidity", sub_f, INK_2, SURFACE)
            if st.box_count >= 2:
                b2_x = MAIN_R - 14 - 4 * 29 - 52
                b2_x += c.text(b2_x, _baseline(row3_y, 54, dim_f), "BOX 2", dim_f, INK_3, SURFACE) + 10
                for slot in [s for s in st.slots if s.box == 2][:4]:
                    col = _parse_hex_color(slot.color_hex) if (slot.present and slot.color_hex) else (INK_3 if slot.present else None)
                    draw_swatch(c, round(b2_x + 11), row3_y + 27, 11, col, SURFACE)
                    b2_x += 29
        else:
            msg = "External spool detected" if st.toolhead_filament else "No QIDI Box connected · External spool"
            c.text(MAIN_X + 16, _baseline(row3_y, 54, sub_f), msg, sub_f, INK_2, SURFACE)
        self._btn("home:box", MAIN_X, row3_y, MAIN_W, 54)

        bw = (MAIN_W - 36) / 4.0
        preheat_on = st.bed_target > 0 or st.nozzle_target > 0
        self._draw_button(c, "home:preheat", MAIN_X, BOTTOM_Y, bw, BOTTOM_H,
                          "Cooldown" if preheat_on else "Preheat", icon="bed",
                          kind="active" if preheat_on else "default")
        self._draw_button(c, "home:load", MAIN_X + bw + 12, BOTTOM_Y, bw, BOTTOM_H, "Load", icon="drop")
        self._draw_button(c, "home:home_all", MAIN_X + (bw + 12) * 2, BOTTOM_Y, bw, BOTTOM_H, "Home all", icon="home")
        self._draw_button(c, "home:light", MAIN_X + (bw + 12) * 3, BOTTOM_Y, bw, BOTTOM_H, "Light", icon="light",
                          kind="active" if st.light_on else "default")

    def _is_starting_print(self) -> bool:
        st = self.state
        if st.print_state != "printing":
            return False
        if st.print_duration > 1.0 or st.progress > 0.015:
            return False
        if st.print_started_at > 0.0 and (time.monotonic() - st.print_started_at) > 300.0:
            return False
        return True

    def _starting_steps(self) -> tuple[list[str], int, str]:
        st = self.state
        bed_tgt = round(st.bed_target)
        ch_tgt = round(st.chamber_target)
        noz_tgt = round(st.nozzle_target)

        if self.print_mesh_mode == "saved" and self.print_mesh_profile:
            mesh_lbl = f"Bed mesh, {self.print_mesh_profile}"
        elif self.print_mesh_mode == "full":
            mesh_lbl = "Bed mesh, full bed"
        else:
            mesh_lbl = "Bed mesh, adaptive"

        slot_num = None
        if self.print_mapping:
            for item in (self._file_tools(self.selected_file) if self.selected_file else []):
                mapped = self.print_mapping.get(item["tool"])
                if mapped is not None and mapped != EXTERNAL_SLOT:
                    slot_num = mapped
                    break
        if slot_num is None and st.loaded_slot is not None and st.loaded_slot != EXTERNAL_SLOT:
            slot_num = st.loaded_slot
        load_lbl = f"Load slot {slot_num + 1}" if slot_num is not None else "Load external spool"

        steps = [
            "Home",
            f"Warm the bed to {bed_tgt} °C" if bed_tgt > 0 else "Warm the bed",
            f"Warm the chamber to {ch_tgt} °C" if ch_tgt > 0 else "Chamber check",
            mesh_lbl,
            f"Heat the nozzle to {noz_tgt} °C" if noz_tgt > 0 else "Heat the nozzle",
            load_lbl,
            "Purge and wipe",
            "Prime line",
        ]

        msg = (st.status_message or "").lower()
        homing_ok = bool(set("xyz").issubset(set(st.homed_axes or "")))

        if any(k in msg for k in ("prime", "line")):
            active_idx = 7
        elif any(k in msg for k in ("purge", "wipe", "clean")):
            active_idx = 6
        elif any(k in msg for k in ("load", "slot", "filament", "extrud", "box_print")):
            active_idx = 5
        elif any(k in msg for k in ("mesh", "bed_mesh", "g31", "g32", "probing", "kamp")):
            active_idx = 3
        elif noz_tgt >= 170 and st.nozzle < (noz_tgt - 4.0) and bed_tgt > 0 and st.bed >= (bed_tgt - 3.0):
            active_idx = 4
        elif ch_tgt > 0 and st.chamber < (ch_tgt - 2.0):
            active_idx = 2
        elif bed_tgt > 0 and st.bed < (bed_tgt - 2.0):
            active_idx = 1
        elif not homing_ok:
            active_idx = 0
        elif ch_tgt > 0 and st.chamber < (ch_tgt - 1.5):
            active_idx = 2
        elif noz_tgt >= 170 and st.nozzle < (noz_tgt - 4.0):
            active_idx = 4
        else:
            active_idx = 6

        summary = steps[min(active_idx, len(steps) - 1)]
        detail = ""
        if st.status_message:
            detail = f"· {st.status_message}"
        elif active_idx == 1 and bed_tgt > 0:
            detail = f"· {round(st.bed)} of {bed_tgt} °C"
        elif active_idx == 2 and ch_tgt > 0:
            detail = f"· {round(st.chamber)} of {ch_tgt} °C"
        elif active_idx == 4 and noz_tgt > 0:
            detail = f"· {round(st.nozzle)} of {noz_tgt} °C"
        return steps, active_idx, detail

    def _draw_starting(self, c: Canvas) -> None:
        st = self.state
        fname = (st.filename or (self.selected_file.path if self.selected_file else "") or "print").split("/")[-1]
        self._draw_topbar(c, f"Starting {fname}", show_temps=True)

        step_list, now_idx, detail = self._starting_steps()
        sum_f = c.font("body_semibold")
        det_f = c.font("body")
        sy = BODY_Y + 4
        sw = sum_f.measure(summary := step_list[min(now_idx, len(step_list) - 1)])
        c.text(MAIN_X, _baseline(sy, 26, sum_f), summary, sum_f, INK, BG)
        if detail:
            c.text(MAIN_X + sw + 10, _baseline(sy, 26, det_f),
                   _truncate(det_f, detail, MAIN_W - sw - 16), det_f, INK_2, BG)

        bar_y = sy + 34
        bar_h = 8
        c.round_rect(MAIN_X, bar_y, MAIN_W, bar_h, 4, SURFACE_2)
        ratio = max(0.05, min(1.0, (now_idx + 0.5) / max(1, len(step_list))))
        c.round_rect(MAIN_X, bar_y, max(12, round(MAIN_W * ratio)), bar_h, 4, AMBER)

        # 2-column x 4-row named steps grid matching screens.html 05-starting
        grid_y = bar_y + 22
        grid_h = (BOTTOM_Y - 12) - grid_y
        row_h = grid_h // 4
        col_w = MAIN_W // 2
        sf = c.font("body")
        for i, label in enumerate(step_list[:8]):
            col, row = divmod(i, 4)
            gx = MAIN_X + col * col_w
            gy = grid_y + row * row_h
            if i < now_idx:
                draw_icon(c, "check", gx + 9, gy + row_h / 2.0, 15, GREEN)
                tcol = INK_2
            elif i == now_idx:
                c.text(gx + 2, _baseline(gy, row_h, sf), "›", sf, AMBER, BG)
                tcol = INK
            else:
                draw_circle(c, gx + 9, gy + row_h / 2.0, 3.0, INK_3)
                tcol = INK_3
            c.text(gx + 24, _baseline(gy, row_h, sf), _truncate(sf, label, col_w - 34), sf, tcol, BG)

        # Bottom right: Cancel button (uses hold-to-cancel)
        cancel_ratio = 0.0
        if self.pressed_button == "cancel" and self.hold_start is not None:
            cancel_ratio = min(1.0, (time.monotonic() - self.hold_start) / CANCEL_HOLD_SECONDS)
        bw = 190
        self._draw_button(
            c, "cancel", MAIN_R - bw, BOTTOM_Y, bw, BOTTOM_H,
            "Holding…" if cancel_ratio > 0 else "Cancel",
            icon="stop", kind="danger", fill_ratio=cancel_ratio,
        )

    @staticmethod
    def _color_name(color_hex: str) -> str:
        if not color_hex:
            return ""
        r, g, b = _parse_hex_color(color_hex)
        mx, mn = max(r, g, b), min(r, g, b)
        if (mx - mn) < 26:
            if mx < 52:
                return "Black"
            if mn > 215:
                return "White"
            return "Gray"
        if r >= g and r >= b:
            if g > 175 and b < 95:
                return "Yellow"
            if g > 105 and b < 85:
                return "Orange"
            if b > 145:
                return "Pink"
            if g > 70 and r < 165:
                return "Brown"
            return "Red"
        if g >= r and g >= b:
            return "Teal" if b > 140 else "Green"
        return "Purple" if r > 125 else "Blue"

    def _runout_tool(self) -> int:
        st = self.state
        if st.current_tool is not None and 0 <= st.current_tool < 16:
            return st.current_tool
        if self._last_printing_tool is not None and 0 <= self._last_printing_tool < 16:
            return self._last_printing_tool
        rslot = self._runout_slot_index()
        if rslot is not None:
            for t, s_idx in sorted((self._last_printing_tool_map or st.tool_map).items()):
                if s_idx == rslot:
                    return t
        return 0

    def _runout_slot_index(self) -> int | None:
        st = self.state
        if st.box_count == 0 or not st.enable_box:
            return EXTERNAL_SLOT
        tmap = self._last_printing_tool_map or st.tool_map
        tool = st.current_tool if st.current_tool is not None else self._last_printing_tool
        for idx in (st.loaded_slot, self._last_printing_slot, tmap.get(tool) if tool is not None else None):
            if idx is not None and 0 <= idx < st.box_count * 4:
                return idx
        return None

    def _is_runout_pause(self) -> bool:
        st = self.state
        if st.print_state != "paused":
            return False
        msg = f"{st.status_message} {st.print_message}".lower()
        if any(k in msg for k in ("runout", "ran out", "no filament", "out of filament", "empty")):
            return True
        if not st.toolhead_filament:
            return True
        return False

    def _suggest_runout_slot(self, rslot: int | None) -> int | None:
        st = self.state
        if st.box_count == 0:
            return EXTERNAL_SLOT if st.toolhead_filament else None
        src = next((s for s in st.slots if s.index == rslot), None) if rslot is not None else None
        src_mat = (src.material or "").strip().upper() if src else ""
        src_rgb = _parse_hex_color(src.color_hex) if (src and src.color_hex) else None

        candidates = []
        for s in st.slots:
            if s.index >= st.box_count * 4 or not s.present or s.index == rslot:
                continue
            _, _, _, drying = st.box_temps.get(s.box, (0.0, 0.0, 0.0, False))
            if drying:
                continue
            s_mat = (s.material or "").strip().upper()
            same_mat = bool(src_mat and s_mat == src_mat)
            dist = math.dist(src_rgb, _parse_hex_color(s.color_hex)) if (src_rgb is not None and s.color_hex) else 999.0
            candidates.append((0 if same_mat else 1, dist, s.index))
        candidates.sort()
        if candidates and candidates[0][0] == 0:
            return candidates[0][2]
        if src and src.present:
            return src.index
        return candidates[0][2] if candidates else None

    def _continue_from_runout(self) -> None:
        st = self.state
        rslot = self._runout_slot_index()
        target = self.runout_selected_slot if self.runout_selected_slot is not None else self._suggest_runout_slot(rslot)
        if st.box_count == 0 or target == EXTERNAL_SLOT:
            if not st.toolhead_filament:
                self._set_toast("Load filament into the toolhead first", 3.2)
                return
            self.client.call("printer.print.resume")
            self._set_toast("Resuming print…")
            return
        if target is None:
            self._set_toast("Pick a loaded Box slot or insert a new spool", 3.2)
            return
        slot = next((s for s in st.slots if s.index == target), None)
        if slot is None or not slot.present:
            self._set_toast(f"Box {target // 4 + 1} slot {target % 4 + 1} is empty", 3.2)
            return
        _, _, _, drying = st.box_temps.get(slot.box, (0.0, 0.0, 0.0, False))
        if drying:
            self._set_toast(f"Box {slot.box} is drying — pick another slot", 3.2)
            return
        if target == rslot:
            self.client.call("printer.print.resume")
            self._set_toast(f"Resuming from Box {slot.box} slot {slot.slot}…")
            return
        tool = self._runout_tool()
        load_cmd = f"LOAD_FILAMENT_CONTROL SLOT={target}" if st.has_controller else f"E_LOAD slot={target}"
        script = "\n".join([
            f'SAVE_VARIABLE VARIABLE=value_t{tool} VALUE=\'"slot{target}"\'',
            load_cmd,
            "RESUME",
        ])
        self._gcode(script)
        self._set_toast(f"Switching to Box {slot.box} slot {slot.slot} and resuming…", 3.6)

    def _done_job_key(self) -> tuple[str, int]:
        st = self.state
        return (st.filename, round(st.total_duration or st.print_duration))

    def _is_print_finished(self) -> bool:
        st = self.state
        if st.print_state != "complete" or not st.filename:
            return False
        return self.done_dismissed_key != self._done_job_key()

    def _draw_runout(self, c: Canvas) -> None:
        st = self.state
        rslot = self._runout_slot_index()
        title = f"Paused: slot {rslot + 1} ran out" if (rslot is not None and rslot != EXTERNAL_SLOT) else "Paused: filament ran out"
        self._draw_topbar(c, title, show_temps=True)

        pct = max(0, min(100, round(st.progress * 100)))
        where = f"Paused at {pct}%" + (f", layer {st.current_layer}" if st.current_layer else "")
        nozzle_note = "The nozzle is parked and stays hot." if (st.nozzle >= 150 or st.nozzle_target > 0) else "The nozzle is parked and will reheat on resume."
        c.text(MAIN_X, _baseline(BODY_Y, 22, c.font("small")),
               _truncate(c.font("small"), f"{where}. {nozzle_note}", MAIN_W), c.font("small"), INK_2, BG)

        suggested = self._suggest_runout_slot(rslot)
        if self.runout_selected_slot is not None:
            sel_obj = next((s for s in st.slots if s.index == self.runout_selected_slot), None)
            if sel_obj is None or not sel_obj.present:
                self.runout_selected_slot = None
        selected = self.runout_selected_slot if self.runout_selected_slot is not None else suggested

        src_slot = next((s for s in st.slots if s.index == rslot), None) if rslot is not None else None
        src_mat = (src_slot.material or "").strip().upper() if src_slot else ""
        src_rgb = _parse_hex_color(src_slot.color_hex) if (src_slot and src_slot.color_hex) else None

        y = BODY_Y + 30
        if st.box_count > 0:
            dim_f = c.font("button_note")
            c.text(MAIN_X, _baseline(y, 18, dim_f), "CONTINUE FROM", dim_f, INK_3, BG)
            if st.box_count > 2:
                max_page = max(0, (st.box_count - 1) // 2)
                self.runout_box_page = max(0, min(max_page, self.runout_box_page))
                if self.runout_box_page > 0:
                    self._draw_button(c, "runout:box_page:-1", MAIN_R - 136, y - 4, 62, 24, "Prev", font_name="button_note")
                if self.runout_box_page < max_page:
                    self._draw_button(c, "runout:box_page:1", MAIN_R - 66, y - 4, 66, 24, "Next", font_name="button_note")
            y += 22

            start_box = self.runout_box_page * 2 + 1
            visible_boxes = list(range(start_box, min(st.box_count, start_box + 1) + 1))
            lbl_w = 50
            gap = 8
            card_w = (MAIN_W - lbl_w - gap * 3) / 4.0
            card_h = 58
            nf = c.font("button_note")
            df = c.font("small")

            for bnum in visible_boxes:
                c.text(MAIN_X, _baseline(y, card_h, dim_f), f"BOX {bnum}", dim_f, INK_3, BG)
                for local_i in range(4):
                    s_idx = (bnum - 1) * 4 + local_i
                    cx = MAIN_X + lbl_w + local_i * (card_w + gap)
                    slot = next((s for s in st.slots if s.index == s_idx), None)
                    present = bool(slot and slot.present)
                    is_sel = (selected == s_idx)
                    is_runout = (rslot == s_idx)
                    is_same = False
                    if present and slot and not is_runout and src_mat and (slot.material or "").strip().upper() == src_mat:
                        if src_rgb is None or not slot.color_hex or math.dist(src_rgb, _parse_hex_color(slot.color_hex)) <= 75.0:
                            is_same = True

                    bg = SURFACE_2 if self.pressed_button == f"runout:pick:{s_idx}" else SURFACE
                    bdr = AMBER if is_sel else (LINE if present else mix(LINE, BG, 0.5))
                    c.round_rect(cx, y, card_w, card_h, 12, bg, bdr)
                    if is_sel:
                        c.round_rect(cx + 1, y + 1, card_w - 2, card_h - 2, 11, bg, AMBER)

                    sx = round(cx + 21)
                    sy = round(y + card_h / 2.0)
                    if present and slot and slot.color_hex:
                        draw_swatch(c, sx, sy, 11, _parse_hex_color(slot.color_hex), bg)
                    else:
                        c.round_rect(sx - 11, sy - 11, 22, 22, 11, bg, LINE)

                    tx = cx + 40
                    tw = card_w - 46
                    mat = (slot.material or "Spool") if (present and slot) else "Empty"
                    c.text(tx, _baseline(y + 8, 20, nf), _truncate(nf, f"{local_i + 1} · {mat}", tw),
                           nf, INK if present else INK_3, bg)
                    if is_runout and not present:
                        sub, scol = "ran out", PINK
                    elif present and slot:
                        cname = self._color_name(slot.color_hex) or (slot.brand or "Ready")
                        sub, scol = (f"{cname} · same", AMBER) if is_same else (cname, INK_2)
                    else:
                        sub, scol = "empty", INK_3
                    c.text(tx, _baseline(y + 30, 18, df), _truncate(df, sub, tw), df, scol, bg)
                    if present:
                        self._btn(f"runout:pick:{s_idx}", cx, y, card_w, card_h)
                y += card_h + 10

            refill_y = max(y + 2, BOTTOM_Y - 76)
            refill_h = 62
            r_bg = SURFACE_2 if self.pressed_button == "runout:refill" else SURFACE
            r_ready = bool(src_slot and src_slot.present)
            c.round_rect(MAIN_X, refill_y, MAIN_W, refill_h, 13, r_bg, GREEN if r_ready else LINE)
            draw_icon(c, "check" if r_ready else "box", MAIN_X + 28, refill_y + refill_h / 2.0, 22, GREEN if r_ready else AMBER)
            if rslot is not None and rslot != EXTERNAL_SLOT:
                r_title = f"Load a new spool into Box {rslot // 4 + 1} slot {rslot % 4 + 1}"
                r_sub = "Spool detected — tap to continue from this slot" if r_ready else "Put the spool in, then continue"
            else:
                r_title = "Load a new spool"
                r_sub = "Insert filament, then continue"
            c.text(MAIN_X + 54, _baseline(refill_y + 10, 22, c.font("body_semibold")), r_title, c.font("body_semibold"), INK, r_bg)
            c.text(MAIN_X + 54, _baseline(refill_y + 34, 18, df), r_sub, df, GREEN if r_ready else INK_2, r_bg)
            draw_icon(c, "right", MAIN_R - 20, refill_y + refill_h / 2.0, 16, INK_3)
            self._btn("runout:refill", MAIN_X, refill_y, MAIN_W, refill_h)
        else:
            card_h = 96
            r_bg = SURFACE_2 if self.pressed_button == "runout:refill" else SURFACE
            c.round_rect(MAIN_X, y + 12, MAIN_W, card_h, 14, r_bg, GREEN if st.toolhead_filament else AMBER_BORDER)
            draw_icon(c, "check" if st.toolhead_filament else "warn", MAIN_X + 34, y + 12 + card_h / 2.0, 26,
                      GREEN if st.toolhead_filament else AMBER)
            et = "New filament detected" if st.toolhead_filament else "Load a new external spool"
            es = "Tap Continue to heat up and resume printing" if st.toolhead_filament else "Feed filament into the toolhead until the sensor triggers"
            c.text(MAIN_X + 66, _baseline(y + 26, 26, c.font("body_semibold")), et, c.font("body_semibold"), INK, r_bg)
            c.text(MAIN_X + 66, _baseline(y + 56, 22, c.font("small")), es, c.font("small"), INK_2, r_bg)
            self._btn("runout:refill", MAIN_X, y + 12, MAIN_W, card_h)

        cancel_ratio = 0.0
        if self.pressed_button == "cancel" and self.hold_start is not None:
            cancel_ratio = min(1.0, (time.monotonic() - self.hold_start) / CANCEL_HOLD_SECONDS)
        self._draw_button(
            c, "cancel", MAIN_X, BOTTOM_Y, 186, BOTTOM_H,
            "Holding…" if cancel_ratio > 0 else "Cancel print",
            icon="stop", kind="danger", fill_ratio=cancel_ratio,
        )
        if selected is not None and selected != EXTERNAL_SLOT:
            cont_lbl = f"Continue from Box {selected // 4 + 1} slot {selected % 4 + 1}"
        elif st.box_count == 0 or selected == EXTERNAL_SLOT:
            cont_lbl = "Continue print"
        else:
            cont_lbl = "Pick a slot to continue"
        self._draw_button(c, "runout:continue", MAIN_R - 360, BOTTOM_Y, 360, BOTTOM_H, cont_lbl, icon="play", kind="primary")

    def _draw_done(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Finished", show_temps=True)

        fname = st.filename or st.last_print_name or "Print"
        entry = next((f for f in st.files if f.path == fname), None)
        used_colors = self._used_colors_and_materials(entry)[0] if entry else []
        accent = used_colors[0] if used_colors else "#2F7FD8"
        self._draw_thumb(c, MAIN_X, BODY_Y + 8, 190, fname, accent, BG)

        tx = MAIN_X + 208
        tw = MAIN_R - tx
        short_name = fname.split("/")[-1]
        nf = c.font("body_semibold")
        bf = c.font("body")
        sf = c.font("small")
        c.text(tx, _baseline(BODY_Y + 6, 28, nf), _truncate(nf, short_name, tw), nf, INK, BG)

        took_s = _fmt_duration(st.total_duration or st.print_duration)
        est_g = (entry.filament_weight if (entry and entry.filament_weight > 0)
                 else (st.filament_used_mm / 1000.0) * 2.98)
        wt_str = f"{round(est_g)} g" if est_g >= 10 else (f"{est_g:.1f} g" if est_g >= 0.5 else "")

        tools = self._file_tools(entry) if (entry and entry.meta_loaded) else []
        tmap = self._last_printing_tool_map or st.tool_map
        slot_rows: list[tuple[str, tuple[int, int, int] | None, str, str]] = []
        if tools:
            for item in tools[:3]:
                t = item["tool"]
                s_idx = tmap.get(t)
                if s_idx is None and len(tools) == 1:
                    s_idx = self._last_printing_slot if self._last_printing_slot is not None else st.loaded_slot
                s_obj = next((s for s in st.slots if s.index == s_idx), None) if s_idx is not None else None
                left_lbl = "External" if s_idx == EXTERNAL_SLOT else (f"Slot {s_idx + 1}" if s_idx is not None else f"Filament {t + 1}")
                col_hex = s_obj.color_hex if (s_obj and s_obj.color_hex) else item["color"]
                sw = _parse_hex_color(col_hex) if col_hex else None
                mat = (item["type"] or (s_obj.material if s_obj else "") or "Filament").strip()
                cname = self._color_name(col_hex)
                slot_rows.append((left_lbl, sw, f"{mat} {cname}".strip(), wt_str if len(tools) == 1 else ""))
        else:
            s_idx = self._last_printing_slot if self._last_printing_slot is not None else st.loaded_slot
            s_obj = next((s for s in st.slots if s.index == s_idx), None) if s_idx is not None else None
            left_lbl = "External" if s_idx in (None, EXTERNAL_SLOT) else f"Slot {s_idx + 1}"
            sw = _parse_hex_color(s_obj.color_hex) if (s_obj and s_obj.color_hex) else None
            mat = s_obj.material if (s_obj and s_obj.material) else "Filament"
            cname = self._color_name(s_obj.color_hex) if (s_obj and s_obj.color_hex) else ""
            slot_rows.append((left_lbl, sw, f"{mat} {cname}".strip(), wt_str))

        card_y = BODY_Y + 42
        row_h = 40
        card_h = min(176, 10 + (1 + len(slot_rows)) * row_h)
        c.round_rect(tx, card_y, tw, card_h, 14, SURFACE, LINE)

        ry = card_y + 5
        c.text(tx + 14, _baseline(ry, row_h, bf), "Took", bf, INK_2, SURFACE)
        took_val = f"{took_s} · {wt_str}" if (len(tools) > 1 and wt_str) else took_s
        c.text(tx + tw - 14 - nf.measure(took_val), _baseline(ry, row_h, nf), took_val, nf, INK, SURFACE)

        for idx, (left_lbl, sw, desc, row_wt) in enumerate(slot_rows):
            ry = card_y + 5 + (idx + 1) * row_h
            c.fill(tx + 14, ry, tw - 28, 1, LINE)
            c.text(tx + 14, _baseline(ry, row_h, bf), left_lbl, bf, INK_2, SURFACE)
            dx = tx + 94
            if sw is not None:
                draw_swatch(c, dx + 8, ry + row_h // 2, 8, sw, SURFACE)
                dx += 24
            rw = sf.measure(row_wt) if row_wt else 0
            c.text(dx, _baseline(ry, row_h, bf), _truncate(bf, desc, (tx + tw - 18 - rw) - dx), bf, INK, SURFACE)
            if row_wt:
                c.text(tx + tw - 14 - rw, _baseline(ry, row_h, sf), row_wt, sf, INK_2, SURFACE)

        cool_y = card_y + card_h + 14
        if st.bed <= 40.0:
            cool_col = GREEN
            cool_msg = f"Bed is {round(st.bed)} °C. Ready to remove the part."
        else:
            cool_col = AMBER
            elapsed_m = (time.monotonic() - st.completed_at) / 60.0 if st.completed_at > 0 else 0.0
            drop = st.completed_bed_temp - st.bed
            rate = max(0.5, min(8.0, drop / elapsed_m)) if (elapsed_m >= 0.5 and drop >= 1.5) else 2.0
            eta_m = max(1, round((st.bed - 40.0) / rate))
            cool_msg = f"Bed is {round(st.bed)} °C. Releases below 40 °C, about {eta_m} min."
        draw_icon(c, "bed", tx + 10, cool_y + 11, 18, cool_col)
        c.text(tx + 28, _baseline(cool_y, 22, sf), _truncate(sf, cool_msg, tw - 30), sf, cool_col, BG)

        bw = (MAIN_W - 14) / 2.0
        self._draw_button(c, "done:again", MAIN_X, BOTTOM_Y, bw, BOTTOM_H, "Print again", icon="refresh")
        self._draw_button(c, "done:clear", MAIN_X + bw + 14, BOTTOM_Y, bw, BOTTOM_H, "Bed is clear", icon="check", kind="primary")

    def _draw_printing(self, c: Canvas) -> None:
        st = self.state
        title = st.filename or "Printing"
        if st.print_state == "paused":
            title = f"Paused · {title}"
        self._draw_topbar(c, title, show_temps=True)

        pct = max(0, min(100, round(st.progress * 100)))
        ring_size = 208
        ring_x, ring_y = MAIN_X + 6, BODY_Y + 24
        c.blit(ring_x, ring_y, ring_size, ring_size, _progress_ring_rgb(ring_size, pct, BG))
        inner_size = 144
        self._draw_thumb(c, ring_x + (ring_size - inner_size) // 2, ring_y + (ring_size - inner_size) // 2,
                         inner_size, st.filename, "#2F7FD8", THUMB_BG, circular=True)

        rx = MAIN_X + 238
        pw, _ = draw_scaled_text(c, rx, BODY_Y + 34, str(pct), "title", 64.0, INK, BG)
        pct_f = c.font("title")
        c.text(rx + pw + 4, _baseline(BODY_Y + 60, 36, pct_f), "%", pct_f, INK_3, BG)

        if st.estimated_time > st.print_duration:
            rem = st.estimated_time - st.print_duration
        elif st.progress > 0.01 and st.print_duration > 0:
            rem = st.print_duration * (1.0 - st.progress) / st.progress
        else:
            rem = 0.0
        body_f = c.font("body_semibold")
        body_r = c.font("body")
        time_left = f"{_fmt_duration(rem)} left" if rem > 0 else f"Elapsed {_fmt_duration(st.print_duration)}"
        w_left = c.text(rx, _baseline(BODY_Y + 114, 26, body_f), time_left, body_f, INK, BG)
        if rem > 0:
            c.text(rx + w_left, _baseline(BODY_Y + 114, 26, body_r), f" · done at {_fmt_eta(rem)}", body_r, INK_2, BG)

        layer_text = (f"Layer {st.current_layer} of {st.total_layers} · {st.speed_pct}% speed"
                      if st.total_layers else f"{st.speed_pct}% speed · {st.flow_pct}% flow")
        c.text(rx, _baseline(BODY_Y + 146, 24, c.font("note")), layer_text, c.font("note"), INK_2, BG)

        active = next((s for s in st.slots if s.index == st.loaded_slot), None)
        if active is not None:
            loc = f"Box {active.box} Slot {active.slot}" if active.box else "External"
            chip_text = f"{active.material or 'Filament'} {active.brand} · {loc}".replace("  ", " ").strip()
            swatch_col = _parse_hex_color(active.color_hex) if active.color_hex else INK_3
        else:
            chip_text = "External spool"
            swatch_col = INK_3
        chip_f = c.font("chip")
        chip_w = min(MAIN_R - rx, 48 + chip_f.measure(chip_text))
        chip_y = BODY_Y + 184
        c.round_rect(rx, chip_y, chip_w, 42, 21, SURFACE_2, BUTTON_LINE)
        draw_swatch(c, rx + 21, chip_y + 21, 9, swatch_col, SURFACE_2)
        c.text(rx + 38, _baseline(chip_y, 42, chip_f), chip_text, chip_f, INK, SURFACE_2, clip=rx + chip_w - 12)

        # Live fan speeds strip (tapping opens Tune)
        fan_y = 326
        fan_h = 60
        fw = (MAIN_W - 24) / 3.0
        dim_f = c.font("button_note")
        fans = (
            ("Part fan", st.part_fan),
            ("Aux fan", st.aux_fan),
            ("Exhaust", st.exhaust_fan),
        )
        for i, (flbl, fpct) in enumerate(fans):
            fx = round(MAIN_X + i * (fw + 12))
            active_f = fpct > 0
            fbg = SURFACE_2 if self.pressed_button == "print:tune" else SURFACE
            c.round_rect(fx, fan_y, round(fw), fan_h, 13, fbg, AMBER_BORDER if active_f else LINE)
            draw_icon(c, "fan", fx + 24, fan_y + fan_h / 2.0, 20, AMBER if active_f else INK_3)
            c.text(fx + 44, _baseline(fan_y + 8, 20, dim_f), flbl.upper(), dim_f, INK_3, fbg)
            val_s = f"{fpct}%" if active_f else "Off"
            c.text(fx + 44, _baseline(fan_y + 28, 26, body_f), val_s, body_f, AMBER if active_f else INK_2, fbg)
            self._btn("print:tune", fx, fan_y, round(fw), fan_h)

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
                ("nozzle", "Nozzle", f"{round(st.nozzle_target)}°", f"now {round(st.nozzle)}°", True),
                ("bed", "Bed", f"{round(st.bed_target)}°", f"now {round(st.bed)}°", True),
                ("chamber", "Chamber", f"{round(st.chamber_target)}°", f"now {round(st.chamber)}°", True),
            ),
            (
                ("speed", "Speed", f"{st.speed_pct}%", "", False),
                ("flow", "Flow", f"{st.flow_pct}%", "", False),
                ("z", "Z offset", f"{st.z_offset:+.3f}", "", False),
            ),
            (
                ("part", "Part fan", f"{st.part_fan}%", "", False),
                ("aux", "Aux fan", f"{st.aux_fan}%", "", False),
                ("exhaust", "Exhaust", f"{st.exhaust_fan}%", "", False),
            ),
        )
        tile_w = (MAIN_W - 20) / 3.0
        tile_h = 98
        lab_f = c.font("small")
        val_f = c.font("title_small")
        pm_f = c.font("title")
        for r_idx, row in enumerate(rows):
            ty = BODY_Y + r_idx * (tile_h + 10)
            for c_idx, (key, label, val, now_s, is_temp) in enumerate(row):
                tx = MAIN_X + c_idx * (tile_w + 10)
                c.round_rect(tx, ty, tile_w, tile_h, 14, SURFACE, AMBER_BORDER if is_temp else LINE)
                c.text(tx + 12, _baseline(ty + 8, 22, lab_f), label, lab_f, INK_2, SURFACE)
                if now_s:
                    nw = lab_f.measure(now_s)
                    c.text(tx + tile_w - 12 - nw, _baseline(ty + 8, 22, lab_f), now_s, lab_f, INK_3, SURFACE)
                by = ty + 38
                for sign, sym, bx in (("-", "–", tx + 10), ("+", "+", tx + tile_w - 56)):
                    bid = f"tune:{key}:{sign}"
                    p = self.pressed_button == bid
                    c.round_rect(bx, by, 46, 46, 12, SURFACE_2, AMBER if p else BUTTON_LINE)
                    c.text(bx + 23 - pm_f.measure(sym) / 2, _baseline(by, 46, pm_f), sym, pm_f, INK, SURFACE_2)
                    self._btn(bid, bx - 2, by - 2, 50, 50)
                vw = val_f.measure(val)
                c.text(tx + tile_w / 2 - vw / 2, _baseline(by, 46, val_f), val, val_f,
                       AMBER if is_temp else INK, SURFACE)

        sy = 414
        nf = c.font("small")
        cx = float(MAIN_X)
        cx += c.text(cx, _baseline(sy, 42, nf), "Z step", nf, INK_2, BG) + 10
        for step in (0.005, 0.01, 0.05):
            lbl = f"{step:g}"
            on = abs(self.z_step - step) < 1e-6
            cw = max(56, nf.measure(lbl) + 24)
            c.round_rect(cx, sy, cw, 40, 20, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(cx + cw / 2 - nf.measure(lbl) / 2, _baseline(sy, 40, nf), lbl, nf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"zstep:{step}", cx, sy, cw, 40)
            cx += cw + 8

        rx = float(MAIN_R)
        for step in (1, 5):
            lbl = f"{step}°"
            on = self.temp_step == step
            cw = 54
            rx -= cw
            c.round_rect(rx, sy, cw, 40, 20, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(rx + cw / 2 - nf.measure(lbl) / 2, _baseline(sy, 40, nf), lbl, nf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"tstep:{step}", rx, sy, cw, 40)
            rx -= 8
        t_lbl = "Temp step"
        c.text(rx - nf.measure(t_lbl) - 4, _baseline(sy, 42, nf), t_lbl, nf, INK_2, BG)

    def _draw_files(self, c: Canvas) -> None:
        usb_ready = self._has_usb_storage()
        if not usb_ready and self.files_source == "usb":
            self.files_source = "printer"
            self.files_page = 0
        segs = [
            ("files_src:printer", "Printer", self.files_source == "printer"),
            ("files_src:folders", "Folders", self.files_source == "folders"),
        ]
        if usb_ready:
            segs.append(("files_src:usb", "USB", self.files_source == "usb"))
        self._draw_topbar(c, "Files", segs=segs)
        all_items = self._visible_file_items()
        total_pages = max(1, math.ceil(len(all_items) / 4))
        self.files_page = min(self.files_page, total_pages - 1)
        start = self.files_page * 4
        page_items = all_items[start:start + 4]

        in_subdir = (self.files_source == "folders" and bool(self.files_folder))
        list_y = BODY_Y
        row_h = 84
        thumb_sz = 68

        if in_subdir:
            # Breadcrumb & Up navigation bar
            c.round_rect(MAIN_X, BODY_Y, MAIN_W, 42, 12, SURFACE, LINE)
            self._draw_button(c, "files_dir:up", MAIN_X + 6, BODY_Y + 5, 78, 32, "Up", icon="left", font_name="button_note")
            crumb_f = c.font("body_semibold")
            has_root = "/" in self.files_folder
            right_limit = MAIN_R - (84 if has_root else 14)
            crumb = " / ".join(self.files_folder.split("/"))
            max_cw = max(80, right_limit - (MAIN_X + 96))
            if crumb_f.measure(crumb) > max_cw:
                parts = self.files_folder.split("/")
                while len(parts) > 1 and crumb_f.measure("… / " + " / ".join(parts)) > max_cw:
                    parts.pop(0)
                crumb = "… / " + " / ".join(parts)
            c.text(MAIN_X + 94, _baseline(BODY_Y, 42, crumb_f), crumb, crumb_f, AMBER, SURFACE, clip=right_limit)
            if has_root:
                self._draw_button(c, "files_dir:root", MAIN_R - 74, BODY_Y + 5, 68, 32, "Root", font_name="button_note")
            list_y = BODY_Y + 48
            row_h = 72
            thumb_sz = 56

        max_card_h = BOTTOM_Y - 8 - list_y
        card_h = max(row_h, len(page_items) * row_h)
        c.round_rect(MAIN_X, list_y, MAIN_W, min(max_card_h, card_h), 14, SURFACE, LINE)
        if not page_items:
            if self.files_source == "usb":
                msg = "No USB files found."
            elif in_subdir:
                msg = "This folder has no G-code files."
            elif self.files_source == "folders":
                msg = "No folders found."
            else:
                msg = "No G-code files found."
            c.text(MAIN_X + 20, _baseline(list_y + 20, 30, c.font("body")), msg, c.font("body"), INK_2, SURFACE)
        else:
            name_f = c.font("body_semibold")
            meta_f = c.font("small")
            for i, item in enumerate(page_items):
                ry = list_y + i * row_h
                if i:
                    c.fill(MAIN_X + 12, ry, MAIN_W - 24, 1, LINE)
                if item[0] == "dir":
                    _, _full_path, dname, fcnt, scnt, dmod = item
                    badge_y = ry + (row_h - thumb_sz) // 2
                    c.round_rect(MAIN_X + 12, badge_y, thumb_sz, thumb_sz, 12, AMBER_TINT, AMBER_BORDER)
                    draw_icon(c, "files", MAIN_X + 12 + thumb_sz / 2.0, badge_y + thumb_sz / 2.0, 28, AMBER)
                    tx = MAIN_X + 12 + thumb_sz + 14
                    c.text(tx, _baseline(ry + (8 if in_subdir else 12), 26, name_f), dname, name_f, INK, SURFACE, clip=MAIN_R - 140)
                    parts = [f"{fcnt} file" + ("" if fcnt == 1 else "s")]
                    if scnt > 0:
                        parts.append(f"{scnt} folder" + ("" if scnt == 1 else "s"))
                    c.text(tx, _baseline(ry + (38 if in_subdir else 44), 24, meta_f), " · ".join(parts), meta_f, INK_2, SURFACE, clip=MAIN_R - 140)
                    if dmod > 0:
                        date_s = _fmt_date(dmod)
                        dw = meta_f.measure(date_s)
                        c.text(MAIN_R - 36 - dw, _baseline(ry, row_h, meta_f), date_s, meta_f, INK_3, SURFACE)
                    c.text(MAIN_R - 22, _baseline(ry, row_h, name_f), "›", name_f, AMBER, SURFACE)
                    self._btn(f"files_dir_open:{start + i}", MAIN_X, ry, MAIN_W, row_h)
                else:
                    entry = item[1]
                    used_colors, used_mats = self._used_colors_and_materials(entry)
                    accent = used_colors[0] if used_colors else "#2F7FD8"
                    ty_off = (row_h - thumb_sz) // 2
                    self._draw_thumb(c, MAIN_X + 12, ry + ty_off, thumb_sz, entry.path, accent, SURFACE)
                    tx = MAIN_X + 12 + thumb_sz + 14
                    disp = entry.path.split("/")[-1]
                    c.text(tx, _baseline(ry + (8 if in_subdir else 12), 26, name_f), disp, name_f, INK, SURFACE, clip=MAIN_R - 140)
                    meta_s = _fmt_file_meta(entry)
                    mx = tx
                    meta_y = ry + (38 if in_subdir else 44)
                    if meta_s:
                        mx += c.text(mx, _baseline(meta_y, 24, meta_f), meta_s, meta_f, INK_2, SURFACE) + 10
                    for col_hex in used_colors[:5]:
                        draw_swatch(c, round(mx + 8), meta_y + 12, 8, _parse_hex_color(col_hex), SURFACE)
                        mx += 22
                    date_s = _fmt_date(entry.modified)
                    dw = meta_f.measure(date_s)
                    date_x = MAIN_R - 36 - dw
                    if used_mats and (entry.used_tools_named or len(used_mats) == 1) and mx < date_x - 32:
                        mat_s = _truncate(meta_f, " / ".join(used_mats[:2]), date_x - mx - 14)
                        c.text(mx + 2, _baseline(meta_y, 24, meta_f), mat_s, meta_f, INK_2, SURFACE)
                    c.text(date_x, _baseline(ry, row_h, meta_f), date_s, meta_f, INK_3, SURFACE)
                    c.text(MAIN_R - 22, _baseline(ry, row_h, name_f), "›", name_f, INK_3, SURFACE)
                    self._btn(f"file_open:{start + i}", MAIN_X, ry, MAIN_W, row_h)

        if total_pages > 1:
            py = BOTTOM_Y + 6
            if self.files_page > 0:
                self._draw_button(c, "files_page:-1", MAIN_X, py, 140, 46, "Previous", icon="left", font_name="chip")
            pf = c.font("small")
            plbl = f"Page {self.files_page + 1} of {total_pages}"
            c.text(MAIN_X + (MAIN_W - pf.measure(plbl)) / 2.0, _baseline(py, 46, pf), plbl, pf, INK_2, BG)
            if self.files_page < total_pages - 1:
                self._draw_button(c, "files_page:1", MAIN_R - 140, py, 140, 46, "Next", icon="right", font_name="chip")

    def _draw_file_confirm(self, c: Canvas) -> None:
        st = self.state
        entry = self.selected_file or FileEntry(path="")
        self._draw_topbar(c, entry.path.split("/")[-1], back=True)

        # Left column: 170x170 thumbnail + quick Box/External toggle & readiness badge
        used_colors = self._used_colors_and_materials(entry)[0]
        accent = used_colors[0] if used_colors else "#2F7FD8"
        self._draw_thumb(c, MAIN_X, BODY_Y + 6, 170, entry.path, accent, BG)

        tools = self._file_tools(entry)
        use_external = (st.box_count == 0) or (not self.print_use_box) or any(
            self.print_mapping.get(item["tool"]) == EXTERNAL_SLOT for item in tools
        )

        if st.box_count > 0:
            src_label = "QIDI Box" if not use_external else "External"
            self._draw_button(
                c, "print_use_box", MAIN_X, BODY_Y + 188, 170, 44, src_label,
                icon="box" if not use_external else None,
                kind="active" if not use_external else "default",
                font_name="body_semibold",
            )

        warn_msg = ""
        if use_external and not self._ext_spool_loaded():
            warn_msg = "External spool empty"
        elif not use_external:
            missing = [item["tool"] + 1 for item in tools if self.print_mapping.get(item["tool"]) is None]
            mapped_count = len(tools) - len(missing)
            if missing and (entry.used_tools_named or mapped_count == 0):
                warn_msg = f"Pick slot for #{missing[0]}"
        if warn_msg:
            wy = BODY_Y + (242 if st.box_count > 0 else 188)
            c.round_rect(MAIN_X, wy, 170, 46, 12, CRIMSON_TINT, CRIMSON)
            draw_icon(c, "warn", MAIN_X + 18, wy + 23, 18, PINK)
            nf = c.font("button_note")
            c.text(MAIN_X + 34, _baseline(wy, 46, nf), _truncate(nf, warn_msg, 128), nf, PINK, CRIMSON_TINT)

        # Right column: metadata + filaments card + BED MESH + THIS PRINT
        tx = MAIN_X + 186
        tw = MAIN_R - tx

        # 1. Metadata strip (clock + duration, weight, layer height)
        mx = tx
        my = BODY_Y + 4
        mfont = c.font("body_semibold")
        if entry.estimated_time > 0:
            draw_icon(c, "clock", mx + 9, my + 12, 18, INK_2)
            mx += 24
            mx += c.text(mx, _baseline(my, 24, mfont), _fmt_duration(entry.estimated_time), mfont, INK_2, BG) + 16
        if entry.filament_weight > 0:
            mx += c.text(mx, _baseline(my, 24, mfont), f"{round(entry.filament_weight)} g", mfont, INK_2, BG) + 16
        if entry.layer_height > 0:
            mx += c.text(mx, _baseline(my, 24, mfont), f"{entry.layer_height:g} mm", mfont, INK_2, BG)
        if mx == tx:
            c.text(tx, _baseline(my, 24, mfont), _fmt_file_meta(entry), mfont, INK_2, BG)

        # 2. Filaments-to-slots card (with dedicated Up/Down scroll rail + physical swipe)
        card_y = BODY_Y + 34
        card_h = 128
        c.round_rect(tx, card_y, tw, card_h, 14, SURFACE, LINE)
        visible_rows = 3
        scrollable = len(tools) > visible_rows
        rail_w = 50 if scrollable else 0
        row_w = tw - rail_w
        self._fil_card_rect = (tx, card_y, row_w, card_h) if scrollable else None

        max_off = max(0, len(tools) - visible_rows)
        self.print_fil_offset = max(0, min(max_off, self.print_fil_offset))
        page_tools = tools[self.print_fil_offset:self.print_fil_offset + visible_rows]
        row_h = 56 if len(page_tools) <= 2 else 40

        for idx, item in enumerate(page_tools):
            ry = card_y + 4 + idx * row_h
            t = item["tool"]
            btn_id = f"print_pick_tool:{t}"
            if idx > 0:
                draw_line(c, tx + 12, ry, tx + row_w - 12, ry, LINE, 1.0)
            if self.pressed_button == btn_id:
                c.round_rect(tx + 4, ry + 2, row_w - 8, row_h - 4, 10, SURFACE_2)
                rbg = SURFACE_2
            else:
                rbg = SURFACE

            # Left: Filament label + swatch + material name
            flabel = f"Filament {t + 1}"
            c.text(tx + 12, _baseline(ry, row_h, c.font("body")), flabel, c.font("body"), INK_2, rbg)
            sw_rgb = _parse_hex_color(item["color"]) if item["color"] else None
            draw_swatch(c, tx + 132, ry + row_h // 2, 9, sw_rgb, rbg)

            slot_idx = self.print_mapping.get(t)
            slot_obj = next((s for s in st.slots if s.index == slot_idx), None) if slot_idx is not None else None
            mat_text = item["type"] or (slot_obj.material if slot_obj and slot_obj.material else "Any filament")
            bf = c.font("body_semibold")
            mat_max_w = max(80, row_w - 252)
            c.text(tx + 148, _baseline(ry, row_h, bf), _truncate(bf, mat_text, mat_max_w), bf, INK, rbg)

            # Right: matched slot status (green check only when material AND color match)
            slot_dot = None
            if slot_idx == EXTERNAL_SLOT:
                if self._ext_spool_loaded():
                    s_txt, s_col, ok = "External", GREEN, True
                else:
                    s_txt, s_col, ok = "Ext empty", PINK, False
            elif slot_idx is not None:
                if slot_obj and slot_obj.present:
                    quality = self._slot_match_quality(item, slot_obj)
                    if quality == "exact":
                        s_txt, s_col, ok = f"Slot {slot_idx + 1}", GREEN, True
                    else:
                        s_txt, s_col, ok = f"Slot {slot_idx + 1}", AMBER, False
                        if slot_obj.color_hex:
                            slot_dot = _parse_hex_color(slot_obj.color_hex)
                else:
                    s_txt, s_col, ok = f"Slot {slot_idx + 1} empty", PINK, False
            else:
                s_txt, s_col, ok = "Pick slot", AMBER, False

            sf = c.font("button_note")
            sw_txt = sf.measure(s_txt)
            rx = tx + row_w - 12
            if ok:
                draw_icon(c, "check", rx - 8, ry + row_h / 2.0, 16, s_col)
                rx -= 20
            c.text(rx - sw_txt, _baseline(ry, row_h, sf), s_txt, sf, s_col, rbg)
            if slot_dot is not None:
                draw_swatch(c, round(rx - sw_txt - 12), ry + row_h // 2, 6, slot_dot, rbg)
            self._btn(btn_id, tx + 2, ry, row_w - 4, row_h)

        if scrollable:
            rail_x = tx + row_w
            draw_line(c, rail_x, card_y + 8, rail_x, card_y + card_h - 8, LINE, 1.0)
            bx, bw, bh = rail_x + 5, rail_w - 10, 42

            # Up button (step -1)
            up_id = "print_fil_step:-1"
            up_en = self.print_fil_offset > 0
            up_pr = self.pressed_button == up_id
            up_fill = SURFACE_2 if up_en else SURFACE
            up_bdr = AMBER if (up_pr and up_en) else (BUTTON_LINE if up_en else LINE)
            c.round_rect(bx, card_y + 5, bw, bh, 9, up_fill, up_bdr)
            draw_icon(c, "up", bx + bw / 2.0, card_y + 5 + bh / 2.0, 18, INK if up_en else INK_3)
            self._btn(up_id, rail_x + 1, card_y + 2, rail_w - 2, bh + 6)

            # Position label (e.g. 1-3/4)
            pos_txt = f"{self.print_fil_offset + 1}-{self.print_fil_offset + len(page_tools)}/{len(tools)}"
            pf = c.font("button_note")
            if pf.measure(pos_txt) > rail_w - 4:
                pos_txt = f"{self.print_fil_offset + 1}/{len(tools)}"
            pw = pf.measure(pos_txt)
            c.text(rail_x + (rail_w - pw) / 2.0, _baseline(card_y + 50, 28, pf), pos_txt, pf, INK_2, SURFACE)

            # Down button (step +1)
            dn_id = "print_fil_step:1"
            dn_en = self.print_fil_offset < max_off
            dn_pr = self.pressed_button == dn_id
            dn_fill = SURFACE_2 if dn_en else SURFACE
            dn_bdr = AMBER if (dn_pr and dn_en) else (BUTTON_LINE if dn_en else LINE)
            dn_y = card_y + card_h - bh - 5
            c.round_rect(bx, dn_y, bw, bh, 9, dn_fill, dn_bdr)
            draw_icon(c, "down", bx + bw / 2.0, dn_y + bh / 2.0, 18, INK if dn_en else INK_3)
            self._btn(dn_id, rail_x + 1, dn_y - 3, rail_w - 2, bh + 6)

        # 3. BED MESH selector row
        mesh_lbl_y = card_y + card_h + 12
        c.text(tx, _baseline(mesh_lbl_y, 18, c.font("button_note")), "BED MESH", c.font("button_note"), INK_3, BG)
        chip_y = mesh_lbl_y + 22
        chip_h = 42
        w1, w2 = 112, 108
        w3 = tw - w1 - w2 - 16
        self._draw_button(
            c, "print_mesh:adaptive", tx, chip_y, w1, chip_h, "Adaptive",
            kind="active" if self.print_mesh_mode == "adaptive" else "default",
            font_name="body_semibold",
        )
        self._draw_button(
            c, "print_mesh:full", tx + w1 + 8, chip_y, w2, chip_h, "Full bed",
            kind="active" if self.print_mesh_mode == "full" else "default",
            font_name="body_semibold",
        )
        saved_name = self.print_mesh_profile or (st.active_bed_mesh or (next(iter(st.bed_meshes), "")))
        saved_lbl = f"Saved: {saved_name}" if (self.print_mesh_mode == "saved" and saved_name) else "Saved…"
        saved_lbl = _truncate(c.font("body_semibold"), saved_lbl, w3 - 34)
        self._draw_button(
            c, "print_mesh:pick", tx + w1 + w2 + 16, chip_y, w3, chip_h, saved_lbl,
            icon="down",
            kind="active" if self.print_mesh_mode == "saved" else "default",
            font_name="body_semibold",
        )

        # 4. THIS PRINT toggles (Timelapse + Polar cooler on printers that have one)
        tp_lbl_y = chip_y + chip_h + 12
        c.text(tx, _baseline(tp_lbl_y, 18, c.font("button_note")), "THIS PRINT", c.font("button_note"), INK_3, BG)
        tp_y = tp_lbl_y + 22
        tp_h = 44
        tl_sub = ("on" if st.timelapse_enabled else "off") if st.has_timelapse else "n/a"
        if st.has_polar_cooler:
            tl_w = (tw - 10) // 2
            pc_w = tw - tl_w - 10
            self._draw_button(
                c, "print_toggle:timelapse", tx, tp_y, tl_w, tp_h, "Timelapse",
                icon="cam", sub=tl_sub,
                kind="active" if (st.has_timelapse and st.timelapse_enabled) else "default",
                font_name="body_semibold",
            )
            self._draw_button(
                c, "print_toggle:polar", tx + tl_w + 10, tp_y, pc_w, tp_h, "Polar cooler",
                icon="fan", sub="on" if st.polar_cooler_enabled else "off",
                kind="active" if st.polar_cooler_enabled else "default",
                font_name="body_semibold",
            )
        else:
            self._draw_button(
                c, "print_toggle:timelapse", tx, tp_y, 230, tp_h, "Timelapse",
                icon="cam", sub=tl_sub,
                kind="active" if (st.has_timelapse and st.timelapse_enabled) else "default",
                font_name="body_semibold",
            )

        # Bottom bar: Hold-to-Delete + Start print
        del_ratio = 0.0
        if self.pressed_button == "file_delete" and self.hold_start is not None:
            del_ratio = min(1.0, (time.monotonic() - self.hold_start) / CANCEL_HOLD_SECONDS)
        self._draw_button(
            c, "file_delete", MAIN_X, BOTTOM_Y, 150, BOTTOM_H,
            "Hold…" if del_ratio > 0 else "Delete",
            kind="danger" if del_ratio > 0 else "default",
            fill_ratio=del_ratio,
        )
        self._draw_button(
            c, "file_start", MAIN_X + 164, BOTTOM_Y, MAIN_W - 164, BOTTOM_H,
            "Start print", icon="play", kind="primary",
        )

    def _draw_mesh_pick(self, c: Canvas) -> None:
        """04b-mesh-pick: Adaptive, Full bed, and live saved Klipper bed meshes."""
        st = self.state
        self._draw_topbar(c, "Bed mesh for this print", back=True)

        # Top row: Adaptive & Full bed option cards
        card_y = BODY_Y + 6
        card_h = 74
        gap = 12
        cw = (MAIN_W - gap) // 2
        for idx, (mode, title, sub) in enumerate((
            ("adaptive", "Adaptive", "Probes where this print goes"),
            ("full", "Full bed", "Probes the whole bed first"),
        )):
            cx = MAIN_X + idx * (cw + gap)
            btn_id = f"mesh_pick:{mode}"
            selected = self.print_mesh_mode == mode
            pressed = self.pressed_button == btn_id
            fill = AMBER_TINT if selected else (SURFACE_2 if pressed else SURFACE)
            border = AMBER if (selected or pressed) else LINE
            c.round_rect(cx, card_y, cw, card_h, 14, fill, border)
            draw_icon(c, "mesh", cx + 26, card_y + card_h / 2.0, 24, AMBER if selected else INK_2)
            c.text(cx + 52, _baseline(card_y + 12, 26, c.font("body_semibold")),
                   title, c.font("body_semibold"), AMBER if selected else INK, fill)
            c.text(cx + 52, _baseline(card_y + 40, 22, c.font("button_note")),
                   sub, c.font("button_note"), INK_2, fill)
            self._btn(btn_id, cx, card_y, cw, card_h)

        # Saved meshes header + optional pager
        lbl_y = card_y + card_h + 16
        c.text(MAIN_X, _baseline(lbl_y, 20, c.font("button_note")), "SAVED MESHES", c.font("button_note"), INK_3, BG)

        names = sorted(st.bed_meshes.keys(), key=lambda n: (n != st.active_bed_mesh, n.lower()))
        per_page = 4
        total_pages = max(1, (len(names) + per_page - 1) // per_page)
        self.mesh_pick_page = max(0, min(total_pages - 1, self.mesh_pick_page))
        if total_pages > 1:
            p_txt = f"{self.mesh_pick_page + 1} / {total_pages}"
            c.text(MAIN_R - 140, _baseline(lbl_y - 2, 24, c.font("button_note")), p_txt, c.font("button_note"), INK_2, BG)
            self._draw_button(c, "mesh_pick_page:-1", MAIN_R - 86, lbl_y - 6, 40, 28, "<", font_name="button_note")
            self._draw_button(c, "mesh_pick_page:1", MAIN_R - 40, lbl_y - 6, 40, 28, ">", font_name="button_note")

        list_y = lbl_y + 26
        list_h = HEIGHT - list_y - 16
        c.round_rect(MAIN_X, list_y, MAIN_W, list_h, 14, SURFACE, LINE)

        if not names:
            msg = "No saved bed meshes in Klipper yet"
            mw = c.font("body").measure(msg)
            c.text(MAIN_X + (MAIN_W - mw) / 2.0, _baseline(list_y, list_h, c.font("body")),
                   msg, c.font("body"), INK_2, SURFACE)
            return

        page_names = names[self.mesh_pick_page * per_page:(self.mesh_pick_page + 1) * per_page]
        row_h = min(66, (list_h - 8) // max(1, len(page_names)))
        for idx, mname in enumerate(page_names):
            ry = list_y + 4 + idx * row_h
            btn_id = f"mesh_pick_saved:{mname}"
            selected = self.print_mesh_mode == "saved" and self.print_mesh_profile == mname
            pressed = self.pressed_button == btn_id
            if idx > 0:
                draw_line(c, MAIN_X + 16, ry, MAIN_X + MAIN_W - 16, ry, LINE, 1.0)
            rbg = AMBER_TINT if selected else (SURFACE_2 if pressed else SURFACE)
            if rbg != SURFACE:
                c.round_rect(MAIN_X + 4, ry + 2, MAIN_W - 8, row_h - 4, 10, rbg)

            # Radio indicator
            rcx, rcy = MAIN_X + 28, ry + row_h // 2
            draw_circle(c, rcx, rcy, 11, None, border=AMBER if selected else BUTTON_LINE, border_w=2.0)
            if selected:
                draw_circle(c, rcx, rcy, 5, AMBER)

            bf = c.font("body_semibold")
            c.text(MAIN_X + 54, _baseline(ry, row_h, bf), _truncate(bf, mname, 220), bf, INK, rbg)

            rng, rows, cols = st.bed_meshes.get(mname, (0.0, 0, 0))
            parts = []
            if mname == st.active_bed_mesh:
                parts.append("Loaded")
            if rows > 0 and cols > 0:
                parts.append(f"{rows}x{cols}")
            parts.append(f"{rng:.2f} mm range")
            detail = "  ·  ".join(parts)
            c.text(MAIN_X + 290, _baseline(ry, row_h, c.font("body")), detail, c.font("body"), INK_2, rbg)
            self._btn(btn_id, MAIN_X + 2, ry, MAIN_W - 4, row_h)

    def _draw_print_slot_pick(self, c: Canvas) -> None:
        """Pick which Box slot or external spool feeds a filament in 04-print-setup."""
        st = self.state
        entry = self.selected_file or FileEntry(path="")
        tools = self._file_tools(entry)
        tool_info = next((item for item in tools if item["tool"] == self.print_pick_tool), {"tool": self.print_pick_tool, "type": "", "color": ""})
        mat_suffix = f" ({tool_info['type']})" if tool_info["type"] else ""
        self._draw_topbar(c, f"Slot for Filament {self.print_pick_tool + 1}{mat_suffix}", back=True)

        cur_slot = self.print_mapping.get(self.print_pick_tool)
        grid_y = BODY_Y + 8
        box_count = st.box_count

        if box_count > 2:
            for b in range(1, box_count + 1):
                bw = 110
                self._draw_button(
                    c, f"print_slot_box:{b}", MAIN_X + (b - 1) * (bw + 10), grid_y, bw, 38,
                    f"Box {b}", kind="active" if self.print_slot_box_tab == b else "default",
                    font_name="body_semibold",
                )
            grid_y += 50
            slot_indices = list(range((self.print_slot_box_tab - 1) * 4, self.print_slot_box_tab * 4))
        else:
            slot_indices = list(range(box_count * 4))

        if slot_indices:
            cols = 4
            gap = 12
            cw = (MAIN_W - gap * (cols - 1)) // cols
            rows = (len(slot_indices) + cols - 1) // cols
            avail_h = (BOTTOM_Y - 14) - grid_y
            ch = min(148, (avail_h - gap * (rows - 1)) // max(1, rows))
            for i, s_idx in enumerate(slot_indices):
                r, col = divmod(i, cols)
                sx = MAIN_X + col * (cw + gap)
                sy = grid_y + r * (ch + gap)
                slot = next((s for s in st.slots if s.index == s_idx), None)
                btn_id = f"print_assign_slot:{s_idx}"
                selected = cur_slot == s_idx
                pressed = self.pressed_button == btn_id
                fill = AMBER_TINT if selected else (SURFACE_2 if pressed else SURFACE)
                border = AMBER if (selected or pressed) else LINE
                c.round_rect(sx, sy, cw, ch, 14, fill, border)

                spool_col = _parse_hex_color(slot.color_hex) if (slot and slot.present and slot.color_hex) else None
                draw_spool(c, sx + 34, sy + ch // 2, 22, spool_col, fill)
                c.text(sx + 66, _baseline(sy + 14, 24, c.font("body_semibold")),
                       f"Slot {s_idx + 1}", c.font("body_semibold"), AMBER if selected else INK, fill)
                mat_lbl = (slot.material or "Loaded") if (slot and slot.present) else "Empty"
                bf = c.font("body")
                c.text(sx + 66, _baseline(sy + 42, 22, bf), _truncate(bf, mat_lbl, cw - 74), bf,
                       INK if (slot and slot.present) else INK_3, fill)
                if ch >= 96:
                    st_lbl = (slot.status.upper() if slot and slot.present else "EMPTY")
                    st_col = GREEN if (slot and slot.present) else INK_3
                    c.text(sx + 66, _baseline(sy + 68, 20, c.font("button_note")), st_lbl, c.font("button_note"), st_col, fill)
                self._btn(btn_id, sx, sy, cw, ch)
        else:
            msg = "No QIDI Box connected — print uses the external spool"
            mw = c.font("body").measure(msg)
            c.text(MAIN_X + (MAIN_W - mw) / 2.0, _baseline(BODY_Y + 60, 40, c.font("body")),
                   msg, c.font("body"), INK_2, BG)

        # Bottom row: External spool option
        ext = next((s for s in st.slots if s.index == EXTERNAL_SLOT), None)
        ext_loaded = self._ext_spool_loaded()
        ext_mat = (ext.material if ext and ext.material else "Loaded") if ext_loaded else "Empty"
        self._draw_button(
            c, f"print_assign_slot:{EXTERNAL_SLOT}", MAIN_X, BOTTOM_Y, MAIN_W, BOTTOM_H,
            f"External spool  ·  {ext_mat}",
            kind="active" if cur_slot == EXTERNAL_SLOT else "default",
            font_name="body_semibold",
        )

    def _draw_box(self, c: Canvas) -> None:
        st = self.state
        segs = [(f"box_tab:{b}", f"Box {b}", self.selected_box == b) for b in range(1, st.box_count + 1)]
        segs.append(("box_tab:ext", "External", self.selected_box == "ext" or st.box_count == 0))
        if st.box_count == 0:
            self.selected_box = "ext"
            self.selected_slot_index = EXTERNAL_SLOT
        elif isinstance(self.selected_box, int) and self.selected_box > st.box_count:
            self.selected_box = 1
            self.selected_slot_index = 0
        self._draw_topbar(c, "QIDI Box", segs=segs)

        if self.selected_box == "ext":
            ext = next((s for s in st.slots if s.index == EXTERNAL_SLOT), BoxSlot(EXTERNAL_SLOT, 0, 0))
            ext_loaded = ext.status == "loaded" and not self.ext_cleared
            is_empty = self.ext_cleared
            c.round_rect(MAIN_X, BODY_Y, MAIN_W, 240, 14, SURFACE, AMBER if ext_loaded else LINE)
            col = None if is_empty else (_parse_hex_color(ext.color_hex) if ext.color_hex else (INK_2 if ext_loaded else None))
            draw_spool(c, MAIN_X + 90, BODY_Y + 120, 56, col, SURFACE)
            title_txt = "Empty" if is_empty else f"{ext.brand} {ext.material or 'External spool'}".strip()
            c.text(MAIN_X + 176, _baseline(BODY_Y + 42, 32, c.font("title_small")), title_txt, c.font("title_small"),
                   INK_3 if is_empty else INK, SURFACE)
            sub = "No external spool loaded" if is_empty else ("Loaded at toolhead" if ext_loaded else "Ready on external holder")
            c.text(MAIN_X + 176, _baseline(BODY_Y + 86, 26, c.font("body")), sub, c.font("body"), INK_2, SURFACE)
            self._draw_button(c, "box:ext_clear", MAIN_R - 152, BODY_Y + 18, 136, 38,
                              "Set loaded" if is_empty else "Set empty", font_name="chip")
            self._btn(f"box_slot:{EXTERNAL_SLOT}", MAIN_X, BODY_Y, MAIN_W - 156, 240)
            bw = (MAIN_W - 24) / 3.0
            self._draw_button(c, "box:unload", MAIN_X, BOTTOM_Y, bw, BOTTOM_H, "Unload")
            self._draw_button(c, "box:edit", MAIN_X + bw + 12, BOTTOM_Y, bw, BOTTOM_H, "Edit", icon="edit")
            self._draw_button(c, "box:load", MAIN_X + (bw + 12) * 2, BOTTOM_Y, bw, BOTTOM_H, "Load", kind="primary")
            return

        bnum = int(self.selected_box)
        slots = [s for s in st.slots if s.box == bnum][:4]
        sw = (MAIN_W - 30) / 4.0
        sh = 250
        for idx, slot in enumerate(slots):
            sx = MAIN_X + idx * (sw + 10)
            selected = self.selected_slot_index == slot.index
            is_loaded = slot.status == "loaded"
            border = AMBER if (is_loaded or selected) else LINE
            c.round_rect(sx, BODY_Y, sw, sh, 14, SURFACE, border)
            c.text(sx + 11, _baseline(BODY_Y + 8, 20, c.font("button_note")), str(slot.slot),
                   c.font("button_note"), INK_3, SURFACE)
            # Top-right pen edit button (registered before card hit-box so single tap opens editor)
            pen_x, pen_y = sx + sw - 34, BODY_Y + 6
            pen_bid = f"box_edit_slot:{slot.index}"
            c.round_rect(pen_x, pen_y, 28, 28, 8, SURFACE_2, AMBER if self.pressed_button == pen_bid else LINE)
            draw_icon(c, "edit", pen_x + 14, pen_y + 14, 15, AMBER if self.pressed_button == pen_bid else INK_2)
            self._btn(pen_bid, pen_x - 4, pen_y - 4, 36, 36)
            if slot.present and slot.rfid:
                draw_icon(c, "tag", sx + sw - 48, BODY_Y + 20, 16, INK_3)

            # Empty slot (runout_button == 1) always shows dashed empty spool & "Tap to set"
            col = _parse_hex_color(slot.color_hex) if (slot.present and slot.color_hex) else (INK_2 if slot.present else None)
            draw_spool(c, round(sx + sw / 2), BODY_Y + 84, 40, col, SURFACE)
            mat = slot.material if slot.present else ""
            mf = c.font("body_bold")
            if mat:
                c.text(sx + sw / 2 - mf.measure(mat) / 2, _baseline(BODY_Y + 142, 26, mf), mat, mf,
                       INK if mat != "Unknown" else AMBER, SURFACE, clip=sx + sw - 6)
            br = (slot.brand or slot.name or "Unknown") if slot.present else "Tap to set"
            sf = c.font("small")
            c.text(sx + sw / 2 - sf.measure(br) / 2, _baseline(BODY_Y + 172, 22, sf), br, sf, INK_2, SURFACE,
                   clip=sx + sw - 8)
            status_lbl = slot.status.upper()
            stf = c.font("button_note")
            st_col = AMBER if slot.status in ("loaded", "hub", "reading") else INK_3
            c.text(sx + sw / 2 - stf.measure(status_lbl) / 2, _baseline(BODY_Y + 206, 20, stf),
                   status_lbl, stf, st_col, SURFACE)
            self._btn(f"box_slot:{slot.index}", sx, BODY_Y, sw, sh)

        # Box climate bar
        bar_y = BODY_Y + sh + 12
        c.round_rect(MAIN_X, bar_y, MAIN_W, 56, 14, SURFACE, LINE)
        bt, bh, btgt, drying = st.box_temps.get(bnum, (0.0, 0.0, 0.0, False))
        draw_icon(c, "chamber", MAIN_X + 24, bar_y + 28, 18, INK_3)
        bf = c.font("body")
        cx = MAIN_X + 40
        cx += c.text(cx, _baseline(bar_y, 56, bf), f"{round(bt)} °C", bf, INK, SURFACE) + 22
        draw_icon(c, "drop", cx, bar_y + 28, 18, INK_3)
        cx += 16
        cx += c.text(cx, _baseline(bar_y, 56, bf), f"{round(bh)}% humidity", bf, INK, SURFACE) + 20
        dry_on = drying or btgt > 0
        dry_s = f"Drying {round(btgt)} °C" if dry_on else "Dryer off"
        c.text(cx, _baseline(bar_y, 56, bf), dry_s, bf, AMBER if dry_on else INK_2, SURFACE)
        self._draw_button(c, "box:dry", MAIN_R - 118, bar_y + 9, 106, 38,
                          "Stop dry" if dry_on else "Dry", icon="sun",
                          kind="active" if dry_on else "default", font_name="chip")

        # Bottom controls: Unload | Edit | Load slot N
        sel_slot = next((s for s in slots if s.index == self.selected_slot_index), slots[0] if slots else None)
        s_num = sel_slot.slot if sel_slot else 1
        w_unload = 200
        w_edit = 156
        w_load = MAIN_W - w_unload - w_edit - 24
        self._draw_button(c, "box:unload", MAIN_X, BOTTOM_Y, w_unload, BOTTOM_H, "Unload")
        self._draw_button(c, "box:edit", MAIN_X + w_unload + 12, BOTTOM_Y, w_edit, BOTTOM_H,
                          f"Edit {s_num}", icon="edit")
        self._draw_button(c, "box:load", MAIN_X + w_unload + w_edit + 24, BOTTOM_Y, w_load, BOTTOM_H,
                          f"Load slot {s_num}", kind="primary")

    def _draw_slot_edit(self, c: Canvas) -> None:
        """11-slot: Material, Brand, Profile, 3-row Color palette, Read RFID, Save."""
        idx = self.edit_slot_index
        title = "External spool" if idx == EXTERNAL_SLOT else f"Box {idx // 4 + 1} · Slot {idx % 4 + 1}"
        self._draw_topbar(c, title, back=True)

        dim_f = c.font("button_note")
        chip_f = c.font("chip")

        # Row 1: MATERIAL
        c.text(MAIN_X, _baseline(BODY_Y, 18, dim_f), "MATERIAL", dim_f, INK_3, BG)
        core, extra = self._available_materials()
        mats = (extra if (self.edit_more_mat and extra) else core)[:7]
        mx = float(MAIN_X)
        my = BODY_Y + 20
        for mat in mats:
            on = mat.upper() == self.edit_type.upper()
            cw = max(62, round(chip_f.measure(mat) + 26))
            if mx + cw > MAIN_R - (76 if extra else 0):
                break
            c.round_rect(mx, my, cw, 38, 19, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(mx + cw / 2 - chip_f.measure(mat) / 2, _baseline(my, 38, chip_f), mat, chip_f,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"edit_mat:{mat}", mx, my, cw, 38)
            mx += cw + 8
        if extra:
            mlbl = "Back" if self.edit_more_mat else "More"
            mw = max(68, round(chip_f.measure(mlbl) + 22))
            c.round_rect(mx, my, mw, 38, 19, SURFACE_2, BUTTON_LINE)
            c.text(mx + mw / 2 - chip_f.measure(mlbl) / 2, _baseline(my, 38, chip_f), mlbl, chip_f, INK_2, SURFACE_2)
            self._btn("edit_mat_more", mx, my, mw, 38)

        # Row 2: BRAND
        by_lbl = BODY_Y + 66
        c.text(MAIN_X, _baseline(by_lbl, 18, dim_f), "BRAND", dim_f, INK_3, BG)
        vendors = self._vendors_for_type(self.edit_type)
        pages = max(1, math.ceil(len(vendors) / 5))
        self.edit_brand_page %= pages
        page_vendors = vendors[self.edit_brand_page * 5:self.edit_brand_page * 5 + 5]
        bx = float(MAIN_X)
        by = by_lbl + 20
        for vendor in page_vendors:
            on = vendor.lower() == self.edit_vendor.lower()
            cw = max(70, round(chip_f.measure(vendor) + 26))
            if bx + cw > MAIN_R - (76 if pages > 1 else 0):
                break
            c.round_rect(bx, by, cw, 38, 19, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(bx + cw / 2 - chip_f.measure(vendor) / 2, _baseline(by, 38, chip_f), vendor, chip_f,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"edit_brand:{vendor}", bx, by, cw, 38)
            bx += cw + 8
        if pages > 1:
            mlbl = "More"
            mw = 72
            c.round_rect(bx, by, mw, 38, 19, SURFACE_2, BUTTON_LINE)
            c.text(bx + mw / 2 - chip_f.measure(mlbl) / 2, _baseline(by, 38, chip_f), mlbl, chip_f, INK_2, SURFACE_2)
            self._btn("edit_brand_more", bx, by, mw, 38)

        # Row 3: COLOR header + matched filament profile picker on the right
        cy_lbl = BODY_Y + 132
        c.text(MAIN_X, _baseline(cy_lbl, 22, dim_f), "COLOR", dim_f, INK_3, BG)
        profiles = self._profiles_for_selection()
        cur_p = next((p for p in profiles if p.id == self.edit_filament_id), profiles[0] if profiles else None)
        if cur_p is not None:
            plbl = f"{cur_p.name} ({cur_p.id})" + (" ›" if len(profiles) > 1 else "")
            pw = min(380, round(chip_f.measure(plbl) + 22))
            px = MAIN_R - pw
            c.round_rect(px, cy_lbl - 4, pw, 28, 10, SURFACE_2, AMBER if len(profiles) > 1 else LINE)
            c.text(px + 11, _baseline(cy_lbl - 4, 28, chip_f), plbl, chip_f, INK, SURFACE_2, clip=MAIN_R - 8)
            if len(profiles) > 1:
                self._btn("edit_profile_next", px, cy_lbl - 6, pw, 32)

        # 3 rows of color circles
        swatch_r = 19
        step_x = 51
        step_y = 48
        grid_y = cy_lbl + 28
        for r_idx, row in enumerate(COLOR_ROWS):
            cy = grid_y + r_idx * step_y + swatch_r
            for c_idx, hex_col in enumerate(row):
                cx = MAIN_X + c_idx * step_x + swatch_r + 2
                sel = hex_col.upper() == self.edit_color.upper()
                draw_swatch(c, cx, cy, swatch_r, _parse_hex_color(hex_col), BG, selected=sel)
                self._btn(f"edit_color:{hex_col}", cx - 23, cy - 22, 46, 44)

        # Bottom buttons: Read tag + Write tag + Save (for QIDI Box slots)
        if idx != EXTERNAL_SLOT:
            gap = 10
            save_w = 138
            other_w = (MAIN_W - gap * 2 - save_w) / 2.0
            self._draw_button(c, "edit_rfid", MAIN_X, BOTTOM_Y, round(other_w), BOTTOM_H,
                              "Read tag", icon="tag", font_name="chip")
            self._draw_button(c, "edit_rfid_write", MAIN_X + other_w + gap, BOTTOM_Y, round(other_w), BOTTOM_H,
                              "Write tag", icon="edit", font_name="chip")
            self._draw_button(c, "edit_save", MAIN_R - save_w, BOTTOM_Y, save_w, BOTTOM_H,
                              "Save", icon="check", kind="primary", font_name="chip")
        else:
            self._draw_button(c, "edit_save", MAIN_X, BOTTOM_Y, MAIN_W, BOTTOM_H, "Save", kind="primary")

    def _draw_box_dry(self, c: Canvas) -> None:
        self._draw_topbar(c, f"Dry Box {self.dry_box_num}", back=True)
        dim_f = c.font("button_note")
        chip_f = c.font("body_semibold")
        sm_f = c.font("chip")

        # Material presets (recommended temp & hours for QIDI Box)
        c.text(MAIN_X, _baseline(BODY_Y, 18, dim_f), "MATERIAL PRESET", dim_f, INK_3, BG)
        presets = (
            ("PLA", 45, 4), ("PETG", 55, 6), ("TPU", 50, 6),
            ("ABS", 60, 6), ("ASA", 60, 6), ("PA", 65, 8), ("PC", 65, 8),
        )
        pw = (MAIN_W - 8 * (len(presets) - 1)) / len(presets)
        for i, (name, pt, ph) in enumerate(presets):
            on = self.dry_temp == pt and self.dry_hours == ph
            px = MAIN_X + i * (pw + 8)
            c.round_rect(px, BODY_Y + 22, pw, 40, 12, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(px + pw / 2 - sm_f.measure(name) / 2, _baseline(BODY_Y + 22, 40, sm_f), name, sm_f,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"dry_preset:{pt}:{ph}", px, BODY_Y + 22, pw, 40)

        ty = BODY_Y + 78
        c.text(MAIN_X, _baseline(ty, 18, dim_f), "TEMPERATURE", dim_f, INK_3, BG)
        temps = (45, 50, 55, 60, 65)
        tw = (MAIN_W - 10 * (len(temps) - 1)) / len(temps)
        for i, t in enumerate(temps):
            on = self.dry_temp == t
            tx = MAIN_X + i * (tw + 10)
            c.round_rect(tx, ty + 22, tw, 52, 13, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            lbl = f"{t} °C"
            c.text(tx + tw / 2 - chip_f.measure(lbl) / 2, _baseline(ty + 22, 52, chip_f), lbl, chip_f,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"dry_temp:{t}", tx, ty + 22, tw, 52)

        hy = ty + 90
        c.text(MAIN_X, _baseline(hy, 18, dim_f), "DURATION", dim_f, INK_3, BG)
        hours = (2, 4, 6, 8, 12)
        hw = (MAIN_W - 10 * (len(hours) - 1)) / len(hours)
        for i, h in enumerate(hours):
            on = self.dry_hours == h
            hx = MAIN_X + i * (hw + 10)
            c.round_rect(hx, hy + 22, hw, 52, 13, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            lbl = f"{h} h"
            c.text(hx + hw / 2 - chip_f.measure(lbl) / 2, _baseline(hy + 22, 52, chip_f), lbl, chip_f,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"dry_hours:{h}", hx, hy + 22, hw, 52)

        c.text(MAIN_X, _baseline(hy + 86, 22, c.font("small")),
               "Spools rest on the rollers with all slots unloaded; Box motors turn them while drying.",
               c.font("small"), INK_2, BG)
        self._draw_button(c, "back", MAIN_X, BOTTOM_Y, 180, BOTTOM_H, "Cancel")
        self._draw_button(c, "dry_start", MAIN_X + 194, BOTTOM_Y, MAIN_W - 194, BOTTOM_H,
                          f"Start drying ({self.dry_temp} °C · {self.dry_hours}h)", icon="sun", kind="primary")

    def _draw_control(self, c: Canvas) -> None:
        segs = [
            ("ctrl_tab:move", "Move", self.control_tab == "move"),
            ("ctrl_tab:heat", "Heat", self.control_tab == "heat"),
            ("ctrl_tab:fans", "Fans", self.control_tab == "fans"),
        ]
        titles = {"move": "Move", "heat": "Temperatures", "fans": "Fans"}
        self._draw_topbar(c, titles[self.control_tab], segs=segs)
        if self.control_tab == "move":
            self._draw_control_move(c)
        elif self.control_tab == "heat":
            self._draw_control_heat(c)
        else:
            self._draw_control_fans(c)

    def _draw_control_move(self, c: Canvas) -> None:
        st = self.state
        pad_x, pad_y, pad_s = MAIN_X, BODY_Y + 6, 236
        c.blit(pad_x, pad_y, pad_s, pad_s, _jog_pad_rgb(pad_s, BG))
        mid_x, mid_y = pad_x + pad_s // 2, pad_y + pad_s // 2

        draw_icon(c, "up", mid_x, pad_y + 34, 28, AMBER if self.pressed_button == "jog:y:+" else INK)
        draw_icon(c, "down", mid_x, pad_y + pad_s - 34, 28, AMBER if self.pressed_button == "jog:y:-" else INK)
        draw_icon(c, "left", pad_x + 34, mid_y, 28, AMBER if self.pressed_button == "jog:x:-" else INK)
        draw_icon(c, "right", pad_x + pad_s - 34, mid_y, 28, AMBER if self.pressed_button == "jog:x:+" else INK)
        draw_icon(c, "home", mid_x, mid_y, 28, AMBER)
        lf = c.font("button_note")
        c.text(mid_x - lf.measure("Y") / 2, _baseline(pad_y + 56, 18, lf), "Y", lf, INK_3, SURFACE)
        c.text(pad_x + pad_s - 68, _baseline(mid_y - 9, 18, lf), "X", lf, INK_3, SURFACE)

        self._btn("jog:y:+", pad_x + 74, pad_y, 88, 76)
        self._btn("jog:y:-", pad_x + 74, pad_y + 160, 88, 76)
        self._btn("jog:x:-", pad_x, pad_y + 74, 76, 88)
        self._btn("jog:x:+", pad_x + 160, pad_y + 74, 76, 88)
        self._btn("ctrl_home:all", mid_x - 38, mid_y - 38, 76, 76)

        zx = pad_x + pad_s + 16
        c.round_rect(zx, pad_y + 20, 66, 78, 13, SURFACE_2, AMBER if self.pressed_button == "jog:z:-" else BUTTON_LINE)
        draw_icon(c, "up", zx + 33, pad_y + 59, 28, INK)
        self._btn("jog:z:-", zx, pad_y + 20, 66, 78)

        c.text(zx + 33 - lf.measure("Z") / 2, _baseline(pad_y + 108, 20, lf), "Z", lf, INK_3, BG)

        c.round_rect(zx, pad_y + 138, 66, 78, 13, SURFACE_2, AMBER if self.pressed_button == "jog:z:+" else BUTTON_LINE)
        draw_icon(c, "down", zx + 33, pad_y + 177, 28, INK)
        self._btn("jog:z:+", zx, pad_y + 138, 66, 78)

        rx = zx + 66 + 16
        rw = MAIN_R - rx
        c.round_rect(rx, pad_y, rw, 128, 14, SURFACE, LINE)
        af = c.font("body_bold")
        vf = c.font("body_semibold")
        df = c.font("small")
        for i, axis in enumerate(("x", "y", "z")):
            ry = pad_y + 6 + i * 39
            if i:
                c.fill(rx + 14, ry - 2, rw - 28, 1, LINE)
            c.text(rx + 16, _baseline(ry, 36, af), axis.upper(), af, INK_2, SURFACE)
            if axis in st.homed_axes:
                val = f"{st.pos[i]:.1f}"
                mm_w = df.measure(" mm")
                vw = vf.measure(val)
                c.text(rx + rw - 16 - mm_w - vw, _baseline(ry, 36, vf), val, vf, INK, SURFACE)
                c.text(rx + rw - 16 - mm_w, _baseline(ry + 1, 36, df), " mm", df, INK_3, SURFACE)
            else:
                nh = "not homed"
                c.text(rx + rw - 16 - df.measure(nh), _baseline(ry, 36, df), nh, df, INK_3, SURFACE)

        hy = pad_y + 140
        hb_w = (rw - 24) / 4.0
        for i, (axis, lbl) in enumerate((("x", "Home X"), ("y", "Home Y"), ("z", "Home Z"), ("all", "Home all"))):
            self._draw_button(c, f"ctrl_home:{axis}", rx + i * (hb_w + 8), hy, hb_w, 50, lbl, font_name="chip")

        zy = hy + 60
        zb_w = (rw - 8) / 2.0
        max_down = max(20, round(st.axis_max[2] - 10))
        self._draw_button(c, "ctrl_z_up", rx, zy, zb_w, 54, "Z all the way up",
                          font_name="chip", stacked_sub="bed to Z 10 mm")
        self._draw_button(c, "ctrl_z_down", rx + zb_w + 8, zy, zb_w, 54, "Z all the way down",
                          font_name="chip", stacked_sub=f"bed to Z {max_down} mm")

        sy = 414
        sf = c.font("small")
        cx = float(MAIN_X)
        cx += c.text(cx, _baseline(sy, 42, sf), "Step", sf, INK_2, BG) + 12
        for step in (0.1, 1, 10, 50):
            lbl = f"{step:g} mm"
            on = abs(self.jog_step - step) < 1e-6
            cw = max(68, sf.measure(lbl) + 24)
            c.round_rect(cx, sy, cw, 42, 21, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(cx + cw / 2 - sf.measure(lbl) / 2, _baseline(sy, 42, sf), lbl, sf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"jog_step:{step}", cx, sy, cw, 42)
            cx += cw + 8

        mw = 128
        mx = MAIN_R - mw
        p = self.pressed_button == "motors_off"
        c.round_rect(mx, sy, mw, 42, 21, SURFACE_2, AMBER if p else BUTTON_LINE)
        c.text(mx + mw / 2 - sf.measure("Motors off") / 2, _baseline(sy, 42, sf), "Motors off", sf, INK, SURFACE_2)
        self._btn("motors_off", mx, sy, mw, 42)

    def _draw_control_heat(self, c: Canvas) -> None:
        st = self.state
        sf = c.font("chip")
        cx = float(MAIN_X)
        for name, noz, bed, _ in HEAT_PRESETS:
            on = round(st.nozzle_target) == noz and round(st.bed_target) == bed
            cw = max(66, sf.measure(name) + 28)
            c.round_rect(cx, BODY_Y, cw, 42, 21, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(cx + cw / 2 - sf.measure(name) / 2, _baseline(BODY_Y, 42, sf), name, sf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"preset:{name}", cx, BODY_Y, cw, 42)
            cx += cw + 8

        cd_w = 122
        c.round_rect(MAIN_R - cd_w, BODY_Y, cd_w, 42, 21, SURFACE_2, BLUE_BORDER)
        c.text(MAIN_R - cd_w / 2 - sf.measure("Cool down") / 2, _baseline(BODY_Y, 42, sf), "Cool down", sf, BLUE, SURFACE_2)
        self._btn("cooldown", MAIN_R - cd_w, BODY_Y, cd_w, 42)

        card_y = BODY_Y + 56
        row_h = 84
        c.round_rect(MAIN_X, card_y, MAIN_W, row_h * 3, 14, SURFACE, LINE)
        rows = (
            ("nozzle", "nozzle", "Nozzle", st.nozzle, st.nozzle_target),
            ("bed", "bed", "Bed", st.bed, st.bed_target),
            ("chamber", "chamber", "Chamber", st.chamber, st.chamber_target),
        )
        nf = c.font("body_semibold")
        tf = c.font("title_small")
        pm_f = c.font("title")
        mf = c.font("small")
        for i, (key, icon, name, cur, tgt) in enumerate(rows):
            ry = card_y + i * row_h
            if i:
                c.fill(MAIN_X + 16, ry, MAIN_W - 32, 1, LINE)
            hot = tgt > 0
            draw_icon(c, icon, MAIN_X + 30, ry + row_h / 2, 22, AMBER if hot else INK_3)
            c.text(MAIN_X + 52, _baseline(ry, row_h, nf), name, nf, INK, SURFACE)
            c.text(MAIN_X + 166, _baseline(ry, row_h, tf), f"{round(cur)}°", tf, INK, SURFACE)
            status = "ready" if hot and abs(cur - tgt) <= 2.5 else ("heating" if hot else "off")
            c.text(MAIN_X + 246, _baseline(ry, row_h, mf), status, mf, AMBER if status == "heating" else INK_2, SURFACE)

            ox = MAIN_R - 274
            oy = ry + 18
            obg = SURFACE_2 if hot else BG
            obdr = BLUE_BORDER if hot else LINE
            ofg = BLUE if hot else INK_3
            c.round_rect(ox, oy, 54, 48, 12, obg, obdr)
            c.text(ox + 27 - sf.measure("Off") / 2, _baseline(oy, 48, sf), "Off", sf, ofg, obg)
            self._btn(f"tune_off:{key}", ox - 2, oy - 2, 58, 52)

            by = ry + 16
            mx = MAIN_R - 208
            px = MAIN_R - 68
            for sign, sym, bx in (("-", "–", mx), ("+", "+", px)):
                bid = f"tune:{key}:{sign}"
                p = self.pressed_button == bid
                c.round_rect(bx, by, 52, 52, 13, SURFACE_2, AMBER if p else BUTTON_LINE)
                c.text(bx + 26 - pm_f.measure(sym) / 2, _baseline(by, 52, pm_f), sym, pm_f, INK, SURFACE_2)
                self._btn(bid, bx - 2, by - 2, 56, 56)
            tgt_s = f"{round(tgt)}°" if hot else "Off"
            c.text(mx + 52 + (px - mx - 52 - tf.measure(tgt_s)) / 2, _baseline(ry, row_h, tf),
                   tgt_s, tf, AMBER if hot else INK_3, SURFACE)

        sy = 414
        cx = float(MAIN_X)
        cx += c.text(cx, _baseline(sy, 42, mf), "Temperature step", mf, INK_2, BG) + 12
        for step in (1, 5, 10):
            lbl = f"{step}°"
            on = self.temp_step == step
            cw = 58
            c.round_rect(cx, sy, cw, 40, 20, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(cx + cw / 2 - mf.measure(lbl) / 2, _baseline(sy, 40, mf), lbl, mf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"tstep:{step}", cx, sy, cw, 40)
            cx += cw + 8

    def _draw_control_fans(self, c: Canvas) -> None:
        st = self.state
        row_h = 84
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, row_h * 3, 14, SURFACE, LINE)
        rows = (
            ("part", "Part cooling fan", st.part_fan),
            ("aux", "Auxiliary fan", st.aux_fan),
            ("exhaust", "Exhaust / filter fan", st.exhaust_fan),
        )
        nf = c.font("body_semibold")
        tf = c.font("title_small")
        pm_f = c.font("title")
        for i, (key, name, val) in enumerate(rows):
            ry = BODY_Y + i * row_h
            if i:
                c.fill(MAIN_X + 16, ry, MAIN_W - 32, 1, LINE)
            draw_icon(c, "fan", MAIN_X + 30, ry + row_h / 2, 22, AMBER if val > 0 else INK_3)
            c.text(MAIN_X + 52, _baseline(ry, row_h, nf), name, nf, INK, SURFACE)
            sf = c.font("chip")
            ox = MAIN_R - 274
            oy = ry + 18
            obg = SURFACE_2 if val > 0 else BG
            obdr = BLUE_BORDER if val > 0 else LINE
            ofg = BLUE if val > 0 else INK_3
            c.round_rect(ox, oy, 54, 48, 12, obg, obdr)
            c.text(ox + 27 - sf.measure("Off") / 2, _baseline(oy, 48, sf), "Off", sf, ofg, obg)
            self._btn(f"tune_off:{key}", ox - 2, oy - 2, 58, 52)
            by = ry + 16
            mx = MAIN_R - 208
            px = MAIN_R - 68
            for sign, sym, bx in (("-", "–", mx), ("+", "+", px)):
                bid = f"tune:{key}:{sign}"
                p = self.pressed_button == bid
                c.round_rect(bx, by, 52, 52, 13, SURFACE_2, AMBER if p else BUTTON_LINE)
                c.text(bx + 26 - pm_f.measure(sym) / 2, _baseline(by, 52, pm_f), sym, pm_f, INK, SURFACE_2)
                self._btn(bid, bx - 2, by - 2, 56, 56)
            vs = f"{val}%"
            c.text(mx + 52 + (px - mx - 52 - tf.measure(vs)) / 2, _baseline(ry, row_h, tf),
                   vs, tf, AMBER if val > 0 else INK_3, SURFACE)

        self._draw_button(c, "home:light", MAIN_X, BOTTOM_Y, 220, BOTTOM_H,
                          "Case light: On" if st.light_on else "Case light: Off",
                          icon="light", kind="active" if st.light_on else "default")
        any_fan = (st.part_fan > 0 or st.aux_fan > 0 or st.exhaust_fan > 0)
        self._draw_button(c, "fans:all_off", MAIN_R - 190, BOTTOM_Y, 190, BOTTOM_H,
                          "All fans off", icon="fan",
                          kind="active" if any_fan else "default")

    def _draw_preheat(self, c: Canvas) -> None:
        self._draw_topbar(c, "Preheat presets", back=True, show_temps=True)
        dim_f = c.font("button_note")
        nf = c.font("body_semibold")
        sf = c.font("small")
        ch_name = self._chamber_heater_name()
        presets = self._effective_preheat_presets()
        per_page = 6
        max_p = max(0, (len(presets) - 1) // per_page)
        self.preheat_page = max(0, min(max_p, self.preheat_page))

        if self.temp_presets:
            lbl = f"VALVE OIL UI PRESETS ({len(self.temp_presets)}) · TAP TO PREHEAT"
        else:
            lbl = "STARTER PRESETS · TAP TO PREHEAT OR EDIT TO SAVE"
        c.text(MAIN_X, _baseline(BODY_Y, 22, dim_f), lbl, dim_f, INK_3, BG, clip=MAIN_R - 210)

        rx = MAIN_R
        self._draw_button(c, "preheat:sync", rx - 76, BODY_Y - 2, 76, 26, "Sync", font_name="button_note")
        rx -= 84
        if max_p > 0:
            if self.preheat_page < max_p:
                self._draw_button(c, "preheat:page:1", rx - 62, BODY_Y - 2, 62, 26, "Next", font_name="button_note")
            rx -= 68
            if self.preheat_page > 0:
                self._draw_button(c, "preheat:page:-1", rx - 62, BODY_Y - 2, 62, 26, "Prev", font_name="button_note")

        cols = 2
        card_w = (MAIN_W - 12) / 2.0
        card_h = 70
        start_idx = self.preheat_page * per_page
        for slot_i, preset in enumerate(presets[start_idx:start_idx + per_page]):
            idx = start_idx + slot_i
            row, col = divmod(slot_i, cols)
            cw = round(card_w)
            px = round(MAIN_X + col * (card_w + 12))
            py = BODY_Y + 26 + row * (card_h + 8)
            edit_w = 54
            c.round_rect(px, py, cw, card_h, 13, SURFACE, LINE)
            c.text(px + 14, _baseline(py + 6, 28, nf), str(preset.get("name") or "Preset"), nf, INK, SURFACE, clip=px + cw - edit_w - 18)

            temp_parts = []
            vals = preset.get("values") or {}
            nz = self._preset_value_lookup(vals, "extruder")
            bd = self._preset_value_lookup(vals, "heater_bed")
            ch = self._preset_value_lookup(vals, ch_name, "chamber", f"heater_generic {ch_name}", "heater_generic chamber")
            if nz and nz.get("active"):
                temp_parts.append(f"Noz {round(float(nz.get('value') or 0))}°")
            if bd and bd.get("active"):
                temp_parts.append(f"Bed {round(float(bd.get('value') or 0))}°")
            if ch and ch.get("active"):
                temp_parts.append(f"Ch {round(float(ch.get('value') or 0))}°")
            aux_p = self._preset_aux_pct(preset)
            temp_str = " · ".join(temp_parts)
            aux_str = f"Aux {aux_p}%" if aux_p > 0 else ""
            full_str = (f"{temp_str} · {aux_str}" if (temp_str and aux_str) else (temp_str or aux_str or "Custom G-code"))
            mf = sf if sf.measure(full_str) <= (cw - 26) else dim_f
            my = _baseline(py + 39, 24, mf)
            mx = float(px + 14)
            if temp_str:
                mx += c.text(mx, my, temp_str, mf, AMBER, SURFACE, clip=px + cw - 12)
                if aux_str:
                    mx += c.text(mx, my, " · ", mf, INK_3, SURFACE, clip=px + cw - 12)
            if aux_str:
                c.text(mx, my, aux_str, mf, BLUE, SURFACE, clip=px + cw - 12)
            elif not temp_str:
                c.text(mx, my, "Custom G-code", mf, AMBER, SURFACE, clip=px + cw - 12)

            # Top-right is Edit; remaining card area runs the preset
            self._btn(f"preheat_run:{idx}", px, py, cw - edit_w - 14, 38)
            self._btn(f"preheat_run:{idx}", px, py + 38, cw, card_h - 38)
            self._draw_button(c, f"preheat_edit:{idx}", px + cw - edit_w - 8, py + 6, edit_w, 28, "Edit", font_name="button_note")

        # Heat-soak fan override strip
        fy = 326
        c.text(MAIN_X, _baseline(fy, 18, dim_f), "HEAT-SOAK FANS (WHEN PRESET DOESN'T SET AUX)", dim_f, INK_3, BG)
        cf = c.font("chip")
        ax = float(MAIN_X)
        ax += c.text(ax, _baseline(fy + 24, 38, sf), "Aux", sf, INK_2, BG) + 8
        for pct in (0, 50, 75, 100):
            on = self.preheat_aux_fan == pct
            t = "Off" if pct == 0 else f"{pct}%"
            w = 56
            c.round_rect(round(ax), fy + 24, w, 38, 19, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(ax + w / 2 - cf.measure(t) / 2, _baseline(fy + 24, 38, cf), t, cf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"preheat_aux:{pct}", ax, fy + 24, w, 38)
            ax += w + 6

        ex = float(MAIN_X + MAIN_W / 2 + 12)
        ex += c.text(ex, _baseline(fy + 24, 38, sf), "Exhaust", sf, INK_2, BG) + 8
        for pct in (0, 25, 50, 100):
            on = self.preheat_exhaust_fan == pct
            t = "Off" if pct == 0 else f"{pct}%"
            w = 54
            c.round_rect(round(ex), fy + 24, w, 38, 19, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(ex + w / 2 - cf.measure(t) / 2, _baseline(fy + 24, 38, cf), t, cf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"preheat_exh:{pct}", ex, fy + 24, w, 38)
            ex += w + 6

        self._draw_button(c, "back", MAIN_X, BOTTOM_Y, 170, BOTTOM_H, "Back")
        self._draw_button(c, "preheat:new", MAIN_R - 230, BOTTOM_Y, 230, BOTTOM_H,
                          "+ New preset", kind="primary")

    def _draw_settings(self, c: Canvas) -> None:
        self._draw_topbar(c, "Settings")
        st = self.state
        mesh_sub = (
            f"Default: {st.start_bed_mesh_profile}" if st.start_bed_mesh_profile
            else f"Adaptive · {len(st.bed_meshes)} saved"
        )
        sweep_on = self._vo_var_bool("vo_resonance_sweep", True)
        cam_sub = (
            f"Timelapse {'on' if st.timelapse_enabled else 'off'} · QIDI AI off"
            if st.has_timelapse else "QIDI AI detection off"
        )
        wifi_sub = (
            f"{self.wifi_ssid} · {st.ip_address}" if (self.wifi_ssid and st.ip_address)
            else (st.ip_address or ("Connected" if st.connected else "Disconnected"))
        )
        tiles = (
            ("wifi", "wifi", "Wi-Fi", wifi_sub),
            ("valve_oil", "drop", "Valve Oil", self._vo_tile_subtitle()),
            ("screen", "sun", "Screen & Clock",
             f"Brightness {self.screen_brightness_pct}% · " + (f"sleeps after {self.sleep_timeout_min} min" if self.sleep_timeout_min else "sleep off")),
            ("bed_mesh", "mesh", "Bed mesh", mesh_sub),
            ("input_shaper", "tune", "Input shaper", f"Sweeping test {'on' if sweep_on else 'off'}"),
            ("load_cell", "move", "Nozzle load cell", f"Z {st.z_offset:+.3f} mm · Probe & screws"),
            ("camera", "cam", "Camera and AI", cam_sub),
            ("about", "warn", "About & stats", f"{self.last_compose_ms:.0f} ms · {_process_rss_mb():.1f} MiB RSS"),
        )
        tw = (MAIN_W - 12) / 2.0
        th = 86
        tf = c.font("body_semibold")
        sf = c.font("small")
        for idx, (tid, icon, title, sub) in enumerate(tiles):
            row, col = divmod(idx, 2)
            tx = MAIN_X + col * (tw + 12)
            ty = BODY_Y + row * (th + 10)
            bid = f"settings:{tid}"
            c.round_rect(tx, ty, tw, th, 14, SURFACE, AMBER if self.pressed_button == bid else LINE)
            c.round_rect(tx + 12, ty + 23, 40, 40, 11, SURFACE_2)
            draw_icon(c, icon, tx + 32, ty + 43, 20, AMBER)
            c.text(tx + 64, _baseline(ty + 18, 24, tf), title, tf, INK, SURFACE, clip=tx + tw - 28)
            c.text(tx + 64, _baseline(ty + 46, 22, sf), sub, sf, INK_2, SURFACE, clip=tx + tw - 28)
            c.text(tx + tw - 20, _baseline(ty, th, tf), "›", tf, INK_3, SURFACE)
            self._btn(bid, tx, ty, tw, th)

    def _draw_sleep(self, c: Canvas) -> None:
        st = self.state
        custom = _render_svg_icon_rgb(self.identity_icon_svg, 112, 112, BG) if self.identity_icon_svg else None
        if custom is not None:
            lw, lh, lrgb = custom
            c.blit(round(self.sleep_x), round(self.sleep_y), lw, lh, lrgb)
        else:
            lw, lh, lrgb = _sleep_logo_rgb(self.sleep_color_idx)
            c.blit(round(self.sleep_x), round(self.sleep_y), lw, lh, lrgb)
        if self.printer_name:
            nf = c.font("body_semibold")
            nw = nf.measure(self.printer_name)
            c.text((WIDTH - nw) / 2.0, _baseline(HEIGHT - 134, 24, nf), self.printer_name, nf, mix(AMBER, BG, 0.72), BG)

        clock_str = time.strftime("%H:%M")
        clock_col = mix(INK, BG, 0.78)
        if getattr(self, "_sleep_clock_key", None) != (clock_str, clock_col):
            scratch = Canvas(260, 60, BG, self.assets)
            cw, _ = draw_scaled_text(scratch, 0, 0, clock_str, "title", 44.0, clock_col, BG)
            self._sleep_clock_key = (clock_str, clock_col)
            self._sleep_clock_w = cw
        draw_scaled_text(c, round((WIDTH - self._sleep_clock_w) / 2.0), HEIGHT - 98, clock_str, "title", 44.0, clock_col, BG)

        slot_idx = st.loaded_slot
        if slot_idx == EXTERNAL_SLOT and st.box_count > 0 and st.enable_box:
            tmap = self._last_printing_tool_map or st.tool_map
            fallback = (
                self._last_printing_slot
                if (self._last_printing_slot is not None and self._last_printing_slot != EXTERNAL_SLOT)
                else tmap.get(st.current_tool if st.current_tool is not None else 0)
            )
            if fallback is not None:
                slot_idx = fallback
        active = next((s for s in st.slots if s.index == slot_idx), None)
        if active is not None:
            mat = active.material or "Filament"
            cname = self._color_name(active.color_hex) if active.color_hex else ""
            fil_s = f"{mat} {cname}".strip()
        elif st.toolhead_filament:
            fil_s = "External spool"
        else:
            fil_s = ""

        if st.print_state in ("printing", "paused"):
            pct = max(0, min(100, round(st.progress * 100)))
            fil_part = f" · {fil_s}" if fil_s else ""
            if st.print_state == "paused":
                line = f"Paused {pct}%{fil_part} · Bed {round(st.bed)} °C"
            else:
                if st.estimated_time > st.print_duration:
                    rem = st.estimated_time - st.print_duration
                elif st.progress > 0.01 and st.print_duration > 0:
                    rem = st.print_duration * (1.0 - st.progress) / st.progress
                else:
                    rem = 0.0
                tail = f"{_fmt_duration(rem)} left" if rem > 0 else f"Elapsed {_fmt_duration(st.print_duration)}"
                line = f"Printing {pct}% · {tail}{fil_part} · Bed {round(st.bed)} °C"
        else:
            loaded_s = f"{fil_s} loaded" if fil_s else "Ready"
            line = f"Bed {round(st.bed)} °C · {loaded_s}"

        sf = c.font("body")
        sw = sf.measure(line)
        c.text(max(20.0, (WIDTH - sw) / 2.0), _baseline(HEIGHT - 44, 24, sf), line, sf, mix(INK_2, BG, 0.78), BG)

    def _draw_settings_screen(self, c: Canvas) -> None:
        self._draw_topbar(c, "Screen & Clock", back=True)
        bf = c.font("body_semibold")
        sf = c.font("small")
        dim_f = c.font("button_note")
        cf = c.font("chip")

        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 56, 14, SURFACE, LINE)
        ntp_txt = self.sys_ntp_server or ("NTP synced" if self.sys_ntp_synced else "NTP not synced")
        c.text(MAIN_X + 16, _baseline(BODY_Y + 6, 22, bf),
               f"{time.strftime('%Y-%m-%d  %H:%M')}  ·  {self.sys_timezone}", bf, INK, SURFACE, clip=MAIN_R - 294)
        c.text(MAIN_X + 16, _baseline(BODY_Y + 30, 20, sf), ntp_txt, sf, INK_2, SURFACE, clip=MAIN_R - 294)
        self._draw_button(
            c, "screen:toggle_sleep_light", MAIN_R - 284, BODY_Y + 9, 146, 38,
            "Light off" if self.sleep_light_off else "Keep light",
            icon="check" if self.sleep_light_off else None,
            kind="primary" if self.sleep_light_off else "default", font_name="chip",
        )
        self._draw_button(c, "screen:sleep_now", MAIN_R - 130, BODY_Y + 9, 118, 38, "Sleep now", font_name="chip")

        by = BODY_Y + 68
        c.text(MAIN_X, _baseline(by, 18, dim_f), "BRIGHTNESS", dim_f, INK_3, BG)
        b_opts = (30, 50, 70, 100)
        bw4 = (MAIN_W - 30) / 4.0
        for i, pct in enumerate(b_opts):
            bx = MAIN_X + i * (bw4 + 10)
            on = abs(self.screen_brightness_pct - pct) <= 10
            c.round_rect(bx, by + 22, bw4, 38, 11, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            lbl = f"{pct}%"
            c.text(bx + (bw4 - cf.measure(lbl)) / 2.0, _baseline(by + 22, 38, cf), lbl, cf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"set_bright:{pct}", bx, by + 22, bw4, 38)

        sy = by + 72
        c.text(MAIN_X, _baseline(sy, 18, dim_f), "SLEEP AFTER", dim_f, INK_3, BG)
        s_opts = ((2, "2 min"), (5, "5 min"), (10, "10 min"), (30, "30 min"), (0, "Never"))
        bw5 = (MAIN_W - 40) / 5.0
        for i, (mins, lbl) in enumerate(s_opts):
            bx = MAIN_X + i * (bw5 + 10)
            on = self.sleep_timeout_min == mins
            c.round_rect(bx, sy + 22, bw5, 38, 11, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(bx + (bw5 - cf.measure(lbl)) / 2.0, _baseline(sy + 22, 38, cf), lbl, cf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"set_sleep:{mins}", bx, sy + 22, bw5, 38)

        ty = sy + 72
        c.text(MAIN_X, _baseline(ty, 18, dim_f), "TIMEZONE", dim_f, INK_3, BG)
        zones = (
            ("America/Toronto", "Eastern (Toronto)"),
            ("America/New_York", "Eastern (NY)"),
            ("America/Chicago", "Central"),
            ("America/Denver", "Mountain"),
            ("America/Los_Angeles", "Pacific"),
            ("Europe/London", "London"),
            ("UTC", "UTC"),
        )
        cols = 2
        bw2 = (MAIN_W - 12) / 2.0
        for i, (tz, lbl) in enumerate(zones):
            r, col = divmod(i, cols)
            bx = MAIN_X + col * (bw2 + 12)
            zy = ty + 22 + r * 43
            on = self.sys_timezone == tz
            c.round_rect(bx, zy, bw2, 36, 10, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(bx + 14, _baseline(zy, 36, cf), lbl, cf, AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"set_tz:{tz}", bx, zy, bw2, 36)

    def _is_print_busy(self) -> bool:
        return self.state.print_state in ("printing", "paused")

    def _vo_var_bool(self, name: str, default: bool = False) -> bool:
        svv = self.raw_status.get("save_variables", {}).get("variables", {})
        if not isinstance(svv, dict) or name not in svv:
            return default
        val = svv[name]
        if isinstance(val, bool):
            return val
        try:
            return int(val) != 0
        except (TypeError, ValueError):
            return str(val).strip().lower() in ("1", "true", "yes", "on")

    def _refresh_wifi_info(self, *, scan: bool = False) -> None:
        def _run() -> None:
            ssid = ""
            sig = ""
            iface = ""
            nets: list[tuple[str, str, bool]] = []
            note = ""
            try:
                cmd = ["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,DEVICE", "dev", "wifi"]
                if scan:
                    cmd.extend(["--rescan", "yes"])
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=6, check=False)
                if res.returncode == 0 and res.stdout.strip():
                    seen: set[str] = set()
                    for raw in res.stdout.splitlines():
                        parts = raw.split(":")
                        if len(parts) < 4:
                            continue
                        active = parts[0].strip().lower() == "yes"
                        s_name = parts[1].strip() or "(Hidden network)"
                        s_sig = parts[2].strip()
                        s_dev = parts[3].strip()
                        if active:
                            ssid, sig, iface = s_name, s_sig, s_dev
                        if s_name not in seen:
                            seen.add(s_name)
                            nets.append((s_name, s_sig, active))
                    nets.sort(key=lambda r: (0 if r[2] else 1, -int(r[1] or 0) if r[1].isdigit() else 0))
                else:
                    note = "No active Wi-Fi adapter reported by nmcli on this host."
            except FileNotFoundError:
                note = "NetworkManager (nmcli) not installed on this host."
            except Exception as exc:
                note = f"Wi-Fi check error: {type(exc).__name__}"
            with self.lock:
                self.wifi_ssid = ssid
                self.wifi_signal = sig
                self.wifi_iface = iface
                self.wifi_networks = nets[:8]
                self.wifi_note = note
                self.dirty = True
        threading.Thread(target=_run, name="wifi-info", daemon=True).start()

    def _refresh_webcams_async(self) -> None:
        base = self.moonraker_url.rstrip("/")
        def _run() -> None:
            cams: list[dict] = []
            try:
                with urllib.request.urlopen(f"{base}/server/webcams/list", timeout=4) as resp:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                raw = payload.get("result", {}).get("webcams", [])
                if isinstance(raw, list):
                    cams = [w for w in raw if isinstance(w, dict)]
            except Exception:
                cams = []
            with self.lock:
                self.webcams = cams
                self.webcams_loaded = True
                self.dirty = True
        threading.Thread(target=_run, name="webcam-info", daemon=True).start()

    def _draw_toggle_pill(self, c: Canvas, x: float, y: float, w: float, h: float, on: bool) -> None:
        bg = AMBER_TINT if on else SURFACE_2
        bdr = AMBER if on else BUTTON_LINE
        ix, iy, iw, ih = round(x), round(y), round(w), round(h)
        c.round_rect(ix, iy, iw, ih, ih // 2, bg, bdr)
        lbl = "On" if on else "Off"
        cf = c.font("chip")
        c.text(x + (w - cf.measure(lbl)) / 2.0, _baseline(y, h, cf), lbl, cf, AMBER if on else INK_3, bg)

    def _draw_settings_wifi(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Wi-Fi & Network", back=True)
        bf = c.font("body")
        sf = c.font("small")
        dim_f = c.font("button_note")

        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 122, 14, SURFACE, LINE)
        conn_val = (
            f"{self.wifi_ssid} ({self.wifi_signal}%)" if self.wifi_ssid
            else ("Host network (Ethernet / local)" if st.ip_address else "Not connected")
        )
        mr_val = f"{self.moonraker_url} · {'Connected' if st.connected else 'Offline'}"
        rows = (
            ("Network", conn_val, INK),
            ("IP address", f"{st.ip_address or 'Unknown'}" + (f"  ({self.wifi_iface})" if self.wifi_iface else ""), INK),
            ("Moonraker", mr_val, GREEN if st.connected else CRIMSON),
        )
        for idx, (k, v, col) in enumerate(rows):
            ry = BODY_Y + 8 + idx * 36
            if idx:
                c.fill(MAIN_X + 16, ry - 3, MAIN_W - 32, 1, LINE)
            c.text(MAIN_X + 16, _baseline(ry, 30, bf), k, bf, INK_2, SURFACE)
            c.text(MAIN_X + 150, _baseline(ry, 30, bf), v, bf, col, SURFACE, clip=MAIN_R - 16)

        ny = BODY_Y + 136
        c.text(MAIN_X, _baseline(ny, 18, dim_f), "NEARBY WI-FI NETWORKS", dim_f, INK_3, BG)
        if self.wifi_networks:
            for i, (ssid, sig, active) in enumerate(self.wifi_networks[:4]):
                ry = ny + 24 + i * 48
                c.round_rect(MAIN_X, ry, MAIN_W, 42, 11, SURFACE, AMBER if active else LINE)
                draw_icon(c, "wifi", MAIN_X + 24, ry + 21, 18, GREEN if active else INK_2)
                c.text(MAIN_X + 46, _baseline(ry, 42, bf), ssid, bf, INK, SURFACE, clip=MAIN_R - 130)
                badge = "Connected" if active else (f"{sig}%" if sig else "")
                bw = sf.measure(badge)
                c.text(MAIN_R - 16 - bw, _baseline(ry, 42, sf), badge, sf, GREEN if active else INK_2, SURFACE)
        else:
            c.round_rect(MAIN_X, ny + 24, MAIN_W, 74, 12, SURFACE, LINE)
            msg = self.wifi_note or "Tap Scan networks to check nearby Wi-Fi on the printer."
            c.text(MAIN_X + 16, _baseline(ny + 24, 74, sf), msg, sf, INK_2, SURFACE, clip=MAIN_R - 16)

        self._draw_button(c, "wifi:refresh", MAIN_R - 210, BOTTOM_Y, 210, BOTTOM_H, "Scan networks", icon="refresh")

    def _vo_tile_subtitle(self) -> str:
        rel = (self.vo_status or {}).get("release") or {}
        ver = str(rel.get("installed") or self.vo_touchscreen_version or "").strip()
        pending = (self.vo_status or {}).get("pending") or []
        if ver and pending:
            return f"v{ver} · Update available"
        if ver:
            return f"v{ver} · Guards, Updates & Rollback"
        return f"Guards, Updates & Rollback · {self.state.box_count} Box(es)"

    def _draw_settings_valve_oil(self, c: Canvas) -> None:
        segs = [
            ("vo_tab:guards", "Guards", self.vo_settings_tab == "guards"),
            ("vo_tab:updates", "Updates", self.vo_settings_tab == "updates"),
            ("vo_tab:rollback", "Rollback", self.vo_settings_tab == "rollback"),
        ]
        self._draw_topbar(c, "Valve Oil", back=True, segs=segs)
        if self.vo_settings_tab == "updates":
            self._draw_settings_vo_updates(c)
            return
        if self.vo_settings_tab == "rollback":
            self._draw_settings_vo_rollback(c)
            return

        items = (
            ("vo_keep_loaded_between_prints", True, "Keep filament loaded", "Leave Box filament loaded in the toolhead between prints"),
            ("vo_staggered_start_heating", False, "Staggered start heating", "Warm the bed first before heating the nozzle"),
            ("vo_homing_guard", True, "XY homing guard", "Protect closed-loop XY homing against frame grinding"),
            ("vo_step_loss_monitor", True, "XY step-loss monitor", "Watch closed-loop motors for mid-print step slips"),
            ("vo_step_loss_recovery", False, "Step-loss auto recovery", "Re-home X and Y before resuming after a detected slip"),
            ("vo_box_spool_roll", False, "Roll spools while heating", "Slowly turn QIDI Box spools during Box heating"),
            ("vo_box_humidity_warning", True, "Box humidity warning", "Warn when QIDI Box humidity stays above threshold"),
            ("vo_resonance_sweep", True, "Sweeping resonance test", "Use upstream Klipper sweeping test for Input Shaper"),
        )
        page = max(0, min(1, self.vo_settings_page))
        tf = c.font("body_semibold")
        sf = c.font("small")

        subset = items[page * 4:(page + 1) * 4]
        for idx, (var, default, title, desc) in enumerate(subset):
            ry = BODY_Y + idx * 82
            on = self._vo_var_bool(var, default)
            bid = f"vo_set:toggle:{var}"
            bg = SURFACE_2 if self.pressed_button == bid else SURFACE
            c.round_rect(MAIN_X, ry, MAIN_W, 74, 13, bg, AMBER if self.pressed_button == bid else LINE)
            c.text(MAIN_X + 16, _baseline(ry + 10, 24, tf), title, tf, INK, bg, clip=MAIN_R - 104)
            c.text(MAIN_X + 16, _baseline(ry + 38, 22, sf), desc, sf, INK_2, bg, clip=MAIN_R - 104)
            self._draw_toggle_pill(c, MAIN_R - 84, ry + 19, 68, 36, on)
            self._btn(bid, MAIN_X, ry, MAIN_W, 74)

        self._draw_button(c, "vo_set:page:-1", MAIN_X, BOTTOM_Y, 150, BOTTOM_H, "Previous", icon="left",
                          kind="default" if page > 0 else "muted")
        self._draw_button(c, "vo_set:page:1", MAIN_X + 162, BOTTOM_Y, 150, BOTTOM_H, "Next", icon="right",
                          kind="default" if page < 1 else "muted")
        plbl = f"Page {page + 1} of 2 · variables.cfg"
        c.text(MAIN_R - sf.measure(plbl), _baseline(BOTTOM_Y, BOTTOM_H, sf), plbl, sf, INK_3, BG)

    def _draw_settings_vo_updates(self, c: Canvas) -> None:
        tf = c.font("body_semibold")
        sf = c.font("small")
        dim_f = c.font("button_note")

        st_data = self.vo_status if isinstance(self.vo_status, dict) else {}
        rel = st_data.get("release") or {}
        au = st_data.get("auto_update") or {}
        pending = st_data.get("pending") or []
        job = st_data.get("job") or {}
        upd_now = st_data.get("update_now") or {}
        chk = st_data.get("check") or {}

        vo_ver = str(rel.get("installed") or self.vo_touchscreen_version or "Unknown")
        vo_chan = str(rel.get("channel") or "")
        ui_ver = _short_version(self.vo_ui_version) or vo_ver
        ts_ver = _short_version(self.vo_touchscreen_version or vo_ver)

        # Top Version & Update Status card
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 128, 14, SURFACE, AMBER_BORDER if pending else LINE)
        ver_head = f"Valve Oil {vo_ver}" + (f" ({vo_chan})" if vo_chan else "")
        c.text(MAIN_X + 16, _baseline(BODY_Y + 12, 26, tf), ver_head, tf, INK, SURFACE, clip=MAIN_R - 16)
        paired = f"Touchscreen {ts_ver}  ·  Valve Oil UI {ui_ver}"
        c.text(MAIN_X + 16, _baseline(BODY_Y + 42, 22, sf), paired, sf, INK_2, SURFACE, clip=MAIN_R - 16)

        c.fill(MAIN_X + 16, BODY_Y + 74, MAIN_W - 32, 1, LINE)
        if self.vo_action_busy:
            status_line, status_col = self.vo_action_busy, AMBER
        elif job.get("kind") == "update_now" and job.get("state") == "running":
            logs = job.get("log") or []
            tail = str(logs[-1]) if logs else "Installing update — do not power off…"
            status_line, status_col = f"Updating: {tail}", AMBER
        elif pending:
            first = pending[0]
            pv = first.get("version") or "new version"
            kind_s = str(first.get("kind") or "release")
            status_line = f"Update ready ({kind_s}): {pv}"
            status_col = AMBER
        elif self.vo_status_error:
            status_line, status_col = f"Status service: {self.vo_status_error}", PINK
        elif chk.get("result") == "ok":
            status_line, status_col = "Valve Oil is up to date", GREEN
        else:
            status_line, status_col = "Tap Check for updates to query Valve Oil status", INK_2
        c.text(MAIN_X + 16, _baseline(BODY_Y + 86, 26, sf), status_line, sf, status_col, SURFACE, clip=MAIN_R - 16)

        # Toggle 1: Automatic updates
        r1_y = BODY_Y + 142
        auto_on = bool(au.get("enabled"))
        c.round_rect(MAIN_X, r1_y, MAIN_W, 76, 13, SURFACE, LINE)
        c.text(MAIN_X + 16, _baseline(r1_y + 11, 24, tf), "Automatic updates", tf, INK, SURFACE, clip=MAIN_R - 104)
        c.text(MAIN_X + 16, _baseline(r1_y + 40, 22, sf),
               "Automatically check and install Valve Oil updates when idle", sf, INK_2, SURFACE, clip=MAIN_R - 104)
        self._draw_toggle_pill(c, MAIN_R - 84, r1_y + 20, 68, 36, auto_on)
        self._btn("vo_upd:auto", MAIN_X, r1_y, MAIN_W, 76)

        # Toggle 2: Dev / Experimental channel
        r2_y = BODY_Y + 230
        dev_on = bool(au.get("experimental"))
        c.round_rect(MAIN_X, r2_y, MAIN_W, 76, 13, SURFACE, AMBER_BORDER if dev_on else LINE)
        c.text(MAIN_X + 16, _baseline(r2_y + 11, 24, tf), "Dev channel (experimental)", tf, INK, SURFACE, clip=MAIN_R - 104)
        c.text(MAIN_X + 16, _baseline(r2_y + 40, 22, sf),
               "Follow pre-release development builds instead of stable releases", sf, INK_2, SURFACE, clip=MAIN_R - 104)
        self._draw_toggle_pill(c, MAIN_R - 84, r2_y + 20, 68, 36, dev_on)
        self._btn("vo_upd:dev", MAIN_X, r2_y, MAIN_W, 76)

        # Bottom buttons: Check for updates + Update now
        bw = (MAIN_W - 12) / 2.0
        self._draw_button(c, "vo_upd:check", MAIN_X, BOTTOM_Y, bw, BOTTOM_H,
                          "Checking…" if self.vo_action_busy else "Check for updates", icon="refresh")
        can_update = bool(upd_now.get("allowed", False)) and (bool(pending) or au.get("source_checked") is False)
        upd_lbl = "Update now" if can_update else ("Update blocked" if pending else "Up to date")
        self._draw_button(c, "vo_upd:run", MAIN_X + bw + 12, BOTTOM_Y, bw, BOTTOM_H,
                          upd_lbl, icon="check" if not pending else "refresh",
                          kind="primary" if can_update else "default")

    def _draw_settings_vo_rollback(self, c: Canvas) -> None:
        tf = c.font("body_semibold")
        sf = c.font("small")
        dim_f = c.font("button_note")

        st_data = self.vo_status if isinstance(self.vo_status, dict) else {}
        un = st_data.get("uninstall") or {}
        job = st_data.get("job") or {}

        print_busy = self._is_print_busy()

        # Card 1: Touchscreen-only rollback (keeps Valve Oil installed)
        c1_y = BODY_Y
        c.round_rect(MAIN_X, c1_y, MAIN_W, 148, 14, SURFACE, LINE)
        c.text(MAIN_X + 16, _baseline(c1_y + 12, 22, dim_f), "TOUCHSCREEN ONLY · KEEPS VALVE OIL", dim_f, AMBER, SURFACE)
        c.text(MAIN_X + 16, _baseline(c1_y + 34, 26, tf), "Restore stock QIDI screen", tf, INK, SURFACE)
        c1_desc = (
            "Blocked: a print is running or paused"
            if print_busy
            else "Switches display back to qidi-client while keeping Valve Oil UI & macros."
        )
        c.text(MAIN_X + 16, _baseline(c1_y + 64, 22, sf), c1_desc, sf, AMBER if print_busy else INK_2, SURFACE, clip=MAIN_R - 16)
        self._draw_button(c, "vo_rb:screen", MAIN_X + 16, c1_y + 92, 260, 44,
                          "Blocked while printing" if print_busy else "Restore QIDI screen",
                          icon="refresh", kind="muted" if print_busy else "default", font_name="chip")

        # Card 2: Full Valve Oil uninstall (restores stock QIDI firmware/UI/config)
        c2_y = BODY_Y + 162
        un_allowed = bool(un.get("allowed", False)) and not print_busy
        c.round_rect(MAIN_X, c2_y, MAIN_W, 174, 14, SURFACE, CRIMSON if un_allowed else LINE)
        c.text(MAIN_X + 16, _baseline(c2_y + 12, 22, dim_f), "FULL UNINSTALL · RESTORES STOCK QIDI", dim_f, PINK, SURFACE)
        c.text(MAIN_X + 16, _baseline(c2_y + 34, 26, tf), "Uninstall Valve Oil completely", tf, INK, SURFACE)
        if job.get("kind") == "uninstall" and job.get("state") == "running":
            desc = "Uninstall running — do not power off printer…"
        elif un and not un.get("allowed", False):
            blocked = un.get("blocked_by") or []
            reason = "; ".join(str(b.get("message") or "") for b in blocked if b.get("message")) or "Blocked"
            desc = f"Blocked: {reason}"
        elif print_busy:
            desc = "Blocked: a print is running or paused"
        else:
            desc = "Removes Valve Oil macros, Web UI, touchscreen, and restores stock QIDI."
        c.text(MAIN_X + 16, _baseline(c2_y + 64, 22, sf), desc, sf, AMBER if not un_allowed else INK_2, SURFACE, clip=MAIN_R - 16)

        # Undo OS optimizations toggle row inside Uninstall card
        opt_y = c2_y + 96
        c.text(MAIN_X + 16, _baseline(opt_y, 34, sf), "Undo OS optimizations (reboots host)", sf, INK, SURFACE)
        self._draw_toggle_pill(c, MAIN_X + 318, opt_y, 64, 34, self.vo_undo_opt)
        self._btn("vo_rb:undo_opt", MAIN_X + 12, opt_y - 4, 380, 42)

        self._draw_button(c, "vo_rb:uninstall", MAIN_R - 236, c2_y + 118, 220, 44,
                          "Uninstall blocked" if not un_allowed else "Uninstall Valve Oil",
                          icon="warn", kind="danger" if un_allowed else "muted", font_name="chip")

        self._draw_button(c, "back", MAIN_X, BOTTOM_Y, 150, BOTTOM_H, "Back")

    def _draw_vo_action_modal(self, c: Canvas) -> None:
        m = self.vo_action_modal
        if not m:
            return
        self.buttons.clear()
        kind = m.get("kind")

        mx, my, mw, mh = 104, 78, 592, 324
        is_danger = (kind == "uninstall_vo")
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, CRIMSON if is_danger else AMBER)

        bf = c.font("body_semibold")
        sf = c.font("body")
        sm = c.font("small")

        if kind == "update_now":
            title = "Install Valve Oil update now?"
            lines = (
                "Valve Oil will download and install the pending update.",
                "Klipper, Moonraker, and the screen will briefly restart.",
                "Do not turn off the printer until the update finishes.",
            )
            confirm_lbl = "Update now"
            confirm_kind = "primary"
        elif kind == "rollback_screen":
            title = "Restore stock QIDI touchscreen?"
            lines = (
                "Stops Valve Oil touchscreen and starts QIDI's stock screen.",
                "Valve Oil macros, Box firmware, and Web UI stay installed.",
                "You can re-enable Valve Oil touchscreen later via installer/SSH.",
            )
            confirm_lbl = "Restore QIDI screen"
            confirm_kind = "primary"
        else:
            title = "Uninstall Valve Oil completely?"
            opt_txt = (
                "OS optimizations WILL be undone and the printer will reboot."
                if self.vo_undo_opt
                else "OS optimizations will be kept; services will restart."
            )
            lines = (
                "Removes Valve Oil, restores QIDI stock config, Fluidd, and screen.",
                opt_txt,
                "Do not turn off the printer while uninstall is running.",
            )
            confirm_lbl = "Uninstall Valve Oil"
            confirm_kind = "danger"

        c.text(mx + 22, _baseline(my + 16, 28, bf), title, bf, PINK if is_danger else INK, SURFACE)
        c.fill(mx + 20, my + 52, mw - 40, 1, LINE)
        c.round_rect(mx + 22, my + 68, mw - 44, 168, 12, BG, LINE)
        for i, line in enumerate(lines):
            c.text(mx + 36, _baseline(my + 86 + i * 44, 28, sf if i == 0 else sm),
                   line, sf if i == 0 else sm, INK if i == 0 else INK_2, BG, clip=mx + mw - 56)

        self._draw_button(c, "vo_modal:cancel", mx + 22, my + mh - 64, 160, 48, "Cancel")
        self._draw_button(c, "vo_modal:confirm", mx + mw - 248, my + mh - 64, 226, 48,
                          confirm_lbl, kind=confirm_kind)

    def _draw_settings_bed_mesh(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Bed mesh", back=True)
        bf = c.font("body_semibold")
        sf = c.font("small")
        dim_f = c.font("button_note")

        # Top summary card + Adaptive (KAMP) default button
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 72, 14, SURFACE, LINE)
        active_txt = st.active_bed_mesh or "None loaded"
        def_txt = st.start_bed_mesh_profile or "Adaptive / KAMP (probes print area)"
        c.text(MAIN_X + 16, _baseline(BODY_Y + 8, 24, bf), f"Active mesh: {active_txt}", bf,
               GREEN if st.active_bed_mesh else INK, SURFACE, clip=MAIN_R - 178)
        c.text(MAIN_X + 16, _baseline(BODY_Y + 38, 22, sf), f"Print-start default: {def_txt}", sf, INK_2, SURFACE, clip=MAIN_R - 178)
        adapt_on = not st.start_bed_mesh_profile
        self._draw_button(c, "smesh:default:", MAIN_R - 162, BODY_Y + 15, 148, 42,
                          "Adaptive" if adapt_on else "Use Adaptive",
                          icon="check" if adapt_on else None,
                          kind="primary" if adapt_on else "default", font_name="chip")

        ly = BODY_Y + 84
        names = sorted(st.bed_meshes.keys())
        per_page = 3
        max_p = max(0, (len(names) - 1) // per_page)
        self.bed_mesh_page = max(0, min(max_p, self.bed_mesh_page))
        c.text(MAIN_X, _baseline(ly, 20, dim_f), f"SAVED MESHES ({len(names)})", dim_f, INK_3, BG)
        if max_p > 0:
            if self.bed_mesh_page > 0:
                self._draw_button(c, "smesh:page:-1", MAIN_R - 140, ly - 4, 64, 26, "Prev", font_name="button_note")
            if self.bed_mesh_page < max_p:
                self._draw_button(c, "smesh:page:1", MAIN_R - 68, ly - 4, 68, 26, "Next", font_name="button_note")

        if names:
            subset = names[self.bed_mesh_page * per_page:(self.bed_mesh_page + 1) * per_page]
            for i, mname in enumerate(subset):
                ry = ly + 24 + i * 58
                z_rng, cols, rows = st.bed_meshes[mname]
                is_act = (st.active_bed_mesh == mname)
                is_def = (st.start_bed_mesh_profile == mname)
                c.round_rect(MAIN_X, ry, MAIN_W, 52, 12, SURFACE, AMBER if (is_act or is_def) else LINE)
                c.text(MAIN_X + 14, _baseline(ry + 5, 22, bf), mname, bf, AMBER if is_act else INK, SURFACE, clip=MAIN_R - 238)
                tags = []
                if is_act:
                    tags.append("loaded now")
                if is_def:
                    tags.append("print-start default")
                meta = f"{cols}×{rows} · {z_rng:.2f} mm range" + (f" · {', '.join(tags)}" if tags else "")
                c.text(MAIN_X + 14, _baseline(ry + 27, 18, sf), meta, sf, INK_2, SURFACE, clip=MAIN_R - 238)
                self._draw_button(c, f"smesh:load:{mname}", MAIN_R - 228, ry + 7, 108, 38,
                                  "Loaded" if is_act else "Load",
                                  icon="check" if is_act else None,
                                  kind="primary" if is_act else "default", font_name="chip")
                self._draw_button(c, f"smesh:default:{mname}", MAIN_R - 112, ry + 7, 102, 38,
                                  "Default",
                                  icon="check" if is_def else None,
                                  kind="primary" if is_def else "default", font_name="chip")
        else:
            c.round_rect(MAIN_X, ly + 24, MAIN_W, 64, 12, SURFACE, LINE)
            c.text(MAIN_X + 16, _baseline(ly + 24, 64, sf), "No saved Klipper bed meshes yet. Calibrate one below.", sf, INK_2, SURFACE)

        # Compact legend above Calibrate mesh
        info_y = BOTTOM_Y - 58
        c.round_rect(MAIN_X, info_y, MAIN_W, 48, 10, SURFACE, LINE)
        c.text(MAIN_X + 12, _baseline(info_y + 4, 20, dim_f),
               "Load: activates mesh in Klipper now (tap Loaded to clear)  ·  Default: reuses mesh at print start",
               dim_f, INK_2, SURFACE, clip=MAIN_R - 12)
        c.text(MAIN_X + 12, _baseline(info_y + 24, 20, dim_f),
               "Adaptive: probes a fresh KAMP mesh over each print's footprint  ·  Calibrate: heat-soak or cold full mesh",
               dim_f, INK_3, SURFACE, clip=MAIN_R - 12)

        busy = self._is_print_busy()
        self._draw_button(c, "smesh:calibrate", MAIN_X, BOTTOM_Y, 260, BOTTOM_H,
                          "Calibrate mesh", icon="mesh", kind="muted" if busy else "primary")
        self._draw_button(c, "calib:save_config", MAIN_R - 210, BOTTOM_Y, 210, BOTTOM_H,
                          "Save config", icon="check", kind="muted" if busy else "default")

    def _draw_settings_input_shaper(self, c: Canvas) -> None:
        self._draw_topbar(c, "Input shaper", back=True)
        tf = c.font("body_semibold")
        sf = c.font("small")
        dim_f = c.font("button_note")
        busy = self._is_print_busy()

        # Current shaper status (from vo_macro_status if subscribed)
        ms = self.raw_status.get("vo_macro_status", {})
        shaper = ms.get("input_shaper") if isinstance(ms, dict) else None
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 84, 14, SURFACE, LINE)
        if isinstance(shaper, dict) and (shaper.get("shaper_type_x") or shaper.get("shaper_type_y")):
            sx = f"{shaper.get('shaper_type_x', '?')} @ {shaper.get('shaper_freq_x', '?')} Hz"
            sy = f"{shaper.get('shaper_type_y', '?')} @ {shaper.get('shaper_freq_y', '?')} Hz"
            c.text(MAIN_X + 16, _baseline(BODY_Y + 10, 26, tf), f"X shaper: {sx}", tf, INK, SURFACE)
            c.text(MAIN_X + 16, _baseline(BODY_Y + 42, 26, tf), f"Y shaper: {sy}", tf, INK, SURFACE)
        else:
            c.text(MAIN_X + 16, _baseline(BODY_Y + 12, 24, tf), "Resonance compensation", tf, INK, SURFACE)
            c.text(MAIN_X + 16, _baseline(BODY_Y + 42, 24, sf),
                   "Measures frame vibrations on X and Y to tune input shaping and reduce ringing.", sf, INK_2, SURFACE, clip=MAIN_R - 16)

        # Sweeping resonance toggle card
        ty = BODY_Y + 98
        sweep_on = self._vo_var_bool("vo_resonance_sweep", True)
        bg = SURFACE_2 if self.pressed_button == "shaper:toggle_sweep" else SURFACE
        c.round_rect(MAIN_X, ty, MAIN_W, 70, 13, bg, AMBER if self.pressed_button == "shaper:toggle_sweep" else LINE)
        c.text(MAIN_X + 16, _baseline(ty + 10, 24, tf), "Sweeping resonance test", tf, INK, bg)
        c.text(MAIN_X + 16, _baseline(ty + 38, 22, sf), "Use upstream Klipper sweeping test during SHAPER_CALIBRATE", sf, INK_2, bg, clip=MAIN_R - 104)
        self._draw_toggle_pill(c, MAIN_R - 84, ty + 17, 68, 36, sweep_on)
        self._btn("shaper:toggle_sweep", MAIN_X, ty, MAIN_W, 70)

        # Axis choice cards (select first, then tap Calibrate below)
        cy = ty + 86
        c.text(MAIN_X, _baseline(cy, 18, dim_f), "SELECT AXIS TO CALIBRATE", dim_f, INK_3, BG)
        bw = (MAIN_W - 24) / 3.0
        opts = (
            ("all", "X & Y (Full)", "Both axes (~2 min)"),
            ("x", "X axis only", "Toolhead (~1 min)"),
            ("y", "Y axis only", "Bed / gantry (~1 min)"),
        )
        for i, (axis_key, title, sub) in enumerate(opts):
            bid = f"shaper:pick:{axis_key}"
            sel = (self.shaper_axis == axis_key)
            bx = MAIN_X + i * (bw + 12)
            by = cy + 24
            p_bg = SURFACE_2 if self.pressed_button == bid else (AMBER_TINT if sel else SURFACE)
            bdr = AMBER if (sel or self.pressed_button == bid) else LINE
            c.round_rect(round(bx), round(by), round(bw), 78, 13, p_bg, bdr)
            c.text(bx + 14, _baseline(by + 13, 24, tf), title, tf, AMBER if sel else INK, p_bg)
            c.text(bx + 14, _baseline(by + 42, 20, sf), sub, sf, INK_2, p_bg)
            self._btn(bid, bx, by, bw, 78)

        desc_map = {
            "all": "Homes first, then runs SHAPER_CALIBRATE on X and Y.",
            "x": "Homes first, then runs SHAPER_CALIBRATE AXIS=X (toolhead only).",
            "y": "Homes first, then runs SHAPER_CALIBRATE AXIS=Y (bed / gantry only).",
        }
        note = "Blocked while a print is running." if busy else desc_map.get(self.shaper_axis, desc_map["all"])
        c.text(MAIN_X, _baseline(BOTTOM_Y - 30, 22, sf), note, sf, AMBER if busy else INK_2, BG, clip=MAIN_R)

        cal_lbl = {"all": "Calibrate X & Y", "x": "Calibrate X", "y": "Calibrate Y"}.get(self.shaper_axis, "Calibrate")
        self._draw_button(c, "shaper:calibrate", MAIN_X, BOTTOM_Y, 260, BOTTOM_H,
                          cal_lbl, icon="tune", kind="muted" if busy else "primary")
        self._draw_button(c, "calib:save_config", MAIN_R - 210, BOTTOM_Y, 210, BOTTOM_H,
                          "Save config", icon="check", kind="muted" if busy else "default")

    def _draw_settings_load_cell(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Nozzle load cell", back=True)
        tf = c.font("body_semibold")
        sf = c.font("small")
        busy = self._is_print_busy()

        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 66, 14, SURFACE, LINE)
        homed = st.homed_axes.upper() if st.homed_axes else "None"
        c.text(MAIN_X + 16, _baseline(BODY_Y + 8, 24, tf),
               f"Z offset: {st.z_offset:+.3f} mm   ·   Homed: {homed}", tf, INK, SURFACE)
        c.text(MAIN_X + 16, _baseline(BODY_Y + 36, 22, sf),
               f"Nozzle {round(st.nozzle)} °C   ·   Bed {round(st.bed)} °C", sf, INK_2, SURFACE)

        actions = (
            ("lc:probe_acc", "tune", "Probe accuracy test", "Runs VO_PROBE_ACCURACY_CENTER at bed center to measure repeatability"),
            ("lc:screws", "mesh", "Bed screws tilt check", "Runs SCREWS_TILT_CALCULATE to measure bed-leveling screw turns"),
            ("lc:home", "home", "Home all axes", "Runs G28 before probing or manual bed leveling"),
        )
        for i, (bid, icon, title, sub) in enumerate(actions):
            ry = BODY_Y + 80 + i * 78
            bg = SURFACE_2 if self.pressed_button == bid else SURFACE
            c.round_rect(MAIN_X, ry, MAIN_W, 68, 13, bg, AMBER if self.pressed_button == bid else LINE)
            c.round_rect(MAIN_X + 12, ry + 14, 40, 40, 10, SURFACE_2)
            draw_icon(c, icon, MAIN_X + 32, ry + 34, 20, INK_3 if busy else AMBER)
            c.text(MAIN_X + 64, _baseline(ry + 10, 24, tf), title, tf, INK_3 if busy else INK, bg)
            c.text(MAIN_X + 64, _baseline(ry + 36, 22, sf), sub, sf, INK_3 if busy else INK_2, bg, clip=MAIN_R - 28)
            c.text(MAIN_R - 20, _baseline(ry, 68, tf), "›", tf, INK_3, bg)
            self._btn(bid, MAIN_X, ry, MAIN_W, 68)

        note = "Unavailable while a print is active." if busy else "Detailed probe/screw results print in the Klipper console."
        c.text(MAIN_X, _baseline(BOTTOM_Y, BOTTOM_H, sf), note, sf, AMBER if busy else INK_2, BG)
        self._draw_button(c, "calib:save_config", MAIN_R - 210, BOTTOM_Y, 210, BOTTOM_H,
                          "Save config", icon="check", kind="muted" if busy else "default")

    def _draw_settings_camera(self, c: Canvas) -> None:
        st = self.state
        self._draw_topbar(c, "Camera and AI", back=True)
        tf = c.font("body_semibold")
        sf = c.font("small")

        # Moonraker webcams card
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 120, 14, SURFACE, LINE)
        c.text(MAIN_X + 16, _baseline(BODY_Y + 10, 24, tf), "Moonraker cameras", tf, INK, SURFACE)
        if not self.webcams_loaded:
            c.text(MAIN_X + 16, _baseline(BODY_Y + 46, 24, sf), "Loading camera list…", sf, INK_2, SURFACE)
        elif self.webcams:
            for idx, cam in enumerate(self.webcams[:2]):
                ry = BODY_Y + 42 + idx * 36
                name = str(cam.get("name") or f"Camera {idx + 1}")
                enabled = bool(cam.get("enabled", True))
                fps = cam.get("target_fps")
                url = str(cam.get("stream_url") or "")
                meta = (f"{fps} fps · " if fps else "") + (url or "Configured")
                c.text(MAIN_X + 16, _baseline(ry, 30, tf), name, tf, GREEN if enabled else INK_3, SURFACE, clip=MAIN_X + 200)
                c.text(MAIN_X + 210, _baseline(ry, 30, sf), meta, sf, INK_2, SURFACE, clip=MAIN_R - 16)
        else:
            c.text(MAIN_X + 16, _baseline(BODY_Y + 46, 24, sf), "No webcams reported by Moonraker.", sf, INK_2, SURFACE)

        # Timelapse toggle card
        ty = BODY_Y + 134
        bg = SURFACE_2 if self.pressed_button == "cam:timelapse" else SURFACE
        c.round_rect(MAIN_X, ty, MAIN_W, 74, 13, bg, AMBER if self.pressed_button == "cam:timelapse" else LINE)
        c.text(MAIN_X + 16, _baseline(ty + 10, 24, tf), "Moonraker Timelapse", tf, INK, bg)
        tl_sub = "Record a timelapse video on each print" if st.has_timelapse else "Moonraker Timelapse component is not installed"
        c.text(MAIN_X + 16, _baseline(ty + 38, 22, sf), tl_sub, sf, INK_2, bg, clip=MAIN_R - 104)
        self._draw_toggle_pill(c, MAIN_R - 84, ty + 19, 68, 36, st.has_timelapse and st.timelapse_enabled)
        self._btn("cam:timelapse", MAIN_X, ty, MAIN_W, 74)

        # QIDI AI status card
        ay = ty + 88
        c.round_rect(MAIN_X, ay, MAIN_W, 102, 13, SURFACE, LINE)
        c.text(MAIN_X + 16, _baseline(ay + 12, 24, tf), "QIDI AI detection", tf, INK, SURFACE)
        self._draw_toggle_pill(c, MAIN_R - 84, ay + 12, 68, 32, False)
        c.text(MAIN_X + 16, _baseline(ay + 44, 22, sf),
               "Spaghetti and foreign-object detection live inside QIDI's stock qidi-client", sf, INK_2, SURFACE, clip=MAIN_R - 16)
        c.text(MAIN_X + 16, _baseline(ay + 68, 22, sf),
               "app and stay off while Valve Oil runs the touchscreen.", sf, INK_2, SURFACE, clip=MAIN_R - 16)

        self._draw_button(c, "cam:refresh", MAIN_R - 210, BOTTOM_Y, 210, BOTTOM_H, "Refresh cameras", icon="refresh")

    # ---- Calibration progress & results modal ----

    def _chamber_heater_name(self) -> str:
        for obj in self.raw_status:
            if obj.startswith("heater_generic ") and "chamber" in obj.lower():
                return obj.split(" ", 1)[1]
        return "chamber"

    def _refresh_bed_soak_runs_async(self) -> None:
        base = self.moonraker_url.rstrip("/")
        def _run() -> None:
            parsed: list[dict] = []
            try:
                with urllib.request.urlopen(f"{base}/server/files/list?root=config", timeout=5) as resp:
                    flist = json.loads(resp.read().decode("utf-8", errors="replace")).get("result", [])
                soak_paths = sorted(
                    [f["path"] for f in flist if isinstance(f, dict) and str(f.get("path", "")).startswith("vo_bed_soak/") and str(f.get("path", "")).endswith(".jsonl")],
                    reverse=True,
                )
                for spath in soak_paths[:15]:
                    try:
                        qpath = urllib.parse.quote(spath, safe="/")
                        with urllib.request.urlopen(f"{base}/server/files/config/{qpath}", timeout=5) as rf:
                            raw = rf.read().decode("utf-8", errors="replace")
                        bed_t = None
                        ch_t = 0.0
                        res_obj = None
                        for raw_l in raw.splitlines():
                            raw_l = raw_l.strip()
                            if not raw_l:
                                continue
                            obj = json.loads(raw_l)
                            if not isinstance(obj, dict):
                                continue
                            otype = obj.get("type")
                            if otype == "settings" or ("bed" in obj and bed_t is None and otype != "result"):
                                if obj.get("bed") is not None:
                                    bed_t = float(obj["bed"])
                                if obj.get("chamber") is not None:
                                    ch_t = float(obj["chamber"])
                            elif otype == "result":
                                res_obj = obj
                        if bed_t is not None and isinstance(res_obj, dict) and res_obj.get("state") == "finished":
                            ms = res_obj.get("milestones") or {}
                            settled_s = ms.get("settled")
                            ready_s = ms.get("ready")
                            best_s = ready_s if isinstance(ready_s, (int, float)) else settled_s
                            if isinstance(best_s, (int, float)) and best_s > 0:
                                parsed.append({
                                    "path": spath,
                                    "bed": round(bed_t),
                                    "chamber": round(ch_t),
                                    "settled_min": round(float(settled_s) / 60.0, 1) if isinstance(settled_s, (int, float)) else None,
                                    "ready_min": round(float(best_s) / 60.0, 1),
                                })
                    except Exception:
                        continue
            except Exception:
                pass
            with self.lock:
                self.bed_soak_runs = parsed
                self.bed_soak_runs_loaded = True
                if self.mesh_setup_modal is not None:
                    self._apply_soak_suggestion(self.mesh_setup_modal)
                self.dirty = True
        threading.Thread(target=_run, name="bed-soak-runs", daemon=True).start()

    def _find_matching_soak_run(self, bed: int, chamber: int) -> dict | None:
        if bed <= 0:
            return None
        for r in self.bed_soak_runs:
            if abs(int(r["bed"]) - bed) <= 5 and abs(int(r["chamber"]) - chamber) <= 5:
                return r
        return None

    def _apply_soak_suggestion(self, cfg: dict) -> None:
        bed = int(cfg["bed"])
        chamber = int(cfg["chamber"])
        if bed <= 0:
            cfg["match"] = None
            cfg["mode"] = "none"
            return
        match = self._find_matching_soak_run(bed, chamber)
        cfg["match"] = match
        if match is not None:
            ref_m = float(match["settled_min"] or match["ready_min"])
            cfg["soak_min"] = max(2, min(90, int(math.ceil(ref_m)) + 2))

    def _open_mesh_setup_modal(self) -> None:
        st = self.state
        if not self.bed_soak_runs_loaded:
            self._refresh_bed_soak_runs_async()
        # Default to current heated targets if warm, otherwise Cold (0/0)
        init_bed = round(st.bed_target / 5.0) * 5 if st.bed_target >= 30 else 0
        init_ch = round(st.chamber_target / 5.0) * 5 if st.chamber_target >= 25 else 0
        cfg = {
            "bed": int(init_bed),
            "chamber": int(init_ch),
            "aux_fan": int(self.preheat_aux_fan) if init_ch > 0 else 0,
            "aux_manual": False,
            "mode": "timed" if init_bed > 0 else "none",  # none | timed | movement
            "soak_min": 15,
            "match": None,
        }
        self._apply_soak_suggestion(cfg)
        self.mesh_setup_modal = cfg
        self.dirty = True

    def _set_mesh_setup_temps(self, bed: int, chamber: int) -> None:
        cfg = self.mesh_setup_modal
        if not cfg:
            return
        prev_bed = int(cfg["bed"])
        prev_ch = int(cfg["chamber"])
        cfg["bed"] = bed
        cfg["chamber"] = chamber
        if bed <= 0:
            cfg["chamber"] = 0
            cfg["aux_fan"] = 0
            cfg["aux_manual"] = False
            cfg["mode"] = "none"
            cfg["match"] = None
        else:
            if prev_bed <= 0 and cfg["mode"] == "none":
                cfg["mode"] = "timed"
            if not cfg.get("aux_manual"):
                cfg["aux_fan"] = int(self.preheat_aux_fan) if chamber > 0 else 0
            elif prev_ch <= 0 and chamber > 0 and int(cfg.get("aux_fan", 0)) == 0:
                cfg["aux_fan"] = int(self.preheat_aux_fan)
            self._apply_soak_suggestion(cfg)

    def _start_bed_mesh_workflow(self, cfg: dict) -> None:
        st = self.state
        bed = int(cfg["bed"])
        chamber = int(cfg["chamber"]) if bed > 0 else 0
        aux_fan = max(0, min(100, int(cfg.get("aux_fan") or 0))) if bed > 0 else 0
        mode = str(cfg["mode"]) if bed > 0 else "none"
        soak_min = int(cfg.get("soak_min") or 15)
        exp_pts = 49
        if "default" in st.bed_meshes:
            _, mc, mr = st.bed_meshes["default"]
            if mc > 0 and mr > 0:
                exp_pts = mc * mr

        if bed <= 0:
            self._start_calib(
                "bed_mesh", "Bed mesh calibration (Cold)", "G28\nBED_MESH_CALIBRATE",
                est_sec=180.0, can_save=True,
                extra={"expected_pts": exp_pts, "phase": "meshing", "heated": False},
            )
            return

        now = time.monotonic()
        if mode == "movement":
            title = f"Bed soak + Mesh ({bed}°/{chamber}°C)" if chamber > 0 else f"Bed soak + Mesh ({bed}°C)"
            cmd = f"VO_BED_SOAK BED={bed}" + (f" CHAMBER={chamber}" if chamber > 0 else "") + " STOP_WHEN_SETTLED=1 KEEP_HEATING=1"
            modal = self._make_calib_modal(
                "bed_mesh", title, est_sec=1200.0, can_save=True,
                extra={
                    "expected_pts": exp_pts,
                    "phase": "soak_test",
                    "phase_started_at": now,
                    "target_bed": bed,
                    "target_chamber": chamber,
                    "aux_fan": aux_fan,
                    "heated": True,
                    "soak_seen_running": False,
                    "soak_settled_min": None,
                    "stage": "Starting VO_BED_SOAK movement test…",
                    "pct": 5,
                },
            )
            self.calib_modal = modal
            self._calib_last_tick = now
            self.dirty = True
            if aux_fan > 0:
                cmd = f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={aux_fan / 100.0:.2f}\n" + cmd
            self._gcode(cmd)
            return

        # Heated (no soak or timed soak) -> monitor temps, optional soak countdown, then G28 + BED_MESH_CALIBRATE
        title = (
            f"Heat soak ({soak_min}m) + Mesh ({bed}°/{chamber}°C)"
            if (mode == "timed" and chamber > 0)
            else (f"Heat soak ({soak_min}m) + Mesh ({bed}°C)" if mode == "timed"
                  else (f"Heated bed mesh ({bed}°/{chamber}°C)" if chamber > 0 else f"Heated bed mesh ({bed}°C)"))
        )
        soak_sec = float(soak_min * 60) if mode == "timed" else 0.0
        modal = self._make_calib_modal(
            "bed_mesh", title, est_sec=240.0 + soak_sec + 180.0, can_save=True,
            extra={
                "expected_pts": exp_pts,
                "phase": "heating",
                "phase_started_at": now,
                "target_bed": bed,
                "target_chamber": chamber,
                "aux_fan": aux_fan,
                "soak_sec": soak_sec,
                "soak_start_at": 0.0,
                "heated": True,
                "stage": f"Heating bed to {bed} °C" + (f" & chamber to {chamber} °C…" if chamber > 0 else "…"),
                "pct": 4,
            },
        )
        self.calib_modal = modal
        self._calib_last_tick = now
        self.dirty = True
        lines = [f"SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET={bed}"]
        if chamber > 0:
            lines.append(f"SET_HEATER_TEMPERATURE HEATER={self._chamber_heater_name()} TARGET={chamber}")
        if aux_fan > 0:
            lines.append(f"SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED={aux_fan / 100.0:.2f}")
        self._gcode("\n".join(lines))

    def _launch_bed_mesh_probe_phase(self, m: dict, *, note: str = "") -> None:
        now = time.monotonic()
        m["phase"] = "meshing"
        m["phase_started_at"] = now
        m["probed"] = 0
        m["probe_z"] = []
        m["pct"] = max(int(m.get("pct") or 0), 65)
        m["stage"] = "Homing & probing bed mesh…"
        if note:
            m["last_line"] = note
        script = "G28\nBED_MESH_CALIBRATE"
        if int(m.get("aux_fan") or 0) > 0:
            script = "SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0\n" + script
        req_id = self.client.call("printer.gcode.script", {"script": script})
        m["active_req_id"] = req_id if isinstance(req_id, int) else None
        self.dirty = True

    def _tick_calib_workflow(self, now: float) -> None:
        m = self.calib_modal
        if not m or m.get("state") != "running" or m.get("kind") != "bed_mesh":
            return
        st = self.state
        phase = m.get("phase")

        if phase == "heating":
            t_bed = float(m.get("target_bed") or 0)
            t_ch = float(m.get("target_chamber") or 0)
            bed_ok = st.bed >= (t_bed - 1.5) if t_bed > 0 else True
            ch_ok = st.chamber >= (t_ch - 2.0) if t_ch > 0 else True
            frac_b = min(1.0, max(0.0, (st.bed - 20.0) / max(10.0, t_bed - 20.0))) if t_bed > 0 else 1.0
            frac_c = min(1.0, max(0.0, (st.chamber - 20.0) / max(10.0, t_ch - 20.0))) if t_ch > 0 else 1.0
            m["pct"] = max(4, min(28, round(4 + min(frac_b, frac_c) * 24)))
            aux_p = int(m.get("aux_fan") or 0)
            m["stage"] = (
                f"Heating: Bed {round(st.bed)}/{round(t_bed)} °C"
                + (f" · Ch {round(st.chamber)}/{round(t_ch)} °C" if t_ch > 0 else "")
                + (f" · Aux {aux_p}%" if aux_p > 0 else "")
            )
            if bed_ok and ch_ok:
                if float(m.get("soak_sec") or 0.0) > 0:
                    m["phase"] = "soaking"
                    m["soak_start_at"] = now
                    m["phase_started_at"] = now
                    m["pct"] = 30
                    m["stage"] = "At temperature — soaking bed…"
                    self.dirty = True
                else:
                    self._launch_bed_mesh_probe_phase(m, note="Targets reached. Starting bed mesh…")

        elif phase == "soaking":
            soak_sec = max(1.0, float(m.get("soak_sec") or 60.0))
            done_s = max(0.0, now - float(m.get("soak_start_at") or now))
            rem_s = max(0.0, soak_sec - done_s)
            m["pct"] = min(64, round(30 + (done_s / soak_sec) * 34))
            aux_p = int(m.get("aux_fan") or 0)
            aux_txt = f" · Aux {aux_p}%" if aux_p > 0 else ""
            m["stage"] = f"Soaking bed ({int(rem_s // 60)}:{int(rem_s % 60):02d} left){aux_txt}"
            if rem_s <= 0.0:
                self._launch_bed_mesh_probe_phase(m, note="Heat soak complete. Starting bed mesh…")

        elif phase == "soak_test":
            bs = self.raw_status.get("vo_bed_soak")
            if isinstance(bs, dict):
                bstate = str(bs.get("state") or "")
                bstep = str(bs.get("step") or "")
                bmeshes = bs.get("meshes")
                mcnt = len(bmeshes) if isinstance(bmeshes, list) else (int(bmeshes) if isinstance(bmeshes, int) else 0)
                if bstate == "running":
                    m["soak_seen_running"] = True
                    m["pct"] = min(62, max(8, 8 + mcnt * 7))
                    step_txt = bstep.replace("_", " ").capitalize() if bstep else "Monitoring bed drift"
                    m["stage"] = f"Movement test: {step_txt}" + (f" (mesh {mcnt})" if mcnt > 0 else "")
                elif m.get("soak_seen_running") and bstate == "finished":
                    ms = bs.get("milestones") or {}
                    set_s = ms.get("settled") if isinstance(ms, dict) else None
                    if isinstance(set_s, (int, float)):
                        m["soak_settled_min"] = round(float(set_s) / 60.0, 1)
                    sm = m.get("soak_settled_min")
                    suffix = f" after {sm} min" if sm else ""
                    self._launch_bed_mesh_probe_phase(
                        m, note=f"Bed stopped moving{suffix}. Starting full mesh…",
                    )
                elif m.get("soak_seen_running") and bstate in ("stopped", "failed"):
                    m["state"] = "error"
                    m["finished_at"] = now
                    m["error"] = str(bs.get("reason") or f"Bed soak test {bstate}.")
                    self.dirty = True

    def _abort_calib_workflow(self) -> None:
        m = self.calib_modal
        if not m:
            return
        if m.get("kind") == "bed_mesh" and m.get("state") == "running":
            phase = m.get("phase")
            if phase == "soak_test":
                self._gcode("VO_BED_SOAK_STOP")
            if m.get("heated"):
                lines = ["SET_HEATER_TEMPERATURE HEATER=heater_bed TARGET=0"]
                if int(m.get("target_chamber") or 0) > 0:
                    lines.append(f"SET_HEATER_TEMPERATURE HEATER={self._chamber_heater_name()} TARGET=0")
                if int(m.get("aux_fan") or 0) > 0:
                    lines.append("SET_FAN_SPEED FAN=auxiliary_cooling_fan SPEED=0")
                self._gcode("\n".join(lines))
            self._set_toast("Bed mesh heat soak cancelled")
        self.calib_modal = None

    def _make_calib_modal(
        self,
        kind: str,
        title: str,
        *,
        est_sec: float = 60.0,
        can_save: bool = False,
        extra: dict | None = None,
    ) -> dict:
        now = time.monotonic()
        modal = {
            "kind": kind,
            "title": title,
            "state": "running",  # running | done | error
            "phase": "running",
            "phase_started_at": now,
            "active_req_id": None,
            "started_at": now,
            "finished_at": 0.0,
            "est_sec": est_sec,
            "can_save": can_save,
            "pct": 4,
            "stage": "Homing & preparing…",
            "last_line": "",
            "results": [],
            "error": "",
            "probed": 0,
            "probe_z": [],
            "sweep_idx": 0,
            "max_freq": 0.0,
            "shaper_x": "",
            "shaper_y": "",
            "max_accel": "",
            "screws": [],
            "probe_summary": None,
            "save_prompt": False,
        }
        if extra:
            modal.update(extra)
        return modal

    def _start_calib(
        self,
        kind: str,
        title: str,
        script: str,
        *,
        est_sec: float = 60.0,
        can_save: bool = False,
        extra: dict | None = None,
    ) -> None:
        now = time.monotonic()
        modal = self._make_calib_modal(kind, title, est_sec=est_sec, can_save=can_save, extra=extra)
        self.calib_modal = modal
        self._calib_last_tick = now
        self.dirty = True
        req_id = self.client.call("printer.gcode.script", {"script": script})
        modal["active_req_id"] = req_id if isinstance(req_id, int) else None

    def _on_calib_gcode_line(self, raw: str) -> None:
        m = self.calib_modal
        if not m or m.get("state") != "running":
            return
        for raw_line in raw.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("//"):
                line = line[2:].strip()
            if line.startswith("!!"):
                m["error"] = line[2:].strip()
                m["state"] = "error"
                m["finished_at"] = time.monotonic()
                self.dirty = True
                return
            m["last_line"] = line
            kind = m["kind"]
            low = line.lower()

            if "save_config" in low:
                m["save_prompt"] = True

            if kind == "shaper":
                fm = re.search(r"testing frequency\s+(\d+(?:\.\d+)?)\s*hz", low)
                if fm:
                    freq = float(fm.group(1))
                    if m.get("axis") == "all" and m["sweep_idx"] == 0 and m["max_freq"] > 60.0 and freq < 25.0:
                        m["sweep_idx"] = 1
                    m["max_freq"] = max(m["max_freq"], freq)
                    frac = max(0.0, min(1.0, (freq - 5.0) / 128.0))
                    if m.get("axis") == "all":
                        m["pct"] = min(96, round(6 + (m["sweep_idx"] * 0.5 + frac * 0.45) * 90))
                        ax_lbl = "X" if m["sweep_idx"] == 0 else "Y"
                        m["stage"] = f"Sweeping {ax_lbl} axis: {freq:.0f} Hz"
                    else:
                        m["pct"] = min(96, round(8 + frac * 86))
                        m["stage"] = f"Sweeping {str(m.get('axis', '')).upper()} axis: {freq:.0f} Hz"
                elif "calculating the best input shaper" in low or "wait for calculations" in low:
                    m["stage"] = "Calculating optimal shaper parameters…"
                    m["pct"] = max(m["pct"], 48 if (m.get("axis") == "all" and m["sweep_idx"] == 0) else 94)

                rx = re.search(r"recommended\s+shaper_type_x\s*=\s*(\w+),\s*shaper_freq_x\s*=\s*([\d.]+)\s*hz", low)
                if rx:
                    m["shaper_x"] = f"{rx.group(1).upper()} @ {rx.group(2)} Hz"
                ry = re.search(r"recommended\s+shaper_type_y\s*=\s*(\w+),\s*shaper_freq_y\s*=\s*([\d.]+)\s*hz", low)
                if ry:
                    m["shaper_y"] = f"{ry.group(1).upper()} @ {ry.group(2)} Hz"
                rs = re.search(r"recommended shaper is\s+(\w+)\s*@\s*([\d.]+)\s*hz", low)
                if rs:
                    val = f"{rs.group(1).upper()} @ {rs.group(2)} Hz"
                    if m.get("axis") == "y" or (m["shaper_x"] and not m["shaper_y"]):
                        m["shaper_y"] = val
                    elif not m["shaper_x"]:
                        m["shaper_x"] = val
                ma = re.search(r"max_accel\s*<=\s*(\d+)", low)
                if ma:
                    m["max_accel"] = f"{ma.group(1)} mm/s²"

            elif kind == "bed_mesh":
                if m.get("phase") == "soak_test":
                    if "bed soak test finished" in low:
                        self._launch_bed_mesh_probe_phase(m, note="Bed settled — starting full bed mesh…")
                elif m.get("phase", "meshing") in ("running", "meshing"):
                    pm = re.search(r"probe at\s+([\d.-]+),([\d.-]+)\s+is\s+z=([\d.-]+)", low)
                    if pm:
                        m["probed"] += 1
                        m["probe_z"].append(float(pm.group(3)))
                        exp = max(1, int(m.get("expected_pts") or 49))
                        base_pct = 65 if m.get("heated") else 8
                        span = 97 - base_pct
                        m["pct"] = min(97, round(base_pct + min(1.0, m["probed"] / exp) * span))
                        m["stage"] = f"Probing point {m['probed']} of ~{exp} (z={float(pm.group(3)):+.3f} mm)"
                    elif "mesh bed leveling complete" in low:
                        m["pct"] = 98
                        m["stage"] = "Finalizing bed mesh…"

            elif kind == "probe_acc":
                sm = re.search(r"samples=(\d+)", low)
                if sm:
                    m["total_samples"] = max(1, int(sm.group(1)))
                pm = re.search(r"probe at\s+[\d.-]+,[\d.-]+\s+is\s+z=([\d.-]+)", low)
                if pm:
                    m["probed"] += 1
                    m["probe_z"].append(float(pm.group(1)))
                    tot = max(1, int(m.get("total_samples") or 10))
                    m["pct"] = min(96, round(10 + min(1.0, m["probed"] / tot) * 86))
                    m["stage"] = f"Sample {m['probed']} of {tot}: z={float(pm.group(1)):+.4f} mm"
                am = re.search(
                    r"maximum\s+([\d.-]+),\s*minimum\s+([\d.-]+),\s*range\s+([\d.-]+),\s*average\s+([\d.-]+),.*standard deviation\s+([\d.-]+)",
                    low,
                )
                if am:
                    m["probe_summary"] = {
                        "max": float(am.group(1)),
                        "min": float(am.group(2)),
                        "range": float(am.group(3)),
                        "avg": float(am.group(4)),
                        "std": float(am.group(5)),
                    }
                    m["pct"] = 98
                    m["stage"] = "Probe accuracy complete"

            elif kind == "screws":
                pm = re.search(r"probe at\s+([\d.-]+),([\d.-]+)\s+is\s+z=([\d.-]+)", low)
                if pm:
                    m["probed"] += 1
                    m["pct"] = min(95, round(12 + min(1.0, m["probed"] / 4.0) * 80))
                    m["stage"] = f"Probing bed corner {min(4, m['probed'])} of 4…"
                if "screw" in low and ("(base)" in low or "adjust" in low):
                    parts = [pt.strip() for pt in line.split(":")]
                    sname = parts[0].replace("screw", "").strip().title()
                    if "(base)" in low:
                        m["screws"].append(f"{sname}: reference (base)")
                    else:
                        adj = next((pt for pt in parts[1:] if "adjust" in pt.lower() or "cw" in pt.lower()), parts[-1])
                        m["screws"].append(f"{sname}: {adj.replace('adjust', '').strip()}")

            elif kind == "home":
                if "homing" in low:
                    m["stage"] = line
                    m["pct"] = max(m["pct"], 50)

            elif kind == "rfid_write":
                m["last_line"] = line
                if "turn" in low or "spin" in low or "rotate" in low or "jog" in low:
                    m["stage"] = "Turning spool to locate RFID tag…"
                    m["pct"] = max(m["pct"], 35)
                elif "writ" in low or "program" in low or "block" in low:
                    m["stage"] = "Writing filament data to spool tag…"
                    m["pct"] = max(m["pct"], 70)
                if any(k in low for k in ("wrote", "written", "tag written", "success")):
                    m["rfid_ok_line"] = line
                    m["pct"] = 95

        self.dirty = True

    def _on_calib_gcode_done(self, ok: bool, info: dict) -> None:
        m = self.calib_modal
        if not m or m.get("state") != "running":
            return
        if m.get("kind") == "bed_mesh" and m.get("phase") in ("heating", "soaking", "soak_test"):
            if ok:
                return
        want_id = m.get("active_req_id")
        got_id = info.get("req_id") if isinstance(info, dict) else None
        if want_id is not None and got_id is not None and got_id != want_id:
            return
        m["finished_at"] = time.monotonic()
        if not ok:
            m["state"] = "error"
            m["error"] = str(info.get("message") or "Calibration command failed.")
            self.dirty = True
            return

        m["state"] = "done"
        m["pct"] = 100
        kind = m["kind"]
        st = self.state
        res: list[tuple[str, tuple[int, int, int]]] = []

        if kind == "shaper":
            ms = self.raw_status.get("vo_macro_status", {})
            sh = ms.get("input_shaper") if isinstance(ms, dict) else None
            sx = m["shaper_x"] or (
                f"{str(sh.get('shaper_type_x')).upper()} @ {sh.get('shaper_freq_x')} Hz"
                if isinstance(sh, dict) and sh.get("shaper_type_x") else ""
            )
            sy = m["shaper_y"] or (
                f"{str(sh.get('shaper_type_y')).upper()} @ {sh.get('shaper_freq_y')} Hz"
                if isinstance(sh, dict) and sh.get("shaper_type_y") else ""
            )
            if sx:
                res.append((f"X shaper: {sx}", GREEN))
            if sy:
                res.append((f"Y shaper: {sy}", GREEN))
            if m["max_accel"]:
                res.append((f"Suggested max accel: <= {m['max_accel']}", INK))
            if not res:
                res.append(("Resonance calibration finished cleanly.", GREEN))
            res.append(("Tap Save config to write the new shaper to printer.cfg.", AMBER))

        elif kind == "bed_mesh":
            if m.get("soak_settled_min") is not None:
                res.append((f"Bed stopped moving after {m['soak_settled_min']} min soak", GREEN))
            elif m.get("heated"):
                tb = int(m.get("target_bed") or 0)
                tc = int(m.get("target_chamber") or 0)
                res.append((f"Calibrated hot: Bed {tb} °C" + (f" · Chamber {tc} °C" if tc > 0 else ""), INK))
            zs = m["probe_z"]
            if zs:
                rng = max(zs) - min(zs)
                res.append((f"Probed {len(zs)} points · Z range: {rng:.3f} mm", GREEN if rng <= 0.25 else AMBER))
                res.append((f"Min Z: {min(zs):+.3f} mm  ·  Max Z: {max(zs):+.3f} mm", INK))
            elif st.active_bed_mesh and st.active_bed_mesh in st.bed_meshes:
                rng, cols, rows = st.bed_meshes[st.active_bed_mesh]
                res.append((f"Mesh '{st.active_bed_mesh}' ({cols}×{rows}) · {rng:.3f} mm range", GREEN))
            else:
                res.append(("Bed mesh calibration completed.", GREEN))
            res.append(("Tap Save config to store this mesh across reboots.", AMBER))

        elif kind == "probe_acc":
            ps = m.get("probe_summary")
            if ps:
                healthy = ps["range"] <= 0.025
                res.append((f"Range: {ps['range']:.4f} mm  ·  Std dev: {ps['std']:.4f} mm", GREEN if healthy else AMBER))
                res.append((f"Avg: {ps['avg']:+.4f} mm  (Min {ps['min']:+.4f} .. Max {ps['max']:+.4f})", INK))
                res.append(("Load cell repeatability looks healthy." if healthy else "Range is high — clean nozzle and check mount.", GREEN if healthy else AMBER))
            elif m["probe_z"]:
                zs = m["probe_z"]
                rng = max(zs) - min(zs)
                res.append((f"Samples: {len(zs)}  ·  Range: {rng:.4f} mm", GREEN if rng <= 0.025 else AMBER))
            else:
                res.append(("Probe accuracy test completed.", GREEN))

        elif kind == "screws":
            if m["screws"]:
                for sline in m["screws"][:4]:
                    res.append((sline, INK))
            else:
                res.append(("Bed screws tilt calculation completed.", GREEN))
                res.append(("Check Klipper console for turn details.", INK_2))

        elif kind == "home":
            homed = st.homed_axes.upper() if st.homed_axes else "XYZ"
            res.append((f"All axes homed ({homed}).", GREEN))
            res.append((f"Position: X {st.pos[0]:.1f}  Y {st.pos[1]:.1f}  Z {st.pos[2]:.2f} mm", INK_2))

        elif kind == "rfid_write":
            slot_lbl = f"Box {int(m.get('slot_idx', 0)) // 4 + 1} · Slot {int(m.get('slot_idx', 0)) % 4 + 1}"
            fid = str(m.get("filament_id") or "")
            fname = str(m.get("filament_name") or fid)
            cols = str(m.get("colors_hex") or "")
            detail = m.get("rfid_ok_line") or m.get("last_line") or f"Wrote {fname} ({fid}) to {slot_lbl}"
            res.append((detail, GREEN))
            if cols:
                res.append((f"Colors written: {cols}", INK))
            res.append(("Box will read this tag automatically when spool loads.", INK_2))

        m["results"] = res
        m["stage"] = "Finished"
        self.dirty = True

    def _draw_calib_modal(self, c: Canvas) -> None:
        m = self.calib_modal
        if not m:
            return
        # Block clicks on underlying screen while popup is open
        self.buttons.clear()

        mx, my, mw, mh = 110, 62, 580, 356
        state = m["state"]
        bdr = AMBER if state == "running" else (GREEN if state == "done" else CRIMSON)
        # Subtle shadow border + modal card
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, bdr)

        tf = c.font("title")
        bf = c.font("body_semibold")
        sf = c.font("body")
        sm = c.font("small")

        # Title + status badge
        c.text(mx + 22, _baseline(my + 16, 30, bf), m["title"], bf, INK, SURFACE, clip=mx + mw - 125)
        badge_txt = "Running" if state == "running" else ("Done" if state == "done" else "Error")
        badge_bg = AMBER_TINT if state == "running" else (mix(GREEN, SURFACE, 0.20) if state == "done" else CRIMSON_TINT)
        badge_fg = AMBER if state == "running" else (GREEN if state == "done" else CRIMSON)
        bw = max(78, sm.measure(badge_txt) + 26)
        c.round_rect(mx + mw - 20 - bw, my + 16, bw, 30, 15, badge_bg, badge_fg)
        c.text(mx + mw - 20 - bw + (bw - sm.measure(badge_txt)) / 2.0, _baseline(my + 16, 30, sm),
               badge_txt, sm, badge_fg, badge_bg)
        c.fill(mx + 20, my + 58, mw - 40, 1, LINE)

        elapsed = max(0.0, (m["finished_at"] or time.monotonic()) - m["started_at"])
        el_str = f"{int(elapsed // 60)}:{int(elapsed % 60):02d}"

        if state == "running":
            pct = max(2, min(99, int(m["pct"])))
            est = float(m.get("est_sec") or 60.0)
            if pct >= 15 and elapsed >= 8.0:
                rem = max(1.0, elapsed * (100.0 - pct) / float(pct))
            else:
                rem = max(0.0, est - elapsed)
            rem_str = f"~{int(rem // 60)}:{int(rem % 60):02d} left" if rem >= 1.0 else "Finishing…"

            c.text(mx + 22, _baseline(my + 74, 26, bf), m["stage"], bf, INK, SURFACE, clip=mx + mw - 22)

            # Progress bar
            bx, by, bar_w, bar_h = mx + 22, my + 114, mw - 44, 18
            c.round_rect(bx, by, bar_w, bar_h, 9, SURFACE_2, LINE)
            fill_w = max(18, round(bar_w * pct / 100.0))
            c.round_rect(bx, by, fill_w, bar_h, 9, AMBER)

            c.text(mx + 22, _baseline(my + 142, 24, bf), f"{pct}%", bf, AMBER, SURFACE)
            time_txt = f"Elapsed {el_str}  ·  {rem_str}"
            c.text(mx + mw - 22 - sm.measure(time_txt), _baseline(my + 142, 24, sm), time_txt, sm, INK_2, SURFACE)

            # Latest Klipper console line
            c.round_rect(mx + 22, my + 182, mw - 44, 72, 12, BG, LINE)
            c.text(mx + 34, _baseline(my + 190, 20, sm), "KLIPPER STATUS", sm, INK_3, BG)
            last_l = m.get("last_line") or "Waiting for Klipper response…"
            c.text(mx + 34, _baseline(my + 216, 24, sm), _truncate(sm, last_l, mw - 68), sm, INK_2, BG)

            phase = m.get("phase")
            if m.get("kind") == "bed_mesh" and phase in ("heating", "soaking", "soak_test"):
                self._draw_button(c, "calib_modal:stop", mx + 22, my + mh - 58, 130, 42,
                                  "Stop", icon="stop", kind="danger", font_name="chip")
                if phase == "soaking":
                    self._draw_button(c, "calib_modal:skip_soak", mx + 164, my + mh - 58, 176, 42,
                                      "Skip soak & mesh", kind="primary", font_name="chip")
                self._draw_button(c, "calib_modal:ok", mx + mw - 126, my + mh - 58, 104, 42, "Hide", font_name="chip")
            else:
                c.text(mx + 22, _baseline(my + mh - 56, 40, sm),
                       "Stay clear of moving axes until finished.", sm, INK_3, SURFACE)
                self._draw_button(c, "calib_modal:ok", mx + mw - 136, my + mh - 58, 114, 42, "Hide", font_name="chip")

        elif state == "done":
            c.text(mx + 22, _baseline(my + 70, 26, bf), f"Job finished in {el_str}", bf, GREEN, SURFACE)
            # Findings card
            c.round_rect(mx + 22, my + 106, mw - 44, 168, 12, BG, LINE)
            results = m.get("results") or [("Completed.", GREEN)]
            for idx, (rtext, rcol) in enumerate(results[:5]):
                ry = my + 116 + idx * 30
                c.text(mx + 36, _baseline(ry, 26, sm), _truncate(sm, rtext, mw - 72), sm, rcol, BG)

            if m.get("can_save"):
                self._draw_button(c, "calib_modal:save", mx + 22, my + mh - 64, 210, 48,
                                  "Save config", icon="check", kind="primary")
                self._draw_button(c, "calib_modal:ok", mx + mw - 180, my + mh - 64, 158, 48, "Okay")
            else:
                self._draw_button(c, "calib_modal:ok", mx + mw - 190, my + mh - 64, 168, 48, "Okay", kind="primary")

        else:
            c.text(mx + 22, _baseline(my + 70, 26, bf), "Calibration stopped with an error", bf, CRIMSON, SURFACE)
            c.round_rect(mx + 22, my + 108, mw - 44, 160, 12, BG, CRIMSON)
            err = m.get("error") or "Unknown Klipper error."
            c.text(mx + 36, _baseline(my + 124, 26, sf), _truncate(sf, err, mw - 72), sf, INK, BG)
            self._draw_button(c, "calib_modal:ok", mx + mw - 190, my + mh - 64, 168, 48, "Okay", kind="primary")

    def _draw_mesh_setup_modal(self, c: Canvas) -> None:
        cfg = self.mesh_setup_modal
        if not cfg:
            return
        self.buttons.clear()

        mx, my, mw, mh = 96, 36, 608, 408
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, AMBER)

        bf = c.font("body_semibold")
        sm = c.font("small")
        dim_f = c.font("button_note")

        bed = int(cfg["bed"])
        chamber = int(cfg["chamber"])
        aux_fan = int(cfg.get("aux_fan") or 0)
        mode = str(cfg["mode"])
        soak_min = int(cfg["soak_min"])
        match = cfg.get("match")

        c.text(mx + 20, _baseline(my + 12, 28, bf), "Calibrate bed mesh", bf, INK, SURFACE)
        c.text(mx + mw - 20 - sm.measure("Choose temperature & heat soak"),
               _baseline(my + 12, 28, sm), "Choose temperature & heat soak", sm, INK_2, SURFACE)
        c.fill(mx + 18, my + 48, mw - 36, 1, LINE)

        # Row 1: Presets
        py = my + 58
        presets = (
            ("Cold", 0, 0),
            ("PLA 60/0", 60, 0),
            ("PETG 80/0", 80, 0),
            ("ABS 100/50", 100, 50),
            ("ASA 100/60", 100, 60),
        )
        pw = (mw - 40 - 32) / 5.0
        for i, (lbl, pb, pc) in enumerate(presets):
            px = round(mx + 20 + i * (pw + 8))
            sel = (bed == pb and chamber == pc)
            self._draw_button(c, f"mesh_setup:preset:{pb}:{pc}", px, py, round(pw), 36,
                              lbl, kind="primary" if sel else "default", font_name="button_note")

        # Row 2: Bed, Chamber & Aux Fan steppers (3 columns)
        ty = my + 106
        col_w = 182
        col_gap = 11
        controls = (
            ("BED", f"{bed} °C" if bed > 0 else "Cold", bed > 0, "mesh_setup:bed:-5", "mesh_setup:bed:5"),
            ("CHAMBER", f"{chamber} °C" if chamber > 0 else "Off", chamber > 0, "mesh_setup:chamber:-5", "mesh_setup:chamber:5"),
            ("AUX FAN", f"{aux_fan}%" if aux_fan > 0 else "Off", aux_fan > 0, "mesh_setup:aux:-25", "mesh_setup:aux:25"),
        )
        for i, (lbl, val_s, active, dec_id, inc_id) in enumerate(controls):
            bx = mx + 20 + i * (col_w + col_gap)
            c.round_rect(bx, ty, col_w, 54, 12, BG, LINE)
            c.text(bx + 10, _baseline(ty + 5, 18, dim_f), lbl, dim_f, INK_3, BG)
            c.text(bx + 10, _baseline(ty + 25, 24, bf), val_s, bf, AMBER if active else INK, BG, clip=bx + col_w - 84)
            self._draw_button(c, dec_id, bx + col_w - 82, ty + 9, 36, 36, "-", font_name="body_semibold")
            self._draw_button(c, inc_id, bx + col_w - 42, ty + 9, 36, 36, "+", font_name="body_semibold")

        # Row 3: Soak mode selector
        sy = my + 174
        c.text(mx + 20, _baseline(sy, 18, dim_f), "HEAT SOAK BEFORE PROBING", dim_f, INK_3, SURFACE)
        modes = (
            ("none", "No soak", "Mesh right away"),
            ("timed", f"Timed ({soak_min} min)", "Wait then mesh"),
            ("movement", "Movement test", "VO_BED_SOAK first"),
        )
        mbw = (mw - 40 - 16) / 3.0
        for i, (mkey, mtitle, msub) in enumerate(modes):
            bx = round(mx + 20 + i * (mbw + 8))
            by = sy + 22
            disabled = (bed <= 0 and mkey != "none")
            sel = (mode == mkey)
            bg = AMBER_TINT if sel else BG
            bdr = AMBER if sel else LINE
            c.round_rect(bx, by, round(mbw), 62, 12, bg, bdr)
            c.text(bx + 12, _baseline(by + 10, 22, bf), mtitle, bf, INK_3 if disabled else (AMBER if sel else INK), bg)
            c.text(bx + 12, _baseline(by + 34, 20, dim_f), msub, dim_f, INK_3 if disabled else INK_2, bg)
            self._btn(f"mesh_setup:mode:{mkey}", bx, by, round(mbw), 62)

        # Row 4: Saved soak hint + Timed minutes adjuster
        hy = my + 270
        c.round_rect(mx + 20, hy, mw - 40, 58, 12, BG, LINE)
        if bed <= 0:
            c.text(mx + 32, _baseline(hy, 58, sm),
                   "Cold mesh: homes and probes immediately without heating.", sm, INK_2, BG)
        elif mode == "timed":
            if match is not None:
                sm_val = match.get("settled_min") or match.get("ready_min")
                hint = f"Past {match['bed']}/{match['chamber']}°C soak settled in {sm_val} min (suggested {int(math.ceil(float(sm_val))) + 2} min)"
                c.text(mx + 32, _baseline(hy + 6, 22, sm), _truncate(sm, hint, mw - 180), sm, GREEN, BG)
            else:
                c.text(mx + 32, _baseline(hy + 6, 22, sm),
                       "No saved soak run for these temps (adjust timer or use Movement test)", sm, INK_2, BG, clip=mx + mw - 148)
            aux_note = f" · Aux {aux_fan}% (off for probe)" if aux_fan > 0 else ""
            c.text(mx + 32, _baseline(hy + 30, 22, dim_f),
                   f"Soak {soak_min} min at {bed}°/{chamber}°C{aux_note}", dim_f, INK_3, BG, clip=mx + mw - 142)
            self._draw_button(c, "mesh_setup:soak_min:-2", mx + mw - 134, hy + 11, 48, 36, "-2m", font_name="button_note")
            self._draw_button(c, "mesh_setup:soak_min:2", mx + mw - 80, hy + 11, 48, 36, "+2m", font_name="button_note")
        elif mode == "movement":
            c.text(mx + 32, _baseline(hy + 8, 22, sm),
                   "Runs Valve Oil VO_BED_SOAK until the bed stops moving (KEEP_HEATING=1),", sm, INK, BG)
            c.text(mx + 32, _baseline(hy + 30, 22, sm),
                   "then automatically runs a full BED_MESH_CALIBRATE while still hot.", sm, INK_2, BG)
        else:
            c.text(mx + 32, _baseline(hy, 58, sm),
                   f"Heats to {bed}°/{chamber}°C and starts probing as soon as targets are reached.", sm, INK_2, BG)

        # Bottom action buttons
        self._draw_button(c, "mesh_setup:close", mx + 20, my + mh - 62, 148, 46, "Cancel")
        start_lbl = (
            "Start cold mesh" if bed <= 0
            else ("Start soak test + mesh" if mode == "movement"
                  else (f"Soak {soak_min}m + mesh" if mode == "timed" else "Heat + calibrate mesh"))
        )
        self._draw_button(c, "mesh_setup:start", mx + mw - 270, my + mh - 62, 250, 46,
                          start_lbl, icon="play", kind="primary")

    def _draw_preset_editor_modal(self, c: Canvas) -> None:
        ed = self.preset_editor_modal
        if not ed:
            return
        self.buttons.clear()

        mx, my, mw, mh = 96, 34, 608, 412
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, AMBER)

        bf = c.font("body_semibold")
        sm = c.font("small")
        dim_f = c.font("button_note")
        cf = c.font("chip")

        is_edit = isinstance(ed.get("edit_index"), int)
        c.text(mx + 20, _baseline(my + 10, 28, bf), "Edit preset" if is_edit else "New preheat preset", bf, INK, SURFACE)
        c.text(mx + mw - 20 - sm.measure("Shared with Valve Oil UI"),
               _baseline(my + 10, 28, sm), "Shared with Valve Oil UI", sm, INK_2, SURFACE)
        c.fill(mx + 18, my + 44, mw - 36, 1, LINE)

        # Row 1: Preset name display + Type name button
        ny = my + 54
        c.round_rect(mx + 20, ny, 434, 42, 11, BG, LINE)
        pname = str(ed.get("name") or "")
        c.text(mx + 34, _baseline(ny, 42, bf), pname or "Unnamed preset", bf, INK if pname else INK_3, BG, clip=mx + 444)
        self._btn("preset_ed:type_name", mx + 20, ny, 434, 42)
        self._draw_button(c, "preset_ed:type_name", mx + 464, ny, 124, 42, "Type name", font_name="chip")

        # Row 2: Quick material name chips
        qy = my + 104
        qnames = ("PLA", "PETG", "ABS", "ASA", "PA-CF", "Heat Soak")
        qw = (mw - 40 - 40) / 6.0
        for i, qn in enumerate(qnames):
            qx = round(mx + 20 + i * (qw + 8))
            sel = (pname.lower() == qn.lower())
            self._draw_button(c, f"preset_ed:qname:{qn}", qx, qy, round(qw), 32, qn,
                              kind="primary" if sel else "default", font_name="button_note")

        # Row 3: 3-column Nozzle / Bed / Chamber targets with On/Off + steppers
        hy = my + 148
        col_w = 182
        col_gap = 11
        heaters = (
            ("nozzle", "NOZZLE", int(ed["nozzle"]), bool(ed["nozzle_on"]), 10),
            ("bed", "BED", int(ed["bed"]), bool(ed["bed_on"]), 5),
            ("chamber", "CHAMBER", int(ed["chamber"]), bool(ed["chamber_on"]), 5),
        )
        for i, (hkey, hlbl, hval, hon, step) in enumerate(heaters):
            bx = mx + 20 + i * (col_w + col_gap)
            c.round_rect(bx, hy, col_w, 86, 12, BG, AMBER_BORDER if hon else LINE)
            c.text(bx + 10, _baseline(hy + 6, 22, dim_f), hlbl, dim_f, INK_3, BG)
            self._draw_button(
                c, f"preset_ed:toggle:{hkey}", bx + col_w - 60, hy + 6, 52, 24,
                "On" if hon else "Skip", kind="primary" if hon else "default", font_name="button_note",
            )
            val_s = f"{hval} °C" if hon else "Skip"
            c.text(bx + 10, _baseline(hy + 44, 34, bf), val_s, bf, AMBER if hon else INK_3, BG, clip=bx + 90)
            self._draw_button(c, f"preset_ed:step:{hkey}:{-step}", bx + col_w - 84, hy + 42, 36, 36, "-", font_name="body_semibold")
            self._draw_button(c, f"preset_ed:step:{hkey}:{step}", bx + col_w - 44, hy + 42, 36, 36, "+", font_name="body_semibold")

        # Row 4: Saved Aux Fan speed (stored in preset gcode)
        ay = my + 248
        c.round_rect(mx + 20, ay, mw - 40, 62, 12, BG, LINE)
        c.text(mx + 32, _baseline(ay + 8, 22, dim_f), "CHAMBER AUX FAN", dim_f, INK_3, BG)
        c.text(mx + 32, _baseline(ay + 30, 22, sm), "Saved into preset G-code for UI & screen", sm, INK_2, BG, clip=mx + 332)
        aux_cur = int(ed.get("aux_fan") or 0)
        ax = mx + mw - 270
        for pct in (0, 50, 75, 100):
            on = (aux_cur == pct)
            lbl = "Off" if pct == 0 else f"{pct}%"
            c.round_rect(ax, ay + 12, 56, 38, 19, AMBER_TINT if on else SURFACE_2, AMBER if on else BUTTON_LINE)
            c.text(ax + 28 - cf.measure(lbl) / 2, _baseline(ay + 12, 38, cf), lbl, cf,
                   AMBER if on else INK, AMBER_TINT if on else SURFACE_2)
            self._btn(f"preset_ed:aux:{pct}", ax, ay + 12, 56, 38)
            ax += 62

        c.text(mx + 20, _baseline(my + 320, 22, dim_f),
               "Syncs directly to Moonraker (fluidd / uiSettings.dashboard.tempPresets).", dim_f, INK_3, SURFACE)

        # Bottom action buttons
        by = my + mh - 58
        self._draw_button(c, "preset_ed:close", mx + 20, by, 134, 46, "Cancel")
        if is_edit:
            self._draw_button(c, "preset_ed:delete", mx + 166, by, 138, 46, "Delete", icon="stop", kind="danger")
        self._draw_button(c, "preset_ed:save", mx + mw - 210, by, 190, 46, "Save preset", icon="check", kind="primary")

    def _draw_kbd_modal(self, c: Canvas) -> None:
        km = self.kbd_modal
        if not km:
            return
        self.buttons.clear()

        mx, my, mw, mh = 40, 44, 720, 396
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, AMBER)

        bf = c.font("body_semibold")
        sm = c.font("small")
        shift = bool(km.get("shift"))
        val = str(km.get("text") or "")

        c.text(mx + 20, _baseline(my + 10, 30, bf), str(km.get("title") or "Enter text"), bf, INK, SURFACE)
        self._draw_button(c, "kbd:cancel", mx + mw - 112, my + 8, 96, 34, "Cancel", font_name="chip")

        # Input preview field
        iy = my + 48
        c.round_rect(mx + 16, iy, mw - 32, 44, 10, BG, AMBER_BORDER)
        c.text(mx + 30, _baseline(iy, 44, bf), f"{val}_", bf, INK, BG, clip=mx + mw - 30)

        rows = (
            list("1234567890-"),
            list("qwertyuiop"),
            list("asdfghjkl"),
        )
        ky = my + 104
        kh = 50
        kgap = 6

        for r_idx, keys in enumerate(rows):
            kw = 57 if r_idx == 0 else (63 if r_idx == 1 else 65)
            row_w = len(keys) * kw + (len(keys) - 1) * kgap
            rx = mx + (mw - row_w) // 2
            for k in keys:
                disp = k.upper() if shift else k
                self._draw_button(c, f"kbd:ch:{k}", rx, ky, kw, kh, disp, font_name="body_semibold")
                rx += kw + kgap
            ky += kh + kgap

        # Row 4: Shift + ZXCVBNM + Del
        zkeys = list("zxcvbnm")
        sw_w, kw, del_w = 86, 63, 86
        row_w = sw_w + kgap + len(zkeys) * kw + (len(zkeys) - 1) * kgap + kgap + del_w
        rx = mx + (mw - row_w) // 2
        self._draw_button(c, "kbd:shift", rx, ky, sw_w, kh, "ABC" if shift else "abc",
                          kind="primary" if shift else "default", font_name="chip")
        rx += sw_w + kgap
        for k in zkeys:
            disp = k.upper() if shift else k
            self._draw_button(c, f"kbd:ch:{k}", rx, ky, kw, kh, disp, font_name="body_semibold")
            rx += kw + kgap
        self._draw_button(c, "kbd:del", rx, ky, del_w, kh, "Del", kind="danger", font_name="chip")
        ky += kh + 10

        # Row 5: Clear, Space, Done
        self._draw_button(c, "kbd:clear", mx + 16, ky, 116, 46, "Clear", font_name="chip")
        self._draw_button(c, "kbd:space", mx + 144, ky, 356, 46, "Space", font_name="chip")
        self._draw_button(c, "kbd:done", mx + mw - 206, ky, 190, 46, "Done", icon="check", kind="primary")

    def _selected_editor_filament(self) -> tuple[str, str, list[str]]:
        profiles = self._profiles_for_selection()
        cur_p = next((p for p in profiles if p.id == self.edit_filament_id), profiles[0] if profiles else None)
        fid = (cur_p.id if cur_p else (self.edit_filament_id or "")).strip()
        fname = (cur_p.name if cur_p else "").strip()
        if not fname:
            parts = [x for x in (self.edit_vendor, self.edit_type) if x]
            fname = " ".join(parts) or fid or "Filament"
        hex_clean = _normalize_hex(self.edit_color).lstrip("#").upper()
        colors = [hex_clean] if hex_clean else []
        return fid, fname, colors

    def _open_rfid_write_modal(self) -> None:
        idx = self.edit_slot_index
        if idx == EXTERNAL_SLOT:
            self._set_toast("RFID tag writing only works on QIDI Box slots", 2.8)
            return
        if self._is_print_busy():
            self._set_toast("Can't write RFID tags while a print is active", 3.0)
            return
        if self.state.box_busy:
            self._set_toast("Wait for the QIDI Box to finish before writing a tag", 3.0)
            return
        if "vo_box_rfid" not in self.raw_status:
            self._set_toast("VO_BOX_RFID_WRITE requires Valve Oil Box firmware", 3.2)
            return
        fid, fname, colors = self._selected_editor_filament()
        if not fid:
            self._set_toast("Pick a filament profile with a Filament ID first", 3.0)
            return
        slot_lbl = f"Box {idx // 4 + 1} · Slot {idx % 4 + 1}"
        self.rfid_write_modal = {
            "slot_idx": idx,
            "slot_lbl": slot_lbl,
            "filament_id": fid,
            "filament_name": fname,
            "colors": colors,
            "color_hex": self.edit_color,
        }
        self.dirty = True

    def _execute_rfid_write(self) -> None:
        rm = self.rfid_write_modal
        self.rfid_write_modal = None
        if not rm:
            return
        idx = int(rm["slot_idx"])
        fid = str(rm["filament_id"])
        fname = str(rm["filament_name"])
        colors = list(rm.get("colors") or [])
        cmd = f"VO_BOX_RFID_WRITE SLOT={idx} FILAMENT={fid}"
        if colors:
            cmd += f" COLORS={','.join(colors)}"
        self._start_calib(
            "rfid_write",
            f"Write RFID · {rm['slot_lbl']}",
            cmd,
            est_sec=20.0,
            can_save=False,
            extra={
                "slot_idx": idx,
                "filament_id": fid,
                "filament_name": fname,
                "colors_hex": ", ".join(f"#{c}" for c in colors),
                "stage": f"Writing {fname} ({fid}) to {rm['slot_lbl']}…",
                "pct": 15,
            },
        )

    def _draw_rfid_write_modal(self, c: Canvas) -> None:
        rm = self.rfid_write_modal
        if not rm:
            return
        self.buttons.clear()

        mx, my, mw, mh = 104, 68, 592, 344
        c.round_rect(mx - 4, my - 4, mw + 8, mh + 8, 18, BG, LINE)
        c.round_rect(mx, my, mw, mh, 16, SURFACE, AMBER)

        bf = c.font("body_semibold")
        sf = c.font("body")
        sm = c.font("small")
        dim_f = c.font("button_note")

        c.text(mx + 22, _baseline(my + 14, 28, bf), f"Write spool tag · {rm['slot_lbl']}", bf, INK, SURFACE)
        c.fill(mx + 20, my + 50, mw - 40, 1, LINE)

        c.round_rect(mx + 22, my + 66, mw - 44, 178, 12, BG, LINE)
        c.text(mx + 36, _baseline(my + 78, 22, dim_f), "FILAMENT TO WRITE", dim_f, INK_3, BG)
        c.text(mx + 36, _baseline(my + 100, 26, bf),
               _truncate(bf, f"{rm['filament_name']}  [{rm['filament_id']}]", mw - 72), bf, AMBER, BG)

        sw_x = mx + 36
        sw_y = my + 148
        draw_swatch(c, sw_x + 12, sw_y, 12, _parse_hex_color(rm.get("color_hex") or "#FFFFFF"), BG)
        cols_txt = ", ".join(f"#{col}" for col in (rm.get("colors") or [])) or "None"
        c.text(sw_x + 34, _baseline(sw_y - 12, 24, sf), f"Colors: {cols_txt}", sf, INK, BG, clip=mx + mw - 56)

        c.text(mx + 36, _baseline(my + 188, 22, sm),
               "Writes directly to the tag on the spool in this slot.", sm, INK_2, BG, clip=mx + mw - 72)
        c.text(mx + 36, _baseline(my + 212, 22, sm),
               "If needed, the Box turns the spool until the tag passes.", sm, INK_3, BG, clip=mx + mw - 72)

        self._draw_button(c, "rfid_write:cancel", mx + 22, my + mh - 64, 170, 48, "Cancel")
        self._draw_button(c, "rfid_write:confirm", mx + mw - 240, my + mh - 64, 218, 48,
                          "Write tag", icon="tag", kind="primary")

    def _draw_settings_about(self, c: Canvas) -> None:
        self._draw_topbar(c, "About & stats", back=True)
        rel = (self.vo_status or {}).get("release") or {}
        vo_ver = str(rel.get("installed") or self.vo_touchscreen_version or "Unknown")
        vo_chan = str(rel.get("channel") or "")
        vo_commit = str(rel.get("commit") or "")
        vo_str = vo_ver + (f" ({vo_chan}" + (f" · {vo_commit}" if vo_commit else "") + ")" if vo_chan else "")
        ui_ver = _short_version(self.vo_ui_version) or vo_ver
        ts_ver = _short_version(self.vo_touchscreen_version or vo_ver)
        thumb_mode = "Pillow enabled" if Image is not None else "No Pillow"
        rows = (
            ("Valve Oil", vo_str),
            ("UI & Screen", f"UI {ui_ver}  ·  Touchscreen {ts_ver}"),
            ("Moonraker", f"{self.moonraker_url} ({'connected' if self.state.connected else 'disconnected'})"),
            ("Thumbnails", f"{thumb_mode} · {len(self.state.filament_db)} filaments loaded"),
            ("Last compose", f"{self.last_compose_ms:.1f} ms  (diff {self.last_diff_ms:.1f} ms, fb {self.last_fb_ms:.1f} ms)"),
            ("Process RSS", f"{_process_rss_mb():.1f} MiB · Boxes: {self.state.box_count} · {self.last_dirty_rects} rect(s)"),
        )
        c.round_rect(MAIN_X, BODY_Y, MAIN_W, 316, 14, SURFACE, LINE)
        bf = c.font("body")
        for idx, (k, v) in enumerate(rows):
            ry = BODY_Y + 12 + idx * 50
            if idx:
                c.fill(MAIN_X + 16, ry - 6, MAIN_W - 32, 1, LINE)
            c.text(MAIN_X + 18, _baseline(ry, 36, bf), k, bf, INK_2, SURFACE)
            c.text(MAIN_X + 178, _baseline(ry, 36, bf), v, bf, INK, SURFACE, clip=MAIN_R - 18)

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
        self._draw_button(c, "firmware_restart", 36, 392, WIDTH - 72, 62, "Restart firmware",
                          icon="refresh", kind="primary")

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
<title>Valve Oil Touchscreen (Live · 800×480)</title>
<style>
  * { box-sizing: border-box; user-select: none; -webkit-user-select: none; }
  body { margin: 0; background: #05070a; color: #f0f0f0; font-family: system-ui, -apple-system, sans-serif;
         display: flex; flex-direction: column; align-items: center; justify-content: center; min-height: 100vh; gap: 14px; }
  .bar { width: 800px; display: flex; align-items: center; gap: 10px; font-size: 13px; color: #a3adba; flex-wrap: wrap; }
  .pill { background: #161c25; border: 1px solid #2b3440; border-radius: 8px; padding: 5px 10px; }
  .bezel { padding: 14px; background: #11161f; border: 1px solid #2b3440; border-radius: 16px;
           box-shadow: 0 24px 60px rgba(0,0,0,0.65); }
  #screen { width: 800px; height: 480px; display: block; border-radius: 4px; cursor: pointer; touch-action: none; }
</style>
</head>
<body>
  <div class="bar">
    <strong style="color:#f2b05a">Valve Oil Touchscreen (Live · 800×480)</strong>
    <span class="pill" id="stats">Connecting…</span>
  </div>
  <div class="bezel">
    <img id="screen" src="/frame.png" width="800" height="480" draggable="false" alt="Touchscreen canvas">
  </div>
<script>
const img = document.getElementById('screen');
const stats = document.getElementById('stats');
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

async function poll() {
  try {
    const r = await fetch('/state');
    const s = await r.json();
    stats.textContent = `${s.moonraker} · compose ${s.compose_ms.toFixed(1)} ms · diff ${s.diff_ms.toFixed(1)} ms · ` +
                        `dirty ${s.dirty_pct.toFixed(1)}% (${s.dirty_rects}) · RSS ${s.rss_mb.toFixed(1)} MiB`;
    if (s.seq !== lastSeq) {
      lastSeq = s.seq;
      img.src = `/frame.png?seq=${s.seq}`;
    }
  } catch (_) {}
}
setInterval(poll, 75);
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
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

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
                        "moonraker": app.moonraker_url,
                        "compose_ms": app.last_compose_ms,
                        "diff_ms": app.last_diff_ms,
                        "dirty_rects": app.last_dirty_rects,
                        "dirty_pct": app.last_dirty_pct,
                        "rss_mb": _process_rss_mb(),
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
            else:
                self._send(404, "text/plain", b"not found")

    server = http.server.ThreadingHTTPServer((host, port), Handler)
    print(f"Valve Oil touchscreen listening on http://{host}:{port} -> {app.moonraker_url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


# ---- Printer framebuffer loop ----------------------------------------------------------------------------------------

def run_framebuffer(app: TouchscreenApp, device: str) -> None:
    running = True

    def _stop(_sig, _frame):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, _stop)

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
        while running:
            timeout = 0.05 if app.pressed_button in ("cancel", "file_delete") else (0.25 if app.asleep else 0.20)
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
        app.backlight.set_percent(app.screen_brightness_pct)
        if touch is not None:
            touch.close()
        panel.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Valve Oil live touchscreen app.")
    parser.add_argument("--web", type=int, metavar="PORT", help="Run local browser simulator on PORT (e.g. 8766)")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address for --web (default 127.0.0.1)")
    parser.add_argument("--moonraker", default="http://127.0.0.1:7125",
                        help="Moonraker HTTP base URL (default http://127.0.0.1:7125)")
    parser.add_argument("--fb", default=update_screen.FRAMEBUFFER, help="Framebuffer device when running on printer")
    args = parser.parse_args(argv)

    app = TouchscreenApp(moonraker_url=args.moonraker)
    try:
        if args.web:
            run_web_simulator(app, args.host, args.web)
        else:
            run_framebuffer(app, args.fb)
    finally:
        app.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())