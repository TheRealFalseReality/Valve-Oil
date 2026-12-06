"""The VO screen's loop: which screen shows, the frame around it, touches, redraws, and sleep.

Each redraw records the whole frame from one snapshot of the printer's state as drawing steps, with no lock held, then
draws and writes to the panel only where its steps differ from the frame on the panel (drawing.py). Redraws that the
printer's status asks for come at most twice a second; a tap redraws at once.

Between prints, without a touch for the minutes the operator chose, the screen sleeps: the backlight dims and a still
clock is drawn, moved each minute so it doesn't mark the panel, and nothing else is drawn until then. A touch wakes it
and does nothing else. A print, running, starting, or paused, and a stopped Klipper keep it awake.
"""
from __future__ import annotations

import os
import select
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

from installer.runtime import touch_ui
from installer.runtime.touch_canvas import AMBER, BG, CRIMSON, INK, INK_2, INK_3, LINE, Canvas, load_assets, mix, wrap

from . import box as qidi_box
from . import display_settings, drawing
from .controls import Controls, Refused
from .display_settings import SLEEP_BRIGHTNESS, Backlight, DisplaySettings
from .fmt import clock
from .job import Job, read_job
from .session import State
from .ui import AMBER_TINT, HEIGHT, LEFT, RAIL, RIGHT, WIDTH, Action, Painter, Target

STATUS_REDRAW = 0.5  # seconds between redraws the printer's status asks for
TOAST_SECONDS = 4.0
TAP_SLOP = 8


@dataclass
class Context:
    """What a screen draws from: one snapshot of the printer, and the app to act through."""

    state: State
    job: Job
    box: Optional[qidi_box.BoxState]
    app: "App"
    now: float

    @property
    def controls(self) -> Controls:
        return self.app.controls

    def do(self, action: Callable, *args) -> Action:
        """A tap's action: `action(state, *args)`, with a refusal shown as a message."""
        return lambda: self.app.act(lambda: action(self.state, *args))

    def fetch(self, key: str, method: str, params: Optional[dict] = None):
        return self.app.session.fetch(key, method, params)


class Screen:
    """A screen: the rail item it lights, its title, and what it draws in the main area."""

    nav = "home"
    temps = True  # the top bar shows the heaters' temperatures
    needs_klipper = True  # while Klipper isn't ready, the Klipper screen shows instead

    def title(self, ctx: Context) -> str:
        return ""

    def bar(self, p: Painter, ctx: Context, right: float) -> float:
        """What the top bar shows left of the clock, drawn right to left from `right`; where it starts."""
        return _temps(p, ctx, right) if self.temps and ctx.state.ready else right

    def draw(self, p: Painter, ctx: Context) -> None:
        raise NotImplementedError


@dataclass
class Toast:
    text: str
    until: float


@dataclass
class Frame:
    """A frame's drawing steps and taps; once painted, its pixels and the boxes that changed from the frame before."""

    steps: List[drawing.Step]
    targets: List[Target] = field(default_factory=list)
    canvas: Optional[Canvas] = None
    changed: List[drawing.Box] = field(default_factory=list)

    def paint(self, previous: Optional["Frame"]) -> None:
        """Draw this frame over the previous one's pixels, which it takes, only where the steps differ."""
        if previous is None or previous.canvas is None:
            self.canvas = drawing.full_frame(self.steps, load_assets(), WIDTH, HEIGHT)
            self.changed = [(0, 0, WIDTH, HEIGHT)]
            return
        self.canvas, previous.canvas = previous.canvas, None
        self.changed = drawing.redraw(self.canvas, previous.steps, self.steps)

    def image(self) -> Canvas:
        """The whole frame drawn, as for a preview or a test."""
        if self.canvas is None:
            self.paint(None)
        return self.canvas


class UnsupportedPanel(OSError):
    """A panel the VO screen doesn't draw for. Retrying can't help, so the VO screen exits with UNSUPPORTED_PANEL."""


