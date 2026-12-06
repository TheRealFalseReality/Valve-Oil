"""Which app owns the touchscreen, QIDI's or the VO screen: exactly the one the operator chose runs, whatever starts
the other, through the switch, a crash loop, a reboot, and a power cut. The VO screen's install and removal, and the
paths that stop and start the touchscreen, are covered with their own flows; this module covers the choice itself."""
from __future__ import annotations

import importlib.util
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import (auto_update, install_flow, screen_switch, system_optimizations, touchscreen,
                               vo_screen_service)
from installer.runtime.auto_update import SYSTEM_ROOT_ENV
from installer.runtime.errors import InstallerError
from installer.runtime.locking import acquire
from installer.runtime.reporter import PlainReporter
from installer.runtime.safety import FIRMWARE_UPDATE_MARKER
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.models import SystemOptimizationCliOptions
from installer.runtime.runner import run_install
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import (REPO_ROOT, FakeKlipperSocket, build_env, copy_base_runtime, fake_host_run,
                                     fake_system_root, fake_vo_screen, moonraker_urlopen, temp_path)

VO, QIDI = touchscreen.VO_SCREEN, touchscreen.QIDI_APP


class PowerCut(BaseException):
    pass


class Printer:
    """A printer with the VO screen installed, its systemd faked by helpers.fake_host_run under a system root."""

    def __init__(self, choice: str | None = None, *, running: str | None = None):
        self.root = temp_path("vo-screen")
        self.printer_data = fake_vo_screen(self.root, choice=choice)
        (self.printer_data / "config").mkdir(exist_ok=True)
        self.paths = SimpleNamespace(
            printer_data_root=self.printer_data, config_root=self.printer_data / "config",
            lock_path=self.printer_data / ".vo_installer.lock",
            recovery_sentinel_path=self.printer_data / ".vo_recovery_required",
            restart_marker_path=self.printer_data / ".vo_restart_pending.json", moonraker_url="http://moonraker.invalid",
            bundle_root=REPO_ROOT)
        self.environ = {SYSTEM_ROOT_ENV: str(self.root)}
        self.host = fake_host_run(self.root)
        self.cut_after = None  # a command; every command after it is lost, as in a power cut
        self.commands: list[list[str]] = []
        for unit in touchscreen.UNITS:
            self.set(unit, "active" if unit == running else "inactive")

    def run(self, command, **kwargs):
        if self.cut_after == "now":
            raise PowerCut(command)
        self.commands.append([part for part in command if part not in ("sudo", "-S", "-p", "")])
        result = self.host(command, **kwargs)
        if self.cut_after is not None and self.commands[-1] == self.cut_after:
            self.cut_after = "now"
        return result

    def set(self, unit: str, active: str) -> None:
        path = self.root / "systemd" / f"{unit}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"exists": True, "service": unit, "enabled": "enabled", "active": active}))

    def running(self) -> list[str]:
        return sorted(unit for unit in touchscreen.UNITS
                      if json.loads((self.root / "systemd" / f"{unit}.json").read_text())["active"] == "active")

    def boot(self) -> list[str]:
        """Power off and on: /run is cleared, and systemd starts both enabled apps, each after its start checks."""
        self.cut_after = None
        (self.root / touchscreen.FALLBACK_FILE.lstrip("/")).unlink(missing_ok=True)
        for unit in touchscreen.UNITS:
            self.set(unit, "inactive")
        for unit in touchscreen.UNITS:
            self.host(["systemctl", "start", unit])
        return self.running()

    def switch(self, use: str):
        return screen_switch.switch(self.paths, use=use, source="ui", reporter=PlainReporter(io.StringIO()),
                                    environ=self.environ, run=self.run)


