from __future__ import annotations

import contextlib
import io
import itertools
import json
import signal
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from installer.runtime import thr_firmware
from installer.runtime.auto_update import LOCK_HELD_ENV
from installer.runtime.cli import main
from installer.runtime.safety import THR_RECOVERY_MARKER, ensure_no_recovery_sentinel
from installer.runtime.errors import InstallerError
from installer.tests.firmware import harness
from installer.tests.helpers import REPO_ROOT, build_env
from scripts import flash_thr_firmware as protocol
from scripts.build_thr_firmware import patch_thr


class Printer(harness.Host):
    """A printer whose THR answers the THR tool, behind Moonraker.

    failure: "unknown-app" or "unknown-boot" (the first read finds an image or bootloader nothing admits), "transfer",
    "interrupt", "fell-back", "end-unconfirmed", or "end-unconfirmed-stock" (how the write ends), "readback" (the write
    reports success and the board still holds QIDI's image), or "restore" (Klipper won't start again).
    rescue: how the tool's rescue of an unfinished write ends: "patched" (it finishes the write), "stock" (the board
    runs QIDI's image), or "fail".
    timer: whether the automatic-update timer is installed.
    """

    def __init__(self, manifest, stock, boot, *, patched=False, superseded=False, failure=None, timer=True,
                 rescue="patched", gcc=True):
        states = {service: 'active' for service in protocol.SERVICES if timer or not service.endswith('.timer')}
        states['qidi-client.service'] = 'inactive'
        super().__init__(states, fail_start='klipper.service' if failure == 'restore' else None, gcc=gcc)
        self.manifest = manifest
        self.stock, self.boot = stock, boot
        self.image = patch_thr(stock, manifest) if patched else harness.superseded_image(stock) if superseded else stock
        self.transfer_backups = []
        self.failure = failure
        self.transfers = 0
        self.rescues = []
        self.rescue = rescue
        self.on_transfer = None
        self.recovery_requested = None
        self.snapshots = 0
        self.state = 'standby'
        self.idle_state = 'Ready'
        self.restarting_queries = 0
        self.targets = {'extruder': 0, 'heater_bed': 0, 'heater_generic chamber': 0, 'heater_generic extra': 0}

    def urlopen(self, *args, **kwargs):
        if self.restarting_queries:
            self.restarting_queries -= 1
            raise OSError('Klippy not connected')
        status = {'print_stats': {'state': self.state}, 'webhooks': {'state': 'ready'},
                  'idle_timeout': {'state': self.idle_state}, 'heaters': {'available_heaters': list(self.targets)}}
        status.update({name: {'target': value} for name, value in self.targets.items()})
        thr = self.manifest['thr']
        status['mcu THR'] = {'mcu_version': thr['patched_version'] if protocol.digest(self.image) == thr['patched_sha256']
                             else thr['stock_version']}
        return io.BytesIO(json.dumps({'result': {'status': status}}).encode())

    def tool(self, command, **kwargs):
        def result(code=0):
            return subprocess.CompletedProcess(command, code, stdout='', stderr='')

        assert command[1].endswith('/scripts/flash_thr_firmware.py'), command
        if command[2] == 'snapshot':
            self.snapshots += 1
            destination = Path(command[command.index('--output-dir') + 1])
            destination.mkdir()
            image, boot = self.image, self.boot
            if self.failure == 'unknown-app' and self.snapshots == 1:
                image = image[:-1] + bytes([image[-1] ^ 1])
            if self.failure == 'unknown-boot' and self.snapshots == 1:
                boot = boot[:-1] + bytes([boot[-1] ^ 1])
            if self.failure == 'readback' and self.snapshots == 2:
                image = self.stock
            supported = protocol.digest(boot) in protocol.thr_bootloaders.ADMITTED_BOOTLOADERS
            region = image + b'\xff' * (0x18000 - len(image)) if not supported else None
            protocol.save_snapshot(destination, boot, image, application_region=region)
            return result(0 if supported else protocol.UNSUPPORTED_BOOTLOADER)
        if command[2] == 'transfer':
            self.transfers += 1
            if self.on_transfer:
                self.on_transfer(kwargs)
            self.recovery_requested = '--recover-to-stock' in command
            backup = Path(command[command.index('--backup-dir') + 1])
            self.transfer_backups.append(protocol.digest((backup / 'application.bin').read_bytes()))
            if self.failure == 'interrupt':
                raise KeyboardInterrupt()
            if self.failure == 'transfer':
                return result(1)
            if self.failure == 'fell-back':
                self.image = self.stock  # the tool wrote QIDI's image instead
                return result(protocol.FELL_BACK)
            if self.failure == 'end-unconfirmed-stock':
                return result(protocol.END_UNCONFIRMED)
            self.image = Path(command[command.index('--image') + 1]).read_bytes()
            return result(protocol.END_UNCONFIRMED if self.failure == 'end-unconfirmed' else 0)
        if command[2] == 'rescue':
            # The tool reads everything from the record, and writes the outcome beside the run's backups.
            record = json.loads(Path(command[command.index('--record') + 1]).read_text())
            self.rescues.append(record['phase'])
            directory = Path(record['backup_directory'])
            readback = directory / f'rescue-{len(self.rescues)}'
            code = 1
            if self.rescue != 'fail':
                self.image = (Path(record['rescue']['image']).read_bytes() if self.rescue == 'patched'
                              else self.stock)
                readback.mkdir()
                protocol.save_snapshot(readback, self.boot, self.image)
                code = 0 if self.rescue == 'patched' else protocol.FELL_BACK
            (directory / protocol.RESCUE_RESULT).write_text(json.dumps({'exit': code, 'readback': str(readback)}))
            return result(code)
        raise AssertionError('Unexpected external operation: ' + str(command))


