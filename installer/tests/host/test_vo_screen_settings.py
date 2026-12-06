"""The VO screen's Settings, Klipper-stopped screen, and sleep (installer/system/vo_screen/): system actions go through
Valve Oil's status service as Valve Oil UI's do, the screen's own settings are kept in Moonraker's database, and the
VO screen starts no process of its own."""
from __future__ import annotations

import ast
import dataclasses
import io
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any, List

from installer.system.vo_screen import display_settings, updates
from installer.system.vo_screen.app import App, Confirm, keeps_awake
from installer.system.vo_screen.display_settings import Backlight, DisplaySettings
from installer.system.vo_screen.job import read_job
from installer.system.vo_screen.screens import tabs
from installer.system.vo_screen.screens.klipper import KlipperStopped
from installer.system.vo_screen.screens.network import bars, band, networks
from installer.system.vo_screen.screens.settings import Touchscreen
from installer.system.vo_screen.screens.updates import Uninstall
from installer.system.vo_screen.session import Failed
from installer.system.vo_screen.system import (POLL_BUSY, POLL_IDLE, Blocker, ServiceError, StatusService,
                                               blocked_text)
from installer.system.vo_screen.ui import RIGHT
from installer.tests.host.test_vo_screen import FakeSession, FakeSystem, state

PACKAGE = Path(__file__).resolve().parents[2] / "system" / "vo_screen"
SWITCH_ALLOWED = {"screen": {"selected": "valve_oil", "running": "valve_oil",
                             "switch": {"to": "qidi", "allowed": True, "blocked_by": []}}}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def make_app(current=None, session=None, system=None, **kwargs) -> App:
    current = current or state()
    return App(session or FakeSession(current), system or FakeSystem(), tabs, clock_now=lambda: 0.0,
               monotonic=kwargs.pop("monotonic", lambda: 0.0), **kwargs)


def tap(app: App, current, x: float, y: float) -> None:
    app.frame = app.compose(current)
    target = app.target_at(round(x), round(y))
    if target is None:
        raise AssertionError(f"nothing to tap at {x}, {y}")
    app.tapped(target)


# ---- the status service ---------------------------------------------------------------------------------------------

class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        self.close()


class FakeService:
    """urlopen for the status service: answers by path, every request recorded."""

    def __init__(self, answers):
        self.answers = answers
        self.requests: List[Any] = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        code, body = self.answers[request.full_url.rsplit("/api/", 1)[1]]
        raw = json.dumps(body).encode()
        if code >= 400:
            raise urllib.error.HTTPError(request.full_url, code, "", {}, io.BytesIO(raw))
        return Response(raw)


class StatusServiceTest(unittest.TestCase):
    def test_a_reading_is_polled_only_while_a_screen_shows_it(self):
        clock = Clock()
        service = FakeService({"status": (200, {"busy": False})})
        system = StatusService(on_change=lambda: None, urlopen=service, monotonic=clock)
        self.assertIsNone(system.poll_once())
        self.assertEqual(service.requests, [])
        self.assertIsNone(system.status())
        self.assertEqual(system.poll_once(), POLL_IDLE)
        self.assertEqual(system.status(), {"busy": False})
        clock.now = 60.0  # nobody asked since
        self.assertIsNone(system.poll_once())
        self.assertEqual(len(service.requests), 1)

    def test_a_running_update_is_polled_more_often(self):
        system = StatusService(on_change=lambda: None, urlopen=FakeService({"status": (200, {"busy": True})}),
                               monotonic=Clock())
        system.status()
        self.assertEqual(system.poll_once(), POLL_BUSY)

    def test_a_service_that_does_not_answer_is_failed(self):
        def down(request, timeout=None):
            raise OSError("connection refused")

        system = StatusService(on_change=lambda: None, urlopen=down, monotonic=Clock())
        system.status()
        system.poll_once()
        self.assertIsInstance(system.status(), Failed)

    def test_an_action_is_posted_as_valve_oil_ui_posts_it_and_a_refusal_keeps_its_reasons(self):
        blocked = [{"code": "printing", "message": "a print is running"}]
        service = FakeService({"screen": (409, {"error": "can't switch", "blocked_by": blocked}),
                               "status": (200, {})})
        system = StatusService(on_change=lambda: None, urlopen=service, monotonic=Clock())
        answers: List[Any] = []
        system._post("screen", {"use": "qidi", "source": "screen"}, lambda answer, error: answers.append(error))
        request = service.requests[0]
        self.assertEqual((request.get_method(), request.get_header("X-valve-oil")), ("POST", "status"))
        self.assertEqual(json.loads(request.data), {"use": "qidi", "source": "screen"})
        self.assertIsInstance(answers[0], ServiceError)
        self.assertEqual(answers[0].blocked_by, (Blocker("printing", "a print is running"),))

    def test_reasons_are_worded_or_shown_as_the_printer_says_them(self):
        reasons = (Blocker("printing", ""), Blocker("recovery_required", "run ./install.sh first"),
                   Blocker("odd", "something else"))
        self.assertEqual(blocked_text(reasons, {"printing": "Not while printing."}),
                         "Not while printing. Run ./install.sh first. Not available now: something else.")