class ChoiceTests(unittest.TestCase):
    def test_only_the_chosen_app_starts_and_a_start_of_the_other_is_skipped(self):
        # Fluidd's service control, a QIDI firmware update, or anything else may start the app that isn't chosen.
        for choice, chosen in ((None, VO), (touchscreen.VALVE_OIL, VO), (touchscreen.QIDI, QIDI), ("unreadable", VO)):
            with self.subTest(choice=choice):
                printer = Printer(None if choice == "unreadable" else choice)
                if choice == "unreadable":
                    touchscreen.choice_path(printer.printer_data).write_text("{not json")
                self.assertEqual(printer.boot(), [chosen])
                other = QIDI if chosen == VO else VO
                printer.host(["systemctl", "start", other])
                printer.host(["systemctl", "restart", other])
                self.assertEqual(printer.running(), [chosen])

    def test_qidis_app_starts_wherever_the_vo_screen_cant(self):
        printer = Printer(touchscreen.VALVE_OIL)
        # A copy that isn't complete, or was never made: the VO screen isn't installed.
        (printer.root / vo_screen_service.APP_MARKER.lstrip("/")).unlink()
        self.assertEqual(printer.boot(), [QIDI])
        # Partway through an uninstall the start check is gone before the drop-in: QIDI's app still starts.
        printer = Printer(touchscreen.VALVE_OIL)
        command = next(line.split("=", 1)[1] for line in vo_screen_service.QIDI_DROPIN_CONTENT.splitlines()
                       if line.startswith("ExecCondition="))
        missing = str(printer.root / "missing-check.py")
        argv = shlex.split(command.replace(vo_screen_service.CHECK_FILE, missing).replace("/usr/bin/python3",
                                                                                           sys.executable))
        self.assertEqual(subprocess.run(argv, timeout=30).returncode, 0)

    def test_a_skipped_start_of_qidis_app_is_not_restarted(self):
        # QIDI's unit has Restart=always, which on systemd 247 restarts a start the check skipped every few seconds.
        # Restart=on-failure doesn't, and forcing a restart on a clean exit and the clean signals keeps every restart
        # "always" makes for the app itself (measured with transient units on a Max 4's systemd 247).
        lines = vo_screen_service.QIDI_DROPIN_CONTENT.splitlines()
        self.assertIn("Restart=on-failure", lines)
        force = next(line.split("=", 1)[1].split() for line in lines if line.startswith("RestartForceExitStatus="))
        self.assertEqual(set(force), {"0", "SIGHUP", "SIGINT", "SIGTERM", "SIGPIPE"})

    def test_a_vo_screen_that_keeps_failing_gives_the_screen_to_qidis_app_until_the_next_boot(self):
        # systemd marks the VO screen failed once its restarts reach the start limit, or at once when it exits for a
        # panel it can't draw on, and starts the fallback unit.
        unit = vo_screen_service.UNIT_CONTENT
        self.assertIn(f"OnFailure={vo_screen_service.FALLBACK_UNIT}\n", unit)
        check = touchscreen.check_program()
        self.assertIn(f"RestartPreventExitStatus={check.UNSUPPORTED_PANEL}\n", unit)
        for status, reason in (("1", "failed"), (str(check.UNSUPPORTED_PANEL), "unsupported_panel")):
            with self.subTest(reason=reason):
                printer = Printer(touchscreen.VALVE_OIL)
                printer.boot()
                printer.set(VO, "failed")
                (printer.root / "run").mkdir()

                def systemd(command, **kwargs):
                    if command[0] == "journalctl":
                        return subprocess.CompletedProcess(command, 0, "Traceback (most recent call last):\n"
                                                           "ValueError: the panel is 800x480\n")
                    if command[:2] == ["systemctl", "show"]:
                        return subprocess.CompletedProcess(
                            command, 0, f"ActiveState=failed\nResult=exit-code\nExecMainStatus={status}\n")
                    return printer.host([part for part in command if part != "--no-block"])

                self.assertEqual(check.fallback(root=str(printer.root), run=systemd), 0)
                self.assertEqual(printer.running(), [QIDI])
                # The choice stays the VO screen; the status service reports the fallback and the last error.
                self.assertEqual(touchscreen.read_choice(printer.printer_data), touchscreen.VALVE_OIL)
                status = _status_service(printer)
                self.assertEqual(status.screen_choice(), "valve_oil")
                self.assertEqual({key: status.screen_fallback()[key] for key in ("reason", "error")},
                                 {"reason": reason, "error": "ValueError: the panel is 800x480"})
                # Fluidd restarting QIDI's app keeps it on the screen meanwhile.
                printer.host(["systemctl", "restart", QIDI])
                self.assertEqual(printer.running(), [QIDI])
                self.assertEqual(printer.boot(), [VO])

    def test_the_switch_moves_the_touchscreen_and_the_choice_holds_across_a_reboot(self):
        # Kept QIDI's app at install (--keep-stock-screen), then chose the VO screen later, and back again.
        printer = Printer(touchscreen.QIDI, running=QIDI)
        for use, chosen in ((touchscreen.VALVE_OIL, VO), (touchscreen.QIDI, QIDI), (touchscreen.VALVE_OIL, VO)):
            with self.subTest(use=use):
                self.assertEqual(printer.switch(use), chosen)
                self.assertEqual(printer.running(), [chosen])
                self.assertEqual(printer.boot(), [chosen])

    def test_choosing_the_vo_screen_again_after_it_fell_back_tries_it_again(self):
        printer = Printer(touchscreen.VALVE_OIL, running=QIDI)
        fallback = printer.root / touchscreen.FALLBACK_FILE.lstrip("/")
        fallback.parent.mkdir(parents=True, exist_ok=True)
        fallback.write_text('{"reason": "failed"}\n')
        self.assertEqual(printer.switch(touchscreen.VALVE_OIL), VO)
        self.assertEqual(printer.running(), [VO])
        self.assertIsNone(touchscreen.read_fallback(printer.root))

    def test_the_switch_is_refused_while_printing_or_busy_and_the_app_keeps_running(self):
        printing = {"print_stats": {"state": "printing"}, "virtual_sdcard": {"is_active": True},
                    "pause_resume": {"is_paused": False}}
        paused = {"print_stats": {"state": "paused"}, "virtual_sdcard": {"is_active": False},
                  "pause_resume": {"is_paused": True}}
        for case, code in (("printing", "printing"), ("paused", "printing"), ("firmware update", "firmware_update_pending"),
                           ("installer run", "installer_busy"), ("board recovery", "recovery_required"),
                           ("no VO screen", "vo_screen_unavailable")):
            with self.subTest(case):
                printer = Printer(touchscreen.QIDI, running=QIDI)
                klipper = None
                if case in ("printing", "paused"):
                    klipper = FakeKlipperSocket(status=printing if case == "printing" else paused)
                    self.addCleanup(klipper.close)
                    (printer.paths.config_root / "moonraker.conf").write_text(
                        f"[server]\nklippy_uds_address: {klipper.path}\n")
                elif case == "firmware update":
                    (printer.printer_data / FIRMWARE_UPDATE_MARKER).write_text("{}")
                elif case == "board recovery":
                    (printer.printer_data / ".vo_box_firmware_pending.json").write_text("{}")
                elif case == "no VO screen":
                    (printer.root / vo_screen_service.APP_MARKER.lstrip("/")).unlink()
                lock = acquire(printer.paths.lock_path) if case == "installer run" else None
                try:
                    if lock is not None:
                        lock.__enter__()
                    with self.assertRaises(screen_switch.ScreenSwitchRefused) as refused:
                        printer.switch(touchscreen.VALVE_OIL)
                finally:
                    if lock is not None:
                        lock.__exit__(None, None, None)
                self.assertIn(code, refused.exception.codes)
                self.assertEqual(printer.running(), [QIDI])
                self.assertEqual(touchscreen.read_choice(printer.printer_data), touchscreen.QIDI)

    def test_a_power_cut_during_the_switch_boots_into_the_old_or_the_new_choice(self):
        # Lost just after the running app stopped: the old choice is still recorded. Lost after the new choice was
        # written, before the new app started: the new one is.
        for cut, chosen in (("after the stop", QIDI), ("after the choice", VO)):
            with self.subTest(cut):
                printer = Printer(touchscreen.QIDI, running=QIDI)
                real = touchscreen.write_choice
                if cut == "after the stop":
                    printer.cut_after = ["systemctl", "stop", QIDI]

                def write(*args, **kwargs):
                    if printer.cut_after == "now":
                        raise PowerCut("before the choice was written")
                    real(*args, **kwargs)
                    printer.cut_after = "now"
                with mock.patch.object(touchscreen, "write_choice", write), self.assertRaises(PowerCut):
                    printer.switch(touchscreen.VALVE_OIL)
                self.assertEqual(printer.running(), [])
                self.assertEqual(printer.boot(), [chosen])

    def test_restarts_an_install_asks_for_act_on_the_chosen_app(self):
        # After Moonraker restarts, the app on the screen reconnects; a change to one app's files restarts it only
        # while it is the one running; an app running that isn't chosen gives way to the chosen one.
        cases = (
            ("Moonraker, VO screen chosen", touchscreen.VALVE_OIL, VO, system_optimizations.MOONRAKER_SERVICE, [VO], [VO]),
            ("Moonraker, QIDI's app chosen", touchscreen.QIDI, QIDI, system_optimizations.MOONRAKER_SERVICE, [QIDI], [QIDI]),
            ("QIDI's app's files, VO screen running", touchscreen.VALVE_OIL, VO, QIDI, [], [VO]),
            ("VO screen chosen while QIDI's app runs", touchscreen.VALVE_OIL, QIDI, QIDI, [], [VO]),
        )
        for case, choice, running, requested, restarted, after in cases:
            with self.subTest(case):
                printer = Printer(choice, running=running)
                restarts = system_optimizations._ServiceRestarts(
                    paths=printer.paths, root=printer.root, sudo_password="", run=printer.run,
                    urlopen=moonraker_urlopen(), reporter=PlainReporter(io.StringIO()))
                restarts.request(requested)
                restarts.flush()
                self.assertEqual([command[-1] for command in printer.commands
                                  if command[:2] == ["systemctl", "restart"] and command[-1] in touchscreen.UNITS],
                                 restarted)
                self.assertEqual(printer.running(), after)