# The exit status for UnsupportedPanel; vo-screen.service (installer/runtime/vo_screen_service.py) doesn't restart on
# it and hands the touchscreen to QIDI's app at once.
UNSUPPORTED_PANEL = 78


class App:
    """`session` is the printer (session.Session) and `system` Valve Oil's status service (system.StatusService).
    `tabs` makes each rail item's first screen, and "klipper", shown instead of a screen that needs Klipper while it
    isn't ready. `backlight` is the panel's, or None. `wake` asks the loop to redraw, from any thread."""

    def __init__(self, session, system, tabs: Callable[["App"], Dict[str, Screen]], *,
                 backlight: Optional[Backlight] = None, clock_now: Callable[[], float] = time.time,
                 monotonic: Callable[[], float] = time.monotonic, wake: Callable[[], None] = lambda: None):
        self.session, self.system, self.backlight = session, system, backlight
        self.controls = Controls(session, self.toast)
        self.now, self.monotonic, self.wake = clock_now, monotonic, wake
        self._toasts_lock = threading.Lock()  # Moonraker's failures arrive on its connection's thread
        self.tabs = tabs(self)
        self.tab = "home"
        self.stack: List[Screen] = []
        self.toasts: List[Toast] = []
        self.frame: Optional[Frame] = None
        self._lists: tuple = (None, None, qidi_box.Lists())  # the texts read, and what they parse to
        self._display: Optional[DisplaySettings] = None  # what this screen last saved, until a save fails
        self.asleep = False
        self.last_touch = monotonic()
        self._awake_brightness: Optional[int] = None  # the backlight's own level before a sleep, when none is chosen

    # ---- navigation ----

    @property
    def screen(self) -> Screen:
        return self.stack[-1] if self.stack else self.tabs[self.tab]

    def switch(self, tab: str) -> None:
        self.tab, self.stack = tab, []

    def push(self, screen: Screen) -> None:
        self.stack.append(screen)

    def back(self) -> None:
        if self.stack:
            self.stack.pop()

    def toast(self, text: str) -> None:
        """Show a message for a few seconds, such as why an action was refused or Moonraker's error."""
        with self._toasts_lock:
            self.toasts = [toast for toast in self.toasts if toast.text != text][-1:] + [
                Toast(text, self.monotonic() + TOAST_SECONDS)]
        self.wake()

    def act(self, action: Callable[[], None]) -> None:
        try:
            action()
        except Refused as refusal:
            self.toast(str(refusal))

    def confirm(self, title: str, body: str, label: str, action: Action, *, keep: str = "Back") -> None:
        """Ask first, as Valve Oil UI's confirm dialogs do; `action` runs only on the confirming tap."""
        self.push(Confirm(title, body, label, action, keep))

    # ---- the display's own settings ----

    def display_settings(self) -> DisplaySettings:
        """The brightness and sleep chosen: as last saved here, or as Moonraker's database holds them."""
        if self._display is not None:
            return self._display
        return display_settings.read(self.session.fetch(
            display_settings.FETCH_KEY, "server.database.get_item",
            {"namespace": display_settings.NAMESPACE, "key": display_settings.KEY}))

    def set_display(self, settings: DisplaySettings) -> None:
        """Use `settings` now and save them; a failed save says so and goes back to what is saved."""
        self._display = settings

        def saved(_: object, error: Optional[Exception]) -> None:
            if error is not None:
                self._display = None
                self.toast(f"The screen settings weren't saved: {error}")

        display_settings.save(self.session, settings, saved)

    def apply_display(self) -> None:
        """Set the backlight: dim while asleep, else the chosen brightness or what it was before the sleep."""
        if self.backlight is None:
            return
        brightness = self.display_settings().brightness
        if self.asleep:
            if self._awake_brightness is None:
                self._awake_brightness = brightness if brightness is not None else self.backlight.percent()
            self.backlight.set_percent(SLEEP_BRIGHTNESS)
            return
        level = brightness if brightness is not None else self._awake_brightness
        self._awake_brightness = None
        if level is not None:
            self.backlight.set_percent(level)

    # ---- sleep ----

    def update_sleep(self, state: State) -> bool:
        """Sleep once the chosen minutes pass without a touch between prints, and wake for a print or a stopped
        Klipper; whether that changed."""
        was = self.asleep
        if keeps_awake(state):
            self.asleep, self.last_touch = False, self.monotonic()
        elif not self.asleep:
            until = self.sleep_in()
            self.asleep = until is not None and until <= 0
        return self.asleep != was

    def sleep_in(self) -> Optional[float]:
        """Seconds until the screen sleeps, or None when it is asleep or never sleeps."""
        minutes = self.display_settings().sleep_minutes
        if self.asleep or minutes <= 0:
            return None
        return self.last_touch + minutes * 60 - self.monotonic()

    def touched(self) -> bool:
        """A touch: it wakes a sleeping screen and then does nothing else; whether it woke it."""
        self.last_touch = self.monotonic()
        woke, self.asleep = self.asleep, False
        return woke

    # ---- composing ----

    def context(self, state: State) -> Context:
        job = read_job(state.status)
        box = None
        if state.ready and (qidi_box.box_count_of(state.status) > 0 or state.model.box_controller):
            box = qidi_box.derive(state.status, state.model, self.box_lists(state), klippy_ready=True)
        return Context(state, job, box, self, self.now())

    def box_lists(self, state: State) -> qidi_box.Lists:
        """QIDI's filament lists, read through Moonraker's file API once per Klipper start, and parsed only when
        what was read changes."""
        legacy = self.session.fetch_file("lists:legacy", "config", qidi_box.LEGACY_LIST_PATH)
        database = None
        if state.model is not None and state.model.box_controller:
            database = self.session.fetch_file("lists:database", "config", qidi_box.DATABASE_PATH)
        legacy = legacy if isinstance(legacy, str) else None
        database = database if isinstance(database, str) else None
        if (legacy, database) != self._lists[:2]:
            parsed = qidi_box.Lists(qidi_box.parse_filament_list(legacy) if legacy is not None else None,
                                    qidi_box.parse_filament_database(database) if database is not None else None)
            self._lists = (legacy, database, parsed)
        return self._lists[2]

    def compose(self, state: State) -> Frame:
        recorder = drawing.Recorder(load_assets(), WIDTH, HEIGHT)
        p = Painter(recorder)
        if self.asleep:
            _sleeping(p, self.now())
            return Frame(recorder.steps)
        ctx = self.context(state)
        screen = self.screen
        if not state.ready and screen.needs_klipper:
            screen = self.tabs["klipper"]
        _rail(p, self, ctx)
        _top_bar(p, self, screen, ctx)
        screen.draw(p, ctx)
        self._draw_toast(p)
        return Frame(recorder.steps, p.targets)

    def _draw_toast(self, p: Painter) -> None:
        now = self.monotonic()
        with self._toasts_lock:
            self.toasts = [toast for toast in self.toasts if toast.until > now]
            if not self.toasts:
                return
            text = self.toasts[-1].text
        width = min(RIGHT - LEFT, p.font("body").measure(text) + 40)
        x, y = LEFT + (RIGHT - LEFT - width) / 2, 340
        fill = mix(CRIMSON, BG, 0.25)
        p.card(x, y, width, 48, fill=fill, border=CRIMSON, radius=12)
        p.line(x + width / 2, y, 48, text, "body", INK, fill, width=width - 32, align="center")

    def next_toast_change(self) -> Optional[float]:
        with self._toasts_lock:
            return min((toast.until for toast in self.toasts), default=None)

    # ---- touches ----

    def target_at(self, x: int, y: int) -> Optional[int]:
        if self.frame is None:
            return None
        return touch_ui.hit({index: [target.rect] for index, target in enumerate(self.frame.targets)}, x, y, TAP_SLOP)

    def tapped(self, index: int) -> None:
        if self.frame is not None and 0 <= index < len(self.frame.targets):
            self.frame.targets[index].action()


