"""The Settings rail item: the touchscreen itself, Valve Oil's updates, and the network, switched in the top bar. None
needs Klipper, so Settings stays open while Klipper is stopped.

The touchscreen section's switch is Valve Oil UI's (ui/src/components/settings/Touchscreen.tsx). The VO screen only
offers QIDI's app, as it is itself the other choice, and QIDI's app has no switch back, so switching back is done from
Valve Oil UI."""
from __future__ import annotations

import dataclasses
from typing import Any, Mapping, Optional

from installer.runtime.touch_canvas import INK, INK_2, PINK, SURFACE

from ..app import Context, Screen
from ..display_settings import BRIGHTNESS_STEP, SLEEP_CHOICES, DisplaySettings, clamp_brightness
from ..session import Failed
from ..system import ServiceError, blocked_text, blockers, sentence
from ..ui import LEFT, RIGHT, Painter
from . import common
from .network import Network
from .updates import Updates

TABS = (("screen", "Screen"), ("updates", "Updates"), ("network", "Network"))
WIDTH = RIGHT - LEFT
SWITCH_BLOCKED = {
    "printing": "A print is running, paused, or starting. Switch once it finishes.",
    "printer_state_unknown": "The printer didn't say whether a print is running. Try again in a moment.",
    "run_in_progress": "A Valve Oil update or uninstall is running. Switch once it finishes.",
    "installer_busy": "Valve Oil's installer is running. Switch once it finishes.",
    "check_running": "Valve Oil is checking for updates. Switch once it finishes.",
    "firmware_update_pending": "A QIDI firmware update hasn't finished. Finish it from Valve Oil's updates first.",
    "installer_missing": "Valve Oil's installer is missing from the printer.",
}
SWITCH_BODY = ("The touchscreen goes blank for a few seconds while the Valve Oil screen stops and the QIDI screen starts. "
               "To come back to the Valve Oil screen, choose it in Valve Oil UI's Settings, under Touchscreen.")
SWITCH_NOTE = ("Switching isn't possible during a print. The choice stays through restarts and updates. To come back, "
               "choose the Valve Oil screen in Valve Oil UI's Settings.")


class SettingsTab(Screen):
    nav = "settings"
    temps = False
    needs_klipper = False

    def __init__(self):
        self.screens = {"screen": Touchscreen(), "updates": Updates(), "network": Network()}
        self.current = "screen"

    def show(self, name: str) -> None:
        self.current = name

    def title(self, ctx: Context) -> str:
        return "Settings"

    def bar(self, p: Painter, ctx: Context, right: float) -> float:
        return common.segmented(p, right, [(label, (lambda chosen: lambda: self.show(chosen))(name),
                                            name == self.current) for name, label in TABS])

    def draw(self, p: Painter, ctx: Context) -> None:
        self.screens[self.current].draw(p, ctx)


def _sleep_label(minutes: int) -> str:
    return "Never" if minutes == 0 else f"{minutes} min"