class InstallChoiceTests(unittest.TestCase):
    def test_a_new_install_and_a_change_of_settings_ask_which_app_and_an_update_keeps_it(self):
        printer_root = copy_base_runtime()
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")

        def asked(*, new_install, kind=install_flow.INSTALL, screen_flag=False):
            with mock.patch("installer.runtime.board_firmware.existing_installation", return_value=not new_install):
                overview = install_flow.plan_install(
                    paths, manifest, environ=env, kind=kind, screen_flag=screen_flag, urlopen=moonraker_urlopen(),
                    run=lambda command, **kwargs: subprocess.CompletedProcess(command, 3, "inactive\n"))
            return install_flow.VO_SCREEN in [question.id for question in overview.questions]

        self.assertTrue(asked(new_install=True))
        self.assertTrue(asked(new_install=False, kind=install_flow.CHANGE_SETTINGS))
        self.assertFalse(asked(new_install=False))
        self.assertFalse(asked(new_install=True, screen_flag=True))
        # The answer, or a flag, is what the install records; no answer keeps the choice.
        self.assertEqual(install_flow.screen_choice(install_flow.Answers(vo_screen=False)), touchscreen.QIDI)
        self.assertEqual(install_flow.screen_choice(install_flow.Answers(), keep_stock_screen=True), touchscreen.QIDI)
        self.assertEqual(install_flow.screen_choice(install_flow.Answers(vo_screen=False), use_vo_screen=True),
                         touchscreen.VALVE_OIL)
        self.assertIsNone(install_flow.screen_choice(install_flow.Answers()))

    def test_the_screen_flags_go_only_with_install(self):
        from installer.runtime.cli import parse_args

        self.assertTrue(parse_args(["install", "--keep-stock-screen"]).keep_stock_screen)
        for argv in (["uninstall", "--keep-stock-screen"], ["uninstall", "--use-vo-screen"],
                     ["install", "--use-vo-screen", "--keep-stock-screen"]):
            with self.subTest(argv=argv), mock.patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
                parse_args(argv)