class ThrFirmwareFlowTests(unittest.TestCase):
    def fixture(self, *, profile=protocol.thr_bootloaders.FIRST, **kwargs):
        manifest, stock, boot = harness.synthetic_manifest('max4-thr-valve-oil-v1.json')
        paths, reporter = harness.printer_home(
            'thr-firmware-flow-', config={}, firmware=harness.qidi_firmware(),
            bundle={'scripts/flash_thr_firmware.py': '# the Printer fake answers for the tool',
                    'installer/system/vo_thr_catch.py': (REPO_ROOT / 'installer/system/vo_thr_catch.py').read_text(),
                    'installer/system/vo_thr_catch.c': (REPO_ROOT / 'installer/system/vo_thr_catch.c').read_text(),
                    'firmware/max4-thr-valve-oil-v1.json': json.dumps(manifest)})
        printer = Printer(manifest, stock, boot, **kwargs)
        printer.profile = replace(profile, sha256=protocol.digest(boot))
        units = paths.printer_data_root.parent / 'systemd'
        units.mkdir()
        for name, value in (('SYSTEMD_DIR', units), ('CATCH_SCRIPT', units / 'vo_thr_catch.py'),
                            ('CATCH_BINARY', units / 'vo_thr_catch'),
                            ('GENERATOR', units / 'system-generators/vo-thr-catch')):
            patcher = patch.object(thr_firmware, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return paths, printer, reporter

    @contextlib.contextmanager
    def patched_profiles(self, printer, admit=True):
        profiles = protocol.thr_bootloaders
        with patch.dict(profiles.PROFILES, {printer.profile.sha256: printer.profile}), patch.object(
            profiles, 'ADMITTED_BOOTLOADERS', frozenset((printer.profile.sha256,)) if admit else frozenset(),
        ):
            yield

    def execute(self, paths, printer, reporter, *, admit=True, **kwargs):
        with self.patched_profiles(printer, admit):
            return thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, **harness.seams(printer), **kwargs)

    def test_stock_and_already_patched_boards_preserve_evidence_and_service_states(self):
        for profile in protocol.thr_bootloaders.PROFILES.values():
            for patched, timer in itertools.product((False, True), repeat=2):
                with self.subTest(profile=profile.sha256, patched=patched, timer=timer):
                    paths, printer, reporter = self.fixture(profile=profile, patched=patched, timer=timer)
                    if not timer:
                        printer.idle_state = 'Idle'
                    printer.restarting_queries = 3
                    outcome = self.execute(paths, printer, reporter)
                    self.assertEqual(outcome, thr_firmware.CURRENT if patched else thr_firmware.FLASHED)
                    self.assertEqual(printer.transfers, 0 if patched else 1)
                    self.assertEqual(printer.states, printer.original)
                    self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                    directories = list((paths.printer_data_root / '.vo_thr_firmware_backups').iterdir())
                    self.assertEqual(len(directories), 1)
                    evidence = json.loads((directories[0] / 'verification.json').read_text())
                    self.assertTrue(evidence['verified'])
                    self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['patched_sha256'])
                    self.assertEqual((directories[0] / 'before/bootloader.bin').read_bytes(), printer.boot)
                    if not patched:
                        self.assertEqual((directories[0] / 'before/application.bin').read_bytes(), printer.stock)
                        self.execute(paths, printer, reporter)
                        self.assertEqual(printer.transfers, 1)
                        self.assertEqual(printer.states, printer.original)

    def test_earlier_fix_is_updated_from_qidi_stock_image(self):
        paths, printer, reporter = self.fixture(superseded=True)
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        self.assertEqual((printer.transfers, printer.states), (0, printer.original))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        update = paths.printer_data_root.parent / 'update'
        update.mkdir()
        (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)
        self.execute(paths, printer, reporter)
        self.assertEqual(printer.transfers, 1)
        self.assertEqual(printer.transfer_backups, [printer.manifest['thr']['stock_sha256']])
        self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_unsafe_preconditions_and_unknown_images_never_program(self):
        for case in ('printing', 'paused', 'unknown-state', 'chamber-hot', 'extra-heater-hot', 'malformed-target', 'unknown-app', 'never-ready'):
            with self.subTest(case=case):
                paths, printer, reporter = self.fixture(failure=case)
                if case in ('printing', 'paused', 'unknown-state'):
                    printer.state = case
                if case == 'chamber-hot':
                    printer.targets['heater_generic chamber'] = 60
                if case == 'extra-heater-hot':
                    printer.targets['heater_generic extra'] = 40
                if case == 'never-ready':
                    printer.restarting_queries = 1000
                if case == 'malformed-target':
                    printer.targets['extruder'] = False
                with self.assertRaises(thr_firmware.ThrFirmwareError):
                    self.execute(paths, printer, reporter)
                self.assertEqual(printer.transfers, 0)
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_unrecognized_and_unadmitted_bootloaders_capture_without_firmware_blocker(self):
        for failure, profile, admit in (
            ('unknown-boot', protocol.thr_bootloaders.FIRST, True),
            (None, protocol.thr_bootloaders.SECOND, False),
        ):
            with self.subTest(failure=failure, profile=profile.sha256):
                paths, printer, reporter = self.fixture(failure=failure, profile=profile)
                self.execute(paths, printer, reporter, admit=admit)
                self.assertEqual(printer.transfers, 0)
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
                capture = directory / 'before'
                self.assertEqual((capture / 'application-region.bin').stat().st_size, 0x18000)
                for path in capture.iterdir():
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                summary = json.loads((capture / 'report.json').read_text())
                self.assertFalse(summary['supported_bootloader'])
                self.assertEqual(len(summary['bootloader_page_sha256']), 16)
                self.assertFalse((directory / 'verification.json').exists())
                self.assertIn('THR firmware was not changed', reporter.stream.getvalue())
                self.assertIn(str(capture / 'report.json'), reporter.stream.getvalue())
                ensure_no_recovery_sentinel(paths.recovery_sentinel_path)

    def test_unverified_service_restoration_retains_blocker(self):
        paths, printer, reporter = self.fixture(failure='restore')
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter, admit=False)
        self.assertTrue((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        self.assertEqual(printer.transfers, 0)
        # Klipper wouldn't start; the services after it are started anyway.
        self.assertEqual((printer.states['klipper.service'], printer.states['vo-auto-update.timer']),
                         ('inactive', 'active'))

    def test_the_terminal_going_away_or_ctrl_c_does_not_stop_a_flash(self):
        paths, printer, reporter = self.fixture()
        printer.on_transfer, seen = harness.terminal_goes_away(reporter)
        interrupt = signal.getsignal(signal.SIGINT)
        try:
            outcome = self.execute(paths, printer, reporter)
        except KeyboardInterrupt:
            self.fail('Ctrl-C stopped the flash mid-write')
        self.assertEqual((outcome, seen), (thr_firmware.FLASHED, [(True, signal.SIG_IGN)]))
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        self.assertIs(signal.getsignal(signal.SIGINT), interrupt)  # Ctrl-C works again afterwards

    def test_tool_transfer_ignores_the_terminal_until_it_ends(self):
        paths, printer, reporter = self.fixture()
        backup = paths.printer_data_root / 'backup'
        backup.mkdir()
        protocol.save_snapshot(backup, printer.boot, printer.stock)
        image = paths.printer_data_root / 'image.bin'
        image.write_bytes(patch_thr(printer.stock, printer.manifest))
        seen = []

        def reset(*args, **kwargs):
            seen.append((signal.getsignal(signal.SIGHUP), signal.getsignal(signal.SIGINT)))
            raise ValueError('stop before the bootloader')

        profiles = protocol.thr_bootloaders
        with patch.object(protocol, 'FIRMWARE', paths.bundle_root / 'firmware'), \
                patch.dict(profiles.PROFILES, {printer.profile.sha256: printer.profile}), \
                patch.object(profiles, 'ADMITTED_BOOTLOADERS', frozenset((printer.profile.sha256,))), \
                patch.object(protocol, 'require_ownership'), patch.object(protocol, 'application_session', side_effect=reset), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(protocol.main(['transfer', '--image', str(image), '--backup-dir', str(backup), '--reset',
                                            '--confirm-write', '--printer-idle-confirmed']), 1)
        self.assertEqual(seen, [(signal.SIG_IGN, signal.SIG_IGN)])
        self.assertIsNot(signal.getsignal(signal.SIGINT), signal.SIG_IGN)

    def install_asks_klipper(self, paths):
        """Whether ./install.sh on this printer gets as far as asking Klipper for its state, which a new install does
        before it stops a service, reads a board, or installs anything. The run is stopped there."""
        env = build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')
        with patch('installer.runtime.cli.ensure_klipper_ready_for_new_install',
                   side_effect=InstallerError('stopped at the Klipper check')) as asked:
            self.assertEqual(main(['install', '--yes', '--plain'], bundle_root=REPO_ROOT, environ=env, stream=io.StringIO()), 1)
        return asked.called

    def test_unfinished_writes_are_finished_by_the_rescue(self):
        for failure, rescue in itertools.product(('transfer', 'readback', 'end-unconfirmed-stock'), ('patched', 'stock')):
            with self.subTest(failure=failure, rescue=rescue):
                paths, printer, reporter = self.fixture(failure=failure, rescue=rescue)
                outcome = self.execute(paths, printer, reporter)
                self.assertEqual(outcome, thr_firmware.FLASHED if rescue == 'patched' else thr_firmware.FELL_BACK)
                self.assertEqual(printer.rescues, ['programming'])
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
                evidence = json.loads((directory / 'verification.json').read_text())
                expected = 'patched_sha256' if rescue == 'patched' else 'stock_sha256'
                self.assertEqual(evidence['application_sha256'], printer.manifest['thr'][expected])

    def test_a_flash_that_cannot_be_finished_now_is_finished_by_the_next_run(self):
        for failure in ('transfer', 'interrupt'):
            with self.subTest(failure=failure):
                paths, printer, reporter = self.fixture(failure=failure, rescue='fail')
                marker = paths.printer_data_root / THR_RECOVERY_MARKER
                with self.assertRaises(KeyboardInterrupt if failure == 'interrupt' else thr_firmware.ThrFirmwareError):
                    self.execute(paths, printer, reporter)
                # The THR may hold half an image: the services stay stopped and the record stays, so nothing else
                # runs until the flash is finished.
                self.assertTrue(marker.is_file())
                self.assertTrue(all(state == 'inactive' for state in printer.states.values()))
                with self.assertRaises(InstallerError):
                    ensure_no_recovery_sentinel(paths.recovery_sentinel_path)
                printer.failure, printer.rescue = None, 'patched'
                with self.patched_profiles(printer):
                    outcome = thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer))
                self.assertEqual(outcome, thr_firmware.FLASHED)
                self.assertFalse(marker.exists())
                self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
                self.assertEqual(printer.states['klipper.service'], 'active')
                self.assertTrue((paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json').is_file())
                ensure_no_recovery_sentinel(paths.recovery_sentinel_path)

    def test_boot_unit_settles_the_rescue_it_ran(self):
        for rescue, settled, gcc in (('patched', True, True), ('stock', True, True), ('fail', False, True),
                                     ('patched', True, False)):
            with self.subTest(rescue=rescue, gcc=gcc):
                paths, printer, reporter = self.fixture(failure='interrupt', rescue=rescue, gcc=gcc)
                if not gcc:
                    # One built from other source is never left for the generator to start.
                    thr_firmware.CATCH_BINARY.write_text('other\n')
                marker = paths.printer_data_root / THR_RECOVERY_MARKER
                with self.assertRaises(KeyboardInterrupt):
                    self.execute(paths, printer, reporter)
                unit = (thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).read_text()
                lines = unit.splitlines()
                # It runs before Klipper takes the THR's serial port, only while the record exists, and starts with the
                # THR tool's rescue of that record.
                self.assertIn('klipper.service', next(line for line in lines if line.startswith('Before=')).split('=')[1].split())
                self.assertIn('ConditionPathExists=' + str(marker), lines)
                first = next(line for line in lines if line.startswith('ExecStart='))
                self.assertIn('flash_thr_firmware.py rescue --record ' + str(marker), first)
                self.assertIn('--at-boot', first)
                # Before it, root's catch, from the root-owned copy the installer made of it.
                self.assertIn(f'ExecStartPre=-+/usr/bin/python3 -I -S {thr_firmware.CATCH_SCRIPT}', lines)
                self.assertEqual(thr_firmware.CATCH_SCRIPT.read_bytes(),
                                 (REPO_ROOT / 'installer/system/vo_thr_catch.py').read_bytes())
                # The generator starts the catch earlier still, only while the record exists and once per boot.
                generator = thr_firmware.GENERATOR.read_text()
                self.assertTrue(thr_firmware.GENERATOR.stat().st_mode & 0o100)
                self.assertIn(f"[ -e '{marker}' ] || exit 0", generator)
                self.assertIn('[ -e /run/vo-thr-catch.started ] && exit 0', generator)
                # It starts the catch compiled on the printer, built from this bundle's source; on a printer without a C
                # compiler, the same catch in Python.
                self.assertIn(f'{thr_firmware.CATCH_SCRIPT} --early', generator)
                self.assertIn(f'{thr_firmware.CATCH_BINARY} --early', generator)
                self.assertEqual(thr_firmware._catch_build(printer.run, thr_firmware.CATCH_BINARY),
                                 protocol.digest((REPO_ROOT / 'installer/system/vo_thr_catch.c').read_bytes()) if gcc
                                 else None)
                self.assertIn('vo-auto-update.service',
                              next(line for line in lines if line.startswith('Before=')).split('=')[1].split())
                self.assertIn(thr_firmware.RESCUE_UNIT, printer.enabled)
                printer.tool(['python', first.split()[1], 'rescue', '--record', str(marker)])
                with patch.dict('os.environ', build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')), \
                        self.patched_profiles(printer):
                    code = thr_firmware.boot_main([], bundle_root=paths.bundle_root)
                self.assertEqual((code, marker.exists()), (0, False) if settled else (1, True))
                shaper = paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json'
                self.assertEqual(shaper.exists(), rescue == 'patched')

    def test_a_rescue_at_boot_leaves_ownership_to_the_units_ordering(self):
        # Early in boot systemd can take seconds to answer, more than a THR's startup window allows; the unit is
        # ordered before every service that could take the port (test_boot_unit_settles_the_rescue_it_ran).
        with patch.object(protocol.subprocess, 'run', side_effect=AssertionError('asked systemd at boot')):
            protocol.require_ownership(True, at_boot=True)
            with self.assertRaises(ValueError):
                protocol.require_ownership(False, at_boot=True)

    def test_a_rescue_keeps_the_journal_it_resumes_from(self):
        # A rescue writes the same journal as it sends; until it writes a packet of its own, the transfer's packet is
        # what a later rescue resumes from.
        paths, printer, reporter = self.fixture()
        journal = paths.printer_data_root / 'progress.json'
        protocol.Journal(journal).packet(protocol.digest(printer.stock), 7)
        rescue = protocol.Journal(journal)
        rescue.sent(force=True)
        self.assertEqual(protocol.read_journal(journal, (printer.stock,))[0], (printer.stock, 7))

    def install_asks_klipper(self, paths, finish):
        """Whether ./install.sh on this printer gets as far as asking Klipper for its state, which a new install does
        before it stops a service, reads a board, or installs anything, after `finish` takes any THR record. The run
        is stopped there."""
        env = build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')
        with patch('installer.runtime.cli.ensure_klipper_ready_for_new_install',
                   side_effect=InstallerError('stopped at the Klipper check')) as asked, \
                patch.object(thr_firmware, 'finish_pending', side_effect=finish) as finished:
            self.assertEqual(main(['install', '--yes', '--plain'], bundle_root=REPO_ROOT, environ=env, stream=io.StringIO()), 1)
        return finished.called, asked.called

    def test_an_install_finishes_a_pending_flash_before_anything_else(self):
        paths, printer, reporter = self.fixture(failure='interrupt', rescue='fail')
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        with self.assertRaises(KeyboardInterrupt):
            self.execute(paths, printer, reporter)

        def cannot(**kwargs):
            raise thr_firmware.ThrFirmwareError('the THR did not answer')
        self.assertEqual(self.install_asks_klipper(paths, cannot), (True, False))
        self.assertTrue(marker.is_file())
        self.assertEqual(self.install_asks_klipper(paths, lambda **kwargs: marker.unlink()), (True, True))

    def test_every_admitted_bootloader_is_flashed_in_recovery_mode_with_its_rescue_in_place(self):
        for profile in protocol.thr_bootloaders.PROFILES.values():
            with self.subTest(profile=profile.sha256):
                paths, printer, reporter = self.fixture(profile=profile)
                seen = []

                def before_erase(kwargs, paths=paths):
                    record = json.loads((paths.printer_data_root / THR_RECOVERY_MARKER).read_text())
                    seen.append(('rescue' in record, (thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).is_file(),
                                 thr_firmware.RESCUE_UNIT in printer.enabled))
                printer.on_transfer = before_erase
                self.execute(paths, printer, reporter)
                self.assertTrue(printer.recovery_requested)
                self.assertEqual(seen, [(True, True, True)])

    def test_bootloaders_without_validated_recovery_are_never_erased(self):
        paths, printer, reporter = self.fixture(profile=replace(protocol.thr_bootloaders.FIRST, tick=None))
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        self.assertEqual(printer.transfers, 0)
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_fallen_back_transfer_restores_services_without_blocker_or_calibration_loss(self):
        paths, printer, reporter = self.fixture(profile=protocol.thr_bootloaders.SECOND, failure='fell-back')
        # The THR still runs the firmware the saved input shaper calibration was measured with; only a FLASHED outcome
        # has the installer ask for a new calibration.
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FELL_BACK)
        self.assertEqual(printer.transfers, 1)
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
        evidence = json.loads((directory / 'verification.json').read_text())
        self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['stock_sha256'])

    def test_unconfirmed_end_is_settled_by_readback(self):
        paths, printer, reporter = self.fixture(profile=protocol.thr_bootloaders.SECOND, failure='end-unconfirmed')
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)
        self.assertEqual(printer.rescues, [])
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_dry_run_and_unsupported_firmware_do_not_access_uart_or_services(self):
        paths, printer, reporter = self.fixture()
        def forbidden(*args, **kwargs):
            raise AssertionError('Preview or admission accessed services/UART')
        thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, dry_run=True, run=forbidden, urlopen=printer.urlopen)
        self.assertEqual(sorted(paths.printer_data_root.iterdir()), [paths.config_root, paths.firmware_manifest_path])
        # Unsupported firmware, and a supported one that isn't the target (another Klipper), never reach the THR.
        for firmware in ('09.09.09.09', '01.01.06.05'):
            paths.firmware_manifest_path.write_text('{"SOC":{"version":"%s"}}' % firmware)
            with self.subTest(firmware=firmware), self.assertRaises(InstallerError):
                thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, run=forbidden, urlopen=printer.urlopen)

    def test_services_stopped_by_the_caller_are_left_to_it(self):
        # A firmware update stops Klipper, Moonraker, and the touchscreen itself and starts them again afterwards.
        paths, printer, reporter = self.fixture()
        printer.stopped_by_caller()
        self.assertEqual(self.execute(paths, printer, reporter, services_stopped=True, environ={LOCK_HELD_ENV: '1'}),
                         thr_firmware.FLASHED)
        self.assertEqual((printer.transfers, set(printer.states.values())), (1, {'inactive'}))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())


