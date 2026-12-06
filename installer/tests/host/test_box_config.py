from __future__ import annotations

import fcntl
import json
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import box_config
from installer.tests.helpers import REPO_ROOT, _JsonResponse, moonraker_http, temp_path

MONITOR = box_config.monitor()


class Printer:
    """printer_data and /dev/serial/by-id, with a clock the monitor's waits advance and events at given times."""

    def __init__(self, box_cfg: str):
        root = temp_path("box-monitor-")
        self.data = root / "printer_data"
        (self.data / "config").mkdir(parents=True)
        self.box_cfg = self.data / "config/box.cfg"
        self.box_cfg.write_text(box_cfg, encoding="utf-8")
        self.by_id = root / "by-id"
        self.by_id.mkdir()
        (self.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00").write_text("")
        self.now, self.events, self.restarts, self.busy = 0.0, [], 0, None
        self.print_started = False  # a print that started after the monitor's idle check

    def box(self, serial: str) -> str:
        return str(self.by_id / f"usb-Klipper_QIDI_BOX_V2_1.2.1_{serial}-if00")

    def plug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).write_text("")

    def unplug(self, *serials: str) -> None:
        for serial in serials:
            Path(self.box(serial)).unlink()

    def at(self, seconds: float, action) -> None:
        self.events.append((self.now + seconds, action))

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        for event in [event for event in self.events if event[0] <= self.now]:
            self.events.remove(event)
            event[1]()

    def run(self, *, patched=True, took_over=False):
        def restart():
            if self.print_started:
                raise MONITOR.PrintRunning("a print is running or paused")
            self.restarts += 1

        return MONITOR.run(str(self.data), boxes_now=lambda: MONITOR.connected(str(self.by_id)),
                           patched=lambda: patched, busy=lambda: self.busy, restart=restart,
                           clock=lambda: self.now, sleep=self.sleep, say=lambda message: None,
                           took_over=lambda: took_over, by_id=str(self.by_id))

    def record(self) -> dict:
        return json.loads((self.data / MONITOR.RECORD).read_text())["boxes"]

    def waiting(self) -> dict | None:
        path = self.data / MONITOR.STATE
        return json.loads(path.read_text())["waiting"] if path.exists() else None


