from __future__ import annotations

import importlib.util
import io
import logging
import os
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

from installer.tests.klipper_fakes import Reactor, load_extra
from installer.tests.klipper.test_save_variables_fast import (
    AUTOSAVE_HEADER, ConfigError, Klipper, PRINTER_CFG, PrinterConfig,
    parse_config, split_autosave,
)


class StatusPrinter(Klipper):
    def __init__(self, module, cfg, native=None):
        self.module, self.cfg = module, cfg
        self.reactor = Reactor()
        self.console, self.restarts = [], []
        self.commands = {}
        if native is None:
            self.configfile = PrinterConfig("[probe]\nz_offset = 0.100\n", cfg.parent)
            self.configfile.status_save_pending = {}
            self.configfile.save_config_pending = False
            self.fileconfig = self.configfile.loaded_fileconfig
            # Native pre-split status is built only after extra loading.
            self.configfile.status_raw_config = {}
            self.commands = {"SAVE_CONFIG": self.native_save, "SAVE_CONFIG_QD": self.native_save}
        else:
            self.configfile = native.PrinterConfig(self)
            self.fileconfig = self.configfile.read_main_config().fileconfig
        self.extra = module.load_config(self)

    def lookup_object(self, name):
        return self if name == "gcode" else self.configfile

    def native_save(self, gcmd):
        # Pre-split QIDI's save-without-restart path writes the autosave snapshot.
        values = self.configfile.autosave.fileconfig
        if not values.sections():
            return
        text = io.StringIO()
        values.write(text)
        regular, _saved = split_autosave(self.cfg.read_text())
        regular = self.configfile._strip_duplicates(regular, self.configfile.autosave)
        data = regular.rstrip() + AUTOSAVE_HEADER + "\n".join(
            ("#*# " + line).strip() for line in text.getvalue().splitlines()) + "\n"
        new = self.cfg.with_suffix(".new")
        new.write_text(data)
        os.replace(new, self.cfg)

    def request_restart(self, command):
        self.restarts.append(command)

    def run(self, command):
        self.commands[command](types.SimpleNamespace(error=ConfigError, respond_raw=self.respond_raw))

    def finish_saves(self):
        thread = self.module._save_thread
        if thread is not None:
            thread.join(5)
            if thread.is_alive():
                raise AssertionError("background save did not finish")

    def callbacks(self):
        callbacks, self.reactor.callbacks = self.reactor.callbacks, []
        for callback in callbacks:
            callback(self.reactor.now)


