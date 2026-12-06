"""Times, ages, and names as Valve Oil UI writes them in English (ui/src/lib/format.ts)."""
from __future__ import annotations

import math
import re
import time
from typing import Optional

from .gcode import js_round


def duration(seconds: Optional[float]) -> str:
    """fmtDuration."""
    if seconds is None or not math.isfinite(seconds) or seconds < 0:
        return "—"
    whole = js_round(seconds)
    hours, minutes = whole // 3600, whole % 3600 // 60
    if hours > 0:
        return f"{hours} h {minutes:02d} m"
    if minutes > 0:
        return f"{minutes} min"
    return f"{whole} s"


def clock(epoch: float) -> str:
    """A time of day, 24-hour, as the screen's clock shows it."""
    return time.strftime("%H:%M", time.localtime(epoch))


def eta(remaining: Optional[float], now: float) -> str:
    """fmtEta: when something `remaining` seconds away ends."""
    if remaining is None or not math.isfinite(remaining):
        return "—"
    return clock(now + remaining)


def ago(epoch: float, now: float) -> str:
    """fmtAgo."""
    elapsed = now - epoch
    if elapsed < 90:
        return "just now"
    if elapsed < 3600:
        return f"{js_round(elapsed / 60)} min ago"
    if elapsed < 86400:
        return f"{js_round(elapsed / 3600)} h ago"
    if elapsed < 86400 * 14:
        days = js_round(elapsed / 86400)
        return f"{days} day ago" if days == 1 else f"{days} days ago"
    return time.strftime("%d %b %Y", time.localtime(epoch)).lstrip("0")


def day(epoch: float, now: float) -> str:
    """A file's date in the list: today's time, Yesterday, or the day and month."""
    then, today = time.localtime(epoch), time.localtime(now)
    if (then.tm_year, then.tm_yday) == (today.tm_year, today.tm_yday):
        return "Today " + time.strftime("%H:%M", then)
    if (now - epoch) < 2 * 86400 and time.localtime(now - 86400).tm_yday == then.tm_yday:
        return "Yesterday"
    return time.strftime("%d %b", then).lstrip("0")


def display_name(path: str) -> str:
    """displayName: without folders and without .gcode or .gcode.3mf."""
    return re.sub(r"\.gcode(\.3mf)?$", "", path.split("/")[-1], flags=re.IGNORECASE)


def grams(value: Optional[float]) -> str:
    return f"{js_round(value)} g" if value else ""


def metres(millimetres: float) -> str:
    return f"{millimetres / 1000:.1f} m"