class Confirm(Screen):
    """A question before an action that can't be undone, such as cancelling a print."""

    temps = False
    needs_klipper = False  # an answer asked for stays, whatever Klipper does meanwhile

    def __init__(self, title: str, body: str, label: str, action: Action, keep: str):
        self._title, self.body, self.label, self.action, self.keep = title, body, label, action, keep

    def title(self, ctx: Context) -> str:
        return self._title

    def draw(self, p: Painter, ctx: Context) -> None:
        font = p.font("body")
        for index, line in enumerate(wrap([(self.body, font, INK_2, 0.0)], RIGHT - LEFT)):
            for offset, text, line_font, color, spacing in line:
                p.c.text(LEFT + offset, 90 + index * 26, text, line_font, color, BG, spacing)

        def confirmed() -> None:
            ctx.app.back()
            self.action()

        y = HEIGHT - 16 - 58
        p.button(LEFT, y, 220, 58, self.keep, ctx.app.back)
        p.button(RIGHT - 300, y, 300, 58, self.label, lambda: ctx.app.act(confirmed), kind="danger")


# ---- the frame ----------------------------------------------------------------------------------------------------

NAV = (("home", "Home", "home"), ("files", "Files", "files"), ("box", "Box", "box"), ("control", "Control", "move"),
       ("settings", "Settings", "settings"))