# ---- Klipper stopped ------------------------------------------------------------------------------------------------

class KlipperStoppedTest(unittest.TestCase):
    def stopped(self):
        return dataclasses.replace(state(), klippy="shutdown", message="MCU 'mcu' shutdown: Timer too close")

    def test_a_stopped_klipper_shows_its_reason_and_the_restarts(self):
        current = self.stopped()
        session = FakeSession(current)
        app = make_app(current, session)
        self.assertEqual(KlipperStopped().title(app.context(current)), "Klipper stopped")
        tap(app, current, RIGHT - 40, 440)
        self.assertEqual(session.calls, [("printer.firmware_restart", None)])

    def test_no_restart_is_offered_while_valve_oil_updates(self):
        current = self.stopped()
        session = FakeSession(current)
        app = make_app(current, session, FakeSystem({"status": {"busy": True, "run": {"step_label": "Installing"}}}))
        with self.assertRaises(AssertionError):
            tap(app, current, RIGHT - 40, 440)
        self.assertEqual(session.calls, [])

    def test_settings_stay_open_while_klipper_is_stopped(self):
        current = self.stopped()
        app = make_app(current)
        app.switch("settings")
        tap(app, current, 700, 32)  # the Network tab
        self.assertEqual(app.tabs["settings"].current, "network")


# ---- settings -------------------------------------------------------------------------------------------------------

class TouchscreenSwitchTest(unittest.TestCase):
    def test_the_switch_asks_first_then_posts_valve_oil_ui_s_request(self):
        system = FakeSystem({"status": SWITCH_ALLOWED})
        app = make_app(system=system)
        app.switch("settings")
        tap(app, state(), RIGHT - 60, 440)
        self.assertEqual(system.posted, [])  # an accidental tap leaves the screen as it is
        self.assertIsInstance(app.screen, Confirm)
        app.screen.action()
        self.assertEqual(system.posted, [("screen", {"use": "qidi", "source": "screen"})])

    def test_a_blocked_switch_is_not_offered_and_says_why(self):
        blocked = {"screen": {"switch": {"to": "qidi", "allowed": False,
                                         "blocked_by": [{"code": "printing", "message": "a print is running"}]}}}
        app = make_app(system=FakeSystem({"status": blocked}))
        app.switch("settings")
        with self.assertRaises(AssertionError):
            tap(app, state(), RIGHT - 60, 440)

    def test_a_refusal_is_shown(self):
        refusal = ServiceError("refused", (Blocker("installer_busy", ""),))
        system = FakeSystem({"status": SWITCH_ALLOWED}, {"screen": refusal})
        screen = Touchscreen()
        app = make_app(system=system)
        screen._ask(app.context(state()))
        self.assertIn("installer is running", screen.error)
        self.assertFalse(screen.asking)


