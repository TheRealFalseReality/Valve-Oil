"""One module per screen. tabs() makes each rail item's first screen, and the Klipper screen."""
from __future__ import annotations

from typing import Dict

from ..app import App, Screen
from .box import BoxTab
from .control import ControlTab
from .files import Files
from .home import HomeTab
from .klipper import KlipperStopped
from .settings import SettingsTab


def tabs(app: App) -> Dict[str, Screen]:
    return {"home": HomeTab(), "files": Files(), "box": BoxTab(), "control": ControlTab(app),
            "settings": SettingsTab(), "klipper": KlipperStopped()}
