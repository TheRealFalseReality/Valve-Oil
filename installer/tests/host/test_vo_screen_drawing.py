"""The VO screen draws a frame only where its drawing steps changed (installer/system/vo_screen/drawing.py), with the
same pixels as drawing the whole frame."""
from __future__ import annotations

import dataclasses
import unittest

from installer.runtime.touch_canvas import load_assets
from installer.system.vo_screen import drawing
from installer.system.vo_screen.app import App
from installer.system.vo_screen.screens import tabs
from installer.system.vo_screen.screens.tune import Tune
from installer.tests.host.test_vo_screen import FakeSession, FakeSystem, state
from installer.tests.host.test_vo_screen_settings import SWITCH_ALLOWED

PRINTING = dict(print_stats={"state": "printing", "filename": "part.gcode", "print_duration": 600,
                             "total_duration": 640, "info": {"current_layer": 12, "total_layer": 200}},
                virtual_sdcard={"progress": 0.10}, print_stats_manager={"main_status": "printing"},
                extruder={"temperature": 249.6, "target": 250}, heater_bed={"temperature": 60.2, "target": 60})


class Screen:
    """An app whose state and screen a test changes between frames."""

    def __init__(self):
        self.current = state()
        self.session = FakeSession(self.current)
        self.app = App(self.session, FakeSystem({"status": SWITCH_ALLOWED}), tabs, clock_now=lambda: 1_000_000.0,
                       monotonic=lambda: 0.0)

    def set(self, current) -> None:
        self.current = self.session.current = current

    def frame(self):
        return self.app.compose(self.current)


class RedrawTest(unittest.TestCase):
    def test_drawing_only_what_changed_matches_drawing_the_whole_frame(self):
        screen = Screen()
        app = screen.app
        steps = [
            ("the nozzle warms", lambda: screen.set(state(extruder={"temperature": 31.6, "target": 0}))),
            ("a target is set", lambda: screen.set(state(extruder={"temperature": 31.6, "target": 220}))),
            ("a print runs", lambda: screen.set(state(**PRINTING))),
            ("its progress moves", lambda: screen.set(state(**{**PRINTING, "virtual_sdcard": {"progress": 0.11}}))),
            ("Tune opens", lambda: app.push(Tune())),
            ("Tune closes", app.back),
            ("a toast shows", lambda: app.toast("Klipper isn't ready.")),
            ("Control", lambda: app.switch("control")),
            ("Settings", lambda: app.switch("settings")),
            ("Klipper stops", lambda: screen.set(dataclasses.replace(state(), klippy="shutdown",
                                                                     message="MCU 'mcu' shutdown: Timer too close"))),
            ("Klipper is back, at Home", lambda: (screen.set(state()), app.switch("home"))),
            ("the screen sleeps", lambda: setattr(app, "asleep", True)),
            ("it wakes", lambda: setattr(app, "asleep", False)),
        ]
        previous = screen.frame()
        previous.paint(None)
        for name, change in steps:
            with self.subTest(name):
                change()
                frame = screen.frame()
                frame.paint(previous)
                self.assertTrue(frame.changed)
                self.assertEqual(bytes(frame.canvas.pixels), bytes(screen.frame().image().pixels))
                previous = frame

    def test_a_frame_with_the_same_steps_draws_nothing(self):
        screen = Screen()
        first = screen.frame()
        first.paint(None)
        again = screen.frame()
        again.paint(first)
        self.assertEqual(again.changed, [])
        self.assertIsNone(first.canvas)  # the new frame took its pixels

    def test_a_small_change_draws_a_small_area(self):
        screen = Screen()
        first = screen.frame()
        first.paint(None)
        screen.set(state(extruder={"temperature": 31.6, "target": 0}))
        frame = screen.frame()
        frame.paint(first)
        area = sum((right - left) * (bottom - top) for left, top, right, bottom in frame.changed)
        self.assertLess(area, 800 * 480 // 10)

    def test_text_boxes_hold_every_glyph(self):
        font = load_assets().fonts["vo_big"]
        canvas = drawing.full_frame([], load_assets(), 800, 480)
        advance, box = drawing.text_box(100.4, 200.6, "Wj·°%", font, 0.5)
        self.assertEqual(advance, canvas.text(100.4, 200.6, "Wj·°%", font, (255, 255, 255), (0, 0, 0), 0.5))
        left, top, right, bottom = box
        for y in range(480):
            for x in range(800):
                if canvas.pixel(x, y) != (0, 0, 0) and canvas.pixel(x, y) != tuple(drawing.BG):
                    self.assertTrue(left <= x < right and top <= y < bottom, (x, y, box))


if __name__ == "__main__":
    unittest.main()
