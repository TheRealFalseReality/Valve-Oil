"""One module per screen. tabs() makes each rail item's first screen."""
from __future__ import annotations

from typing import Dict

from ..app import App, Screen
from .box import BoxTab
from .control import ControlTab
from .files import Files
from .home import HomeTab


def tabs(app: App) -> Dict[str, Screen]:
    return {"home": HomeTab(), "files": Files(), "box": BoxTab(), "control": ControlTab(app)}