class CopyTests(unittest.TestCase):
    """The VO screen runs from a copy that only root can change, made from the installed bundle."""


    def test_an_install_puts_the_copy_in_place_and_gives_the_screen_to_the_vo_screen(self):
        printer = Printer(touchscreen.VALVE_OIL, running=QIDI)
        shutil.rmtree(printer.root / vo_screen_service.APP_DIR.lstrip("/"))
        printer.paths.bundle_root = _bundle("1")
        with mock.patch.object(auto_update, "INSTALLED_BUNDLE", printer.printer_data.parent / "valve-oil"):
            self.assertTrue(vo_screen_service.settle_app(printer.paths, environ=printer.environ, run=printer.run))
        app = printer.root / vo_screen_service.APP_DIR.lstrip("/")
        self.assertEqual((app / "installer/system/vo_screen/__init__.py").read_text(), "VERSION = '1'\n")
        self.assertTrue((app / "installer/__init__.py").is_file())
        self.assertEqual(printer.running(), [VO])
        # The same bundle again changes nothing and restarts nothing.
        printer.commands.clear()
        self.assertFalse(vo_screen_service.settle_app(printer.paths, environ=printer.environ, run=printer.run))
        self.assertEqual(printer.commands, [])
        # The copy's entry point is the one the boot animation knows the VO screen by.
        self.assertIn(f"-m {vo_screen_service.APP_MODULE}\n", vo_screen_service.UNIT_CONTENT)

    def test_a_rolled_back_update_restarts_the_vo_screen_on_the_restored_copy(self):
        printer = Printer(touchscreen.VALVE_OIL, running=VO)
        installed = printer.printer_data.parent / "valve-oil"
        old = _bundle("old")
        os.rename(old, installed)
        (installed / "install.sh").write_text("#!/bin/sh\nexit 0\n")
        printer.paths.bundle_root = installed
        printer.paths.installer_root = installed / "installer"
        vo_screen_service.deploy_app(installed, root=printer.root, sudo=None, work=temp_path("work"))
        app = printer.root / vo_screen_service.APP_DIR.lstrip("/")
        # The update's installer put its own copy in place, then failed before its state was written.
        new = _bundle("new")
        vo_screen_service.deploy_app(new, root=printer.root, sudo=None, work=temp_path("work"))
        printer.commands.clear()
        archive = temp_path("vo-screen-archive") / "valve-oil.tar.gz"
        with mock.patch.object(auto_update, "INSTALLED_BUNDLE", installed), \
                mock.patch.object(auto_update, "_download_archive", side_effect=lambda url, path, **_: path.write_bytes(b"")), \
                mock.patch.object(auto_update, "_verify_archive_checksum"), \
                mock.patch.object(auto_update, "_extract_validated_archive",
                                  side_effect=lambda path, root: root.mkdir(parents=True)
                                  or os.rename(new, root / "valve-oil")
                                  or (root / "valve-oil/install.sh").write_text("#!/bin/sh\nexit 1\n")), \
                self.assertRaises(auto_update.AutoUpdateError):
            auto_update.run_latest_installer(paths=printer.paths, archive_url="https://invalid/" + archive.name,
                                             expected_checksum="0" * 64, urlopen=None, environ=printer.environ,
                                             run=lambda command, **kwargs: (
                                                 subprocess.CompletedProcess(command, 1) if "install.sh" in str(command)
                                                 else printer.run(command, **kwargs)))
        self.assertEqual((app / "installer/system/vo_screen/__init__.py").read_text(), "VERSION = 'old'\n")
        self.assertIn(["systemctl", "restart", VO], printer.commands)
        self.assertEqual(printer.running(), [VO])

    def test_a_directory_that_isnt_valve_oils_is_left_alone(self):
        printer = Printer(touchscreen.VALVE_OIL, running=QIDI)
        app = printer.root / vo_screen_service.APP_DIR.lstrip("/")
        (app / vo_screen_service.APP_MARKER_NAME).unlink()
        (app / "someone-elses").write_text("kept\n")
        printer.paths.bundle_root = _bundle("1")
        output = io.StringIO()
        with mock.patch.object(auto_update, "INSTALLED_BUNDLE", printer.printer_data.parent / "valve-oil"):
            self.assertFalse(vo_screen_service.settle_app(printer.paths, environ=printer.environ,
                                                          reporter=PlainReporter(output), run=printer.run))
        self.assertEqual((app / "someone-elses").read_text(), "kept\n")
        self.assertIn("left alone", output.getvalue())
        self.assertEqual(printer.running(), [QIDI])