class ThrFirmwareScriptTests(ThrFirmwareFlowTests.__base__):
    """thr-firmware.sh: what an operator runs to check the THR, put QIDI's firmware back, or Valve Oil's on again."""

    fixture = ThrFirmwareFlowTests.fixture
    patched_profiles = ThrFirmwareFlowTests.patched_profiles

    def script(self, paths, printer, reporter, action, answer='FLASH\n', **kwargs):
        with self.patched_profiles(printer):
            return thr_firmware.run_thr_firmware(paths=paths, reporter=reporter, action=action,
                                                 input_stream=io.StringIO(answer), **harness.seams(printer), **kwargs)

    def backups(self, paths):
        return paths.printer_data_root / thr_firmware.BACKUP_DIRECTORY

    def installed(self, paths):
        from installer.runtime.board_firmware import admission_path
        admission_path(paths).write_text('{}')

    def test_restore_puts_qidi_image_back_from_the_backup_an_install_kept(self):
        for installed in (False, True):
            with self.subTest(installed=installed):
                paths, printer, reporter = self.fixture()
                if installed:
                    self.installed(paths)
                # An install flashed Valve Oil's image and kept QIDI's in its backup.
                with self.patched_profiles(printer):
                    thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, **harness.seams(printer))
                self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
                shaper = paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json'
                shaper.unlink(missing_ok=True)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual(printer.image, printer.stock)
                self.assertEqual(printer.transfers, 2)
                # The transfer's fallback is QIDI's image too, and its bootloader the board's own.
                self.assertEqual(printer.transfer_backups[-1], printer.manifest['thr']['stock_sha256'])
                self.assertTrue(printer.recovery_requested)
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                evidence = json.loads(sorted(self.backups(paths).glob('thr-*/verification.json'),
                                             key=lambda path: path.stat().st_mtime_ns)[-1].read_text())
                self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['stock_sha256'])
                # Valve Oil's boot rescue stays only where Valve Oil is installed, with Fluidd's calibration warning.
                unit = thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT
                self.assertEqual((unit.exists(), thr_firmware.GENERATOR.exists(), thr_firmware.CATCH_SCRIPT.exists()),
                                 (installed,) * 3)
                self.assertEqual(thr_firmware.RESCUE_UNIT in printer.enabled, installed)
                self.assertEqual(shaper.exists(), installed)
                # Run again, it reads the board (the earlier fix reported QIDI's version too) and writes nothing.
                self.assertEqual(self.script(paths, printer, reporter, 'status'), 0)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual((printer.transfers, printer.states), (2, printer.original))

    def test_restore_takes_qidi_image_from_update_and_never_writes_without_it(self):
        paths, printer, reporter = self.fixture(patched=True)
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.script(paths, printer, reporter, 'restore')
        self.assertEqual((printer.transfers, printer.states), (0, printer.original))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        update = paths.printer_data_root.parent / 'update'
        update.mkdir()
        (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual((printer.image, printer.states), (printer.stock, printer.original))

    def test_a_board_reporting_qidis_version_is_read_since_the_earlier_fix_reports_it_too(self):
        for superseded in (False, True):
            with self.subTest(superseded=superseded):
                paths, printer, reporter = self.fixture(superseded=superseded)
                if superseded:
                    update = paths.printer_data_root.parent / 'update'
                    update.mkdir()
                    (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual((printer.image, printer.transfers), (printer.stock, int(superseded)))
                self.assertEqual(printer.states, printer.original)

    def test_a_restore_that_falls_back_has_written_qidis_image(self):
        paths, printer, reporter = self.fixture(patched=True, failure='fell-back')
        self.qidi_image_in_update(paths, printer)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual((printer.image, printer.states), (printer.stock, printer.original))

    def qidi_image_in_update(self, paths, printer):
        update = paths.printer_data_root.parent / 'update'
        update.mkdir()
        (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)

    def test_cancelled_unsafe_or_automatic_runs_never_touch_the_printer(self):
        for case in ('cancel', 'printing', 'chamber-hot', 'automatic'):
            with self.subTest(case=case):
                paths, printer, reporter = self.fixture(patched=True)
                self.qidi_image_in_update(paths, printer)
                printer.state = 'printing' if case == 'printing' else 'standby'
                printer.targets['heater_generic chamber'] = 60 if case == 'chamber-hot' else 0
                if case == 'cancel':
                    self.assertEqual(self.script(paths, printer, reporter, 'restore', answer='flash\n'), 1)
                else:
                    with self.assertRaises(thr_firmware.ThrFirmwareError):
                        self.script(paths, printer, reporter, 'restore',
                                    **({'environ': {LOCK_HELD_ENV: '1'}} if case == 'automatic' else {}))
                self.assertEqual((printer.service_changes, printer.tool_runs, printer.states), (0, 0, printer.original))
                printer.state, printer.targets['heater_generic chamber'] = 'standby', 0
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual(printer.image, printer.stock)

    def test_install_puts_valve_oils_image_back_after_a_restore(self):
        paths, printer, reporter = self.fixture(patched=True)
        self.qidi_image_in_update(paths, printer)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual(self.script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
        transfers = printer.transfers
        self.assertEqual(self.script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(printer.transfers, transfers)

    def test_an_unfinished_restore_is_finished_as_a_restore(self):
        paths, printer, reporter = self.fixture(patched=True, failure='interrupt', rescue='fail')
        self.qidi_image_in_update(paths, printer)
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        with self.assertRaises(KeyboardInterrupt):
            self.script(paths, printer, reporter, 'restore')
        self.assertTrue(json.loads(marker.read_text())['rescue']['restore'])
        printer.failure, printer.rescue = None, 'patched'
        with self.patched_profiles(printer):
            self.assertEqual(thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer)),
                             thr_firmware.FLASHED)
        self.assertEqual((printer.image, marker.exists()), (printer.stock, False))
        # The rescue unit the write needed goes with the next run on a printer without Valve Oil.
        self.assertTrue((thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).exists())
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual(printer.transfers, 1)
        self.assertFalse((thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).exists())

    def test_thr_firmware_takes_status_install_and_restore(self):
        from installer.runtime.cli import parse_args
        for action in ('status', 'install', 'restore'):
            self.assertEqual(parse_args(['thr-firmware', action]).box_action, action)
        for argv in (['thr-firmware'], ['thr-firmware', 'rescue'], ['thr-firmware', 'restore', '--box', '1']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                parse_args(argv)