class PendingConfigLegacyTest(unittest.TestCase):
    split = False

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "printer.cfg"
        self.path.write_text(PRINTER_CFG)
        native = None
        if self.split:
            source = Path(__file__).resolve().parents[3] / "klipper/klippy/configfile.py"
            spec = importlib.util.spec_from_file_location("pending_native_configfile", source.resolve())
            assert spec is not None and spec.loader is not None
            native = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(native)
            config_module = native
        else:
            config_module = types.ModuleType("configfile")
            config_module.AUTOSAVE_HEADER, config_module.error = AUTOSAVE_HEADER, ConfigError
        self.module = load_extra("background_save_config", stand_ins={"configfile": config_module})
        self.printer = StatusPrinter(self.module, self.path, native)
        self.addCleanup(self.printer.finish_saves)
        self.config = self.printer.configfile

    def pending(self):
        status = self.config.get_status(0)
        self.assertEqual(status["save_config_pending"], bool(status["save_config_pending_items"]))
        return status["save_config_pending_items"]

    def save(self):
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.callbacks()

    def native_save(self):
        # QIDI's handler writes on the main loop; the read-back that confirms it runs in the save thread.
        self.printer.run("SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.callbacks()

    def disk(self):
        _regular, saved = split_autosave(self.path.read_text())
        values = parse_config(saved, self.path.parent).fileconfig
        return {s: dict(values.items(s)) for s in values.sections()}

    def test_identical_and_reverted_values_are_not_pending(self):
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})
        self.config.set("probe", "z_offset", "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})

    def test_value_already_saved_outside_autosave_is_not_pending(self):
        self.config.set("probe", "pin", "PB1")
        self.assertEqual(self.pending(), {})

    def test_added_then_removed_section_is_not_pending(self):
        self.config.set("bed_mesh trial", "points", "0.1, 0.2")
        self.config.remove_section("bed_mesh trial")
        self.assertEqual(self.pending(), {})

    def test_background_save_clears_only_after_reactor_acknowledgement(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertTrue(self.pending())
        self.printer.callbacks()
        self.assertEqual(self.pending(), {})

    def test_native_save_without_restart_clears_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        threads = []
        original = self.printer.extra._read_saved
        def recorded(*args):
            threads.append(threading.current_thread())
            return original(*args)
        with mock.patch.object(self.printer.extra, "_read_saved", side_effect=recorded):
            self.printer.run("SAVE_CONFIG_QD")
            self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
            self.assertTrue(self.pending())
            self.printer.finish_saves()
            self.printer.callbacks()
        self.assertEqual(self.pending(), {})
        self.assertTrue(threads)
        self.assertNotIn(threading.current_thread(), threads)

    def test_saved_multiline_mesh_is_not_pending(self):
        # bed_mesh.save_profile indents each row of points; reading printer.cfg back strips the indentation.
        points = "\n  0.100000, 0.200000\n  0.300000, 0.400000"
        for save in (self.save, self.native_save):
            with self.subTest(save=save.__name__):
                self.config.set("bed_mesh kamp", "version", "1")
                self.config.set("bed_mesh kamp", "points", points)
                self.assertIn("bed_mesh kamp", self.pending())
                save()
                self.assertEqual(self.disk()["bed_mesh kamp"]["points"], "\n0.100000, 0.200000\n0.300000, 0.400000")
                self.assertEqual(self.pending(), {})
                self.config.set("bed_mesh kamp", "points", points)
                self.assertEqual(self.pending(), {})
                self.config.remove_section("bed_mesh kamp")
                save()

    def test_keyword_arguments_reach_the_native_setter(self):
        self.config.set("probe", "z_offset", value="0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_saved_option_missing_from_readded_section_is_pending(self):
        self.config.set("probe", "samples", "3")
        self.save()
        self.assertEqual(self.pending(), {})
        self.config.remove_section("probe")
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.100"}})
        self.save()
        self.assertEqual(self.disk(), {"probe": {"z_offset": "0.100"}})
        self.assertEqual(self.pending(), {})

    def test_final_saved_section_can_be_removed_and_saved(self):
        self.config.remove_section("probe")
        self.assertEqual(self.pending(), {"probe": None})
        self.save()
        self.assertEqual(self.disk(), {})
        self.assertEqual(self.pending(), {})

    def test_native_noop_does_not_acknowledge_unsaved_section_removal(self):
        self.config.remove_section("probe")
        self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": None})

    def test_write_failure_preserves_pending_and_reports_error(self):
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with mock.patch.object(os, "replace", side_effect=OSError("write failed")):
            self.save()
        self.assertEqual(self.path.read_text(), before)
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_flush_failure_preserves_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(os, "fsync", side_effect=OSError("flush failed")):
            self.save()
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_native_flush_failure_preserves_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.module, "_fsync_saved", side_effect=OSError("flush failed")):
            self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)

    def test_newer_edits_and_reverts_survive_background_completion(self):
        for latest in ("0.300", "0.100"):
            with self.subTest(latest=latest):
                self.config.set("probe", "z_offset", "0.250")
                entered, release = threading.Event(), threading.Event()
                original = self.printer.extra._write
                def held(*args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("save gate was not released")
                    return original(*args)
                with mock.patch.object(self.printer.extra, "_write", side_effect=held):
                    self.printer.run("VO_SAVE_CONFIG_QD")
                    try:
                        self.assertTrue(entered.wait(5))
                        self.config.set("probe", "z_offset", latest)
                    finally:
                        release.set()
                    self.printer.finish_saves()
                self.printer.callbacks()
                self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
                self.assertEqual(self.pending(), {"probe": {"z_offset": latest}})

    def test_new_section_removal_survives_completion(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.remove_section("probe")
        self.printer.callbacks()
        self.assertEqual(self.pending(), {"probe": None})

    def test_readback_failure_does_not_acknowledge_written_values(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.printer.extra, "_read_saved", side_effect=OSError("read failed")):
            self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})
        self.assertTrue(self.printer.console)
        self.save()
        self.assertEqual(self.pending(), {})

    def test_failed_flush_then_revert_does_not_claim_disk_is_unchanged(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(self.module, "_fsync_path", side_effect=OSError("directory flush failed")):
            self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.config.set("probe", "z_offset", "0.100")
        self.assertTrue(self.config.get_status(0)["save_config_pending"])
        self.save()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.100")
        self.assertEqual(self.pending(), {})

    def test_out_of_order_background_callbacks_keep_latest_baseline(self):
        for value in ("0.250", "0.300"):
            self.config.set("probe", "z_offset", value)
            self.printer.run("VO_SAVE_CONFIG_QD")
            self.printer.finish_saves()
        self.printer.reactor.callbacks.reverse()
        self.printer.callbacks()
        self.assertEqual(self.pending(), {})
        self.config.set("probe", "z_offset", "0.250")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_older_callback_cannot_erase_newer_save_failure(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.set("probe", "z_offset", "0.300")
        with mock.patch.object(self.module, "_fsync_saved", side_effect=OSError("flush failed")):
            self.printer.run("SAVE_CONFIG_QD")
        self.config.set("probe", "z_offset", "0.100")
        self.printer.callbacks()
        self.assertTrue(self.config.get_status(0)["save_config_pending"])
        self.save()
        self.assertEqual(self.pending(), {})

    def test_new_native_write_failure_keeps_original_exception_and_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        with mock.patch.object(os, "rename", side_effect=OSError("rename failed")), \
             mock.patch.object(os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises((ConfigError, OSError)):
                self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.pending(), {"probe": {"z_offset": "0.250"}})

    def test_native_save_refused_before_writing_then_reverted_is_not_pending(self):
        self.config.set("probe", "z_offset", "0.250")
        before = self.path.read_text()
        with mock.patch.object(os, "rename", side_effect=OSError("rename failed")), \
             mock.patch.object(os, "replace", side_effect=OSError("replace failed")):
            with self.assertRaises((ConfigError, OSError)):
                self.printer.run("SAVE_CONFIG_QD")
        self.assertEqual(self.path.read_text(), before)
        self.config.set("probe", "z_offset", "0.100")
        self.assertEqual(self.pending(), {})
        self.assertFalse(self.config.get_status(0)["save_config_pending"])

    def test_restart_save_preserves_the_native_restart_request(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("SAVE_CONFIG")
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.250")
        self.assertEqual(self.pending(), {})
        if self.split:
            self.assertEqual(self.printer.restarts, ["firmware_restart"])

    def test_older_callback_cannot_replace_newer_native_save(self):
        self.config.set("probe", "z_offset", "0.250")
        self.printer.run("VO_SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.config.set("probe", "z_offset", "0.300")
        self.printer.run("SAVE_CONFIG_QD")
        self.printer.finish_saves()
        self.printer.reactor.callbacks.reverse()
        self.printer.callbacks()
        self.assertEqual(self.disk()["probe"]["z_offset"], "0.300")
        self.assertEqual(self.pending(), {})


class PendingConfigSplitTest(PendingConfigLegacyTest):
    split = True