class UpdatesTest(unittest.TestCase):
    def test_uninstall_undoes_the_optimizations_unless_asked_not_to(self):
        system = FakeSystem({"status": {"uninstall": {"allowed": True, "blocked_by": []}}})
        app = make_app(system=system)
        for undo, keep in ((True, False), (False, True)):
            screen = Uninstall()
            screen.undo_optimizations = undo
            screen._ask(app.context(state()))
            self.assertEqual(system.posted[-1], ("uninstall", {"keep_system_optimizations": keep}))
            self.assertTrue(screen.started)

    def test_the_update_shown_is_the_run_or_update_now_s_job_until_the_run_is_recorded(self):
        job = {"id": "j1", "kind": "update_now", "state": "failed", "started_at": "2026-12-06T10:00:00Z",
               "message": "lock held"}
        older_run = {"id": "r0", "kind": "automatic", "state": "succeeded", "started_at": "2026-12-05T10:00:00Z"}
        shown = updates.update({"job": job, "run": older_run, "busy": False})
        self.assertEqual((shown.kind, shown.state, shown.message), ("update_now", "failed", "lock held"))
        run = {**older_run, "id": "r1", "kind": "update_now", "state": "running", "step_label": "Installing",
               "started_at": "2026-12-06T10:00:05Z"}
        shown = updates.update({"job": {**job, "run_id": "r1"}, "run": run, "busy": True})
        self.assertEqual((shown.state, shown.step), ("running", "Installing"))
        self.assertIsNone(updates.update({"job": {"kind": "screen", "state": "failed"}, "run": None}))

    def test_update_now_is_offered_for_what_is_waiting_and_blocked_while_busy(self):
        status = {"pending": [{"kind": "release", "version": "26.12.12.1", "current": "26.12.06.1"}], "busy": True,
                  "update_now": {"allowed": True, "blocked_by": []}}
        now = updates.update_now(status, None)
        self.assertTrue(now.offered)
        self.assertFalse(now.allowed)
        self.assertEqual(now.blocked_by[0].code, "run_in_progress")
        self.assertEqual(updates.waiting(status), ["Valve Oil 26.12.12.1 (this printer has 26.12.06.1)"])
        self.assertIn("26.12.12.1", updates.confirm_text(status, now))


class NetworkTest(unittest.TestCase):
    def test_networks_read_as_valve_oil_ui_reads_them(self):
        self.assertEqual([bars(level) for level in (-50, -60, -70, -80, -90, None)], [4, 3, 2, 1, 0, 0])
        self.assertEqual([band(frequency) for frequency in (2437, 5180, 5955, None)], ["2.4", "5", "6", None])
        found = networks({"networks": [{"ssid": "B", "signal": -40}, {"ssid": "", "signal": -30},
                                       {"ssid": "A", "signal": -70, "current": True}]})
        self.assertEqual([item["ssid"] for item in found], ["A", "B"])


# ---- the display's own settings and sleep ---------------------------------------------------------------------------

class DisplaySettingsTest(unittest.TestCase):
    def test_settings_are_saved_in_valve_oil_ui_s_namespace_and_used_at_once(self):
        session = FakeSession(state())
        app = make_app(session=session)
        app.set_display(DisplaySettings(brightness=60, sleep_minutes=10))
        self.assertEqual(session.calls, [("server.database.post_item", {
            "namespace": "valve_oil_ui", "key": "screen", "value": {"brightness": 60, "sleep_minutes": 10}})])
        self.assertEqual(app.display_settings(), DisplaySettings(60, 10))

    def test_what_is_stored_is_read_defensively(self):
        self.assertEqual(display_settings.read(None), DisplaySettings())
        self.assertEqual(display_settings.read({"value": {"brightness": 3, "sleep_minutes": 7}}),
                         DisplaySettings(brightness=display_settings.MIN_BRIGHTNESS))
        self.assertEqual(display_settings.read({"value": {"brightness": True, "sleep_minutes": 0}}),
                         DisplaySettings(None, 0))

    def test_the_backlight_is_set_in_percent_of_its_maximum(self):
        with tempfile.TemporaryDirectory() as root:
            device = Path(root) / "backlight0"
            device.mkdir()
            (device / "max_brightness").write_text("255\n")
            (device / "brightness").write_text("255\n")
            backlight = Backlight(Path(root))
            self.assertEqual(backlight.percent(), 100)
            backlight.set_percent(50)
            self.assertEqual((device / "brightness").read_text(), "128\n")
        self.assertIsNone(Backlight(Path("/nonexistent")).percent())