class Touchscreen(Screen):
    """Brightness, sleep, and the touchscreen app."""

    needs_klipper = False

    def __init__(self):
        self.asking = False  # the switch was asked for and the status service hasn't answered
        self.error = ""

    def draw(self, p: Painter, ctx: Context) -> None:
        settings = ctx.app.display_settings()
        connected = ctx.state.connected  # the settings are kept in Moonraker's database
        self._brightness(p, ctx, settings, connected, 66)
        self._sleep(p, ctx, settings, connected, 158)
        self._switch(p, ctx, ctx.app.system.status(), 262)

    def _brightness(self, p: Painter, ctx: Context, settings: DisplaySettings, connected: bool, y: float) -> None:
        p.card(LEFT, y, WIDTH, 80)
        p.overline(LEFT + 16, y + 14, "Brightness", SURFACE)
        p.line(LEFT + 16, y + 38, 26, "How bright the touchscreen is while it's awake.", "chip", INK_2, SURFACE)
        backlight = ctx.app.backlight
        current = settings.brightness if settings.brightness is not None else (
            backlight.percent() if backlight is not None else None)
        if backlight is None or backlight.path is None or current is None:
            p.line(RIGHT - 16, y, 80, "Can't be set on this touchscreen", "chip", INK_2, SURFACE, align="right")
            return

        def to(percent: int):
            if not connected or clamp_brightness(percent) == current:
                return None
            return lambda: ctx.app.set_display(dataclasses.replace(settings, brightness=clamp_brightness(percent)))

        p.stepper(RIGHT - 16 - 240, y + 14, 240, 52, str(current), "%", to(current - BRIGHTNESS_STEP),
                  to(current + BRIGHTNESS_STEP))

    def _sleep(self, p: Painter, ctx: Context, settings: DisplaySettings, connected: bool, y: float) -> None:
        """Minutes without a touch before the screen dims to a clock."""
        p.card(LEFT, y, WIDTH, 92)
        p.overline(LEFT + 16, y + 14, "Sleep after", SURFACE)
        chips = [(_sleep_label(minutes),
                  (lambda chosen: lambda: ctx.app.set_display(dataclasses.replace(settings, sleep_minutes=chosen)))(
                      minutes) if connected else None,
                  minutes == settings.sleep_minutes) for minutes in SLEEP_CHOICES]
        p.chips(LEFT + 16, y + 38, chips, bg=SURFACE)

    def _switch(self, p: Painter, ctx: Context, status: Any, y: float) -> None:
        height = common.BOTTOM_Y + 58 - y
        p.card(LEFT, y, WIDTH, height)
        p.overline(LEFT + 16, y + 14, "Touchscreen app", SURFACE)
        screen = status.get("screen") if isinstance(status, Mapping) else None
        job = status.get("job") if isinstance(status, Mapping) else None
        job = job if isinstance(job, Mapping) and job.get("kind") == "screen" else None
        switching = self.asking or (job is not None and job.get("state") == "running")
        action = None
        if status is None:
            state, note = "Asking the printer which app is on the touchscreen…", ""
        elif isinstance(status, Failed) or not isinstance(screen, Mapping):
            state, note = "The switch isn't available.", "Valve Oil's status service isn't answering."
        else:
            switch = screen.get("switch") if isinstance(screen.get("switch"), Mapping) else {}
            allowed = bool(switch.get("allowed")) and switch.get("to") == "qidi"
            state = "Switching the touchscreen…" if switching else "The touchscreen shows the Valve Oil screen."
            note = self._note(switch, job, switching, allowed)
            if allowed and not switching:
                action = lambda: ctx.app.confirm("Use the QIDI screen?", SWITCH_BODY, "Switch",  # noqa: E731
                                                 lambda: self._ask(ctx))
        p.line(LEFT + 16, y + 38, 30, state, "body_bold", INK, SURFACE, width=WIDTH - 32)
        button_width = 260
        common.paragraph(p, LEFT + 16, y + 74, WIDTH - 48 - button_width, note, style="chip",
                         color=PINK if self.error else INK_2, bg=SURFACE, line_height=22, lines=4)
        p.button(RIGHT - 16 - button_width, y + height - 16 - 58, button_width, 58, "Use the QIDI screen", action,
                 bg=SURFACE)

    def _note(self, switch: Mapping[str, Any], job: Optional[Mapping[str, Any]], switching: bool, allowed: bool) -> str:
        if self.error:
            return self.error
        if job is not None and job.get("state") == "failed" and not switching:
            return f"The touchscreen wasn't switched: {sentence(str(job.get('message') or ''))}"
        if not allowed and not switching:
            return blocked_text(blockers(switch.get("blocked_by")), SWITCH_BLOCKED, none="Can't switch right now.",
                                other="Can't switch now: {message}.")
        return SWITCH_NOTE

    def _ask(self, ctx: Context) -> None:
        self.asking, self.error = True, ""

        def answered(_: Any, error: Optional[ServiceError]) -> None:
            self.asking = False
            if error is not None:
                self.error = (blocked_text(error.blocked_by, SWITCH_BLOCKED, none="Can't switch right now.",
                                           other="Can't switch now: {message}.") if error.blocked_by
                              else f"The touchscreen wasn't switched: {error}")

        ctx.app.system.post("screen", {"use": "qidi", "source": "screen"}, answered)
