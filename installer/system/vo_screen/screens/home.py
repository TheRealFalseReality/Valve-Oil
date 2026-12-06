"""Home: the heaters, what's loaded, and the last print, between prints. While there is a print, the Home rail item
shows the print's own screen instead: starting, printing, paused, or finished."""
from __future__ import annotations

from typing import Optional

from installer.runtime.touch_canvas import INK, INK_2, INK_3, SURFACE

from .. import box as qidi_box
from ..app import Context, Screen
from ..fmt import ago, display_name
from ..ui import LEFT, RIGHT, Painter
from . import common
from .finished import Finished
from .paused import Paused
from .print_setup import PrintSetup
from .printing import Printing
from .starting import Starting

LAST_PRINT = {"completed": "Last print, finished {ago}", "cancelled": "Last print, cancelled {ago}"}


class HomeTab(Screen):
    """The Home rail item."""

    nav = "home"

    def __init__(self):
        self.idle, self.starting, self.printing = Home(), Starting(), Printing()
        self.paused, self.finished = Paused(), Finished()

    def current(self, ctx: Context) -> Screen:
        job = ctx.job
        if job.starting:
            return self.starting
        if job.state == "printing":
            return self.printing
        if job.state == "paused":
            return self.paused
        if job.finished and job.filename:
            return self.finished
        return self.idle

    def title(self, ctx: Context) -> str:
        return self.current(ctx).title(ctx)

    def bar(self, p: Painter, ctx: Context, right: float) -> float:
        return self.current(ctx).bar(p, ctx, right)

    def draw(self, p: Painter, ctx: Context) -> None:
        self.current(ctx).draw(p, ctx)


class Home(Screen):
    temps = False  # the cards show them

    def title(self, ctx: Context) -> str:
        return "Ready to print"

    def draw(self, p: Painter, ctx: Context) -> None:
        heaters = ctx.state.model.heaters
        width = (RIGHT - LEFT - common.GAP * (len(heaters) - 1)) / max(1, len(heaters))
        for index, heater in enumerate(heaters):
            common.heater_card(p, ctx, heater, LEFT + index * (width + common.GAP), 62, width, 112,
                               lambda: _open_temperatures(ctx))
        loaded_width = (RIGHT - LEFT - common.GAP) / 2.25
        _loaded(p, ctx, LEFT, 186, loaded_width, 96)
        _last_print(p, ctx, LEFT + loaded_width + common.GAP, 186, RIGHT - LEFT - loaded_width - common.GAP, 96)
        if ctx.box is not None and ctx.box.box_count:
            _box_row(p, ctx, 294)
        buttons = [("Preheat", lambda: _open_temperatures(ctx), "normal", "bed")]
        if ctx.box is not None and ctx.box.box_count:
            buttons.append(("Load", lambda: ctx.app.switch("box"), "normal", "drop"))
        buttons.append(("Home all", ctx.do(ctx.controls.home), "normal", "home"))
        common.bottom_row(p, buttons)


def _open_temperatures(ctx: Context) -> None:
    ctx.app.switch("control")
    ctx.app.tabs["control"].show("heat")


def _loaded(p: Painter, ctx: Context, x: float, y: float, w: float, h: float) -> None:
    slot = _loaded_slot(ctx)
    p.card(x, y, w, h)
    p.swatch(qidi_box.rgb(slot.color) if slot else None, 40, x + 16, y + (h - 40) / 2, SURFACE)
    p.overline(x + 70, y + 14, "Loaded", SURFACE)
    p.line(x + 70, y + 34, 26, common.slot_name(slot), "body_bold", INK, SURFACE, width=w - 86)
    if slot is not None:
        p.line(x + 70, y + 60, 22, common.where(slot), "chip", INK_2, SURFACE, width=w - 86)


def _loaded_slot(ctx: Context) -> Optional[qidi_box.Slot]:
    if ctx.box is not None:
        return ctx.box.slot(ctx.box.loaded_slot)
    return None


def _last_print(p: Painter, ctx: Context, x: float, y: float, w: float, h: float) -> None:
    history = ctx.fetch("history:last", "server.history.list", {"limit": 1, "order": "desc"})
    jobs = history.get("jobs") if isinstance(history, dict) else None
    last = jobs[0] if isinstance(jobs, list) and jobs and isinstance(jobs[0], dict) else None
    p.card(x, y, w, h)
    if last is None:
        p.overline(x + 16, y + 20, "Ready to print", SURFACE)
        p.line(x + 16, y + 42, 26, "Send a file from your slicer.", "chip", INK_2, SURFACE, width=w - 32)
        return
    filename = str(last.get("filename") or "")
    status = str(last.get("status") or "")
    when = ago(float(last.get("end_time") or 0), ctx.now) if last.get("end_time") else ""
    note = LAST_PRINT.get(status, "Last print, failed {ago}").format(ago=when)
    exists = last.get("exists", True) is not False
    p.line(x + 16, y + 22, 28, display_name(filename), "detail_now", INK, SURFACE, width=w - 100)
    p.line(x + 16, y + 50, 24, note, "chip", INK_2, SURFACE, width=w - 100)
    p.square(x + w - 70, y + (h - 54) / 2, 54, 54, "refresh", 24,
             (lambda: ctx.app.push(PrintSetup(filename))) if exists and not ctx.job.active else None)


def _box_row(p: Painter, ctx: Context, y: float) -> None:
    """Each Box's slots as swatches, with its temperature and humidity while there is room."""
    box = ctx.box
    p.card(LEFT, y, RIGHT - LEFT, 52)
    x = LEFT + 16
    for climate in box.climates:
        if x + 52 + 4 * 32 > RIGHT - 16:
            break
        p.line(x, y, 52, f"BOX {climate.box}", "vo_overline", INK_3, SURFACE, spacing=0.5)
        x += 52
        for index in qidi_box.box_slots(climate.box):
            slot = box.slot(index)
            p.swatch(qidi_box.rgb(slot.color) if slot and slot.present else None, 26, x, y + 13, SURFACE)
            x += 32
        if climate.temperature is not None and climate.humidity is not None:
            text = f"{round(climate.temperature)} °C · {climate.humidity}%"
            if x + 8 + p.font("chip").measure(text) <= RIGHT - 16:
                x += 8 + p.line(x + 8, y, 52, text, "chip", INK_2, SURFACE)
        x += 28
    p.tap(LEFT, y, RIGHT - LEFT, 52, lambda: ctx.app.switch("box"))
