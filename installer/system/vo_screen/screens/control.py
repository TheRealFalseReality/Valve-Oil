"""The Control rail item: Move, Heat, and Fans, switched in the top bar."""
from __future__ import annotations

from ..app import App, Context, Screen
from ..ui import Painter
from . import common
from .fans import Fans
from .move import Move
from .temperatures import Temperatures

TABS = (("move", "Move"), ("heat", "Heat"), ("fans", "Fans"))


class ControlTab(Screen):
    nav = "control"
    temps = False

    def __init__(self, app: App):
        self.app = app
        self.screens = {"move": Move(), "heat": Temperatures(), "fans": Fans()}
        self.current = "move"

    def show(self, name: str) -> None:
        self.current = name
        if name == "heat":
            self.app.session.forget("presets")  # Valve Oil UI or Fluidd may have changed them

    def title(self, ctx: Context) -> str:
        return self.screens[self.current].title(ctx)

    def bar(self, p: Painter, ctx: Context, right: float) -> float:
        return common.segmented(p, right, [(label, (lambda chosen: lambda: self.show(chosen))(name),
                                            name == self.current) for name, label in TABS])

    def draw(self, p: Painter, ctx: Context) -> None:
        self.screens[self.current].draw(p, ctx)