def _rail(p: Painter, app: App, ctx: Context) -> None:
    p.c.fill(RAIL - 1, 0, 1, HEIGHT, LINE)
    p.c.sprite("mark", (RAIL - 21) // 2, 10)
    y = 58
    for tab, label, icon in NAV:
        if tab == "box" and ctx.box is None:
            continue
        on = app.screen.nav == tab
        fill = AMBER_TINT if on else BG
        if on:
            p.c.round_rect(7, y, 66, 66, 14, fill)
        color = AMBER if on else INK_3
        p.icon(icon, 26, 27, y + 9, color, fill)
        p.line(40, y + 40, 18, label, "vo_nav", color, fill, align="center")
        p.tap(0, y, RAIL, 66, (lambda chosen: lambda: app.switch(chosen))(tab))
        y += 70


def _top_bar(p: Painter, app: App, screen: Screen, ctx: Context) -> None:
    x = LEFT
    if app.stack:
        p.square(x, 11, 42, 42, "left", 24, app.back, bg=BG)
        x += 52
    right = screen.bar(p, ctx, RIGHT - p.line(RIGHT, 12, 40, clock(ctx.now), "chip", INK_2, BG, align="right") - 14)
    p.line(x, 12, 40, screen.title(ctx), "title_small", INK, BG, width=right - x - 10)


def _temps(p: Painter, ctx: Context, right: float) -> float:
    """The heaters' temperatures, right to left from `right`; amber while a heater has a target."""
    for heater in reversed(ctx.state.model.heaters):
        status = ctx.state.status.get(heater.obj, {})
        temperature = status.get("temperature")
        text = f"{round(temperature)}°" if isinstance(temperature, (int, float)) else "—"
        color = AMBER if (status.get("target") or 0) > 0 else INK_2
        width = p.font("chip").measure(text)
        p.line(right - width, 12, 40, text, "chip", color, BG)
        p.icon(heater.icon, 18, right - width - 23, 23, color if color == AMBER else INK_3, BG)
        right -= width + 23 + 14
    return right


# Moonraker's klippy_state values for a Klipper that stopped and waits for a restart.
KLIPPER_STOPPED = frozenset({"shutdown", "error"})


def keeps_awake(state: State) -> bool:
    """A print, running, starting, or paused, or a stopped Klipper: the screen sleeps only while the printer is idle."""
    stopped = state.connected and state.klippy in KLIPPER_STOPPED
    return stopped or read_job(state.status).active


def _sleeping(p: Painter, now: float) -> None:
    """The clock, at a place that changes each minute."""
    minute = int(now // 60)
    x, y = 120 + minute * 67 % 420, 90 + minute * 41 % 280
    p.c.sprite("mark", x, y + 22)
    p.line(x + 36, y, 84, clock(now), "vo_big", INK_3, BG)


# ---- the panel ----------------------------------------------------------------------------------------------------

class Display:
    """The framebuffer and the touchscreen, opened as touch_ui.open() opens them."""

    def __init__(self, panel: touch_ui.Panel, touch: touch_ui.Touch):
        self.panel, self.touch = panel, touch

    @classmethod
    def open(cls) -> "Display":
        """A panel of a size the VO screen doesn't draw for fails, so QIDI's app takes the screen instead."""
        panel = touch_ui.Panel.open()
        if panel.geometry.upright != (WIDTH, HEIGHT):
            panel.close()
            raise UnsupportedPanel(f"the VO screen draws for an 800x480 panel, not {panel.geometry.upright[0]}x"
                          f"{panel.geometry.upright[1]}")
        path = touch_ui.find_touchscreen()
        if path is None:
            panel.close()
            raise OSError("no touchscreen input device found")
        return cls(panel, touch_ui.Touch(path, panel.geometry))

    def show(self, frame: Frame) -> None:
        """Write what the painted frame changed."""
        for left, top, right, bottom in frame.changed:
            self.panel.write(frame.canvas, left, top, right - left, bottom - top)

    def close(self) -> None:
        self.touch.close()
        self.panel.close()


def run(app: App, display: Display, wake_fd: int) -> None:
    """Draw and take touches until the process is stopped. `wake_fd` is readable when the printer's state changed."""
    pressed: Optional[int] = None
    dirty, last_draw, minute = True, 0.0, -1
    while True:
        now = app.monotonic()
        state = app.session.state()
        if app.update_sleep(state):
            dirty, last_draw = True, 0.0
        due = last_draw + STATUS_REDRAW
        if dirty and now >= due:
            frame = app.compose(state)
            frame.paint(app.frame)
            display.show(frame)
            app.frame, dirty, last_draw, minute = frame, False, now, int(app.now() // 60)
            app.apply_display()
        ready, _, _ = select.select([display.touch.fd, wake_fd], [], [], _timeout(app, now, due if dirty else None))
        if wake_fd in ready:
            os.read(wake_fd, 4096)
            dirty = dirty or not app.asleep  # asleep, only the minute redraws
        if display.touch.fd in ready:
            for action, x, y in display.touch.events():
                if action == "press" and app.touched():
                    pressed, dirty, last_draw = None, True, 0.0
                    continue
                target = app.target_at(x, y)
                if action == "press":
                    pressed = target
                elif pressed is not None and target == pressed:
                    pressed = None
                    app.tapped(target)
                    dirty, last_draw = True, 0.0
                else:
                    pressed = None
        toast = app.next_toast_change()
        if (toast is not None and app.monotonic() >= toast) or int(app.now() // 60) != minute:
            dirty = True


def _timeout(app: App, now: float, due: Optional[float]) -> float:
    """Until the next redraw that is due, the next toast to leave, the clock's next minute, or sleep."""
    wall = app.now()
    deadlines = [60 - wall % 60]
    if due is not None:
        deadlines.append(max(0.0, due - now))
    sleep = app.sleep_in()
    if sleep is not None:
        deadlines.append(max(0.0, sleep))
    toast = app.next_toast_change()
    if toast is not None:
        deadlines.append(max(0.0, toast - now))
    return min(deadlines)

