"""What the VO screen shows while Klipper isn't ready: why, in Klipper's own words, and the restarts, as Valve Oil UI's
KlippyStrip (ui/src/App.tsx) offers them. Valve Oil stops and restarts Klipper itself while it updates, so the restarts
aren't offered then, and the update's progress is shown instead."""
from __future__ import annotations

from typing import Any, Mapping

from installer.runtime.touch_canvas import AMBER, BG, INK_2

from ..app import Context, Screen
from ..ui import LEFT, RIGHT, Painter
from . import common

TITLES = {"startup": "Klipper is starting…", "shutdown": "Klipper stopped", "error": "Klipper reported an error"}
MESSAGE_LINES = 9


def updating(status: Any) -> bool:
    """The status service says an update or uninstall is running."""
    return isinstance(status, Mapping) and bool(status.get("busy"))


class KlipperStopped(Screen):
    temps = False

    def title(self, ctx: Context) -> str:
        if not ctx.state.connected:
            return "Connecting to Moonraker…"
        if ctx.state.klippy == "ready":  # Klipper is ready and its objects are being read
            return TITLES["startup"]
        return TITLES.get(ctx.state.klippy, "Klipper isn't running")

    def draw(self, p: Painter, ctx: Context) -> None:
        status = ctx.app.system.status()
        top = 70.0
        if updating(status):
            run = status.get("run") if isinstance(status.get("run"), Mapping) else {}
            p.line(LEFT, top, 30, "Valve Oil is updating the printer.", "body_bold", AMBER, BG, width=RIGHT - LEFT)
            top += 34
            step = str(run.get("step_label") or "")
            if step:
                p.line(LEFT, top, 30, step, "body", INK_2, BG, width=RIGHT - LEFT)
                top += 34
            p.line(LEFT, top, 30, "Don't turn the printer off until it finishes.", "body", INK_2, BG,
                   width=RIGHT - LEFT)
            return
        message = "\n".join(line.strip() for line in ctx.state.message.splitlines() if line.strip())
        if message:
            for paragraph in message.split("\n"):
                top = common.paragraph(p, LEFT, top, RIGHT - LEFT, paragraph, lines=MESSAGE_LINES) + 4
                if top > common.BOTTOM_Y - 40:
                    break
        if ctx.state.connected and ctx.state.klippy not in ("startup", "ready"):
            common.bottom_row(p, [
                ("Restart Klipper", ctx.do(ctx.controls.restart_klipper), "normal", "refresh"),
                ("Firmware restart", ctx.do(ctx.controls.firmware_restart), "primary", "refresh"),
            ])
