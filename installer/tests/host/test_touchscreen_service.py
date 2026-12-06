from __future__ import annotations

import io
import subprocess
import unittest
from types import SimpleNamespace

from installer.runtime import install_flow, install_screen, system_optimizations, touchscreen_service
from installer.runtime.errors import InstallerError
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.models import SystemOptimizationCliOptions
from installer.runtime.reporter import PlainReporter, create_reporter
from installer.runtime.runner import run_install
from installer.runtime.uninstall import run_uninstall
from installer.runtime.state_file import load_installed_state
from installer.runtime.system_optimizations import SYSTEM_ROOT_ENV
from installer.tests.helpers import (
    REPO_ROOT,
    build_env,
    copy_base_runtime,
    fake_host_run,
    fake_system_root,
    moonraker_urlopen,
    temp_path,
)

MANIFEST = load_manifest(REPO_ROOT / "installer/package.yaml")
COMPATIBILITY = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")


class TouchscreenServiceTests(unittest.TestCase):
    def test_unit_and_dropin_patches_preserve_unrecognized_files(self):
        self.assertEqual(touchscreen_service.patch_unit(""), touchscreen_service.UNIT_CONTENT)
        self.assertEqual(touchscreen_service.patch_unit(touchscreen_service.UNIT_MARKER + "old\n"),
                         touchscreen_service.UNIT_CONTENT)
        self.assertEqual(touchscreen_service.patch_qidi_dropin(""), touchscreen_service.DROPIN_CONTENT)
        self.assertEqual(touchscreen_service.patch_qidi_dropin(touchscreen_service.DROPIN_MARKER + "old\n"),
                         touchscreen_service.DROPIN_CONTENT)
        with self.assertRaises(InstallerError):
            touchscreen_service.patch_unit("[Unit]\nDescription=Custom\n")
        with self.assertRaises(InstallerError):
            touchscreen_service.patch_qidi_dropin("[Unit]\nConditionPathExists=/custom\n")

    def test_default_install_enables_touchscreen_and_uninstall_restores_stock(self):
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root()
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        boot_id = printer_root / "boot-id"
        boot_id.write_text("boot-one\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(boot_id)
        env[SYSTEM_ROOT_ENV] = str(root)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        urlopen = moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg")
        host_run = fake_host_run(root)

        run_install(
            paths, MANIFEST, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env, auto_updates=False, run=host_run,
        )
        unit = root / touchscreen_service.UNIT_FILE.lstrip("/")
        dropin = root / touchscreen_service.QIDI_DROPIN_FILE.lstrip("/")
        self.assertEqual(unit.read_text(encoding="utf-8"), touchscreen_service.UNIT_CONTENT)
        self.assertEqual(dropin.read_text(encoding="utf-8"), touchscreen_service.DROPIN_CONTENT)

        # Full uninstall removes Valve Oil touchscreen even when --keep-system-optimizations is used.
        run_uninstall(
            paths, MANIFEST, COMPATIBILITY, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env,
            system_options=SystemOptimizationCliOptions(keep_system_optimizations=True),
            run=host_run,
        )
        self.assertFalse(unit.exists())
        self.assertFalse(dropin.exists())

    def test_keep_stock_screen_opt_out_persists_and_can_retire_existing_touchscreen(self):
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root()
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        boot_id = printer_root / "boot-id"
        boot_id.write_text("boot-one\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(boot_id)
        env[SYSTEM_ROOT_ENV] = str(root)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        urlopen = moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg")
        host_run = fake_host_run(root)
        state_path = printer_root / MANIFEST.state_file

        # Opt out on fresh install.
        run_install(
            paths, MANIFEST, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env, auto_updates=False,
            system_options=SystemOptimizationCliOptions(keep_stock_screen=True),
            run=host_run,
        )
        unit = root / touchscreen_service.UNIT_FILE.lstrip("/")
        dropin = root / touchscreen_service.QIDI_DROPIN_FILE.lstrip("/")
        self.assertFalse(unit.exists())
        self.assertFalse(dropin.exists())
        self.assertEqual(load_installed_state(state_path).system_ledger["policy"].get("touchscreen"), "stock")

        # Subsequent default update respects the recorded opt-out.
        run_install(
            paths, MANIFEST, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env, auto_updates=False, run=host_run,
        )
        self.assertFalse(unit.exists())

        # Explicit --touchscreen enables it, and later --keep-stock-screen removes it again.
        run_install(
            paths, MANIFEST, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env, auto_updates=False,
            system_options=SystemOptimizationCliOptions(use_touchscreen=True),
            run=host_run,
        )
        self.assertTrue(unit.exists())
        self.assertTrue(dropin.exists())
        self.assertNotIn("touchscreen", load_installed_state(state_path).system_ledger["policy"])

        run_install(
            paths, MANIFEST, PlainReporter(io.StringIO()),
            urlopen=urlopen, environ=env, auto_updates=False,
            system_options=SystemOptimizationCliOptions(keep_stock_screen=True),
            run=host_run,
        )
        self.assertFalse(unit.exists())
        self.assertFalse(dropin.exists())

    def test_install_flow_asks_touchscreen_question_and_applies_answer(self):
        printer_root = copy_base_runtime(homing_patched=True)
        root = fake_system_root()
        env = build_env(printer_root, moonraker_url="http://moonraker.invalid")
        boot_id = printer_root / "boot-id"
        boot_id.write_text("boot-one\n", encoding="utf-8")
        env["VO_BOOT_ID_PATH"] = str(boot_id)
        env[SYSTEM_ROOT_ENV] = str(root)
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=env)
        urlopen = moonraker_urlopen(saved_variables_path=paths.config_root / "saved_variables.cfg")
        host_run = fake_host_run(root)

        overview = install_flow.plan_install(paths, MANIFEST, environ=env, run=host_run, urlopen=urlopen)
        self.assertIn(install_flow.TOUCHSCREEN, [q.id for q in overview.questions])
        self.assertTrue(overview.touchscreen_on)

        opts = install_flow.system_options_for(
            install_flow.Answers(use_touchscreen=False),
            SystemOptimizationCliOptions(),
        )
        self.assertTrue(opts.keep_stock_screen)
        self.assertFalse(opts.use_touchscreen)

    def test_install_screen_holds_and_restores_vo_touchscreen_service(self):
        root = temp_path("install-screen-vo")
        paths = SimpleNamespace(
            printer_data_root=root,
            moonraker_url="http://moonraker.invalid",
            recovery_sentinel_path=root / ".vo_recovery_required",
            restart_marker_path=root / "none",
        )
        services = {install_screen.VO_TOUCHSCREEN: "active", install_screen.TOUCHSCREEN: "inactive"}
        enabled = {install_screen.VO_TOUCHSCREEN: "enabled"}
        commands: list[list[str]] = []

        def run(command, **kwargs):
            if command[:3] == ["sudo", "-S", "-p"]:
                command = command[4:]
            commands.append(command)
            if command[:2] == ["systemctl", "is-active"]:
                return subprocess.CompletedProcess(command, 0, services.get(command[2], "inactive") + "\n", "")
            if command[:2] == ["systemctl", "is-enabled"]:
                state = enabled.get(command[2], "disabled")
                return subprocess.CompletedProcess(command, 0 if state == "enabled" else 1, state + "\n", "")
            if command[:1] == ["systemctl"] and command[1] in ("start", "stop"):
                services[command[2]] = "inactive" if command[1] == "stop" else "active"
            return subprocess.CompletedProcess(command, 0, "", "")

        with install_screen.held(
            paths=paths,
            reporter=create_reporter(stream=io.StringIO(), prefer_plain=True),
            environ={},
            run=run,
            urlopen=moonraker_urlopen("standby"),
            draw=lambda screen, **kw: True,
        ):
            self.assertEqual(services[install_screen.VO_TOUCHSCREEN], "inactive")
            self.assertIn(["systemctl", "stop", install_screen.VO_TOUCHSCREEN], commands)
        self.assertEqual(services[install_screen.VO_TOUCHSCREEN], "active")
        self.assertIn(["systemctl", "start", install_screen.VO_TOUCHSCREEN], commands)


if __name__ == "__main__":
    unittest.main()