class LifecycleTests(unittest.TestCase):
    """Install, update, and uninstall on a printer's host, with the VO screen's package in the bundle."""

    def setUp(self):
        self.printer_root = copy_base_runtime()
        self.root = fake_system_root(include_qidiclient=True)
        self.host = fake_host_run(self.root)
        self.env = build_env(self.printer_root, moonraker_url="http://moonraker.invalid")
        self.env[SYSTEM_ROOT_ENV] = str(self.root)
        boot_id = self.printer_root / "boot-id"
        boot_id.write_text("boot-one\n", encoding="utf-8")
        self.env["VO_BOOT_ID_PATH"] = str(boot_id)
        self.paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=self.env)
        self.manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        bundle = _bundle("1")
        real = vo_screen_service.app_files
        patcher = mock.patch.object(vo_screen_service, "app_files", lambda bundle_root: real(bundle))
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self):
        run_install(self.paths, self.manifest, PlainReporter(io.StringIO()), input_stream=None, environ=self.env,
                    urlopen=moonraker_urlopen(saved_variables_path=self.paths.config_root / "saved_variables.cfg"),
                    run=self.host)

    def running(self) -> list[str]:
        return sorted(touchscreen.running(self.host, self.root))

    def boot(self) -> list[str]:
        for unit in touchscreen.UNITS:
            state = self.root / "systemd" / f"{unit}.json"
            if state.exists():
                state.write_text(json.dumps({**json.loads(state.read_text()), "active": "inactive"}))
        for unit in touchscreen.UNITS:
            self.host(["systemctl", "start", unit])
        return self.running()

    def vo_screen_files(self) -> list[Path]:
        return [self.root / path.lstrip("/") for path in (
            vo_screen_service.UNIT_FILE, vo_screen_service.FALLBACK_UNIT_FILE, vo_screen_service.CHECK_FILE,
            vo_screen_service.QIDI_DROPIN_FILE, vo_screen_service.BACKLIGHT_RULE_FILE, vo_screen_service.APP_MARKER)]

    def test_an_install_puts_the_vo_screen_on_and_uninstall_leaves_only_qidis_app(self):
        for keep in (False, True):
            with self.subTest(keep_system_optimizations=keep):
                self.setUp()
                # A new install, QIDI's app on the screen: the VO screen takes it once its copy is in place.
                self.install()
                self.assertTrue(all(path.is_file() for path in self.vo_screen_files()))
                vo_state = json.loads((self.root / "systemd" / f"{VO}.json").read_text())
                self.assertEqual(vo_state["enabled"], "enabled")
                self.assertEqual(self.running(), [VO])
                self.assertEqual(self.boot(), [VO])
                # An update keeps the choice, here QIDI's app chosen since.
                touchscreen.write_choice(self.paths.printer_data_root, touchscreen.QIDI, "ui")
                (self.root / "home/qidi/printer_data").mkdir(parents=True, exist_ok=True)
                touchscreen.write_choice(self.root / "home/qidi/printer_data", touchscreen.QIDI, "ui")
                self.assertEqual(self.boot(), [QIDI])
                self.install()
                self.assertEqual(self.running(), [QIDI])
                touchscreen.write_choice(self.paths.printer_data_root, touchscreen.VALVE_OIL, "ui")
                touchscreen.write_choice(self.root / "home/qidi/printer_data", touchscreen.VALVE_OIL, "ui")
                self.assertEqual(self.boot(), [VO])
                run_uninstall(self.paths, self.manifest, load_supported_upgrade_sources(
                    REPO_ROOT / "installer/supported_upgrade_sources.yaml"), PlainReporter(io.StringIO()),
                    input_stream=None, urlopen=moonraker_urlopen(), environ=self.env, run=self.host,
                    system_options=SystemOptimizationCliOptions(keep_system_optimizations=keep))
                self.assertEqual([path for path in self.vo_screen_files() if path.exists()], [])
                self.assertFalse((self.root / vo_screen_service.APP_DIR.lstrip("/")).exists())
                self.assertFalse(touchscreen.choice_path(self.paths.printer_data_root).exists())
                self.assertEqual(self.running(), [QIDI])
                self.assertEqual(self.boot(), [QIDI])


