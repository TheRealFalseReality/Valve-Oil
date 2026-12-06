"""The VO screen's own settings, its brightness and when it sleeps, and the backlight they set.

They are kept in Moonraker's database in Valve Oil UI's namespace (ui/src/state/database.ts), so they survive the
VO screen's restarts and updates and every UI reads the same ones. The backlight's brightness file is the panel's,
which the video group may write (vo_screen_service.BACKLIGHT_RULE_CONTENT).
"""
from __future__ import annotations

import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

NAMESPACE = "valve_oil_ui"
KEY = "screen"
FETCH_KEY = "db:screen"
BRIGHTNESS_STEP = 10
MIN_BRIGHTNESS = 10  # never dark enough to look off
SLEEP_BRIGHTNESS = MIN_BRIGHTNESS
SLEEP_CHOICES = (1, 5, 10, 30, 0)  # minutes without a touch; 0 never
DEFAULT_SLEEP = 5
BACKLIGHT_ROOT = Path("/sys/class/backlight")

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class DisplaySettings:
    brightness: Optional[int] = None  # percent; None leaves the backlight as it is
    sleep_minutes: int = DEFAULT_SLEEP


def read(value: Any) -> DisplaySettings:
    """The settings from server.database.get_item's answer; the defaults for what is missing or not understood."""
    item = value.get("value") if isinstance(value, Mapping) else None
    if not isinstance(item, Mapping):
        return DisplaySettings()
    brightness = item.get("brightness")
    sleep = item.get("sleep_minutes")
    return DisplaySettings(
        brightness=clamp_brightness(brightness) if _number(brightness) else None,
        sleep_minutes=int(sleep) if _number(sleep) and int(sleep) in SLEEP_CHOICES else DEFAULT_SLEEP)


def save(session, settings: DisplaySettings, done: Callable[[Any, Optional[Exception]], None]) -> None:
    """Write the settings to Moonraker's database; `done` gets Moonraker's answer."""
    def saved(result: Any, error: Optional[Exception]) -> None:
        session.forget(FETCH_KEY)
        done(result, error)

    session.rpc("server.database.post_item", {"namespace": NAMESPACE, "key": KEY, "value": asdict(settings)}, saved)


def clamp_brightness(percent: float) -> int:
    return int(min(100, max(MIN_BRIGHTNESS, round(percent))))


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Backlight:
    """The panel's backlight, in percent of its maximum. Without one, or without the right to set it, it does
    nothing."""

    def __init__(self, root: Path = BACKLIGHT_ROOT):
        self.path: Optional[Path] = None
        self.maximum = 0
        try:
            devices = sorted(root.iterdir())
        except OSError:
            devices = []
        for device in devices:
            try:
                maximum = int((device / "max_brightness").read_text().strip())
            except (OSError, ValueError):
                continue
            if maximum > 0 and (device / "brightness").exists():
                self.path, self.maximum = device / "brightness", maximum
                break
        self._written: Optional[int] = None

    def percent(self) -> Optional[int]:
        if self.path is None:
            return None
        try:
            return round(int(self.path.read_text().strip()) * 100 / self.maximum)
        except (OSError, ValueError):
            return None

    def set_percent(self, percent: int) -> None:
        if self.path is None or percent == self._written:
            return
        raw = max(1, round(self.maximum * percent / 100))
        try:
            self.path.write_text(f"{raw}\n")
        except OSError as exc:
            LOG.warning("The backlight couldn't be set: %s", exc)
            return
        self._written = percent
