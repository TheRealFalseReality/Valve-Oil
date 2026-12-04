"""Nothing the installer runs ends a print: every service stop or restart, reboot, and firmware restart asks Klipper
first (installer/runtime/printer_disruption.py).

2026-12-03 audit after a report of an update ending a print: the installer's idle check ran once at the start of a run,
and steps that came before it (finishing a host-change journal, finishing a THR flash) or after it restarted Klipper,
Moonraker, or the touchscreen app without asking again.
"""
from __future__ import annotations

import io
import unittest
import urllib.request
from types import SimpleNamespace
from unittest import mock

from installer.runtime import printer_disruption
from installer.runtime.errors import ActivePrintError, PrinterStateError
from installer.runtime.interaction import restart_klipper_unattended
from installer.runtime.reporter import PlainReporter
from installer.tests.helpers import FakeKlipperSocket, moonraker_urlopen, temp_path

IDLE = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False}, "pause_resume": {"is_paused": False}}
PRINTS = {
    "printing": {**IDLE, "print_stats": {"state": "printing"}, "virtual_sdcard": {"is_active": True}},
    "paused": {**IDLE, "print_stats": {"state": "paused"}, "pause_resume": {"is_paused": True}},
    "extracting": {**IDLE, "print_stats": {"state": "extracting"}},
    # A print start returns before print_stats changes; virtual_sdcard already has the file.
    "starting": {**IDLE, "virtual_sdcard": {"is_active": True}},
}


class PrinterDisruptionTests(unittest.TestCase):
    def setUp(self):
        root = temp_path("printer-disruption-")
        self.paths = SimpleNamespace(printer_data_root=root / "printer_data", config_root=root / "printer_data/config",
                                     moonraker_url="http://moonraker.invalid/printer/objects/query")

    def klipper(self, **kwargs) -> FakeKlipperSocket:
        klipper = FakeKlipperSocket(**kwargs)
        self.addCleanup(klipper.close)
        patcher = mock.patch.object(printer_disruption, "klipper_sockets", lambda paths=None: [klipper.path])
        patcher.start()
        self.addCleanup(patcher.stop)
        return klipper

    def commands(self):
        paths = self.paths
        return {
            "stop Klipper": lambda: printer_disruption.systemctl(paths, "stop", "klipper.service"),
            "restart Moonraker": lambda: printer_disruption.systemctl(paths, "restart", "moonraker.service"),
            "restart the touchscreen app": lambda: printer_disruption.systemctl(paths, "try-restart", "qidi-client"),
            "disable --now Klipper": lambda: printer_disruption.systemctl(paths, "disable", "--now", "klipper.service"),
            "reboot": lambda: printer_disruption.reboot(paths),
            "Moonraker's Klipper restart": lambda: printer_disruption.klipper_restart_url(paths),
            "Moonraker's firmware restart": lambda: printer_disruption.firmware_restart_url(paths),
        }

    def test_no_command_that_ends_a_print_is_built_while_one_runs_or_starts(self):
        for state, status in PRINTS.items():
            klipper = self.klipper(status=status)
            for name, build in self.commands().items():
                with self.subTest(state=state, command=name), self.assertRaises(ActivePrintError) as refused:
                    build()
                self.assertIn("not done", refused.exception.message)
            klipper.close()

    def test_commands_run_when_no_print_can_be_lost(self):
        cases = {
            "idle": dict(status=IDLE),
            # A Klipper shut down or halted keeps its last print state but prints nothing.
            "shut down": dict(state="shutdown", status=PRINTS["printing"]),
        }
        for case, kwargs in cases.items():
            self.klipper(**kwargs)
            for name, build in self.commands().items():
                with self.subTest(case=case, command=name):
                    build()
        with mock.patch.object(printer_disruption, "klipper_sockets", lambda paths=None: [self.paths.printer_data_root / "none.sock"]):
            for name, build in self.commands().items():
                with self.subTest(case="no Klipper running", command=name):
                    build()

    def test_other_units_and_read_only_verbs_dont_ask_klipper(self):
        klipper = self.klipper(status=PRINTS["printing"])
        self.assertEqual(printer_disruption.systemctl(self.paths, "restart", "nginx.service"),
                         ["systemctl", "restart", "nginx.service"])
        self.assertEqual(printer_disruption.systemctl(self.paths, "start", "klipper.service"),
                         ["systemctl", "start", "klipper.service"])
        self.assertEqual(printer_disruption.systemctl(self.paths, "show", "moonraker.service", "--property=MainPID"),
                         ["systemctl", "show", "moonraker.service", "--property=MainPID"])
        self.assertEqual(klipper.requests, [])

    def test_a_klipper_that_doesnt_answer_or_reports_no_print_state_fails_closed(self):
        for kwargs in (dict(hang_up=True), dict(status={"print_stats": {"state": "standby"}})):
            klipper = self.klipper(**kwargs)
            for name, build in self.commands().items():
                with self.subTest(kwargs=kwargs, command=name), self.assertRaises(PrinterStateError):
                    build()
            klipper.close()

    def test_a_print_started_after_moonrakers_idle_answer_isnt_restarted(self):
        # Moonraker said idle a moment ago; the print started since. The restart is skipped and nothing is requested.
        self.klipper(status=PRINTS["starting"])
        moonraker = moonraker_urlopen("standby")
        requested = []

        def urlopen(request, timeout=0):
            requested.append(getattr(request, "full_url", str(request)))
            return moonraker(request, timeout=timeout)

        paths = SimpleNamespace(**vars(self.paths), restart_marker_path=self.paths.printer_data_root / "marker")
        stream = io.StringIO()
        self.assertFalse(restart_klipper_unattended(paths=paths, reporter=PlainReporter(stream), urlopen=urlopen))
        self.assertFalse([url for url in requested if "/machine/services/restart" in url])


if __name__ == "__main__":
    unittest.main()