class BoxConfigTests(unittest.TestCase):
    def test_monitor_and_driver_updates_wait_for_all_active_or_unknown_print_states(self):
        from installer.runtime import closed_loop_firmware

        cases = (("printing", False, "printing"), ("paused", False, "printing"),
                 ("extracting", False, "printing"), ("standby", True, "printing"),
                 ("standby", None, "printer_state_unknown"),
                 ("standby", False, None), ("complete", False, None))
        for state, active, expected in cases:
            with self.subTest(state=state, active=active):
                status = {"print_stats": {"state": state}, "virtual_sdcard": {"is_active": active},
                          "heaters": {"available_heaters": []}, "idle_timeout": {"state": "Idle"}}
                def get(url):
                    if url.endswith("/server/info"):
                        return {"klippy_state": "ready"}
                    self.assertIn("virtual_sdcard", url)
                    return {"status": status}

                with mock.patch.object(MONITOR, "_get", side_effect=get):
                    reason = MONITOR.printer_busy()
                self.assertEqual(reason, {"printing": "a print is running",
                                          "printer_state_unknown": "the print state is unknown", None: None}[expected])
                api = closed_loop_firmware.KlipperAPI(Path("unused-test-socket"))
                with mock.patch.object(api, "state", return_value="ready"), \
                        mock.patch.object(api, "query", side_effect=lambda *names: {
                            name: status[name] for name in names if name in status}):
                    self.assertEqual(closed_loop_firmware.idle_blocker(api), expected)


    def test_box_cfg_follows_the_boxes_in_qidis_layout_and_each_box_keeps_its_number(self):
        # QIDI's touchscreen app's box.cfg for two Boxes, with their serials redacted, is exactly what Valve Oil writes.
        qidi = (REPO_ROOT / "config/box.cfg").read_text(encoding="utf-8")
        redacted = qidi.split("serial: ")[1].split("\n")[0]
        self.assertEqual(MONITOR.generate([redacted, redacted]), qidi)
        self.assertEqual(MONITOR.generate([]), "# No Box Config\n")

        # An existing printer: the Boxes keep the numbers box.cfg gives them, against the order of their names, and
        # nothing is written or restarted.
        printer = Printer("")
        printer.plug("AAA", "BBB")
        printer.box_cfg.write_text(MONITOR.generate([printer.box("BBB"), printer.box("AAA")]), encoding="utf-8")
        before = printer.box_cfg.read_text()
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))
        self.assertEqual(printer.record(), {printer.box("BBB"): 1, printer.box("AAA"): 2})
        self.assertEqual(oct((printer.data / MONITOR.RECORD).stat().st_mode & 0o777), "0o600")

        # A Box board reset drops both Boxes off USB for a few seconds: the list returns to what box.cfg holds.
        printer.unplug("AAA", "BBB")
        printer.at(1.0, lambda: printer.plug("BBB"))
        printer.at(4.0, lambda: printer.plug("AAA"))
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (before, 0))

        # Box 1 is disconnected: box.cfg lists Box 2 alone, without a gap, and Klipper restarts once.
        printer.unplug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertEqual((printer.data / MONITOR.PREVIOUS).read_text(), before)

        # It comes back, on whatever port: both Boxes have their numbers and slots again.
        printer.plug("BBB")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), before)

        # A new Box takes the lowest number no connected Box has: Box 1's while Box 1 is away.
        printer.unplug("BBB")
        printer.plug("CCC")
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("CCC"), printer.box("AAA")]))
        self.assertEqual(printer.record(), {printer.box("CCC"): 1, printer.box("AAA"): 2})

        # Every Box gone.
        printer.unplug("AAA", "CCC")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 4))

    def test_mcu_id_and_save_config_backups_are_kept_as_qidis_app_kept_them(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        mainboard = printer.by_id / "usb-Klipper_QIDI_MAIN_V2_1.0.12_M41N-if00"
        mcu_id = printer.data / "config/MCU_ID.cfg"
        mcu_id.write_text("[mcu]\nserial: /dev/serial/by-id/usb-Klipper_QIDI_MAIN_V2_1.0.11_M41N-if00\n"
                          "restart_method: command\n")
        backup = printer.data / "config/printer-20261120_054123.cfg"
        kept = [printer.data / "config/printer.cfg", printer.data / "config/my-printer-20261120.cfg"]
        for path in (backup, *kept):
            path.write_text("[printer]\n")

        # With an app that still does these itself, the monitor leaves them to it.
        printer.run(took_over=False)
        self.assertIn("1.0.11", mcu_id.read_text())
        self.assertTrue(backup.exists())

        # Taken over: the app's exact file for the mainboard connected, and the backups go; Klipper isn't restarted
        # for it, as the app didn't.
        restarts = printer.restarts
        printer.run(took_over=True)
        self.assertEqual(mcu_id.read_text(), f"[mcu]\nserial: {mainboard}\nrestart_method: command\n")
        self.assertFalse(backup.exists())
        self.assertTrue(all(path.exists() for path in kept))
        self.assertEqual(printer.restarts, restarts)

        # Without a mainboard on USB, as on a Smart 5 whose mainboard is on a UART, nothing is touched.
        mainboard.unlink()
        backup.write_text("[printer]\n")
        printer.run(took_over=True)
        self.assertIn("1.0.12", mcu_id.read_text())
        self.assertTrue(backup.exists())

    def test_a_box_change_waits_for_an_idle_printer_and_for_board_work(self):
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        lock = (printer.data / MONITOR.INSTALLER_LOCK).open("a+")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        printer.busy = "a print is running"

        def install_ends():
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)

        def print_ends():
            # Meanwhile nothing changed, and a printer warning said why.
            self.assertEqual(printer.box_cfg.read_text(), "# No Box Config\n")
            self.assertEqual(printer.waiting(), {"reason": "a print is running", "boxes": 1})
            printer.busy = None

        printer.at(60, install_ends)
        printer.at(600, print_ends)
        printer.run()
        self.assertGreaterEqual(printer.now, 600)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        self.assertEqual(printer.restarts, 1)
        self.assertIsNone(printer.waiting())

        # A firmware update or a board waiting for its rescue owns the boards until it ends.
        printer.unplug("AAA")
        rescue = printer.data / ".vo_box_firmware_pending.json"
        rescue.write_text("{}")
        printer.at(30, rescue.unlink)
        printer.run()
        self.assertGreaterEqual(printer.now, 630)
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), ("# No Box Config\n", 2))

    def test_a_print_started_after_the_idle_check_holds_klippers_restart_until_it_ends(self):
        # box.cfg is written once the printer is idle; a print that starts before the restart isn't ended by it.
        printer = Printer("# No Box Config\n")
        printer.plug("AAA")
        printer.print_started = True
        printer.at(900, lambda: setattr(printer, "print_started", False))
        printer.run()
        self.assertGreaterEqual(printer.now, 900)
        self.assertEqual(printer.restarts, 1)
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))

    def test_klipper_is_restarted_only_when_moonraker_reports_no_print(self):
        printing = {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": True}}
        cases = (("ready", printing, True), ("ready", {"print_stats": {"state": "paused"},
                                                      "virtual_sdcard": {"is_active": False}}, True),
                 ("ready", {"print_stats": {"state": "standby"}}, True),  # no print state: fails closed
                 ("ready", {"print_stats": {"state": "standby"}, "virtual_sdcard": {"is_active": False}}, False),
                 ("shutdown", printing, False))
        for klippy_state, status, refused in cases:
            restarts = []

            def urlopen(request, timeout=0):
                url = getattr(request, "full_url", str(request))
                if "/machine/services/restart" in url:
                    restarts.append(url)
                    return _JsonResponse({"result": "ok"})
                if "/server/info" in url:
                    return _JsonResponse({"result": {"klippy_state": klippy_state}})
                return _JsonResponse({"result": {"status": status}})

            with self.subTest(klippy_state=klippy_state, status=status), moonraker_http(urlopen) as moonraker:
                if refused:
                    with self.assertRaises(MONITOR.PrintRunning):
                        MONITOR.restart_klipper(moonraker)
                else:
                    MONITOR.restart_klipper(moonraker)
                self.assertEqual(len(restarts), 0 if refused else 1)

    def test_box_cfg_is_left_to_the_app_or_the_operator_when_valve_oil_doesnt_own_it(self):
        # QIDI's firmware package installs a box.cfg of comments, which lists no Box.
        printer = Printer("# [include box1.cfg]\r\n# [include box2.cfg]\r\n# [include box3.cfg]\r\n# [include box4.cfg]")
        printer.plug("AAA")
        package_file = printer.box_cfg.read_text()
        # A touchscreen app without Valve Oil's patch keeps writing box.cfg itself.
        printer.run(patched=False)
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (package_file, 0))
        printer.run()
        self.assertEqual(printer.box_cfg.read_text(), MONITOR.generate([printer.box("AAA")]))
        # A box.cfg in another layout, such as one edited by hand, stays as it is.
        edited = MONITOR.generate([printer.box("AAA")]) + "[include my_box.cfg]\n"
        printer.box_cfg.write_text(edited, encoding="utf-8")
        printer.unplug("AAA")
        printer.run()
        self.assertEqual((printer.box_cfg.read_text(), printer.restarts), (edited, 1))


if __name__ == "__main__":
    unittest.main()