def _bundle(version: str) -> Path:
    """A bundle holding the files the VO screen's copy takes, with a stand-in for its package."""
    bundle = temp_path("vo-screen-bundle")
    for name in vo_screen_service.APP_FILES:
        (bundle / name).parent.mkdir(parents=True, exist_ok=True)
        (bundle / name).write_bytes((REPO_ROOT / name).read_bytes())
    package = bundle / "installer/system/vo_screen"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(f"VERSION = {version!r}\n")
    (package / "__main__.py").write_text("from . import VERSION\n")
    images = bundle / "installer/system/touchscreen"
    images.mkdir(parents=True)
    (images / "touch-ui.bin").write_bytes(b"images")
    return bundle


def _status_service(printer: Printer):
    """The status service, reading the printer's files."""
    path = REPO_ROOT / "installer/system/vo_status.py"
    spec = importlib.util.spec_from_file_location("vo_status_screen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SCREEN_CHOICE_FILE = printer.printer_data / touchscreen.CHOICE_FILE
    module.SCREEN_FALLBACK_FILE = printer.root / touchscreen.FALLBACK_FILE.lstrip("/")
    return module


if __name__ == "__main__":
    unittest.main()


class UnsupportedPanelExitTest(unittest.TestCase):
    def test_the_unit_does_not_retry_the_exit_the_vo_screen_uses_for_an_unsupported_panel(self):
        from installer.runtime import vo_screen_service
        from installer.system.vo_screen.app import UNSUPPORTED_PANEL

        self.assertIn(f"RestartPreventExitStatus={UNSUPPORTED_PANEL}\n", vo_screen_service.UNIT_CONTENT)