class FakeBacklight:
    path = Path("brightness")

    def __init__(self, level: int):
        self.level = level

    def percent(self) -> int:
        return self.level

    def set_percent(self, percent: int) -> None:
        self.level = percent


class SleepTest(unittest.TestCase):
    def test_the_screen_sleeps_after_the_chosen_minutes_and_a_touch_only_wakes_it(self):
        clock = Clock()
        backlight = FakeBacklight(70)
        current = state()
        app = make_app(current, monotonic=clock, backlight=backlight)  # 5 minutes, the default
        clock.now = 299.0
        self.assertFalse(app.update_sleep(current))
        clock.now = 300.0
        self.assertTrue(app.update_sleep(current))
        app.apply_display()
        self.assertEqual(backlight.level, display_settings.SLEEP_BRIGHTNESS)
        self.assertEqual(app.compose(current).targets, [])  # nothing to tap through a sleeping screen
        self.assertTrue(app.touched())
        app.apply_display()
        self.assertEqual(backlight.level, 70)
        self.assertFalse(app.touched())

    def test_it_sleeps_only_while_the_printer_is_idle(self):
        clock = Clock()
        app = make_app(monotonic=clock)
        clock.now = 10_000.0
        for current in (state(job="printing"), state(job="paused"), dataclasses.replace(state(), klippy="error")):
            with self.subTest(job=read_job(current.status).state, klippy=current.klippy):
                self.assertTrue(keeps_awake(current))
                app.update_sleep(current)
                self.assertFalse(app.asleep)
        for current in (state(), state(job="complete"), state(job="cancelled")):
            with self.subTest(job=read_job(current.status).state):
                self.assertFalse(keeps_awake(current))

    def test_never_means_never(self):
        clock = Clock()
        app = make_app(monotonic=clock)
        app.set_display(DisplaySettings(sleep_minutes=0))
        clock.now = 10_000_000.0
        self.assertFalse(app.update_sleep(state()))
        self.assertIsNone(app.sleep_in())


# ---- no process of its own ------------------------------------------------------------------------------------------

class NoSubprocessTest(unittest.TestCase):
    """System work is the status service's, so the VO screen never starts a process (design.md)."""

    FORBIDDEN_MODULES = {"subprocess", "multiprocessing", "pty", "pexpect"}
    FORBIDDEN_CALLS = {"system", "popen", "spawnl", "spawnv", "spawnve", "fork", "forkpty", "posix_spawn",
                       "execv", "execve", "execl", "execlp", "execvp"}

    def test_the_package_starts_no_process(self):
        files = sorted(PACKAGE.rglob("*.py"))
        self.assertTrue(files)
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                with self.subTest(path=path.name, line=getattr(node, "lineno", 0)):
                    if isinstance(node, ast.Import):
                        self.assertFalse({alias.name.split(".")[0] for alias in node.names} & self.FORBIDDEN_MODULES)
                    elif isinstance(node, ast.ImportFrom):
                        self.assertNotIn((node.module or "").split(".")[0], self.FORBIDDEN_MODULES)
                    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "os":
                        self.assertNotIn(node.attr, self.FORBIDDEN_CALLS)


if __name__ == "__main__":
    unittest.main()
