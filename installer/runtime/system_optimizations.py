from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import urllib.request
import uuid
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from . import messages
from . import adb_usb_only
from . import cpu_governor
from . import static_build
from . import fluidd_filament_config as filament_config
from .fluidd_box_filaments import (
    OPERATION as FLUIDD_BOX_OPERATION,
    SERVICE_WORKER_OPERATION as FLUIDD_SERVICE_WORKER_OPERATION,
    patch_fluidd_bundle,
    patch_fluidd_service_worker,
)
from .klipper_box_config import OPERATION as KLIPPER_BOX_OPERATION, patch_box_config
from . import klipper_chelper
from . import klipper_tree
from .klipper_print_stats_manager import OPERATION as KLIPPER_PRINT_STATS_OPERATION, patch_print_stats_manager
from .fluidd_filament_config import OPERATION as FILAMENT_CONFIG_OPERATION
from .moonraker_file_manager import OPERATION as MOONRAKER_CACHE_OPERATION, patch_file_manager
from . import moonraker_klippy_apis
from . import moonraker_allowed_services
from . import moonraker_fixes
from . import moonraker_speedups
from . import moonraker_spoolman
from . import moonraker_used_extruders
from . import earlier_names
from . import thr_firmware
from . import qidiclient_firmware_popup
from . import addons_service
from . import status_service
from . import auto_update
from . import remote_screen
from . import restart_on_exit
from . import cpu_tuning
from . import service_priority
from . import webcam_id
from . import wifi_wait
from . import zram_swap
from . import printer_disruption
from . import boot_screen
from . import touchscreen
from . import vo_screen_service
from . import box_config
from .auto_update import current_auto_update_checksum
from .errors import InstallerError
from .firmware import detect_firmware, detect_supported_firmware_best_effort
from .fs_atomic import atomic_delete, atomic_write_text, fsync_directory
from .host_reboot import HostRebootError, clear_host_reboot_marker, read_host_reboot_marker, recommend_reboot, write_host_reboot_marker
from .interaction import confirm_yes, prompt_yes
from .models import (
    InstalledState,
    Manifest,
    RuntimePaths,
    SystemOptimizationCliOptions,
    SystemOptimizationsSpec,
    SystemRockchipRootSyncSpec,
)
from .path_safety import ensure_runtime_path_has_no_symlink_components
from .process_restart import server_info_url
from .install_screen import touchscreen_held
from .safety import FIRMWARE_UPDATE_RUN_ENV
from .state_file import StateValidationError, load_installed_state, write_installed_state
from .sudo import authenticate_sudo, run_sudo, run_sudo_ignore_failure, run_sudo_or_raise

SYSTEM_ROOT_ENV = "VO_SYSTEM_ROOT"
DEFAULT_PRINTER_DATA_ROOT = Path("/home/qidi/printer_data")
SYSTEM_BACKUP_DIR = "vo_system_backups"
SYSTEM_JOURNAL = ".vo_system_journal.json"
LEGACY_MIGRATION_JOURNAL = ".vo_system_ledger_migration.json"
LEGACY_MIGRATION_PREFIX = ".ledger-migration-"
LEGACY_MIGRATION_OWNER = ".migration-owner.json"
AI_TOUCHSCREEN_WARNING = (
    "Turn off Settings -> Printing Options -> Spaghetti Detection and Foreign Object "
    "Detection on the touchscreen if you want the screen to match the disabled backend state."
)
QIDICLIENT_ARCHIVE_ROOTS = frozenset(
    {
        "account",
        "block_popup",
        "filament",
        "network",
        "offline_update",
        "set_filament",
        "startup",
    }
)
SYSTEMD_ENABLED_STATES = frozenset({"enabled", "enabled-runtime", "linked", "linked-runtime", "alias", "masked", "masked-runtime", "static", "indirect", "disabled", "generated", "transient", "bad"})
SYSTEMD_ACTIVE_STATES = frozenset({"active", "reloading", "inactive", "failed", "activating", "deactivating", "maintenance", "unknown"})
SERVICE_DISABLED_ENABLED_STATES = frozenset({"disabled", "masked", "masked-runtime"})
SERVICE_DISABLED_ACTIVE_STATES = frozenset({"inactive"})
MOONRAKER_METADATA_OPERATION = "moonraker_metadata_3mf_plate_index"
MOONRAKER_METADATA_PATCH_MARKER = "def _3mf_selected_plate_index(xml_data: str) -> int:"
ROCKCHIP_ROOT_SYNC_OPERATION = "rockchip_root_sync"
# Applied live, but a reboot confirms they start on their own and starts every service fresh.
REBOOT_RECOMMENDING_OPERATIONS = frozenset({
    zram_swap.OPERATION, zram_swap.UNIT_OPERATION, cpu_governor.OPERATION, *service_priority.SERVICES,
    *cpu_tuning.FILES,
})
ROCKCHIP_UNSUPPORTED = frozenset({"unsupported", "conflicting_dropin", "unsafe_path"})
ROCKCHIP_ALREADY_CURRENT = frozenset({"already_current_owned", "already_current_unowned"})
FLUIDD_BUILD_OPERATION = static_build.FLUIDD.operation
VALVE_OIL_UI_OPERATION = static_build.VALVE_OIL_UI.operation
# Package-built web front ends, each installed before the nginx site that serves it and removed after it.
STATIC_BUILDS = {build.operation: build for build in (static_build.FLUIDD, static_build.VALVE_OIL_UI)}
KLIPPER_TREE_OPERATION = klipper_tree.OPERATION
# Restored after everything else: the static builds once nginx stops serving them, and Valve Oil's Klipper once the
# drop-in and launcher that start it are gone.
RESTORED_LAST = frozenset({*STATIC_BUILDS, KLIPPER_TREE_OPERATION})
ZRAM_SWAP_OPERATION = zram_swap.OPERATION
# The modules directory is only ever created where nothing existed or over an earlier package directory, so
# restoration is removal.
ZRAM_SWAP_PREIMAGE = {"path": zram_swap.DESTINATION, "exists": False}
ZRAM_SWAP_UPDATE_PREIMAGE = {"path": zram_swap.DESTINATION, "exists": True, "previous": zram_swap.PREVIOUS}
# Policy and the uninstall prompt cover only these and the service operations; uninstall always undoes every other
# host change, because install makes them regardless of policy.
OPTIONAL_OPERATIONS = frozenset({
    "dns", "apt_sources", "qidiclient_static_gifs", ROCKCHIP_ROOT_SYNC_OPERATION, ZRAM_SWAP_OPERATION, zram_swap.UNIT_OPERATION,
    cpu_governor.OPERATION, adb_usb_only.OPERATION,
})
# QIDI's bundle is patched only while nginx serves it; serving the package build retires these patches.
FLUIDD_BUNDLE_OPERATIONS = (FLUIDD_BOX_OPERATION, FLUIDD_SERVICE_WORKER_OPERATION)
MOONRAKER_SPEEDUPS_OPERATION = moonraker_speedups.OPERATION
# Like the Fluidd build, the speedups directory is only ever created where nothing existed or over an earlier package
# directory, so restoration is removal.
MOONRAKER_SPEEDUPS_PREIMAGE = {"path": moonraker_speedups.DESTINATION, "exists": False}
MOONRAKER_SPEEDUPS_UPDATE_PREIMAGE = {"path": moonraker_speedups.DESTINATION, "exists": True, "previous": moonraker_speedups.PREVIOUS}
MOONRAKER_SERVICE = "moonraker.service"
KLIPPER_SERVICE = "klipper.service"
QIDICLIENT_SERVICE = "qidi-client.service"
SERVICE_NAMES = {
    zram_swap.UNIT: "zram swap",
    "nginx.service": "the web server",
    MOONRAKER_SERVICE: "Moonraker",
    KLIPPER_SERVICE: "Klipper",
    remote_screen.UNIT: "the Printer screen service",
    addons_service.UNIT: "the add-ons service",
    status_service.UNIT: "the Valve Oil status service",
    box_config.UNIT: "the Valve Oil Box monitor",
    auto_update.TIMER_NAME: "the update check",
    QIDICLIENT_SERVICE: "QIDI's touchscreen app",
    touchscreen.VO_SCREEN: "the VO screen",
    cpu_governor.SERVICE: "the CPU governor",
    "crowsnest.service": "the camera",
    cpu_tuning.TUNING_UNIT: "QIDI's CPU tuning",
    cpu_tuning.IRQBALANCE_UNIT: "irqbalance",
    adb_usb_only.SERVICE: "ADB over USB",
}
# Restarted only when already running: a restart that only applies a setting doesn't start a stopped service.
TRY_RESTART_SERVICES = frozenset({adb_usb_only.SERVICE})
STEP_LABELS = {
    ROCKCHIP_ROOT_SYNC_OPERATION: "Speeding up file writes on the printer's storage",
    "dns": "Updating DNS settings",
    "apt_sources": "Updating APT sources",
    "qidiclient_static_gifs": "Replacing touchscreen animations with still images",
    MOONRAKER_METADATA_OPERATION: "Updating Moonraker metadata.py",
    FILAMENT_CONFIG_OPERATION: "Linking the Fluidd filament config",
    FLUIDD_BUILD_OPERATION: "Installing Fluidd",
    VALVE_OIL_UI_OPERATION: "Installing Valve Oil UI",
    MOONRAKER_SPEEDUPS_OPERATION: "Installing Moonraker speedups",
    ZRAM_SWAP_OPERATION: "Installing zram swap",
    KLIPPER_TREE_OPERATION: "Installing Valve Oil's Klipper",
}
SERVICE_STEP_NAMES = {"algo_app.service": "QIDI AI detection"}
# Swap comes up before the services that use memory. nginx goes next so it never serves a removed Fluidd build while
# Moonraker comes back. The touchscreen app goes last so it reconnects to the restarted Moonraker; the Box monitor starts
# after it is patched, and waits for the install to end anyway. Both touchscreen apps restart through
# touchscreen.restart, which acts on the one the operator chose.
RESTART_ORDER = (zram_swap.UNIT, "nginx.service", MOONRAKER_SERVICE, KLIPPER_SERVICE, remote_screen.UNIT, addons_service.UNIT, status_service.UNIT, auto_update.TIMER_NAME, *touchscreen.UNITS, box_config.UNIT)
MOONRAKER_READY_TIMEOUT_SECONDS = 120


@dataclass(frozen=True)
class _GuardedFilePatch:
    label: str
    file: Callable[[SystemOptimizationsSpec], str]
    # None for a binary patch.
    patch: Callable[[str], str] | None
    restart_service: str | None
    missing_message: str | None
    # Unreviewed sources fail the transaction unless the patch is optional for that vendor file.
    skip_unrecognized: bool
    create_if_missing: bool = False
    # Drift fails the install instead of being preserved.
    required: bool = False
    # The file is this systemd unit: apply enables it, restore disables it before removal.
    service_unit: str | None = None
    # The file is a systemd drop-in that takes effect on daemon-reload, without restarting the service.
    reloads_units: bool = False
    # A failed restart of restart_service doesn't fail the transaction.
    restart_optional: bool = False
    # Host state the patch depends on, passed to patch as keyword arguments. Rollback accepts the patch made with any
    # of patch_variants, since that state may have changed since the patch was made.
    patch_options: Callable[[SystemOptimizationsSpec, Path], dict[str, Any]] | None = None
    patch_variants: tuple[dict[str, Any], ...] = ({},)
    # A file too large to hold in memory, patched in pieces instead of as text: a module with needs_patch(path),
    # write_patched(source, destination) and patched_sha256(source_sha256).
    binary: Any = None

    def patched(self, text: str, *, spec: SystemOptimizationsSpec, root: Path) -> str:
        return self.patched_with(text, **(self.patch_options(spec, root) if self.patch_options is not None else {}))

    def patched_with(self, text: str, **options: Any) -> str:
        # A release before 26.11.22.3 wrote the same changes under tltg names.
        return self.patch(earlier_names.current_text(text), **options)


# Patches admit only reviewed vendor sources; patch(text) returns text unchanged once applied.
GUARDED_FILE_PATCHES = {
    MOONRAKER_CACHE_OPERATION: _GuardedFilePatch(
        label="Moonraker file_manager.py",
        file=lambda spec: spec.moonraker_file_manager.file,
        patch=patch_file_manager,
        restart_service="moonraker.service",
        missing_message="Moonraker file_manager.py is missing; cache patch was not applied.",
        skip_unrecognized=False,
    ),
    moonraker_klippy_apis.OPERATION: _GuardedFilePatch(
        label="Moonraker klippy_apis.py",
        file=lambda spec: moonraker_klippy_apis.FILE,
        patch=moonraker_klippy_apis.patch_klippy_apis,
        restart_service=moonraker_klippy_apis.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
    ),
    # Runs after the plate-selection patch of the same file, whose 3MF code it changes.
    moonraker_used_extruders.OPERATION: _GuardedFilePatch(
        label="Moonraker metadata.py used filaments",
        file=lambda spec: moonraker_used_extruders.FILE,
        patch=moonraker_used_extruders.patch_used_extruders,
        restart_service=moonraker_used_extruders.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
    ),
    moonraker_spoolman.OPERATION: _GuardedFilePatch(
        label="Moonraker spoolman.py",
        file=lambda spec: moonraker_spoolman.FILE,
        patch=moonraker_spoolman.patch_spoolman,
        restart_service=moonraker_spoolman.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
    ),
    moonraker_allowed_services.OPERATION: _GuardedFilePatch(
        label="Moonraker allowed services list",
        file=lambda spec: moonraker_allowed_services.FILE,
        patch=moonraker_allowed_services.patch_allowed_services,
        restart_service="moonraker.service",
        missing_message=None,
        skip_unrecognized=True,
    ),
    FLUIDD_BOX_OPERATION: _GuardedFilePatch(
        label="Fluidd box bundle",
        file=lambda spec: spec.fluidd_box_filament_ids.file,
        patch=patch_fluidd_bundle,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
    ),
    FLUIDD_SERVICE_WORKER_OPERATION: _GuardedFilePatch(
        label="Fluidd service worker",
        file=lambda spec: spec.fluidd_box_filament_ids.service_worker,
        patch=patch_fluidd_service_worker,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
    ),
    KLIPPER_BOX_OPERATION: _GuardedFilePatch(
        label="Klipper box_config.py",
        file=lambda spec: spec.klipper_box_config.file,
        patch=patch_box_config,
        restart_service="klipper.service",
        missing_message=None,
        skip_unrecognized=True,
    ),
    KLIPPER_PRINT_STATS_OPERATION: _GuardedFilePatch(
        label="Klipper print_stats_manager.py",
        file=lambda spec: spec.klipper_print_stats_manager.file,
        patch=patch_print_stats_manager,
        restart_service="klipper.service",
        missing_message=None,
        skip_unrecognized=True,
    ),
    qidiclient_firmware_popup.OPERATION: _GuardedFilePatch(
        label="touchscreen app firmware notice",
        file=lambda spec: qidiclient_firmware_popup.FILE,
        patch=None,
        restart_service=qidiclient_firmware_popup.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        binary=qidiclient_firmware_popup,
    ),
    klipper_chelper.OPERATION: _GuardedFilePatch(
        label="Klipper C helper library",
        file=lambda spec: klipper_chelper.FILE,
        patch=None,
        restart_service=klipper_chelper.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        binary=klipper_chelper,
    ),
    moonraker_speedups.PATH_OPERATION: _GuardedFilePatch(
        label="Moonraker speedups path file",
        file=lambda spec: moonraker_speedups.PATH_FILE,
        patch=moonraker_speedups.patch_path_file,
        restart_service=moonraker_speedups.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    moonraker_speedups.KLIPPER_PATH_OPERATION: _GuardedFilePatch(
        label="Klipper speedups path file",
        file=lambda spec: moonraker_speedups.KLIPPER_PATH_FILE,
        patch=moonraker_speedups.patch_klipper_path_file,
        restart_service=moonraker_speedups.KLIPPER_RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    moonraker_fixes.MODULE_OPERATION: _GuardedFilePatch(
        label="Moonraker fixes module",
        file=lambda spec: moonraker_fixes.MODULE_FILE,
        patch=moonraker_fixes.patch_module,
        restart_service=moonraker_fixes.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    moonraker_fixes.PATH_OPERATION: _GuardedFilePatch(
        label="Moonraker fixes path file",
        file=lambda spec: moonraker_fixes.PATH_FILE,
        patch=moonraker_fixes.patch_path_file,
        restart_service=moonraker_fixes.RESTART_SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    restart_on_exit.MOONRAKER_OPERATION: _GuardedFilePatch(
        label="Moonraker restart-on-exit drop-in",
        file=lambda spec: restart_on_exit.FILES[restart_on_exit.MOONRAKER_OPERATION],
        patch=restart_on_exit.patch_dropin(restart_on_exit.FILES[restart_on_exit.MOONRAKER_OPERATION]),
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    restart_on_exit.KLIPPER_OPERATION: _GuardedFilePatch(
        label="Klipper restart-on-exit drop-in",
        file=lambda spec: restart_on_exit.FILES[restart_on_exit.KLIPPER_OPERATION],
        patch=restart_on_exit.patch_dropin(restart_on_exit.FILES[restart_on_exit.KLIPPER_OPERATION]),
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    # Takes effect at the next boot, when QIDI's script runs.
    webcam_id.OPERATION: _GuardedFilePatch(
        label="Camera ID wait drop-in",
        file=lambda spec: webcam_id.FILE,
        patch=webcam_id.patch_dropin,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    # Takes effect at the next boot; restarting Wi-Fi during an install would drop the operator's SSH session.
    wifi_wait.OPERATION: _GuardedFilePatch(
        label="Wi-Fi wait drop-in",
        file=lambda spec: wifi_wait.FILE,
        patch=wifi_wait.patch_dropin,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    # udev reads a changed rules file by itself; the rule applies the next time wlan0 appears.
    wifi_wait.RULE_OPERATION: _GuardedFilePatch(
        label="Wi-Fi start udev rule",
        file=lambda spec: wifi_wait.RULE_FILE,
        patch=wifi_wait.patch_rule,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    **{
        operation: _GuardedFilePatch(
            label=f"{service_priority.SERVICES[operation]} priority drop-in",
            file=lambda spec, operation=operation: service_priority.FILES[operation],
            patch=service_priority.patch_dropin(operation),
            # Nice and CPUAffinity apply when the service starts.
            restart_service=service_priority.RESTART.get(operation),
            missing_message=None,
            skip_unrecognized=True,
            create_if_missing=True,
            reloads_units=True,
            restart_optional=operation in service_priority.OPTIONAL_RESTART,
        )
        for operation in service_priority.SERVICES
    },
    # The restart runs the replacement now; irqbalance's restart applies its bans.
    **{
        operation: _GuardedFilePatch(
            label=f"{cpu_tuning.UNITS[operation]} drop-in",
            file=lambda spec, operation=operation: cpu_tuning.FILES[operation],
            patch=cpu_tuning.patch_dropin(operation),
            restart_service=cpu_tuning.UNITS[operation],
            missing_message=None,
            skip_unrecognized=True,
            create_if_missing=True,
            reloads_units=True,
        )
        for operation in cpu_tuning.FILES
    },
    # The restart, only of a running usbdevice, starts adbd again without its network port.
    adb_usb_only.OPERATION: _GuardedFilePatch(
        label="ADB network setting",
        file=lambda spec: adb_usb_only.FILE,
        patch=adb_usb_only.patch_profile,
        restart_service=adb_usb_only.SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        restart_optional=True,
    ),
    cpu_governor.OPERATION: _GuardedFilePatch(
        label="CPU governor settings",
        file=lambda spec: cpu_governor.FILE,
        patch=cpu_governor.patch_defaults,
        restart_service=cpu_governor.SERVICE,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    zram_swap.UNIT_OPERATION: _GuardedFilePatch(
        label="Zram swap service unit",
        file=lambda spec: zram_swap.UNIT_FILE,
        patch=zram_swap.patch_unit,
        restart_service=zram_swap.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=zram_swap.UNIT,
    ),
    # Unit before server: restore handles the server first, so disabling the unit drops the server's pending restart.
    remote_screen.UNIT_OPERATION: _GuardedFilePatch(
        label="Printer screen service unit",
        file=lambda spec: remote_screen.UNIT_FILE,
        patch=remote_screen.patch_unit,
        restart_service=remote_screen.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=remote_screen.UNIT,
    ),
    remote_screen.SERVER_OPERATION: _GuardedFilePatch(
        label="Printer screen service",
        file=lambda spec: remote_screen.SERVER_FILE,
        patch=remote_screen.patch_server,
        restart_service=remote_screen.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    addons_service.UNIT_OPERATION: _GuardedFilePatch(
        label="Add-ons service unit",
        file=lambda spec: addons_service.UNIT_FILE,
        patch=addons_service.patch_unit,
        restart_service=addons_service.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=addons_service.UNIT,
    ),
    addons_service.SERVER_OPERATION: _GuardedFilePatch(
        label="Add-ons service",
        file=lambda spec: addons_service.SERVER_FILE,
        patch=addons_service.patch_server,
        restart_service=addons_service.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    status_service.UNIT_OPERATION: _GuardedFilePatch(
        label="Valve Oil status service unit",
        file=lambda spec: status_service.UNIT_FILE,
        patch=status_service.patch_unit,
        restart_service=status_service.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=status_service.UNIT,
    ),
    status_service.SERVER_OPERATION: _GuardedFilePatch(
        label="Valve Oil status service",
        file=lambda spec: status_service.SERVER_FILE,
        patch=status_service.patch_server,
        restart_service=status_service.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    # Played at boot only; installing it starts nothing.
    boot_screen.UNIT_OPERATION: _GuardedFilePatch(
        label="Valve Oil boot animation unit",
        file=lambda spec: boot_screen.UNIT_FILE,
        patch=boot_screen.patch_unit,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=boot_screen.UNIT,
    ),
    boot_screen.PLAYER_OPERATION: _GuardedFilePatch(
        label="Valve Oil boot animation",
        file=lambda spec: boot_screen.PLAYER_FILE,
        patch=boot_screen.patch_player,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    # The VO screen's start check goes before the units that run it, and the drop-in that gives it to QIDI's app goes
    # after the VO screen's unit, so restoration removes the drop-in first and QIDI's app can start once the VO screen
    # is gone. The drop-in and the rule take effect without a restart: systemd reads the drop-in at the reload, and
    # udev the rule by itself (vo_screen_service.light_backlight_rule applies it at once).
    vo_screen_service.CHECK_OPERATION: _GuardedFilePatch(
        label="touchscreen start check",
        file=lambda spec: vo_screen_service.CHECK_FILE,
        patch=vo_screen_service.patch_check,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    vo_screen_service.FALLBACK_UNIT_OPERATION: _GuardedFilePatch(
        label="VO screen fallback unit",
        file=lambda spec: vo_screen_service.FALLBACK_UNIT_FILE,
        patch=vo_screen_service.patch_fallback_unit,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    vo_screen_service.UNIT_OPERATION: _GuardedFilePatch(
        label="VO screen unit",
        file=lambda spec: vo_screen_service.UNIT_FILE,
        patch=vo_screen_service.patch_unit,
        restart_service=touchscreen.VO_SCREEN,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=touchscreen.VO_SCREEN,
        restart_optional=True,
    ),
    vo_screen_service.QIDI_DROPIN_OPERATION: _GuardedFilePatch(
        label="touchscreen start check drop-in for QIDI's app",
        file=lambda spec: vo_screen_service.QIDI_DROPIN_FILE,
        patch=vo_screen_service.patch_qidi_dropin,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    vo_screen_service.BACKLIGHT_RULE_OPERATION: _GuardedFilePatch(
        label="touchscreen backlight udev rule",
        file=lambda spec: vo_screen_service.BACKLIGHT_RULE_FILE,
        patch=vo_screen_service.patch_backlight_rule,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    # The monitor does nothing unless the touchscreen app has Valve Oil's Box detector patch. Started at install, it
    # waits for the install to end, then records the Boxes' numbers from box.cfg.
    box_config.MONITOR_OPERATION: _GuardedFilePatch(
        label="Valve Oil Box monitor",
        file=lambda spec: box_config.MONITOR_FILE,
        patch=box_config.patch_monitor,
        restart_service=box_config.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    box_config.UNIT_OPERATION: _GuardedFilePatch(
        label="Valve Oil Box monitor unit",
        file=lambda spec: box_config.UNIT_FILE,
        patch=box_config.patch_unit,
        restart_service=box_config.UNIT,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=box_config.UNIT,
    ),
    # udev reads a changed rules file by itself.
    box_config.RULE_OPERATION: _GuardedFilePatch(
        label="Valve Oil Box monitor udev rule",
        file=lambda spec: box_config.RULE_FILE,
        patch=box_config.patch_rule,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    # The update check runs on every install; enrollment alone decides whether it installs anything (auto_update.py).
    # Restarting the oneshot service would run a check, so only the timer is restarted.
    auto_update.SERVICE_OPERATION: _GuardedFilePatch(
        label="update check service",
        file=lambda spec: auto_update.SERVICE_FILE,
        patch=auto_update.patch_service,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
    ),
    auto_update.TIMER_OPERATION: _GuardedFilePatch(
        label="update check timer",
        file=lambda spec: auto_update.TIMER_FILE,
        patch=auto_update.patch_timer,
        restart_service=auto_update.TIMER_NAME,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        service_unit=auto_update.TIMER_NAME,
        # Enabled, it starts at the next boot anyway; a failed start doesn't undo the install's host changes.
        restart_optional=True,
    ),
    # The launcher goes before the drop-in that runs it, so restoration removes the drop-in first. Neither restarts
    # Klipper: until the operator chooses Valve Oil's Klipper, the launcher starts QIDI's command unchanged.
    klipper_tree.LAUNCHER_OPERATION: _GuardedFilePatch(
        label="launcher for Valve Oil's Klipper",
        file=lambda spec: klipper_tree.LAUNCHER_FILE,
        patch=klipper_tree.patch_launcher,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
    ),
    klipper_tree.DROPIN_OPERATION: _GuardedFilePatch(
        label="drop-in for Valve Oil's Klipper",
        file=lambda spec: klipper_tree.DROPIN_FILE,
        patch=klipper_tree.patch_dropin,
        restart_service=None,
        missing_message=None,
        skip_unrecognized=True,
        create_if_missing=True,
        reloads_units=True,
        patch_options=lambda spec, root: {"unit_recognized": _klipper_unit_recognized(root)},
        patch_variants=({"unit_recognized": True}, {"unit_recognized": False}),
    ),
    remote_screen.NGINX_OPERATION: _GuardedFilePatch(
        label="Fluidd nginx site",
        file=lambda spec: remote_screen.NGINX_SITE,
        patch=remote_screen.patch_nginx_site,
        restart_service="nginx.service",
        missing_message=None,
        skip_unrecognized=True,
        patch_options=lambda spec, root: _nginx_site_options(spec, root),
        patch_variants=({"valve_oil_ui": False}, {"valve_oil_ui": True}),
    ),
}


class SystemOptimizationError(InstallerError):
    pass


class SystemOptimizationApplyError(SystemOptimizationError):
    def __init__(self, message: str, ledger: dict[str, Any]):
        super().__init__(message)
        self.ledger = ledger


class SystemOptimizationRecoveryError(SystemOptimizationError):
    def __init__(self, message: str, ledger: dict[str, Any] | None = None):
        super().__init__(message)
        self.ledger = ledger


def maybe_apply_system_optimizations(
    *,
    paths: RuntimePaths,
    manifest: Manifest,
    reporter,
    state: InstalledState,
    state_path: Path,
    input_stream,
    cli_options: SystemOptimizationCliOptions,
    environ: dict[str, str],
    auto_update_child: bool,
    block_qidi_updates: bool | None,
    run=subprocess.run,
    urlopen=urllib.request.urlopen,
) -> InstalledState:
    spec = manifest.system_optimizations
    if spec is None:
        return state
    policy = resolve_policy(
        prior_ledger=state.system_ledger,
        reporter=reporter,
        input_stream=input_stream,
        cli_options=cli_options,
        ai_detection_running=lambda: _ai_detection_running(spec, paths=paths, environ=environ, run=run),
    )
    ledger = _ledger_with_policy(state.system_ledger, policy)
    if not _system_root_allowed(paths=paths, environ=environ):
        reporter.debug(event="system_optimizations.skipped", reason="non-default-system-root")
        updated = _replace_system_ledger(state, ledger)
        write_installed_state(state_path, updated)
        keep_system_ledger_copy(paths, updated.system_ledger, environ=environ)
        return updated
    try:
        ledger = apply_system_optimizations(
            paths=paths,
            spec=spec,
            ledger=ledger,
            reporter=reporter,
            input_stream=input_stream,
            environ=environ,
            source="auto_update_child" if auto_update_child else "yes_install" if input_stream is None else "interactive_install",
            package_version=manifest.package.version,
            manifest=manifest,
            block_qidi_updates=block_qidi_updates,
            run=run,
            urlopen=urlopen,
        )
    except SystemOptimizationRecoveryError as exc:
        recovery_ledger = exc.ledger or ledger
        updated = _replace_system_ledger(state, recovery_ledger)
        write_installed_state(state_path, updated)
        keep_system_ledger_copy(paths, updated.system_ledger, environ=environ)
        raise
    except SystemOptimizationApplyError as exc:
        ledger = exc.ledger
        reporter.line(f"{messages.SYSTEM_OPTIMIZATIONS_FAILED} {exc.message}")
    except InstallerError as exc:
        reporter.line(f"{messages.SYSTEM_OPTIMIZATIONS_FAILED} {getattr(exc, 'message', str(exc))}")
    updated = _replace_system_ledger(state, ledger)
    write_installed_state(state_path, updated)
    keep_system_ledger_copy(paths, updated.system_ledger, environ=environ)
    _clear_committed_rockchip_journal(paths, ledger)
    return updated


def recover_pending_system_optimization(
    *,
    paths: RuntimePaths,
    manifest: Manifest,
    reporter,
    input_stream,
    environ: dict[str, str],
    run=subprocess.run,
    urlopen=urllib.request.urlopen,
) -> bool:
    if not _journal_path(paths).exists() or not _system_root_allowed(paths=paths, environ=environ):
        return False
    ledger: dict[str, Any] = {}
    state_path = paths.printer_data_root / manifest.state_file
    if state_path.exists():
        try:
            state = load_installed_state(state_path)
        except StateValidationError:
            state = None
        if state is not None and isinstance(state.system_ledger, dict):
            ledger = state.system_ledger
    root = _system_root(environ)
    sudo_password = None if _is_fake_root(root) else _sudo_password(
        reporter=reporter,
        input_stream=input_stream,
        environ=environ,
        run=run,
    )
    if manifest.system_optimizations is None:
        raise SystemOptimizationRecoveryError("Manifest has no host recovery specification.")
    try:
        if ledger:
            validate_system_ledger(ledger, manifest=manifest, paths=paths)
    except StateValidationError:
        # The journal is recovered from its own records; the ledger only goes with errors, and the install's own
        # validation of the state reports a bad one.
        ledger = {}
    restarts = _ServiceRestarts(paths=paths, root=root, sudo_password=sudo_password, run=run, urlopen=urlopen)
    failure, recovered = _recover_pending_host_journal(
        paths=paths,
        root=root,
        sudo_password=sudo_password,
        run=run,
        ledger=ledger,
        spec=manifest.system_optimizations,
        restarts=restarts,
        reporter=reporter,
    )
    restarts.flush()
    if recovered:
        reporter.line(messages.SYSTEM_PENDING_ROLLBACK_FINISHED)
        if failure:
            reporter.line(messages.SYSTEM_PENDING_ROLLBACK_CAUSE.format(failure=failure))
    return recovered


def maybe_reconcile_system_optimizations(
    *,
    paths: RuntimePaths,
    manifest: Manifest,
    reporter,
    environ: dict[str, str],
    block_qidi_updates: bool | None,
    run=subprocess.run,
    urlopen=urllib.request.urlopen,
) -> None:
    if manifest.system_optimizations is None:
        return
    state_path = paths.printer_data_root / manifest.state_file
    if not state_path.exists():
        return
    try:
        state = load_installed_state(state_path)
    except StateValidationError:
        return
    ledger = _ledger_with_policy(
        state.system_ledger,
        _noninteractive_policy(state.system_ledger, SystemOptimizationCliOptions()),
    )
    if not _system_root_allowed(paths=paths, environ=environ):
        return
    try:
        ledger = apply_system_optimizations(
            paths=paths,
            spec=manifest.system_optimizations,
            ledger=ledger,
            reporter=reporter,
            input_stream=None,
            environ=environ,
            source="auto_update_reconcile",
            package_version=manifest.package.version,
            manifest=manifest,
            block_qidi_updates=block_qidi_updates,
            run=run,
            urlopen=urlopen,
        )
    except SystemOptimizationRecoveryError:
        raise
    except SystemOptimizationApplyError as exc:
        ledger = exc.ledger
        reporter.line(f"{messages.SYSTEM_OPTIMIZATIONS_FAILED} {exc.message}")
    except InstallerError as exc:
        reporter.line(f"{messages.SYSTEM_OPTIMIZATIONS_FAILED} {getattr(exc, 'message', str(exc))}")
    updated = _replace_system_ledger(state, ledger)
    write_installed_state(state_path, updated)
    keep_system_ledger_copy(paths, updated.system_ledger, environ=environ)
    _clear_committed_rockchip_journal(paths, ledger)



def maybe_emit_system_dry_run(
    *,
    paths: RuntimePaths,
    manifest: Manifest,
    reporter,
    prior_state: InstalledState | None,
    cli_options: SystemOptimizationCliOptions,
    environ: dict[str, str],
    block_qidi_updates: bool | None,
    run=subprocess.run,
) -> None:
    if manifest.system_optimizations is None:
        return
    prior_ledger = prior_state.system_ledger if prior_state is not None else None
    policy = _noninteractive_policy(prior_ledger, cli_options)
    reporter.line("System optimizations dry-run:")
    for operation_id in _selected_operation_ids(manifest.system_optimizations, policy):
        if operation_id in FLUIDD_BUNDLE_OPERATIONS and _system_root_allowed(paths=paths, environ=environ):
            if _fluidd_build_served(manifest.system_optimizations, _system_root(environ)):
                prior_preimages = (prior_ledger or {}).get("restore_preimages")
                if isinstance(prior_preimages, dict) and operation_id in prior_preimages:
                    reporter.line(f"  - would restore QIDI's original {GUARDED_FILE_PATCHES[operation_id].label}")
                else:
                    reporter.line(f"  - {operation_id}: not needed while the package Fluidd is served")
                continue
        if operation_id in STATIC_BUILDS and _system_root_allowed(paths=paths, environ=environ):
            spec = manifest.system_optimizations
            build = STATIC_BUILDS[operation_id]
            if not _static_build_bundled(operation_id, spec):
                reporter.line(f"  - {operation_id}: the package has no {build.name} build")
                continue
            try:
                state = _static_build_state(operation_id, spec, _system_root(environ))
            except InstallerError as exc:
                reporter.line(f"  - would fail {operation_id}: {getattr(exc, 'message', str(exc))}")
                continue
            label = _static_build_label(operation_id, spec)
            reporter.line({
                static_build.ABSENT: f"  - would install {label} at {build.destination}",
                static_build.OUTDATED: f"  - would replace {build.destination} with {label}",
                static_build.CURRENT: f"  - {operation_id}: already current",
                static_build.FOREIGN: f"  - would preserve existing {build.destination}",
            }[state])
            continue
        if operation_id == KLIPPER_TREE_OPERATION and _system_root_allowed(paths=paths, environ=environ):
            try:
                state, tree, why = _klipper_tree_plan(paths, manifest.system_optimizations, _system_root(environ), manifest)
            except InstallerError as exc:
                reporter.line(f"  - would fail {operation_id}: {getattr(exc, 'message', str(exc))}")
                continue
            reporter.line({
                "missing": f"  - {operation_id}: {why}",
                "unsupported": f"  - {operation_id}: {why}",
                klipper_tree.ABSENT: f"  - would install Valve Oil's Klipper {tree.version if tree else ''} at {klipper_tree.TREE_ROOT}",
                klipper_tree.OUTDATED: f"  - would replace {klipper_tree.TREE_ROOT} with Valve Oil's Klipper {tree.version if tree else ''}",
                klipper_tree.CURRENT: f"  - {operation_id}: already current",
                klipper_tree.FOREIGN: f"  - would preserve existing {klipper_tree.TREE_ROOT}",
            }[state])
            continue
        if operation_id == MOONRAKER_SPEEDUPS_OPERATION and _system_root_allowed(paths=paths, environ=environ):
            spec = manifest.system_optimizations
            if not _moonraker_speedups_bundled(spec):
                reporter.line(f"  - {operation_id}: the package has no Moonraker speedups")
                continue
            if not _moonraker_env_present(_system_root(environ)):
                reporter.line(f"  - {operation_id}: QIDI's Moonraker virtualenv not found")
                continue
            try:
                state = _moonraker_speedups_state(spec, _system_root(environ))
            except InstallerError as exc:
                reporter.line(f"  - would fail {operation_id}: {getattr(exc, 'message', str(exc))}")
                continue
            reporter.line({
                moonraker_speedups.ABSENT: f"  - would install msgspec and uvloop for Moonraker at {moonraker_speedups.DESTINATION}",
                moonraker_speedups.OUTDATED: f"  - would replace {moonraker_speedups.DESTINATION}",
                moonraker_speedups.CURRENT: f"  - {operation_id}: already current",
                moonraker_speedups.FOREIGN: f"  - would preserve existing {moonraker_speedups.DESTINATION}",
            }[state])
            continue
        if operation_id == ZRAM_SWAP_OPERATION and _system_root_allowed(paths=paths, environ=environ):
            try:
                state = _zram_swap_state(paths, manifest.system_optimizations, _system_root(environ))
            except InstallerError as exc:
                reporter.line(f"  - would fail {operation_id}: {getattr(exc, 'message', str(exc))}")
                continue
            reporter.line({
                "missing": f"  - {operation_id}: the package has no zram modules",
                "unsupported": f"  - {operation_id}: this kernel is not the QIDI build the modules are for",
                zram_swap.ABSENT: f"  - would install zram swap modules at {zram_swap.DESTINATION}",
                zram_swap.OUTDATED: f"  - would replace {zram_swap.DESTINATION}",
                zram_swap.CURRENT: f"  - {operation_id}: already current",
                zram_swap.FOREIGN: f"  - would preserve existing {zram_swap.DESTINATION}",
            }[state])
            continue
        if operation_id in GUARDED_FILE_PATCHES and _system_root_allowed(paths=paths, environ=environ):
            guarded = GUARDED_FILE_PATCHES[operation_id]
            root = _system_root(environ)
            spec = manifest.system_optimizations
            prior = prior_ledger or {}
            try:
                if operation_id == qidiclient_firmware_popup.OPERATION and block_qidi_updates is None:
                    reporter.line(f"  - {operation_id}: QIDI's package updates stay blocked or allowed as they are now")
                if _guarded_file_has_drift(operation_id, spec, root, prior.get("restore_preimages", {}), prior.get("outcomes", {})):
                    reporter.line(f"  - would preserve modified {guarded.label}")
                elif _dry_run_needs_apply(operation_id, spec=spec, root=root, run=run, block_qidi_updates=block_qidi_updates):
                    restart = {
                        "moonraker.service": " and restart Moonraker",
                        "klipper.service": " and restart Klipper",
                        "nginx.service": " and restart nginx",
                        remote_screen.UNIT: " and restart the printer screen service",
                        addons_service.UNIT: " and restart the add-ons service",
                        status_service.UNIT: " and restart the Valve Oil status service",
                        auto_update.TIMER_NAME: " and schedule the update check",
                        QIDICLIENT_SERVICE: " and restart QIDI's touchscreen app if it is the one running",
                        touchscreen.VO_SCREEN: " and restart the VO screen if it is the one running",
                        zram_swap.UNIT: " and start zram swap",
                        cpu_governor.SERVICE: " and apply the CPU governor",
                        "crowsnest.service": " and restart the camera",
                        cpu_tuning.TUNING_UNIT: " and pin the toolhead and USB interrupts",
                        cpu_tuning.IRQBALANCE_UNIT: " and restart irqbalance",
                        adb_usb_only.SERVICE: " and restart ADB if it's running",
                    }.get(guarded.restart_service or "", "")
                    reporter.line(f"  - would apply {operation_id}{restart}")
                else:
                    target = _map_path(root, guarded.file(spec))
                    reporter.line(f"  - {operation_id}: {'already current' if target.exists() else 'source missing'}")
            except InstallerError as exc:
                reporter.line(f"  - would preserve {guarded.label}: {exc}")
            continue
        if operation_id == FILAMENT_CONFIG_OPERATION and _system_root_allowed(paths=paths, environ=environ):
            state = _filament_config_state(paths, manifest.system_optimizations, _system_root(environ))
            link = manifest.system_optimizations.fluidd_filament_config.link
            reporter.line({
                filament_config.ABSENT: f"  - would link {link} to the QIDI filament database",
                filament_config.CURRENT: f"  - {operation_id}: already current",
                filament_config.CONFLICT: f"  - would preserve existing {link}",
                filament_config.TARGET_MISSING: f"  - {operation_id}: QIDI filament database missing",
            }[state])
            continue
        if operation_id == "dns" and _system_root_allowed(paths=paths, environ=environ) and _qidi_dns_hook(
                _system_root(environ)):
            prior_preimages = (prior_ledger or {}).get("restore_preimages")
            if isinstance(prior_preimages, dict) and operation_id in prior_preimages:
                reporter.line("  - would hand DNS back to QIDI's dhcpcd hook")
            else:
                reporter.line("  - dns: QIDI's dhcpcd hook already adds fallback DNS servers")
            continue
        if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
            if not _system_root_allowed(paths=paths, environ=environ):
                reporter.line(f"  - would evaluate {operation_id}")
                continue
            classification = _classify_rockchip_operation(
                paths=paths,
                spec=manifest.system_optimizations.rockchip_root_sync,
                root=_system_root(environ),
                prior_owned=(
                    isinstance(prior_ledger, dict)
                    and isinstance(prior_ledger.get("restore_preimages"), dict)
                    and operation_id in prior_ledger["restore_preimages"]
                ),
                run=run,
            )
            if classification in ROCKCHIP_UNSUPPORTED:
                reporter.line(f"  - would preserve rockchip_root_sync ({classification})")
                continue
            if classification in ROCKCHIP_ALREADY_CURRENT:
                reporter.line("  - rockchip_root_sync already current")
                continue
            reporter.line(f"  - would apply {operation_id}")
            reporter.line("  - would install the guarded systemd drop-in, reload/start the unit, and remount / without sync")
            reporter.line("  - would record a pending delayed host reboot after successful postflight")
            continue
        reporter.line(f"  - would apply {operation_id}")
    if not _system_root_allowed(paths=paths, environ=environ):
        reporter.line("  - real system writes skipped outside the printer runtime root")


def maybe_prompt_restore_system_optimizations(
    *,
    state: InstalledState,
    reporter,
    input_stream,
    cli_options: SystemOptimizationCliOptions,
) -> bool:
    preimages = (state.system_ledger or {}).get("restore_preimages")
    if not isinstance(preimages, dict) or not any(_is_optional_operation(operation_id) for operation_id in preimages):
        return False
    if cli_options.keep_system_optimizations:
        return False
    if input_stream is None:
        return True
    return confirm_yes(
        reporter=reporter,
        input_stream=input_stream,
        question=messages.SYSTEM_RESTORE_PROMPT,
        instruction=messages.SYSTEM_RESTORE_PROMPT_INSTRUCTION,
        cancel_message=messages.SYSTEM_RESTORE_SKIPPED,
    )


def _filament_config_link(paths: RuntimePaths, spec: SystemOptimizationsSpec) -> Path:
    link = paths.printer_data_root / spec.fluidd_filament_config.link
    ensure_runtime_path_has_no_symlink_components(printer_data_root=paths.printer_data_root, target=link.parent)
    return link


def _filament_config_state(paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path) -> str:
    config = spec.fluidd_filament_config
    return filament_config.link_state(
        _filament_config_link(paths, spec),
        target=config.target,
        target_present=_map_path(root, config.target).is_dir(),
    )


def _restore_filament_config_link(paths: RuntimePaths, spec: SystemOptimizationsSpec) -> None:
    if not filament_config.remove_link(_filament_config_link(paths, spec), target=spec.fluidd_filament_config.target):
        raise SystemOptimizationRecoveryError("QIDI filament config link changed during the transaction; preserving it for recovery.")


def _static_build_archive(operation_id: str, spec: SystemOptimizationsSpec) -> tuple[Path, str | None]:
    """Return the package archive of a static build and its pinned checksum, which repository checkouts lack for
    Valve Oil UI."""
    pinned = spec.fluidd_build if operation_id == FLUIDD_BUILD_OPERATION else spec.valve_oil_ui
    return Path(__file__).resolve().parents[1] / pinned.archive, pinned.sha256


def _static_build_bundled(operation_id: str, spec: SystemOptimizationsSpec) -> bool:
    archive, sha256 = _static_build_archive(operation_id, spec)
    return sha256 is not None and archive.is_file()


def _static_build_label(operation_id: str, spec: SystemOptimizationsSpec) -> str:
    if operation_id == FLUIDD_BUILD_OPERATION:
        return f"Fluidd {spec.fluidd_build.version}"
    return STATIC_BUILDS[operation_id].name


def _static_build_state(operation_id: str, spec: SystemOptimizationsSpec, root: Path) -> str:
    """Raises StaticBuildError when the package archive is missing or invalid."""
    build = STATIC_BUILDS[operation_id]
    archive, sha256 = _static_build_archive(operation_id, spec)
    if sha256 is None:
        raise static_build.StaticBuildError(f"{build.name} build is missing from the package.")
    destination = _map_path(root, build.destination)
    _reject_parent_symlink_path(destination, root=root)
    hashes = build.archive_files(archive, sha256)
    return build.state(destination, hashes=hashes, sha256=sha256)


def _static_build_current(operation_id: str, spec: SystemOptimizationsSpec, root: Path) -> bool:
    try:
        return _static_build_state(operation_id, spec, root) == static_build.CURRENT
    except InstallerError:
        return False


def _fluidd_build_current(spec: SystemOptimizationsSpec, root: Path) -> bool:
    return _static_build_current(FLUIDD_BUILD_OPERATION, spec, root)


def _nginx_serves_static_build(operation_id: str, root: Path) -> bool:
    serves = remote_screen.serves_fluidd_build if operation_id == FLUIDD_BUILD_OPERATION else remote_screen.serves_valve_oil_ui
    site = _map_path(root, remote_screen.NGINX_SITE)
    try:
        return not site.is_symlink() and site.is_file() and serves(site.read_bytes().decode("utf-8", "replace"))
    except OSError:
        return False


def _fluidd_build_served(spec: SystemOptimizationsSpec, root: Path) -> bool:
    return _nginx_serves_static_build(FLUIDD_BUILD_OPERATION, root) and _fluidd_build_current(spec, root)


def _nginx_site_options(spec: SystemOptimizationsSpec, root: Path) -> dict[str, Any]:
    # nginx never points at a missing, outdated, or foreign Valve Oil UI directory.
    return {"valve_oil_ui": _static_build_current(VALVE_OIL_UI_OPERATION, spec, root)}


def _restore_static_build(operation_id: str, preimage: dict[str, Any], *, root: Path) -> None:
    build = STATIC_BUILDS[operation_id]
    destination = _map_path(root, build.destination)
    previous = _map_path(root, build.previous)
    removing = _map_path(root, build.removing)
    for path in (destination, previous, removing):
        _reject_parent_symlink_path(path, root=root)
    try:
        if preimage.get("exists"):
            # Without a moved-aside build, the replaced build is still in place.
            if previous.is_symlink() or not previous.is_dir():
                return
            if destination.exists() or destination.is_symlink():
                build.remove(destination, removing)
            previous.rename(destination)
        elif destination.exists() or destination.is_symlink():
            build.remove(destination, removing)
    except static_build.StaticBuildError as exc:
        raise SystemOptimizationRecoveryError(exc.message) from exc


KLIPPER_MODULES_CHANGED = ("QIDI's Klipper modules on this printer aren't the ones Valve Oil's Klipper was checked "
                           "with; Klipper stays QIDI's.")
# A QIDI file name as it may go into an issue link; any other name is left out of the link and kept in the report.
_LINKABLE_MODULE = re.compile(r"^[A-Za-z0-9._/+-]{1,120}$")


def _publish_klipper_modules_report(paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, manifest: Manifest,
                                    why: str, tree: klipper_tree.Plan | None, reporter) -> None:
    """Where QIDI's compiled Klipper modules aren't the ones Valve Oil's Klipper was checked with, leave what differs in
    Klipper's log folder and point the operator to a prefilled issue to attach it to; otherwise remove an earlier
    report."""
    target = paths.printer_data_root / "logs" / klipper_tree.MODULES_REPORT
    found = detect_supported_firmware_best_effort(paths.firmware_manifest_path, manifest)
    pins = spec.klipper_tree.modules_for(found[1]) if found is not None else None
    if why != KLIPPER_MODULES_CHANGED or pins is None:
        with suppress(OSError, InstallerError):
            ensure_runtime_path_has_no_symlink_components(printer_data_root=paths.printer_data_root, target=target)
            if target.is_file():
                target.unlink()
        return
    from . import board_firmware

    printer, firmware = found
    qidi_klippy = _map_path(root, klipper_tree.QIDI_KLIPPY)
    report = {
        "package_version": manifest.package.version,
        "printer": printer.id,
        "firmware": printer.soc_version(firmware),
        "qidi_klippy_symlinked": _path_has_symlink_component(qidi_klippy, root=root),
        **klipper_tree.module_differences(qidi_klippy, pins, tree.own_modules() if tree else frozenset()),
    }

    def linkable(entry):
        name = entry if isinstance(entry, str) else entry["path"]
        if _LINKABLE_MODULE.match(name):
            return entry
        return "(name left out)" if isinstance(entry, str) else {**entry, "path": "(name left out)"}

    linked = {key: report[key] for key in ("printer", "firmware", "qidi_klippy_symlinked")}
    linked.update({key: [linkable(entry) for entry in report[key]] for key in ("missing", "changed", "extra")})
    relative = os.path.relpath(target, paths.printer_data_root.parent)
    url, _ = board_firmware.issue_link(
        printer_name=printer.display_name, firmware=report["firmware"], box_count=0,
        details=board_firmware.printer_details(paths), report=linked, report_path=relative,
        output=f"Valve Oil {manifest.package.version} on {printer.display_name} firmware {report['firmware']}:\n{why}",
        report_field="klipper_modules")
    report["issue_url"] = url
    try:
        ensure_runtime_path_has_no_symlink_components(printer_data_root=paths.printer_data_root, target=target)
        atomic_write_text(target, json.dumps(report, indent=2) + "\n", mode=0o644)
    except (OSError, InstallerError):
        reporter.line("To get Valve Oil's Klipper working on this printer, open this prefilled issue: " + url)
        return
    reporter.line(f"What Valve Oil found is in {target}, also in Fluidd's Logs.")
    reporter.line("To get Valve Oil's Klipper working on this printer, open this prefilled issue and attach that file: "
                  + url)


def _choose_valve_oil_klipper_by_default(paths: RuntimePaths, reporter) -> None:
    if klipper_tree.choose_by_default(paths.printer_data_root):
        reporter.line(messages.VALVE_OIL_KLIPPER_DEFAULT)


def _klipper_tree_plan(paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path,
                      manifest: Manifest) -> tuple[str, klipper_tree.Plan | None, str]:
    """The state of Valve Oil's Klipper for the detected printer and firmware, the tree to install, and, when it isn't
    installed here ("missing" or "unsupported"), why. Raises KlipperTreeError on a package that can't make the tree."""
    source = klipper_tree.TREE_SOURCE
    if not (source / "klippy" / "klippy.py").is_file():
        return "missing", None, "The package has no Valve Oil's Klipper; Klipper stays QIDI's."
    found = detect_supported_firmware_best_effort(paths.firmware_manifest_path, manifest)
    if found is None:
        return "unsupported", None, "Valve Oil's Klipper needs a QIDI firmware Valve Oil supports; Klipper stays QIDI's."
    printer, firmware = found
    pins = spec.klipper_tree.modules_for(firmware)
    if pins is None:
        return "unsupported", None, (f"Valve Oil's Klipper isn't checked with QIDI's Klipper modules of firmware "
                                     f"{printer.soc_version(firmware)} yet; Klipper stays QIDI's.")
    destination = _map_path(root, klipper_tree.TREE_ROOT)
    _reject_parent_symlink_path(destination, root=root)
    qidi_klippy = _map_path(root, klipper_tree.QIDI_KLIPPY)
    tree = klipper_tree.plan(
        source=source, printer=printer.id, firmware=firmware, package_version=manifest.package.version,
        extra_modules=[(paths.installer_root / module.source, module.destination) for module in manifest.install.extra_modules],
        qidi_modules=pins,
    )
    # The tree to install comes back with "unsupported" here only so the modules report can tell QIDI's compiled
    # copies of the tree's own modules from the ones it doesn't have.
    if (_path_has_symlink_component(qidi_klippy, root=root)
            or not klipper_tree.qidi_modules_match(qidi_klippy, pins, tree.own_modules())):
        return "unsupported", tree, KLIPPER_MODULES_CHANGED
    return klipper_tree.state(destination, tree), tree, ""


def _restore_klipper_tree(preimage: dict[str, Any], *, root: Path) -> None:
    destination = _map_path(root, klipper_tree.TREE_ROOT)
    previous = _map_path(root, klipper_tree.PREVIOUS)
    removing = _map_path(root, klipper_tree.REMOVING)
    for path in (destination, previous, removing):
        _reject_parent_symlink_path(path, root=root)
    try:
        if preimage.get("exists"):
            # Without a moved-aside tree, the replaced tree is still in place.
            if previous.is_symlink() or not previous.is_dir():
                return
            if destination.exists() or destination.is_symlink():
                klipper_tree.remove(destination, removing)
            previous.rename(destination)
        elif destination.exists() or destination.is_symlink():
            klipper_tree.remove(destination, removing)
    except klipper_tree.KlipperTreeError as exc:
        raise SystemOptimizationRecoveryError(exc.message) from exc


def _klipper_unit_recognized(root: Path) -> bool:
    unit = _map_path(root, klipper_tree.UNIT_FILE)
    return not _path_has_symlink_component(unit, root=root) and klipper_tree.unit_recognized(
        unit, _map_path(root, klipper_tree.UNIT_FILE + ".d"))


def _klipper_launcher_current(root: Path) -> bool:
    launcher = _map_path(root, klipper_tree.LAUNCHER_FILE)
    try:
        return not launcher.is_symlink() and launcher.read_text(encoding="utf-8") == klipper_tree.launcher_source()
    except (OSError, UnicodeDecodeError, InstallerError):
        return False


def _moonraker_speedup_wheels(spec: SystemOptimizationsSpec) -> list[tuple[Path, str]]:
    installer_root = Path(__file__).resolve().parents[1]
    return [(installer_root / wheel.archive, wheel.sha256) for wheel in spec.moonraker_speedups.wheels]


def _moonraker_speedups_bundled(spec: SystemOptimizationsSpec) -> bool:
    return all(path.is_file() for path, _ in _moonraker_speedup_wheels(spec))


def _moonraker_env_present(root: Path) -> bool:
    site_packages = _map_path(root, moonraker_speedups.SITE_PACKAGES)
    return not _path_has_symlink_component(site_packages, root=root) and site_packages.is_dir()


def _moonraker_fixes_module_current(root: Path) -> bool:
    module = _map_path(root, moonraker_fixes.MODULE_FILE)
    try:
        return not module.is_symlink() and module.read_text(encoding="utf-8") == moonraker_fixes.module_source()
    except (OSError, UnicodeDecodeError):
        return False


def _klippy_env_present(root: Path) -> bool:
    site_packages = _map_path(root, moonraker_speedups.KLIPPER_SITE_PACKAGES)
    return not _path_has_symlink_component(site_packages, root=root) and site_packages.is_dir()


def _moonraker_speedups_state(spec: SystemOptimizationsSpec, root: Path) -> str:
    """Raises MoonrakerSpeedupsError when the package wheels are missing or invalid."""
    destination = _map_path(root, moonraker_speedups.DESTINATION)
    _reject_parent_symlink_path(destination, root=root)
    wheels = _moonraker_speedup_wheels(spec)
    return moonraker_speedups.state(
        destination,
        files=moonraker_speedups.wheel_files(wheels),
        wheels_digest=moonraker_speedups.digest(sha256 for _, sha256 in wheels),
    )


def _moonraker_speedups_current(spec: SystemOptimizationsSpec, root: Path) -> bool:
    try:
        return _moonraker_speedups_state(spec, root) == moonraker_speedups.CURRENT
    except InstallerError:
        return False


def _restore_moonraker_speedups(preimage: dict[str, Any], *, root: Path, restarts: _ServiceRestarts) -> None:
    destination = _map_path(root, moonraker_speedups.DESTINATION)
    previous = _map_path(root, moonraker_speedups.PREVIOUS)
    removing = _map_path(root, moonraker_speedups.REMOVING)
    for path in (destination, previous, removing):
        _reject_parent_symlink_path(path, root=root)
    try:
        if preimage.get("exists"):
            # Without a moved-aside directory, the replaced packages are still in place.
            if previous.is_symlink() or not previous.is_dir():
                return
            if destination.exists() or destination.is_symlink():
                moonraker_speedups.remove(destination, removing)
            previous.rename(destination)
        elif destination.exists() or destination.is_symlink():
            moonraker_speedups.remove(destination, removing)
        else:
            return
    except moonraker_speedups.MoonrakerSpeedupsError as exc:
        raise SystemOptimizationRecoveryError(exc.message) from exc
    # Moonraker keeps the packages it imported until it restarts.
    restarts.request(MOONRAKER_SERVICE, required=True)


def _zram_swap_contents(paths: RuntimePaths, spec: SystemOptimizationsSpec) -> dict[str, bytes]:
    return zram_swap.files(spec.zram_swap, paths.installer_root)


def _zram_swap_state(paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path) -> str:
    if not zram_swap.bundled(spec.zram_swap, paths.installer_root):
        return "missing"
    if not zram_swap.kernel_supported(
        spec.zram_swap,
        osrelease=_map_path(root, zram_swap.OSRELEASE),
        version=_map_path(root, zram_swap.VERSION),
    ):
        return "unsupported"
    destination = _map_path(root, zram_swap.DESTINATION)
    _reject_parent_symlink_path(destination, root=root)
    return zram_swap.state(destination, _zram_swap_contents(paths, spec))


def _zram_swap_current(paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path) -> bool:
    try:
        return _zram_swap_state(paths, spec, root) == zram_swap.CURRENT
    except InstallerError:
        return False


def _stage_zram_swap(contents: dict[str, bytes], *, root: Path, sudo_password: str | None, run) -> None:
    """Write the modules directory beside its destination, owned by root so only root can change what boot loads."""
    if _is_fake_root(root):
        zram_swap.write_tree(contents, _map_path(root, zram_swap.STAGING))
        return
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "tree"
        zram_swap.write_tree(contents, tree)
        run_sudo_or_raise(["cp", "-R", str(tree), zram_swap.STAGING], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    run_sudo_or_raise(["chown", "-R", "root:root", zram_swap.STAGING], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _move_root_path(source: str, target: str, *, root: Path, sudo_password: str | None, run) -> None:
    if _is_fake_root(root):
        _map_path(root, source).rename(_map_path(root, target))
        return
    run_sudo_or_raise(["mv", "-T", source, target], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _remove_root_tree(path: str, *, root: Path, sudo_password: str | None, run) -> None:
    mapped = _map_path(root, path)
    if not mapped.exists() and not mapped.is_symlink():
        return
    if _is_fake_root(root):
        if mapped.is_dir() and not mapped.is_symlink():
            shutil.rmtree(mapped)
        else:
            mapped.unlink()
        return
    run_sudo_or_raise(["rm", "-rf", "--", path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _restore_zram_swap(preimage: dict[str, Any], *, root: Path, sudo_password: str | None, run) -> None:
    destination = _map_path(root, zram_swap.DESTINATION)
    previous = _map_path(root, zram_swap.PREVIOUS)
    for path in (destination, previous, _map_path(root, zram_swap.REMOVING)):
        _reject_parent_symlink_path(path, root=root)
    if preimage.get("exists"):
        # Without a moved-aside directory, the replaced modules are still in place.
        if previous.is_symlink() or not previous.is_dir():
            return
        if destination.exists() or destination.is_symlink():
            _remove_zram_swap(root=root, sudo_password=sudo_password, run=run)
        _move_root_path(zram_swap.PREVIOUS, zram_swap.DESTINATION, root=root, sudo_password=sudo_password, run=run)
    elif destination.exists() or destination.is_symlink():
        _remove_zram_swap(root=root, sudo_password=sudo_password, run=run)


def _remove_zram_swap(*, root: Path, sudo_password: str | None, run) -> None:
    """Remove the package-owned modules directory, first moving it aside so boot never loads a partial tree."""
    if zram_swap.installed_digest(_map_path(root, zram_swap.DESTINATION)) is None:
        raise SystemOptimizationRecoveryError(f"{zram_swap.DESTINATION} is not a package-owned zram swap directory; preserving it.")
    _remove_root_tree(zram_swap.REMOVING, root=root, sudo_password=sudo_password, run=run)
    _move_root_path(zram_swap.DESTINATION, zram_swap.REMOVING, root=root, sudo_password=sudo_password, run=run)
    _remove_root_tree(zram_swap.REMOVING, root=root, sudo_password=sudo_password, run=run)


def _retire_fluidd_bundle_patch(
    operation_id: str,
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    root: Path,
    sudo_password: str | None,
    run,
    restore_preimages: dict[str, Any],
    outcomes: dict[str, Any],
    restarts: _ServiceRestarts,
) -> None:
    """Restore an unchanged patched QIDI bundle file and give up its ownership; a changed file is left as it is."""
    preimage = restore_preimages[operation_id]
    if not _guarded_file_has_drift(operation_id, spec, root, restore_preimages, outcomes) and not _file_matches_preimage(preimage, root=root):
        _write_host_journal(paths, operation_id=operation_id, transaction_id=uuid.uuid4().hex, phase="restore", preimage=preimage)
        _restore_guarded_file(GUARDED_FILE_PATCHES[operation_id], preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        atomic_delete(_journal_path(paths))
    del restore_preimages[operation_id]


# QIDI's firmware from Max 4 01.01.06.04 (and Plus 5 01.01.02.01) installs a dhcpcd exit hook that writes
# /etc/resolv.conf with the network's servers and public fallbacks at every lease, and its package replaces a linked
# /etc/resolv.conf with a regular file. Valve Oil's DNS change is then redundant, so it isn't made there (_retire_dns).
QIDI_DNS_HOOK = "/etc/dhcpcd.exit-hook"
QIDI_DNS_HOOK_MARKER = "Automatically generated by QIDI dhcpcd-hook"


def _qidi_dns_hook(root: Path) -> bool:
    hook = _map_path(root, QIDI_DNS_HOOK)
    try:
        return hook.is_file() and not hook.is_symlink() and QIDI_DNS_HOOK_MARKER in hook.read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return False


def _retire_dns(*, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run,
                restore_preimages: dict[str, Any]) -> None:
    """Give up Valve Oil's DNS change where QIDI's hook manages DNS. /etc/resolv.conf, while it is still Valve Oil's
    link to resolvconf's file, becomes a regular file holding the servers the printer uses now: the form QIDI's package
    leaves it in, which its hook rewrites at the next lease. Its recorded preimage isn't put back, since that can be a
    link QIDI's package removes or servers from an earlier network. resolvconf's head and tail go back to their
    preimages while they still hold what Valve Oil wrote; anything else changed since is left as it is."""
    dns = spec.dns
    files = restore_preimages["dns"].get("files", [])
    resolv = _map_path(root, dns.resolv_conf)
    if resolv.is_symlink() and os.readlink(resolv) == dns.target_symlink:
        try:
            current = resolv.read_text(encoding="utf-8")
        except OSError:
            current = ""
        if not any(line.split()[:1] == ["nameserver"] for line in current.splitlines()):
            current = "".join(f"nameserver {server}\n" for server in dns.fallback_nameservers)
        _replace_link_with_file(dns.resolv_conf, current, root=root, sudo_password=sudo_password, run=run)
    head = _map_path(root, dns.resolvconf_head)
    tail = _map_path(root, dns.resolvconf_tail)
    desired_tail = "".join(f"nameserver {server}\n" for server in dns.fallback_nameservers)
    for item, path, ours in ((files[1] if len(files) > 1 else None, head, ""),
                             (files[2] if len(files) > 2 else None, tail, desired_tail)):
        if item is None or path.is_symlink() or not path.is_file():
            continue
        if path.read_text(encoding="utf-8") == ours and not _file_matches_preimage(item, root=root):
            _restore_file_preimage(item, paths=paths, root=root, sudo_password=sudo_password, run=run)
    del restore_preimages["dns"]


def _retire_services(restore_preimages: dict[str, Any], actions: list[dict[str, Any]], *, spec: SystemOptimizationsSpec,
                     root: Path, sudo_password: str | None, run, reporter, source: str) -> bool:
    """Put back each service an earlier package version turned off and this one no longer does, once the change
    replacing it is in place: usbdevice, once its profile file keeps ADB off the network. Runs after the transaction's
    other changes have settled, so no rollback removes that file again; a service that fails to come back keeps its
    preimage, and the next install tries again."""
    retired = False
    for operation_id, replacement in adb_usb_only.RETIRED_SERVICE_OPERATIONS.items():
        preimage = restore_preimages.get(operation_id)
        if not isinstance(preimage, dict):
            continue
        guarded = GUARDED_FILE_PATCHES[replacement]
        target = _map_path(root, guarded.file(spec))
        try:
            in_place = target.is_file() and not target.is_symlink() and (
                target.read_text(encoding="utf-8") == guarded.patched("", spec=spec, root=root)
            )
        except (OSError, UnicodeDecodeError):
            in_place = False
        if not in_place:
            continue
        started_at = _now()
        try:
            _restore_service(preimage, root=root, sudo_password=sudo_password, run=run)
        except InstallerError as exc:
            reporter.line(f"  Could not turn {SERVICE_NAMES.get(str(preimage.get('service', '')), operation_id)} back on: {exc}")
            continue
        del restore_preimages[operation_id]
        service = str(preimage.get("service", ""))
        actions.append(
            _action_record(
                operation_id=operation_id,
                status="retired",
                started_at=started_at,
                preimage=None,
                desired={"enabled": preimage.get("enabled"), "active": preimage.get("active")},
                postflight={**_service_state(service, root=root, run=run), "service": service},
                source=source,
                reconciled=source in {"auto_update_child", "auto_update_reconcile"},
            )
        )
        retired = True
    return retired


def retire_earlier_host_names(*, paths: RuntimePaths, reporter, input_stream, environ: dict[str, str], run=subprocess.run) -> None:
    """Uninstall: remove what releases before 26.11.22.3 installed on the host under tltg names, ledger or not."""
    if not _system_root_allowed(paths=paths, environ=environ):
        return
    root = _system_root(environ)
    if not earlier_names.earlier_host_files(root):
        return
    sudo_password = None if _is_fake_root(root) else _sudo_password(
        reporter=reporter, input_stream=input_stream, environ=environ, run=run
    )
    retire_earlier_names(root=root, sudo_password=sudo_password, run=run, reporter=reporter, folders=True)


def retire_earlier_names(*, root: Path, sudo_password: str | None, run, reporter, folders: bool) -> None:
    """Remove what releases before 26.11.22.3 installed on the host under tltg names (earlier_names). A folder the
    nginx site still serves stays."""
    served = ""
    with suppress(OSError, UnicodeDecodeError):
        served = _map_path(root, remote_screen.NGINX_SITE).read_text(encoding="utf-8")
    removed = earlier_names.retire_earlier_host_files(
        root=root, sudo_password=sudo_password, run=run, folders=folders, keep=lambda path: f"{path}/" in served or f"{path};" in served,
    )
    for path in removed:
        reporter.debug(event="system_optimizations.earlier_name_removed", path=path)


def _replace_link_with_file(path: str, content: str, *, root: Path, sudo_password: str | None, run) -> None:
    """Replace the symlink at path with a regular file, in one rename."""
    mapped = _map_path(root, path)
    if _is_fake_root(root):
        mapped.unlink(missing_ok=True)
        mapped.write_text(content, encoding="utf-8")
        return
    _reject_parent_symlink_path(mapped, root=root)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(content)
        tmp = handle.name
    staged = f"{path}.vo-new"
    try:
        run_sudo_or_raise(["install", "-m", "0644", tmp, staged], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run,
                          password=sudo_password or "")
        run_sudo_or_raise(["mv", "-fT", staged, path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run,
                          password=sudo_password or "")
    finally:
        Path(tmp).unlink(missing_ok=True)
        run_sudo_ignore_failure(["rm", "-f", staged], run=run, password=sudo_password or "")


def _outcome_file_sha256(outcome: dict[str, Any]) -> str | None:
    postflight = outcome.get("postflight")
    return postflight.get("sha256") if isinstance(postflight, dict) else None


def _guarded_file_has_drift(operation_id: str, spec: SystemOptimizationsSpec, root: Path, preimages: dict[str, Any], outcomes: dict[str, Any]) -> bool:
    if operation_id not in preimages:
        return False
    target = _map_path(root, GUARDED_FILE_PATCHES[operation_id].file(spec))
    expected = _outcome_file_sha256(outcomes.get(operation_id, {}))
    if GUARDED_FILE_PATCHES[operation_id].create_if_missing and not target.exists() and not _path_has_symlink_component(target, root=root):
        return False
    if GUARDED_FILE_PATCHES[operation_id].binary is not None:
        # Ownership of a binary is ownership of a reviewed build, whatever form it is in (_binary_original).
        return _path_has_symlink_component(target, root=root)
    return _path_has_symlink_component(target, root=root) or not target.is_file() or (
        _sha256_file(target) != expected
        and not _file_matches_preimage(preimages[operation_id], root=root)
    )


def _outcome_mount_options(outcome: dict[str, Any]) -> tuple[str, ...] | None:
    postflight = outcome.get("postflight")
    if not isinstance(postflight, dict):
        return None
    options = postflight.get("mount_options")
    if not isinstance(options, list) or any(not isinstance(item, str) for item in options):
        return None
    return tuple(options)


_RESTORE, _UNCHANGED, _PRESERVE = "restore", "unchanged", "preserve"


def _restore_decision(operation_id: str, *, preimage: dict[str, Any], outcome: dict[str, Any], manifest: Manifest,
                      paths: RuntimePaths, root: Path, run) -> tuple[str, str]:
    """Whether a host change is still as its install left it: _RESTORE when it is, so its preimage can be put back;
    _UNCHANGED when the host already matches the preimage; _PRESERVE, with what to tell the operator, when something
    else changed it since, so its preimage no longer describes what is there."""
    spec = manifest.system_optimizations
    guarded = GUARDED_FILE_PATCHES.get(operation_id)
    if guarded is not None and _path_has_symlink_component(_map_path(root, guarded.file(spec)), root=root):
        return _PRESERVE, f"{guarded.label} was modified after install and was preserved."
    if _operation_matches_preimage(operation_id, preimage=preimage, spec=spec, paths=paths, root=root, run=run):
        return _UNCHANGED, ""
    if guarded is not None:
        target = _map_path(root, guarded.file(spec))
        expected = _outcome_file_sha256(outcome)
        if _path_has_symlink_component(target, root=root) or not target.is_file() or (
            not guarded.binary.same_build(_sha256_file(target), preimage["sha256"])
            if guarded.binary is not None else _sha256_file(target) != expected
        ):
            return _PRESERVE, f"{guarded.label} was modified after install and was preserved."
    if operation_id == FILAMENT_CONFIG_OPERATION:
        if _filament_config_state(paths, spec, root) != filament_config.CURRENT:
            return _PRESERVE, f"{spec.fluidd_filament_config.link} was modified after install and was preserved."
    elif operation_id in STATIC_BUILDS:
        build = STATIC_BUILDS[operation_id]
        if build.installed_sha256(_map_path(root, build.destination)) is None:
            return _PRESERVE, f"{build.destination} was replaced after install and was preserved."
    elif operation_id == KLIPPER_TREE_OPERATION:
        if klipper_tree.read_marker(_map_path(root, klipper_tree.TREE_ROOT)) is None:
            return _PRESERVE, f"{klipper_tree.TREE_ROOT} was replaced after install and was preserved."
    elif operation_id == MOONRAKER_SPEEDUPS_OPERATION:
        if moonraker_speedups.installed_digest(_map_path(root, moonraker_speedups.DESTINATION)) is None:
            return _PRESERVE, f"{moonraker_speedups.DESTINATION} was replaced after install and was preserved."
    elif operation_id == ZRAM_SWAP_OPERATION:
        if zram_swap.installed_digest(_map_path(root, zram_swap.DESTINATION)) is None:
            return _PRESERVE, f"{zram_swap.DESTINATION} was replaced after install and was preserved."
    elif operation_id != ROCKCHIP_ROOT_SYNC_OPERATION and guarded is None and _operation_needs_apply(
        operation_id, spec=spec, root=root, run=run
    ):
        return _PRESERVE, f"System optimization {operation_id} was modified after install and was preserved."
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        if spec is None:
            raise SystemOptimizationError("Manifest has no Rockchip restore specification.")
        rockchip = spec.rockchip_root_sync
        dropin = _map_path(root, rockchip.dropin)
        if (
            dropin.is_symlink()
            or not dropin.is_file()
            or dropin.read_text(encoding="utf-8") != rockchip.dropin_content
            or tuple(_root_mount_options(spec=rockchip, root=root, run=run)) != _outcome_mount_options(outcome)
        ):
            return _PRESERVE, "Rockchip system state was modified after install and was preserved."
    return _RESTORE, ""


# The system ledger a QIDI firmware update carries across QIDI's package, which deletes the state file holding it. It
# lives beside the update's pending record, and only that update's own install reads it.
CARRIED_LEDGER_FILE = ".vo_carried_system_ledger.json"


def save_carried_system_ledger(paths: RuntimePaths, state_path: Path, update_id: str) -> bool:
    """Before QIDI's package runs: keep the installed state's system ledger for the install that follows it."""
    try:
        ledger = load_installed_state(state_path).system_ledger
        if not isinstance(ledger, dict) or not ledger.get("restore_preimages"):
            return False
        document = json.dumps({"update": update_id, "system_ledger": ledger}) + "\n"
    except (OSError, StateValidationError, TypeError, ValueError):
        return False
    atomic_write_text(paths.printer_data_root / CARRIED_LEDGER_FILE, document, mode=0o600)
    return True


def load_carried_system_ledger(paths: RuntimePaths, *, manifest: Manifest, environ: dict[str, str],
                               run=subprocess.run) -> dict[str, Any] | None:
    """For an install that found no installed state: the ledger its firmware update carried (carried_system_ledger),
    or None when this install isn't that update's or nothing usable was carried."""
    update_id = environ.get(FIRMWARE_UPDATE_RUN_ENV)
    if not update_id:
        return None
    try:
        document = json.loads((paths.printer_data_root / CARRIED_LEDGER_FILE).read_text(encoding="utf-8"))
        ledger = document["system_ledger"]
        if document.get("update") != update_id or not isinstance(ledger, dict):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return carried_system_ledger(ledger, manifest=manifest, paths=paths, environ=environ, run=run)


def clear_carried_system_ledger(paths: RuntimePaths) -> None:
    try:
        atomic_delete(paths.printer_data_root / CARRIED_LEDGER_FILE)
    except OSError:
        pass


def carried_system_ledger(ledger: dict[str, Any], *, manifest: Manifest, paths: RuntimePaths, environ: dict[str, str],
                          run=subprocess.run) -> dict[str, Any] | None:
    """The ledger of the install a QIDI firmware update replaced, for the install that follows QIDI's package, which
    deleted the state file that held it. A host change still as that install left it keeps its restore preimage, so
    uninstall can still undo it, and the operator's earlier choices stay. A change QIDI's package, or anything else,
    has altered since is dropped: the install then takes what is there now as that change's preimage. None when the
    ledger can't be used."""
    if manifest.system_optimizations is None or not _system_root_allowed(paths=paths, environ=environ):
        return None
    try:
        if system_ledger_needs_migration(ledger):
            return None
        validate_system_ledger(ledger, manifest=manifest, paths=paths)
    except StateValidationError:
        return None
    root = _system_root(environ)
    preimages = dict(ledger.get("restore_preimages") or {})
    outcomes = dict(ledger.get("outcomes") or {})
    for operation_id, preimage in list(preimages.items()):
        outcome = outcomes.get(operation_id)
        if not isinstance(outcome, dict) or outcome.get("status") == "legacy_unproven":
            continue
        try:
            decision, _ = _restore_decision(operation_id, preimage=preimage, outcome=outcome, manifest=manifest,
                                            paths=paths, root=root, run=run)
        except (InstallerError, OSError, KeyError, TypeError, ValueError):
            decision = _PRESERVE
        if decision == _PRESERVE:
            del preimages[operation_id]
            outcomes.pop(operation_id, None)
    return {**ledger, "restore_preimages": preimages, "outcomes": outcomes}


# A copy of the system ledger outside the config folder, which QIDI's package replaces: a QIDI update from a USB drive,
# the touchscreen, or a firmware zip deletes the installed state with it, while this copy stays.
KEPT_LEDGER_FILE = ".vo_system_ledger.json"
_DEFAULT_POLICY = {"system_optimizations": "enabled", "ai_detection": "keep_enabled"}


def keep_system_ledger_copy(paths: RuntimePaths, ledger: dict[str, Any] | None, *, environ: dict[str, str]) -> None:
    """Keep a copy of the ledger just written to the installed state beside it in printer_data."""
    if not _system_root_allowed(paths=paths, environ=environ):
        return
    with suppress(OSError, TypeError, ValueError):
        if isinstance(ledger, dict) and ledger.get("restore_preimages"):
            atomic_write_text(paths.printer_data_root / KEPT_LEDGER_FILE,
                              json.dumps({"system_ledger": ledger}) + "\n", mode=0o600)
        else:
            atomic_delete(paths.printer_data_root / KEPT_LEDGER_FILE)


def remove_system_ledger_copy(paths: RuntimePaths) -> None:
    with suppress(OSError):
        atomic_delete(paths.printer_data_root / KEPT_LEDGER_FILE)


def earlier_system_ledgers(paths: RuntimePaths) -> list[dict[str, Any]]:
    """Earlier system ledgers, newest first: the copy kept in printer_data, then each config backup's installed state.
    A backup holds the state from before the install or uninstall that made it. The backups stop at the newest
    uninstall's. Its state, and every older one, describes changes that uninstall undid, so a host now as they describe
    was made so by something else, such as the operator or a later QIDI firmware. Read by an install before it prunes
    the backups (recovered_system_ledger). Never fails, since it only adds to what uninstall undoes."""
    try:
        return _earlier_system_ledgers(paths)
    except Exception:
        return []


def _earlier_system_ledgers(paths: RuntimePaths) -> list[dict[str, Any]]:
    from .backup import list_installer_backups
    from .naming import INSTALL_BACKUP_LABEL_PREFIX
    from .state_file import parse_installed_state
    import yaml
    import zipfile

    found = []
    with suppress(OSError, ValueError, KeyError, TypeError):
        found.append(json.loads((paths.printer_data_root / KEPT_LEDGER_FILE).read_text(encoding="utf-8"))["system_ledger"])
    members = ("config/vo_state.yaml", "config/tltg_optimized_state.yaml")
    for archive in reversed(list_installer_backups(paths.printer_data_root, install_label_prefix=INSTALL_BACKUP_LABEL_PREFIX)):
        if archive.kind == "uninstall":
            break
        try:
            with zipfile.ZipFile(archive.path) as backup:
                member = next((name for name in members if name in backup.namelist()), None)
                if member is not None:
                    found.append(parse_installed_state(yaml.safe_load(backup.read(member))).system_ledger)
        except Exception:  # a damaged or unreadable backup only means one source fewer
            continue
    return [ledger for ledger in found if isinstance(ledger, dict) and ledger.get("restore_preimages")
            and not system_ledger_needs_migration(ledger)]


def _package_named(path: str) -> bool:
    """A file under one of Valve Oil's own names, which no QIDI package ships."""
    name = PurePosixPath(path).name
    return name.startswith(("vo-", "vo_")) or "-vo-" in name or "valve-oil" in name


def recovered_system_ledger(ledger: dict[str, Any] | None, *, manifest: Manifest, paths: RuntimePaths,
                            environ: dict[str, str], run=subprocess.run,
                            earlier: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The ledger with what it lost to a QIDI update put back, so uninstall can undo every host change.

    QIDI's package deletes the installed state but leaves most host changes in place, so the install after it finds
    them already made, with nothing to say what was there before, and uninstall then leaves them. A change the ledger
    has no restore preimage for, and that it has no outcome for or records as already current, takes the preimage
    and outcome of the newest earlier ledger that has one (earlier, else earlier_system_ledgers) while the host is
    still as that install left it (_restore_decision). A file under Valve Oil's own name that is still there and that
    no earlier ledger accounts for didn't exist before Valve Oil. The ledger as it was when nothing is recovered, and
    when anything goes wrong, since recovery only adds to what uninstall undoes and never stops an install or an
    uninstall."""
    try:
        if earlier is None:
            earlier = earlier_system_ledgers(paths)
        return _recovered_system_ledger(ledger, manifest=manifest, paths=paths, environ=environ, run=run,
                                        earlier=earlier)
    except Exception:
        return ledger


def _recovered_system_ledger(ledger: dict[str, Any] | None, *, manifest: Manifest, paths: RuntimePaths,
                             environ: dict[str, str], run, earlier: list[dict[str, Any]]) -> dict[str, Any] | None:
    spec = manifest.system_optimizations
    if (spec is None or not _system_root_allowed(paths=paths, environ=environ)
            or (ledger is not None and (not isinstance(ledger, dict) or system_ledger_needs_migration(ledger)))):
        return ledger
    root = _system_root(environ)
    base = ledger or {}
    preimages = dict(base.get("restore_preimages") or {})
    outcomes = dict(base.get("outcomes") or {})

    def lost(operation_id: str) -> bool:
        guarded = GUARDED_FILE_PATCHES.get(operation_id)
        if operation_id in preimages or (guarded is not None and guarded.binary is not None):
            return False  # a reviewed binary's original is rebuilt from the host by every install (_binary_original)
        outcome = outcomes.get(operation_id)
        # The Rockchip mount found already changed, with nothing saying Valve Oil changed it, is already_current_unowned.
        return not isinstance(outcome, dict) or outcome.get("status") in ("already_current", "already_current_unowned")

    policy = base.get("policy") or next((item["policy"] for item in earlier if isinstance(item.get("policy"), dict)),
                                        _DEFAULT_POLICY)
    # (preimage, outcome, committed transaction) for each lost change, the newest first.
    candidates: dict[str, list[tuple[dict[str, Any], dict[str, Any], str | None]]] = {}
    for item in earlier:
        committed = item.get("committed_transactions") if isinstance(item.get("committed_transactions"), dict) else {}
        for operation_id, preimage in item["restore_preimages"].items():
            outcome = (item.get("outcomes") or {}).get(operation_id)
            if (preimage is not None and isinstance(outcome, dict) and outcome.get("status") != "legacy_unproven"
                    and lost(operation_id)):
                candidates.setdefault(operation_id, []).append((preimage, outcome, committed.get(operation_id)))
    for operation_id, guarded in GUARDED_FILE_PATCHES.items():
        path = guarded.file(spec)
        target = _map_path(root, path)
        if (guarded.create_if_missing and guarded.binary is None and _package_named(path) and lost(operation_id)
                and not target.is_symlink() and target.is_file()):
            candidates.setdefault(operation_id, []).append((
                {"path": path, "exists": False},
                {"status": "applied", "desired": _desired(operation_id, spec),
                 "postflight": {"path": path, "sha256": _sha256_file(target)}, "source": "recovered"},
                None,
            ))
    recovered: dict[str, tuple[dict[str, Any], dict[str, Any], str | None]] = {}
    for operation_id, choices in candidates.items():
        for preimage, outcome, transaction in choices:
            try:
                validate_system_ledger({"schema_version": 2, "policy": policy, "restore_preimages": {operation_id: preimage},
                                        "outcomes": {operation_id: outcome}}, manifest=manifest, paths=paths)
                decision, _ = _restore_decision(operation_id, preimage=preimage, outcome=outcome, manifest=manifest,
                                                paths=paths, root=root, run=run)
            except (InstallerError, OSError, KeyError, TypeError, ValueError):
                continue
            if decision == _RESTORE:
                recovered[operation_id] = (preimage, outcome, transaction)
                break
    if not recovered:
        return ledger
    # In the order an install applies them, so uninstall undoes them in reverse as it does the rest.
    order = {operation_id: index for index, operation_id in enumerate(_selected_operation_ids(spec, policy))}
    merged = {**preimages, **{operation_id: preimage for operation_id, (preimage, _, _) in recovered.items()}}
    result = {
        **base,
        "schema_version": 2,
        "policy": policy,
        "restore_preimages": dict(sorted(merged.items(), key=lambda item: order.get(item[0], len(order)))),
        "outcomes": {**outcomes, **{operation_id: outcome for operation_id, (_, outcome, _) in recovered.items()}},
        "committed_transactions": {
            **(base.get("committed_transactions") or {}),
            **{operation_id: transaction for operation_id, (_, _, transaction) in recovered.items() if transaction},
        },
    }
    try:
        validate_system_ledger(result, manifest=manifest, paths=paths)
    except StateValidationError:
        return ledger
    return result


def restore_system_optimizations(
    *,
    paths: RuntimePaths,
    manifest: Manifest,
    state: InstalledState,
    reporter,
    input_stream,
    environ: dict[str, str],
    include_optional: bool,
    run=subprocess.run,
    urlopen=urllib.request.urlopen,
) -> None:
    """Undo the package's host changes, and the optional OS optimizations when include_optional is set."""
    ledger = state.system_ledger or {}
    validate_system_ledger(ledger, manifest=manifest, paths=paths)
    preimages = ledger.get("restore_preimages")
    if not isinstance(preimages, dict):
        return
    preimages = {
        operation_id: preimage
        for operation_id, preimage in preimages.items()
        if include_optional or not _is_optional_operation(operation_id)
    }
    if not preimages:
        return
    if not _system_root_allowed(paths=paths, environ=environ):
        reporter.debug(event="system_optimizations.restore.skipped", reason="non-default-system-root")
        return
    root = _system_root(environ)
    sudo_password = None if _is_fake_root(root) else _sudo_password(
        reporter=reporter, input_stream=input_stream, environ=environ, run=run
    )
    reporter.line(messages.SYSTEM_CHANGES_RESTORING)
    rockchip_restored = False
    outcomes = ledger.get("outcomes") if isinstance(ledger.get("outcomes"), dict) else {}
    # The static builds go last, after nginx stops serving them, and Valve Oil's Klipper after the drop-in and launcher
    # that start it.
    order = [operation_id for operation_id in reversed(list(preimages)) if operation_id not in RESTORED_LAST]
    order.extend(operation_id for operation_id in preimages if operation_id in RESTORED_LAST)
    restarts = _ServiceRestarts(paths=paths, root=root, sudo_password=sudo_password, run=run, urlopen=urlopen, reporter=reporter)
    try:
        for operation_id in order:
            preimage = preimages[operation_id]
            outcome = outcomes.get(operation_id) if isinstance(outcomes.get(operation_id), dict) else None
            if outcome is None or outcome.get("status") == "legacy_unproven":
                reporter.line(f"System optimization {operation_id} has legacy ownership uncertainty and was preserved.")
                continue
            guarded = GUARDED_FILE_PATCHES.get(operation_id)
            decision, why = _restore_decision(operation_id, preimage=preimage, outcome=outcome, manifest=manifest,
                                              paths=paths, root=root, run=run)
            if decision == _UNCHANGED:
                continue
            if operation_id in STATIC_BUILDS and _nginx_serves_static_build(operation_id, root):
                reporter.line(f"{STATIC_BUILDS[operation_id].destination} was kept because nginx still serves it.")
                continue
            if decision == _PRESERVE:
                reporter.line(why)
                continue
            _write_host_journal(
                paths,
                operation_id=operation_id,
                transaction_id=uuid.uuid4().hex,
                phase="restore",
                preimage=preimage,
            )
            if operation_id == "dns":
                for item in reversed(preimage.get("files", [])):
                    _restore_file_preimage(item, paths=paths, root=root, sudo_password=sudo_password, run=run)
                if not _is_fake_root(root):
                    run_sudo_ignore_failure(["resolvconf", "-u"], run=run, password=sudo_password or "")
            elif operation_id == "apt_sources":
                _restore_file_preimage(preimage["file"], paths=paths, root=root, sudo_password=sudo_password, run=run)
            elif operation_id.startswith("service_"):
                _restore_service(preimage, root=root, sudo_password=sudo_password, run=run)
            elif operation_id == "qidiclient_static_gifs":
                _restore_gifs(preimage, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
            elif operation_id == MOONRAKER_METADATA_OPERATION:
                _restore_file_preimage(preimage, paths=paths, root=root, sudo_password=sudo_password, run=run)
                restarts.request(MOONRAKER_SERVICE)
            elif operation_id == FILAMENT_CONFIG_OPERATION:
                _restore_filament_config_link(paths, manifest.system_optimizations)
            elif operation_id in STATIC_BUILDS:
                _restore_static_build(operation_id, preimage, root=root)
            elif operation_id == KLIPPER_TREE_OPERATION:
                _restore_klipper_tree(preimage, root=root)
            elif operation_id == MOONRAKER_SPEEDUPS_OPERATION:
                _restore_moonraker_speedups(preimage, root=root, restarts=restarts)
            elif operation_id == ZRAM_SWAP_OPERATION:
                _restore_zram_swap(preimage, root=root, sudo_password=sudo_password, run=run)
            elif guarded is not None:
                _restore_guarded_file(guarded, preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
            elif operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
                restored = _restore_rockchip(
                    preimage,
                    spec=manifest.system_optimizations.rockchip_root_sync,
                    paths=paths,
                    root=root,
                    sudo_password=sudo_password,
                    run=run,
                    require_desired_live=True,
                    last_applied_mount_options=_outcome_mount_options(outcome),
                )
                if restored:
                    rockchip_restored = True
                else:
                    reporter.line("Rockchip system state was modified after install and was preserved.")
                    continue
            atomic_delete(_journal_path(paths))
    except BaseException:
        # Services whose files were already restored still restart before the error is reported.
        with suppress(Exception):
            restarts.flush()
        raise
    restarts.flush()
    if rockchip_restored:
        clear_host_reboot_marker(paths)
    if include_optional:
        reporter.line(messages.SYSTEM_RESTORE_COMPLETE)


def resolve_policy(
    *,
    prior_ledger: dict[str, Any] | None,
    reporter,
    input_stream,
    cli_options: SystemOptimizationCliOptions,
    ai_detection_running: Callable[[], bool],
) -> dict[str, str]:
    """Every install and update applies the OS optimizations; only whether AI detection stays on is the operator's."""
    policy = _noninteractive_policy(prior_ledger, cli_options)
    if cli_options.disable_ai_detection or cli_options.keep_ai_detection or input_stream is None:
        return policy
    # The operator is asked only while AI detection is on; otherwise their earlier choice stands.
    if not ai_detection_running():
        return policy
    if prompt_yes(
        reporter=reporter,
        input_stream=input_stream,
        question=messages.AI_DETECTION_PROMPT,
        instruction=messages.AI_DETECTION_PROMPT_INSTRUCTION,
    ):
        return {"system_optimizations": "enabled", "ai_detection": "disable"}
    return {"system_optimizations": "enabled", "ai_detection": "keep_enabled"}


def ai_detection_running(manifest: Manifest, *, paths: RuntimePaths, environ: dict[str, str],
                         run=subprocess.run) -> bool:
    """Whether QIDI's AI detection service runs now, so the operator is asked about it (install_flow.py)."""
    if manifest.system_optimizations is None:
        return False
    return _ai_detection_running(manifest.system_optimizations, paths=paths, environ=environ, run=run)


def _ai_detection_running(spec: SystemOptimizationsSpec, *, paths: RuntimePaths, environ: dict[str, str], run) -> bool:
    if not _system_root_allowed(paths=paths, environ=environ):
        return True
    root = _system_root(environ)
    for item in spec.services.optional_disable:
        state = _service_state(item.service, root=root, run=run)
        if state["exists"] and not _service_state_is_disabled(state):
            return True
    return False


def apply_system_optimizations(
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    ledger: dict[str, Any],
    reporter,
    input_stream,
    environ: dict[str, str],
    source: str,
    block_qidi_updates: bool | None,
    package_version: str = "unknown",
    manifest: Manifest | None = None,
    run=subprocess.run,
    urlopen=urllib.request.urlopen,
) -> dict[str, Any]:
    """Apply the package's host changes. block_qidi_updates decides whether a reviewed touchscreen app is patched to
    refuse QIDI firmware packages and hide QIDI's online update, or keeps only the firmware-version notice fix. Valve
    Oil's Klipper needs the manifest's printers and Klipper modules; without it the tree is left as it is."""
    root = _system_root(environ)
    sudo_password = None if _is_fake_root(root) else _sudo_password(
        reporter=reporter, input_stream=input_stream, environ=environ, run=run
    )
    if source not in {"auto_update_child", "auto_update_reconcile"}:
        reporter.line(messages.SYSTEM_CHANGES_APPLYING)
    restarts = _ServiceRestarts(paths=paths, root=root, sudo_password=sudo_password, run=run, urlopen=urlopen, reporter=reporter)
    actions = list(ledger.get("actions", [])) if isinstance(ledger.get("actions"), list) else []
    prior_action_count = len(actions)
    restore_preimages = dict(ledger.get("restore_preimages", {})) if isinstance(ledger.get("restore_preimages"), dict) else {}
    initial_restore_preimages = dict(restore_preimages)
    policy = ledger.get("policy", {}) if isinstance(ledger.get("policy"), dict) else {}
    _recover_pending_host_journal(
        paths=paths,
        root=root,
        sudo_password=sudo_password,
        run=run,
        ledger=ledger,
        spec=spec,
        restarts=restarts,
        reporter=reporter,
    )
    # Units, files, and Klipper-side .pth files from releases before 26.11.22.3 go before their replacements start.
    retire_earlier_names(root=root, sudo_password=sudo_password, run=run, reporter=reporter, folders=False)
    selected_ids = _selected_operation_ids(spec, policy)
    if "qidiclient_static_gifs" in selected_ids:
        _validate_qidiclient_archive(paths.installer_root / spec.qidiclient_static_gifs.archive, spec.qidiclient_static_gifs.sha256)
    applied_any = False
    current_preimages: dict[str, Any] = {}
    # Backups of reviewed binaries made in this transaction, and preserved originals it stops owning; each is
    # discarded once nothing in the ledger refers to it.
    binary_created: list[dict[str, Any]] = []
    binary_superseded: list[dict[str, Any]] = []
    # The Rockchip journal stays until the installed state commits its transaction.
    rockchip_journal: dict[str, Any] | None = None
    try:
        for operation_id in selected_ids:
            started_at = _now()
            guarded = GUARDED_FILE_PATCHES.get(operation_id)
            if operation_id in FLUIDD_BUNDLE_OPERATIONS and _fluidd_build_served(spec, root):
                if operation_id in restore_preimages:
                    # Retirement is outside rollback, so the changes before it must restart cleanly first.
                    restarts.flush()
                    _retire_fluidd_bundle_patch(
                        operation_id, paths=paths, spec=spec, root=root, sudo_password=sudo_password, run=run,
                        restore_preimages=restore_preimages, outcomes=ledger.get("outcomes", {}), restarts=restarts,
                    )
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="retired",
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": guarded.file(spec)},
                            source=source,
                            reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                        )
                    )
                    applied_any = True
                continue
            if operation_id == "dns" and _qidi_dns_hook(root):
                if operation_id in restore_preimages:
                    _retire_dns(paths=paths, spec=spec, root=root, sudo_password=sudo_password, run=run,
                                restore_preimages=restore_preimages)
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="retired",
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": spec.dns.resolv_conf},
                            source=source,
                            reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                        )
                    )
                    applied_any = True
                continue
            binary_original: dict[str, Any] | None = None
            binary_adopted = False
            if guarded is not None and guarded.binary is not None and not _path_has_symlink_component(_map_path(root, guarded.file(spec)), root=root):
                owned_before = operation_id in restore_preimages
                binary_original = _binary_original(
                    operation_id, guarded, paths=paths, spec=spec, root=root, restore_preimages=restore_preimages,
                    created=binary_created, superseded=binary_superseded,
                )
                # Newly owned, or a different build adopted: the outcome is recorded even when nothing is patched.
                binary_adopted = any(item is binary_original for item in binary_created)
                if binary_original is None and owned_before:
                    reporter.line(guarded.binary.RELEASED)
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="released",
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": guarded.file(spec)},
                            source=source,
                            reconciled=False,
                        )
                    )
                    applied_any = True
                    continue
            if guarded is not None and _guarded_file_has_drift(operation_id, spec, root, restore_preimages, ledger.get("outcomes", {})):
                if guarded.required:
                    raise SystemOptimizationError(f"Required {guarded.label} was modified and was preserved.")
                reporter.line(f"{guarded.label} was modified after install and was preserved.")
                continue
            # What a file in a virtualenv needs before it is written: the virtualenv, and what the file imports.
            env_ready = {
                moonraker_speedups.PATH_OPERATION: lambda: _moonraker_env_present(root) and _moonraker_speedups_current(spec, root),
                moonraker_speedups.KLIPPER_PATH_OPERATION: lambda: _klippy_env_present(root) and _moonraker_speedups_current(spec, root),
                moonraker_fixes.MODULE_OPERATION: lambda: _moonraker_env_present(root),
                moonraker_fixes.PATH_OPERATION: lambda: _moonraker_env_present(root) and _moonraker_fixes_module_current(root),
                # Klipper never starts through a launcher that isn't in place.
                klipper_tree.DROPIN_OPERATION: lambda: _klipper_launcher_current(root),
            }.get(operation_id)
            if env_ready is not None and not env_ready():
                # Never point Moonraker or Klipper at packages or a module that aren't in place.
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="skipped",
                        started_at=started_at,
                        preimage=None,
                        desired=_desired(operation_id, spec),
                        postflight={"path": guarded.file(spec)},
                        source=source,
                        reconciled=False,
                    )
                )
                continue
            if operation_id == zram_swap.UNIT_OPERATION and not _zram_swap_current(paths, spec, root):
                # Never start a unit whose modules aren't in place.
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="skipped",
                        started_at=started_at,
                        preimage=None,
                        desired=_desired(operation_id, spec),
                        postflight={"path": guarded.file(spec)},
                        source=source,
                        reconciled=False,
                    )
                )
                continue
            if operation_id == remote_screen.NGINX_OPERATION and not _fluidd_build_current(spec, root):
                reporter.line(f"{guarded.label} was left unchanged because the package Fluidd is not installed.")
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="skipped",
                        started_at=started_at,
                        preimage=None,
                        desired=_desired(operation_id, spec),
                        postflight={"path": guarded.file(spec)},
                        source=source,
                        reconciled=False,
                    )
                )
                continue
            if guarded is not None and guarded.skip_unrecognized:
                try:
                    _operation_needs_apply(operation_id, spec=spec, root=root, run=run, block_qidi_updates=block_qidi_updates)
                except InstallerError as exc:
                    reporter.line(getattr(exc, "message", str(exc)))
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="unsupported",
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": guarded.file(spec)},
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
            if operation_id == FILAMENT_CONFIG_OPERATION:
                config = spec.fluidd_filament_config
                state = _filament_config_state(paths, spec, root)
                if state == filament_config.CURRENT and operation_id in restore_preimages:
                    continue
                if state != filament_config.ABSENT:
                    if state == filament_config.CONFLICT:
                        reporter.line(f"{config.link} already exists and was preserved.")
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status={filament_config.CURRENT: "already_current", filament_config.CONFLICT: "preserved"}.get(state, "missing"),
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": config.link, "state": state},
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
                _report_step(reporter, operation_id, spec)
                preimage = {"path": config.link, "exists": False}
                current_preimages[operation_id] = preimage
                _write_host_journal(
                    paths,
                    operation_id=operation_id,
                    transaction_id=uuid.uuid4().hex,
                    phase="apply",
                    preimage=preimage,
                    preimages=current_preimages,
                )
                filament_config.create_link(_filament_config_link(paths, spec), target=config.target)
                if _filament_config_state(paths, spec, root) != filament_config.CURRENT:
                    raise SystemOptimizationError(f"{config.link} failed postflight.")
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="applied",
                        started_at=started_at,
                        preimage=preimage,
                        desired=_desired(operation_id, spec),
                        postflight={"path": config.link, "state": filament_config.CURRENT},
                        source=source,
                        reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                    )
                )
                restore_preimages.setdefault(operation_id, preimage)
                _settle_host_journal(paths, rockchip_journal)
                applied_any = True
                continue
            if operation_id in STATIC_BUILDS:
                build = STATIC_BUILDS[operation_id]
                # What happens instead when the build isn't installed.
                fallback = "QIDI's Fluidd stays in use" if operation_id == FLUIDD_BUILD_OPERATION else f"{build.name} isn't served"
                archive, sha256 = _static_build_archive(operation_id, spec)
                if not _static_build_bundled(operation_id, spec):
                    state = "missing"
                    reporter.line(f"The package has no {build.name} build; {fallback}.")
                else:
                    state = _static_build_state(operation_id, spec, root)
                if state == static_build.FOREIGN:
                    reporter.line(f"{build.destination} already exists and was preserved; {fallback}.")
                if state in {"missing", static_build.FOREIGN, static_build.CURRENT}:
                    if state == static_build.CURRENT and operation_id in restore_preimages:
                        continue
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status={"missing": "missing", static_build.FOREIGN: "preserved"}.get(state, "already_current"),
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": build.destination, "state": state},
                            source=source,
                            reconciled=False,
                        )
                    )
                    if state == static_build.CURRENT:
                        # The marker shows a package build, so its restoration is removal.
                        restore_preimages.setdefault(operation_id, build.preimage)
                    continue
                destination = _map_path(root, build.destination)
                staging = _map_path(root, build.staging)
                previous = _map_path(root, build.previous)
                _report_step(reporter, operation_id, spec)
                for leftover in (staging, previous):
                    _reject_parent_symlink_path(leftover, root=root)
                    static_build.discard(leftover)
                build.extract(archive, sha256, staging)
                preimage = build.preimage if state == static_build.ABSENT else build.update_preimage
                current_preimages[operation_id] = preimage
                _write_host_journal(
                    paths,
                    operation_id=operation_id,
                    transaction_id=uuid.uuid4().hex,
                    phase="apply",
                    preimage=preimage,
                    preimages=current_preimages,
                )
                if state == static_build.OUTDATED:
                    destination.rename(previous)
                staging.rename(destination)
                if _static_build_state(operation_id, spec, root) != static_build.CURRENT:
                    raise SystemOptimizationError(f"{build.name} build failed postflight.")
                postflight = {"path": build.destination, "state": static_build.CURRENT}
                if operation_id == FLUIDD_BUILD_OPERATION:
                    postflight["version"] = spec.fluidd_build.version
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="applied",
                        started_at=started_at,
                        preimage=preimage,
                        desired=_desired(operation_id, spec),
                        postflight=postflight,
                        source=source,
                        reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                    )
                )
                restore_preimages.setdefault(operation_id, build.preimage)
                _settle_host_journal(paths, rockchip_journal)
                applied_any = True
                continue
            if operation_id == KLIPPER_TREE_OPERATION:
                if manifest is None:
                    continue
                destination = _map_path(root, klipper_tree.TREE_ROOT)
                state, tree, why = _klipper_tree_plan(paths, spec, root, manifest)
                if why:
                    reporter.line(why)
                elif state == klipper_tree.FOREIGN:
                    reporter.line(f"{klipper_tree.TREE_ROOT} already exists and was preserved; Klipper stays QIDI's.")
                _publish_klipper_modules_report(paths, spec, root, manifest, why, tree, reporter)
                if state == klipper_tree.CURRENT:
                    _choose_valve_oil_klipper_by_default(paths, reporter)
                if state in {"missing", "unsupported", klipper_tree.FOREIGN, klipper_tree.CURRENT}:
                    if state == klipper_tree.CURRENT and operation_id in restore_preimages:
                        continue
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status={klipper_tree.FOREIGN: "preserved", klipper_tree.CURRENT: "already_current"}.get(state, state),
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": klipper_tree.TREE_ROOT, "state": state},
                            source=source,
                            reconciled=False,
                        )
                    )
                    # A package tree, even one for other firmware, which the launcher no longer starts, is removed by
                    # uninstall.
                    if state != klipper_tree.FOREIGN and klipper_tree.read_marker(destination) is not None:
                        restore_preimages.setdefault(operation_id, dict(klipper_tree.PREIMAGE))
                    continue
                staging = _map_path(root, klipper_tree.STAGING)
                previous = _map_path(root, klipper_tree.PREVIOUS)
                _report_step(reporter, operation_id, spec)
                for leftover in (staging, previous):
                    _reject_parent_symlink_path(leftover, root=root)
                    klipper_tree.discard(leftover)
                detected = detect_firmware(paths.firmware_manifest_path)
                try:
                    klipper_tree.stage(tree, staging, qidi_klippy=_map_path(root, klipper_tree.QIDI_KLIPPY),
                                       soc={"version": detected.version, "file": detected.soc_file})
                except BaseException:
                    with suppress(OSError):
                        klipper_tree.discard(staging)
                    raise
                preimage = dict(klipper_tree.PREIMAGE if state == klipper_tree.ABSENT else klipper_tree.UPDATE_PREIMAGE)
                current_preimages[operation_id] = preimage
                _write_host_journal(
                    paths,
                    operation_id=operation_id,
                    transaction_id=uuid.uuid4().hex,
                    phase="apply",
                    preimage=preimage,
                    preimages=current_preimages,
                )
                if state == klipper_tree.OUTDATED:
                    destination.rename(previous)
                staging.rename(destination)
                if klipper_tree.state(destination, tree) != klipper_tree.CURRENT:
                    raise SystemOptimizationError("Valve Oil's Klipper failed postflight.")
                _choose_valve_oil_klipper_by_default(paths, reporter)
                # An install restarts Klipper when it ends; a reconcile starts the new tree now, if it is the one chosen.
                if source == "auto_update_reconcile" and klipper_tree.choice(paths.printer_data_root) == "valve_oil":
                    restarts.request(KLIPPER_SERVICE)
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="applied",
                        started_at=started_at,
                        preimage=preimage,
                        desired=_desired(operation_id, spec),
                        postflight={"path": klipper_tree.TREE_ROOT, "state": klipper_tree.CURRENT,
                                    "firmware": tree.firmware, "version": tree.version},
                        source=source,
                        reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                    )
                )
                restore_preimages.setdefault(operation_id, dict(klipper_tree.PREIMAGE))
                _settle_host_journal(paths, rockchip_journal)
                applied_any = True
                continue
            if operation_id == MOONRAKER_SPEEDUPS_OPERATION:
                if not _moonraker_speedups_bundled(spec):
                    state = "missing"
                elif not _moonraker_env_present(root):
                    state = "missing"
                    reporter.line("QIDI's Moonraker virtualenv was not found; Moonraker runs without msgspec and uvloop.")
                else:
                    state = _moonraker_speedups_state(spec, root)
                if state == moonraker_speedups.FOREIGN:
                    reporter.line(f"{moonraker_speedups.DESTINATION} already exists and was preserved.")
                if state in {"missing", moonraker_speedups.FOREIGN, moonraker_speedups.CURRENT}:
                    if state == moonraker_speedups.CURRENT and operation_id in restore_preimages:
                        continue
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status={"missing": "missing", moonraker_speedups.FOREIGN: "preserved"}.get(state, "already_current"),
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": moonraker_speedups.DESTINATION, "state": state},
                            source=source,
                            reconciled=False,
                        )
                    )
                    if state == moonraker_speedups.CURRENT:
                        # The marker shows a package directory, so its restoration is removal.
                        restore_preimages.setdefault(operation_id, dict(MOONRAKER_SPEEDUPS_PREIMAGE))
                    continue
                destination = _map_path(root, moonraker_speedups.DESTINATION)
                staging = _map_path(root, moonraker_speedups.STAGING)
                previous = _map_path(root, moonraker_speedups.PREVIOUS)
                _report_step(reporter, operation_id, spec)
                for leftover in (staging, previous):
                    _reject_parent_symlink_path(leftover, root=root)
                    moonraker_speedups.discard(leftover)
                moonraker_speedups.extract(_moonraker_speedup_wheels(spec), staging)
                preimage = dict(MOONRAKER_SPEEDUPS_PREIMAGE if state == moonraker_speedups.ABSENT else MOONRAKER_SPEEDUPS_UPDATE_PREIMAGE)
                current_preimages[operation_id] = preimage
                _write_host_journal(
                    paths,
                    operation_id=operation_id,
                    transaction_id=uuid.uuid4().hex,
                    phase="apply",
                    preimage=preimage,
                    preimages=current_preimages,
                )
                if state == moonraker_speedups.OUTDATED:
                    destination.rename(previous)
                staging.rename(destination)
                if _moonraker_speedups_state(spec, root) != moonraker_speedups.CURRENT:
                    raise SystemOptimizationError("Moonraker speedups failed postflight.")
                # Moonraker imports the packages only when it starts; a failed restart rolls them back.
                restarts.request(MOONRAKER_SERVICE, required=True)
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="applied",
                        started_at=started_at,
                        preimage=preimage,
                        desired=_desired(operation_id, spec),
                        postflight={"path": moonraker_speedups.DESTINATION, "state": moonraker_speedups.CURRENT},
                        source=source,
                        reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                    )
                )
                restore_preimages.setdefault(operation_id, dict(MOONRAKER_SPEEDUPS_PREIMAGE))
                _settle_host_journal(paths, rockchip_journal)
                applied_any = True
                continue
            if operation_id == ZRAM_SWAP_OPERATION:
                state = _zram_swap_state(paths, spec, root)
                if state == "unsupported":
                    reporter.line("Zram swap needs QIDI's kernel build that the package's modules are for; this kernel runs without it.")
                elif state == zram_swap.FOREIGN:
                    reporter.line(f"{zram_swap.DESTINATION} already exists and was preserved.")
                if state in {"missing", "unsupported", zram_swap.FOREIGN, zram_swap.CURRENT}:
                    if state == zram_swap.CURRENT and operation_id in restore_preimages:
                        continue
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status={"missing": "missing", "unsupported": "unsupported", zram_swap.FOREIGN: "preserved"}.get(state, "already_current"),
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight={"path": zram_swap.DESTINATION, "state": state},
                            source=source,
                            reconciled=False,
                        )
                    )
                    if state == zram_swap.CURRENT:
                        # The marker shows a package directory, so its restoration is removal.
                        restore_preimages.setdefault(operation_id, dict(ZRAM_SWAP_PREIMAGE))
                    continue
                _report_step(reporter, operation_id, spec)
                for leftover in (zram_swap.STAGING, zram_swap.PREVIOUS):
                    _reject_parent_symlink_path(_map_path(root, leftover), root=root)
                    _remove_root_tree(leftover, root=root, sudo_password=sudo_password, run=run)
                _stage_zram_swap(_zram_swap_contents(paths, spec), root=root, sudo_password=sudo_password, run=run)
                preimage = dict(ZRAM_SWAP_PREIMAGE if state == zram_swap.ABSENT else ZRAM_SWAP_UPDATE_PREIMAGE)
                current_preimages[operation_id] = preimage
                _write_host_journal(
                    paths,
                    operation_id=operation_id,
                    transaction_id=uuid.uuid4().hex,
                    phase="apply",
                    preimage=preimage,
                    preimages=current_preimages,
                )
                if state == zram_swap.OUTDATED:
                    _move_root_path(zram_swap.DESTINATION, zram_swap.PREVIOUS, root=root, sudo_password=sudo_password, run=run)
                    # A running unit keeps the old modules loaded until it restarts.
                    restarts.request(zram_swap.UNIT)
                _move_root_path(zram_swap.STAGING, zram_swap.DESTINATION, root=root, sudo_password=sudo_password, run=run)
                if _zram_swap_state(paths, spec, root) != zram_swap.CURRENT:
                    raise SystemOptimizationError("Zram swap modules failed postflight.")
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status="applied",
                        started_at=started_at,
                        preimage=preimage,
                        desired=_desired(operation_id, spec),
                        postflight={"path": zram_swap.DESTINATION, "state": zram_swap.CURRENT},
                        source=source,
                        reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                    )
                )
                restore_preimages.setdefault(operation_id, dict(ZRAM_SWAP_PREIMAGE))
                _settle_host_journal(paths, rockchip_journal)
                applied_any = True
                continue
            if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
                classification = _classify_rockchip_operation(
                    paths=paths,
                    spec=spec.rockchip_root_sync,
                    root=root,
                    prior_owned=operation_id in restore_preimages,
                    run=run,
                )
                if classification in ROCKCHIP_UNSUPPORTED or classification in ROCKCHIP_ALREADY_CURRENT:
                    if classification in ROCKCHIP_UNSUPPORTED:
                        reporter.line(f"Rockchip root optimization preserved current state: {classification}.")
                    postflight = {"classification": classification}
                    if classification == "already_current_owned":
                        # Uninstall restores the mount only while it still has the options last recorded here.
                        postflight["mount_options"] = list(_root_mount_options(spec=spec.rockchip_root_sync, root=root, run=run))
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status=classification,
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight=postflight,
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
                _report_step(reporter, operation_id, spec)
                preimage = _capture_rockchip_preimage(
                    paths=paths,
                    spec=spec.rockchip_root_sync,
                    root=root,
                    classification=classification,
                    run=run,
                )
                transaction_id = uuid.uuid4().hex
                journal = {
                    "schema_version": 1,
                    "operation": operation_id,
                    "transaction_id": transaction_id,
                    "started_at": started_at,
                    "phase": "captured",
                    "preimage": preimage,
                }
                atomic_write_text(
                    _journal_path(paths),
                    json.dumps(journal, sort_keys=True, indent=2) + "\n",
                    mode=0o600,
                    force_mode=True,
                )
                current_preimages[operation_id] = preimage
                rockchip_journal = {
                    "operation_id": operation_id,
                    "transaction_id": transaction_id,
                    "phase": "apply",
                    "preimage": preimage,
                }
                _write_host_journal(paths, **rockchip_journal)
                _apply_rockchip(
                    spec=spec.rockchip_root_sync,
                    root=root,
                    sudo_password=sudo_password,
                    run=run,
                    classification=classification,
                )
                postflight = _postflight_rockchip(spec=spec.rockchip_root_sync, root=root, run=run)
                installer_owned = classification != "desired_unowned_mount_drift"
                if installer_owned:
                    write_host_reboot_marker(
                        paths,
                        package_version=package_version,
                        source=source,
                        auto_update_checksum_before=(
                            current_auto_update_checksum(paths)
                            if source == "auto_update_child"
                            else None
                        ),
                    )
                    restore_preimages.setdefault(operation_id, preimage)
                action = _action_record(
                    operation_id=operation_id,
                    status="applied" if installer_owned else "reconciled_unowned",
                    started_at=started_at,
                    preimage=preimage,
                    desired=_desired(operation_id, spec),
                    postflight=postflight,
                    source=source,
                    reconciled=source in {"auto_update_child", "auto_update_reconcile"},
                )
                action["transaction_id"] = transaction_id
                actions.append(action)
                applied_any = True
                continue
            preimage = _preimage_before_apply_if_required(
                operation_id,
                paths=paths,
                spec=spec,
                root=root,
                run=run,
            )
            if operation_id.startswith("service_") or operation_id == MOONRAKER_METADATA_OPERATION:
                if preimage is not None and not preimage.get("exists", True):
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="missing",
                            started_at=started_at,
                            preimage=preimage,
                            desired=_desired(operation_id, spec),
                            postflight=(
                                {"path": preimage.get("path"), "exists": False}
                                if operation_id == MOONRAKER_METADATA_OPERATION
                                else {"service": preimage.get("service"), "exists": False}
                            ),
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
                if operation_id == MOONRAKER_METADATA_OPERATION and preimage is None:
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="already_current",
                            started_at=started_at,
                            preimage=None,
                            desired=_desired(operation_id, spec),
                            postflight=_postflight_operation(operation_id, paths=paths, spec=spec, root=root, run=run),
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
                if operation_id == MOONRAKER_METADATA_OPERATION:
                    if not _operation_needs_apply(operation_id, spec=spec, root=root, run=run):
                        actions.append(
                            _action_record(
                                operation_id=operation_id,
                                status="already_current",
                                started_at=started_at,
                                preimage=None,
                                desired=_desired(operation_id, spec),
                                postflight=_postflight_operation(operation_id, paths=paths, spec=spec, root=root, run=run),
                                source=source,
                                reconciled=False,
                            )
                        )
                        continue
                elif _service_state_is_disabled(preimage):
                    actions.append(
                        _action_record(
                            operation_id=operation_id,
                            status="already_current",
                            started_at=started_at,
                            preimage=preimage,
                            desired=_desired(operation_id, spec),
                            postflight=preimage,
                            source=source,
                            reconciled=False,
                        )
                    )
                    continue
            elif not _operation_needs_apply(operation_id, spec=spec, root=root, run=run, block_qidi_updates=block_qidi_updates):
                if guarded is not None and operation_id in restore_preimages and not binary_adopted:
                    # A no-op must not adopt concurrent edits as a new owned file hash.
                    continue
                status = "already_current"
                if guarded is not None and not _map_path(root, guarded.file(spec)).exists():
                    status = "missing"
                    if guarded.missing_message:
                        reporter.line(guarded.missing_message)
                actions.append(
                    _action_record(
                        operation_id=operation_id,
                        status=status,
                        started_at=started_at,
                        preimage=None,
                        desired=_desired(operation_id, spec),
                        postflight=(_postflight_operation(operation_id, paths=paths, spec=spec, root=root, run=run, block_qidi_updates=block_qidi_updates)
                                    if guarded is not None else "ok"),
                        source=source,
                        reconciled=False,
                    )
                )
                continue
            _report_step(reporter, operation_id, spec)
            if (preimage is None and binary_original is not None and not _file_backup_lost(binary_original)
                    and _file_matches_preimage(binary_original, root=root)):
                # QIDI's executable is on the host: the preserved original also rolls the transaction back.
                preimage = binary_original
            if preimage is None:
                preimage = _capture_operation_preimage(
                    operation_id,
                    paths=paths,
                    spec=spec,
                    root=root,
                    run=run,
                )
                if binary_original is not None:
                    binary_created.append(preimage)
            current_preimages[operation_id] = preimage
            _write_host_journal(
                paths,
                operation_id=operation_id,
                transaction_id=uuid.uuid4().hex,
                phase="apply",
                preimage=preimage,
                preimages=current_preimages,
            )
            _apply_operation(
                operation_id,
                paths=paths,
                spec=spec,
                root=root,
                sudo_password=sudo_password,
                run=run,
                preimage=preimage,
                restarts=restarts,
                block_qidi_updates=block_qidi_updates,
            )
            postflight = _postflight_operation(
                operation_id,
                paths=paths,
                spec=spec,
                root=root,
                run=run,
                block_qidi_updates=block_qidi_updates,
            )
            if guarded is not None:
                if guarded.binary is not None:
                    expected = guarded.binary.patched_sha256(preimage["sha256"], block=block_qidi_updates)
                else:
                    original = Path(preimage["backup_path"]).read_bytes().decode("utf-8") if preimage.get("exists") else ""
                    expected = hashlib.sha256(guarded.patched(original, spec=spec, root=root).encode("utf-8")).hexdigest()
                if postflight.get("sha256") != expected:
                    raise SystemOptimizationError(f"{guarded.label} changed before postflight completed.")
            action = _action_record(
                operation_id=operation_id,
                status="applied",
                started_at=started_at,
                preimage=preimage,
                desired=_desired(operation_id, spec),
                postflight=postflight,
                source=source,
                reconciled=source in {"auto_update_child", "auto_update_reconcile"},
            )
            actions.append(action)
            restore_preimages.setdefault(operation_id, preimage)
            _settle_host_journal(paths, rockchip_journal)
            applied_any = True
        for operation_id in _policy_skipped_optional_service_operation_ids(spec, policy, selected_ids):
            started_at = _now()
            preimage = _capture_operation_preimage(
                operation_id,
                paths=paths,
                spec=spec,
                root=root,
                run=run,
            )
            actions.append(
                _action_record(
                    operation_id=operation_id,
                    status="missing" if not preimage.get("exists", True) else "skipped_by_policy",
                    started_at=started_at,
                    preimage=preimage,
                    desired={"enabled": "unchanged", "active": "unchanged"},
                    postflight={"service": preimage.get("service"), "exists": preimage.get("exists", True)},
                    source=source,
                    reconciled=False,
                )
            )
        restarts.flush()
        applied_any = _retire_services(
            restore_preimages, actions, spec=spec, root=root, sudo_password=sudo_password, run=run, reporter=reporter,
            source=source,
        ) or applied_any
        # Their folders go once nginx and the .pth files point at the current ones.
        retire_earlier_names(root=root, sudo_password=sudo_password, run=run, reporter=reporter, folders=True)
        if not _is_fake_root(root):
            with suppress(InstallerError, OSError):
                if thr_firmware.refresh_rescue_unit(paths, run=run, password=sudo_password or ""):
                    reporter.debug(event="system_optimizations.thr_rescue_unit_refreshed")
    except BaseException as exc:
        if current_preimages:
            last_id = next(reversed(current_preimages))
            _write_host_journal(paths, operation_id=last_id, transaction_id=uuid.uuid4().hex, phase="compensating", preimage=current_preimages[last_id], preimages=current_preimages, failure=_failure_text(exc))
        try:
            _restore_preimage_map(
                current_preimages,
                paths=paths,
                spec=spec,
                root=root,
                sudo_password=sudo_password,
                run=run,
                restarts=restarts,
            )
            restarts.flush()
        except Exception as rollback_exc:
            recovery_ledger = _compact_host_ledger(
                ledger,
                actions=actions,
                restore_preimages={
                    **initial_restore_preimages,
                    **current_preimages,
                    # A binary's restoration is always QIDI's executable, never a form a transaction started from.
                    **{
                        operation_id: restore_preimages[operation_id]
                        for operation_id in current_preimages
                        if GUARDED_FILE_PATCHES.get(operation_id) is not None
                        and GUARDED_FILE_PATCHES[operation_id].binary is not None and operation_id in restore_preimages
                    },
                },
            )
            raise SystemOptimizationRecoveryError(
                f"System optimization failed: {_failure_text(exc)} "
                f"Rolling it back also failed: {_failure_text(rollback_exc)}",
                recovery_ledger,
            ) from rollback_exc
        atomic_delete(_journal_path(paths))
        _discard_unreferenced_backups(binary_created, initial_restore_preimages, paths)
        if isinstance(exc, KeyboardInterrupt):
            raise
        # The rollback put back what this transaction changed, so its actions don't describe the host.
        partial = _compact_host_ledger(
            ledger,
            actions=actions[:prior_action_count],
            restore_preimages=initial_restore_preimages,
        )
        raise SystemOptimizationApplyError(getattr(exc, "message", str(exc)), partial) from exc
    _discard_unreferenced_backups([*binary_created, *binary_superseded], restore_preimages, paths)
    # The replaced static builds and Moonraker speedups are kept only while the transaction can still roll back.
    for build in STATIC_BUILDS.values():
        with suppress(OSError, InstallerError):
            previous = _map_path(root, build.previous)
            _reject_parent_symlink_path(previous, root=root)
            static_build.discard(previous)
    with suppress(OSError, InstallerError):
        previous = _map_path(root, moonraker_speedups.PREVIOUS)
        _reject_parent_symlink_path(previous, root=root)
        moonraker_speedups.discard(previous)
    with suppress(OSError, InstallerError):
        previous = _map_path(root, klipper_tree.PREVIOUS)
        _reject_parent_symlink_path(previous, root=root)
        klipper_tree.discard(previous)
    with suppress(OSError, InstallerError):
        _reject_parent_symlink_path(_map_path(root, zram_swap.PREVIOUS), root=root)
        _remove_root_tree(zram_swap.PREVIOUS, root=root, sudo_password=sudo_password, run=run)
    if any(
        action.get("id") in REBOOT_RECOMMENDING_OPERATIONS and action.get("status") == "applied"
        for action in actions[prior_action_count:]
    ):
        with suppress(HostRebootError, OSError):
            recommend_reboot(paths)
    optional_services = {f"service_{item.service}" for item in spec.services.optional_disable}
    if source not in {"auto_update_child", "auto_update_reconcile"} and any(
        action.get("id") in optional_services and action.get("status") == "applied"
        for action in actions[prior_action_count:]
    ):
        # Last, so the touchscreen app has already restarted when the operator turns its settings off.
        reporter.line(AI_TOUCHSCREEN_WARNING)
    if source in {"auto_update_child", "auto_update_reconcile"}:
        reporter.line(
            "System optimizations reconciled."
            if applied_any
            else "System optimizations already current."
        )
    return _compact_host_ledger(
        ledger,
        actions=actions,
        restore_preimages=restore_preimages,
    )


def _failure_text(exc: BaseException) -> str:
    if isinstance(exc, KeyboardInterrupt):
        return "Interrupted."
    text = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    return text if text.endswith((".", "!", "?")) else text + "."


def _action_record(
    *,
    operation_id: str,
    status: str,
    started_at: str,
    preimage: dict[str, Any] | None,
    desired: dict[str, Any],
    postflight: Any,
    source: str,
    reconciled: bool,
) -> dict[str, Any]:
    return {
        "id": operation_id,
        "status": status,
        "started_at": started_at,
        "completed_at": _now(),
        "preimage": preimage,
        "desired": desired,
        "postflight": postflight,
        "source": source,
        "reconciled": reconciled,
    }


def _preimage_before_apply_if_required(
    operation_id: str,
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    root: Path,
    run,
) -> dict[str, Any] | None:
    if operation_id.startswith("service_"):
        return _capture_operation_preimage(operation_id, paths=paths, spec=spec, root=root, run=run)
    if operation_id == MOONRAKER_METADATA_OPERATION and _operation_needs_apply(
        operation_id, spec=spec, root=root, run=run
    ):
        return _capture_operation_preimage(operation_id, paths=paths, spec=spec, root=root, run=run)
    return None


def _postflight_operation(
    operation_id: str,
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    root: Path,
    run,
    block_qidi_updates: bool | None = None,
) -> Any:
    if operation_id.startswith("service_"):
        service = _service_for_operation(operation_id, spec)
        state = {**_service_state(service, root=root, run=run), "service": service}
        if state.get("exists", True) and not _service_state_is_disabled(state):
            raise SystemOptimizationError(f"Service did not reach disabled inactive state: {service}")
        return state
    if operation_id == "qidiclient_static_gifs":
        return _postflight_gifs(paths=paths, spec=spec, root=root)
    if operation_id in GUARDED_FILE_PATCHES:
        guarded = GUARDED_FILE_PATCHES[operation_id]
        path = guarded.file(spec)
        target = _map_path(root, path)
        if not target.exists():
            return {"path": path, "exists": False}
        if _guarded_file_needs_patch(guarded, target, spec=spec, root=root, block_qidi_updates=block_qidi_updates):
            raise SystemOptimizationError(f"{guarded.label} patch failed postflight.")
        return {"path": path, "sha256": _sha256_file(target)}
    if operation_id == MOONRAKER_METADATA_OPERATION:
        target = _map_path(root, spec.moonraker_metadata_3mf.file)
        return {"path": spec.moonraker_metadata_3mf.file, "patched": target.exists() and MOONRAKER_METADATA_PATCH_MARKER in target.read_text(encoding="utf-8")}
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        return _postflight_rockchip(spec=spec.rockchip_root_sync, root=root, run=run)
    return "ok"


def _capture_operation_preimage(operation_id: str, *, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, run) -> dict[str, Any]:
    if operation_id == "dns":
        return {
            "files": [
                _capture_file(spec.dns.resolv_conf, paths=paths, root=root),
                _capture_file(spec.dns.resolvconf_head, paths=paths, root=root),
                _capture_file(spec.dns.resolvconf_tail, paths=paths, root=root),
            ]
        }
    if operation_id == "apt_sources":
        return {"file": _capture_file(spec.apt_sources.file, paths=paths, root=root)}
    if operation_id == "qidiclient_static_gifs":
        return _capture_gifs_preimage(paths=paths, spec=spec, root=root)
    if operation_id in GUARDED_FILE_PATCHES:
        return _capture_file(GUARDED_FILE_PATCHES[operation_id].file(spec), paths=paths, root=root)
    if operation_id == MOONRAKER_METADATA_OPERATION:
        return _capture_file(spec.moonraker_metadata_3mf.file, paths=paths, root=root)
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        return _capture_rockchip_preimage(
            paths=paths,
            spec=spec.rockchip_root_sync,
            root=root,
            classification="owned_reconcile",
            run=run,
        )
    if operation_id.startswith("service_"):
        service = _service_for_operation(operation_id, spec)
        return {**_service_state(service, root=root, run=run), "service": service}
    raise SystemOptimizationError(f"Unknown system operation: {operation_id}")



def _apply_operation(operation_id: str, *, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run, preimage: dict[str, Any], restarts: _ServiceRestarts, block_qidi_updates: bool | None = None) -> None:
    if operation_id == "dns":
        _apply_dns(paths=paths, spec=spec, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id == "apt_sources":
        _apply_apt(spec=spec, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id == "qidiclient_static_gifs":
        _apply_gifs(paths=paths, spec=spec, root=root, sudo_password=sudo_password, run=run, preimage=preimage, restarts=restarts)
        return
    if operation_id in GUARDED_FILE_PATCHES:
        _apply_guarded_file_patch(operation_id, spec=spec, root=root, sudo_password=sudo_password, run=run, preimage=preimage, restarts=restarts, block_qidi_updates=block_qidi_updates)
        return
    if operation_id == MOONRAKER_METADATA_OPERATION:
        _apply_moonraker_metadata_patch(spec=spec, root=root, sudo_password=sudo_password, run=run, preimage=preimage, restarts=restarts)
        return
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        _apply_rockchip(
            spec=spec.rockchip_root_sync,
            root=root,
            sudo_password=sudo_password,
            run=run,
            classification=str(preimage.get("classification", "owned_reconcile")),
        )
        return
    if operation_id.startswith("service_"):
        service = _service_for_operation(operation_id, spec)
        _apply_service(service, root=root, sudo_password=sudo_password, run=run, preimage=preimage)
        return
    raise SystemOptimizationError(f"Unknown system operation: {operation_id}")



def _apply_dns(*, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run) -> None:
    _write_file(spec.dns.resolvconf_head, "", root=root, sudo_password=sudo_password, run=run)
    tail = "".join(f"nameserver {server}\n" for server in spec.dns.fallback_nameservers)
    _write_file(spec.dns.resolvconf_tail, tail, root=root, sudo_password=sudo_password, run=run)
    if _is_fake_root(root):
        target = _map_path(root, spec.dns.target_symlink)
        target.parent.mkdir(parents=True, exist_ok=True)
        _reject_symlink_path(target, root=root)
        target.write_text(tail, encoding="utf-8")
        resolv = _map_path(root, spec.dns.resolv_conf)
        resolv.parent.mkdir(parents=True, exist_ok=True)
        if resolv.exists() and not resolv.is_symlink():
            _reject_symlink_path(resolv, root=root)
        resolv.unlink(missing_ok=True)
        resolv.symlink_to(spec.dns.target_symlink)
    else:
        run_sudo_or_raise(["resolvconf", "-u"], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
        run_sudo_or_raise(["ln", "-sfn", spec.dns.target_symlink, spec.dns.resolv_conf], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")



def _apply_apt(*, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run) -> None:
    _write_file(spec.apt_sources.file, spec.apt_sources.content, root=root, sudo_password=sudo_password, run=run)



def _apply_service(service: str, *, root: Path, sudo_password: str | None, run, preimage: dict[str, Any]) -> None:
    result = run_sudo(printer_disruption.systemctl(None, "disable", "--now", service), run=run, password=sudo_password or "")
    if result.returncode != 0 and preimage.get("exists", True):
        raise SystemOptimizationError(messages.SYSTEM_OPTIMIZATIONS_FAILED)
    run_sudo_ignore_failure(printer_disruption.systemctl(None, "stop", service), run=run, password=sudo_password or "")
    if "." not in service:
        run_sudo_ignore_failure([f"/etc/init.d/{service}", "stop"], run=run, password=sudo_password or "")



def _apply_guarded_file_patch(operation_id: str, *, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run, preimage: dict[str, Any], restarts: _ServiceRestarts, block_qidi_updates: bool | None = None) -> None:
    guarded = GUARDED_FILE_PATCHES[operation_id]
    path = guarded.file(spec)
    target = _map_path(root, path)
    _reject_symlink_path(target, root=root)

    def current() -> bytes | str | None:
        if not target.exists():
            return None
        return _sha256_file(target) if guarded.binary is not None else target.read_bytes()

    original = current()
    original_sha256 = hashlib.sha256(original).hexdigest() if isinstance(original, bytes) else original
    if ((original is None) != (not preimage.get("exists"))
            or (original is not None and original_sha256 != preimage.get("sha256"))
            or (original is None and not guarded.create_if_missing)):
        raise SystemOptimizationError(f"{guarded.label} changed after backup; refusing replacement.")
    staged_path = f"{path}.vo-{uuid.uuid4().hex}.tmp"
    staged = _map_path(root, staged_path)
    try:
        if guarded.binary is not None:
            # The backup just taken is the reviewed original; its directory is on the printer's storage.
            backup = Path(preimage["backup_path"])
            with tempfile.TemporaryDirectory(dir=backup.parent) as work:
                guarded.binary.write_patched(backup, Path(work) / "patched", block=block_qidi_updates)
                _install_file_preserving_preimage(staged_path, Path(work) / "patched", preimage=preimage, root=root, sudo_password=sudo_password, run=run)
            # A power cut after the rename must not leave a truncated executable.
            _sync_host_path(staged_path, root=root, sudo_password=sudo_password, run=run)
        else:
            patched = guarded.patched((original or b"").decode("utf-8"), spec=spec, root=root)
            _write_file_preserving_preimage(staged_path, patched, preimage=preimage, root=root, sudo_password=sudo_password, run=run)
        _reject_symlink_path(target, root=root)
        if current() != original:
            raise SystemOptimizationError(f"{guarded.label} changed before replacement.")
        if original is None:
            if _is_fake_root(root):
                os.link(staged, target)
            else:
                run_sudo_or_raise(["ln", "-T", staged_path, path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
        elif _is_fake_root(root):
            os.replace(staged, target)
        else:
            run_sudo_or_raise(["mv", "-f", staged_path, path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
        if guarded.binary is not None:
            _sync_host_path(str(PurePosixPath(path).parent), root=root, sudo_password=sudo_password, run=run)
    finally:
        if _is_fake_root(root):
            staged.unlink(missing_ok=True)
        else:
            run_sudo_ignore_failure(["rm", "-f", staged_path], run=run, password=sudo_password or "")
    if guarded.service_unit:
        # enable reads the unit file itself; each reload takes seconds on the printer, so one before the restarts
        # loads every new unit.
        run_sudo_or_raise(["systemctl", "enable", "--no-reload", guarded.service_unit], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
        restarts.reload_units()
        restarts.unit_installed(guarded.service_unit)
    if guarded.reloads_units:
        restarts.reload_units()
    if guarded.restart_service:
        restarts.request(guarded.restart_service, required=not guarded.restart_optional)


def _apply_moonraker_metadata_patch(
    *,
    spec: SystemOptimizationsSpec,
    root: Path,
    sudo_password: str | None,
    run,
    preimage: dict[str, Any],
    restarts: _ServiceRestarts,
) -> None:
    path = spec.moonraker_metadata_3mf.file
    mapped = _map_path(root, path)
    _reject_symlink_path(mapped, root=root)
    patched = _patched_moonraker_metadata_text(mapped.read_bytes().decode("utf-8"))
    _write_file_preserving_preimage(path, patched, preimage=preimage, root=root, sudo_password=sudo_password, run=run)
    restarts.request(spec.moonraker_metadata_3mf.restart_service)



def _patched_moonraker_metadata_text(text: str) -> str:
    if MOONRAKER_METADATA_PATCH_MARKER in text:
        return text
    # QIDI ships the Plus 5's metadata.py with CRLF line endings; the patched file keeps them.
    if "\r\n" in text:
        return _patched_moonraker_metadata_text(text.replace("\r\n", "\n")).replace("\n", "\r\n")
    helper = '''\n\ndef _3mf_plate_path(plate_index: int, suffix: str) -> str:\n    return f"Metadata/plate_{plate_index}.{suffix}"\n\n\ndef _3mf_slice_info_root(xml_data: str):\n    try:\n        return ET.fromstring(xml_data)\n    except Exception:\n        return None\n\n\ndef _3mf_selected_plate_index(xml_data: str) -> int:\n    root = _3mf_slice_info_root(xml_data)\n    if root is None:\n        return 1\n    try:\n        for item in root.findall(".//metadata"):\n            if item.get("key") == "index":\n                index = int(item.get("value", "1"))\n                return index if index > 0 else 1\n    except Exception:\n        pass\n    return 1\n'''
    text = text.replace('_3MF_PLATE_1_GCODE_PATH = "Metadata/plate_1.gcode"\n', '_3MF_PLATE_1_GCODE_PATH = "Metadata/plate_1.gcode"\n' + helper, 1)
    replacements = {
        '    plate_num = 1\n    try:\n': '    plate_num = 1\n    plate_index = 1\n    try:\n',
        '            tmp_plate_1_path = ""\n            tmp_plate_1_gcode_path = ""\n            with zipfile.ZipFile(_3mf_path) as zf:\n': '            tmp_plate_path = ""\n            tmp_plate_gcode_path = ""\n            with zipfile.ZipFile(_3mf_path) as zf:\n                names = zf.namelist()\n                if _3MF_SLICE_INFO_PATH in names:\n                    plate_index = _3mf_selected_plate_index(\n                        zf.read(_3MF_SLICE_INFO_PATH).decode("utf-8", "replace")\n                    )\n',
        '                if _3MF_THUMB_PATH_ALL in zf.namelist():': '                if _3MF_THUMB_PATH_ALL in names:',
        '                if _3MF_SLICE_INFO_PATH in zf.namelist():': '                if _3MF_SLICE_INFO_PATH in names:',
        '                if _3MF_PROJECT_SETTINGS_PATH in zf.namelist():': '                if _3MF_PROJECT_SETTINGS_PATH in names:',
        '                if _3MF_PLATE_1_PATH in zf.namelist():\n                    tmp_plate_1_path = zf.extract(\n                        _3MF_PLATE_1_PATH, path=tmp_dir_name\n                    )\n                if _3MF_PLATE_1_GCODE_PATH in zf.namelist():\n                    tmp_plate_1_gcode_path = zf.extract(\n                        _3MF_PLATE_1_GCODE_PATH, path=tmp_dir_name\n                    )\n': '                plate_json_path = _3mf_plate_path(plate_index, "json")\n                plate_gcode_path = _3mf_plate_path(plate_index, "gcode")\n                if plate_json_path in names:\n                    tmp_plate_path = zf.extract(plate_json_path, path=tmp_dir_name)\n                if plate_gcode_path in names:\n                    tmp_plate_gcode_path = zf.extract(plate_gcode_path, path=tmp_dir_name)\n',
        '                plate = ET.fromstring(xml_data).find("plate")\n                for metadata_plate in plate.findall(\'metadata\'):\n': '                xml_root = _3mf_slice_info_root(xml_data)\n                plate = xml_root.find("plate") if xml_root is not None else None\n                if plate is not None:\n                    for metadata_plate in plate.findall(\'metadata\'):\n',
        "                    if metadata_plate.get('key') == 'prediction':\n                        prediction = metadata_plate.get('value')\n                    elif metadata_plate.get('key') == 'weight':\n                        weight = metadata_plate.get('value')\n                    elif metadata_plate.get('key') == 'nozzle_diameters':\n                        nozzle_diameters = metadata_plate.get('value')\n                metadata[\"estimated_time\"] = int(prediction) \n                metadata[\"filament_weight_total\"] = float(weight)   \n                metadata[\"nozzle_diameter\"] = float(nozzle_diameters) \n                metadata[\"filament_total\"] = sum(\n                    float(filament.get(\"used_m\", 0.0))\n                    for filament in plate.findall(\"filament\")\n                ) * 1000\n                plate_num = len(ET.fromstring(xml_data).findall(\"plate\"))\n": "                        if metadata_plate.get('key') == 'prediction':\n                            prediction = metadata_plate.get('value')\n                        elif metadata_plate.get('key') == 'weight':\n                            weight = metadata_plate.get('value')\n                        elif metadata_plate.get('key') == 'nozzle_diameters':\n                            nozzle_diameters = metadata_plate.get('value')\n                    metadata[\"estimated_time\"] = int(prediction) \n                    metadata[\"filament_weight_total\"] = float(weight)   \n                    metadata[\"nozzle_diameter\"] = float(nozzle_diameters) \n                    metadata[\"filament_total\"] = sum(\n                        float(filament.get(\"used_m\", 0.0))\n                        for filament in plate.findall(\"filament\")\n                    ) * 1000\n                    plate_num = len(xml_root.findall(\"plate\"))\n",
        '            if os.path.exists(tmp_plate_1_path):\n                with open(tmp_plate_1_path, "r", encoding="utf-8") as file:\n                    plate_1_data = file.read()\n                plate_json = json.loads(plate_1_data)\n': '            if os.path.exists(tmp_plate_path):\n                with open(tmp_plate_path, "r", encoding="utf-8") as file:\n                    plate_data = file.read()\n                plate_json = json.loads(plate_data)\n',
        '            if os.path.exists(tmp_plate_1_gcode_path):\n                slicer, ident = get_slicer(tmp_plate_1_gcode_path)\n': '            if os.path.exists(tmp_plate_gcode_path):\n                slicer, ident = get_slicer(tmp_plate_gcode_path)\n',
        "        'relative_path': generate_thumb_path(dest_path, \"/home/qidi/printer_data/gcodes/\", 1)": "        'relative_path': generate_thumb_path(dest_path, \"/home/qidi/printer_data/gcodes/\", plate_index)",
    }
    for old, new in replacements.items():
        if old not in text:
            raise SystemOptimizationError("Moonraker metadata.py did not match expected QIDI 3MF extraction shape.")
        text = text.replace(old, new, 1)
    return text



def _capture_gifs_preimage(*, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path) -> dict[str, Any]:
    archive_path = paths.installer_root / spec.qidiclient_static_gifs.archive
    destination = _map_path(root, spec.qidiclient_static_gifs.destination)
    _reject_symlink_path(destination, root=root)
    if not destination.exists() or not destination.is_dir():
        raise SystemOptimizationError(f"qidiclient access directory is missing: {spec.qidiclient_static_gifs.destination}")
    backup_root = paths.printer_data_root / SYSTEM_BACKUP_DIR / _now_for_path() / "gifs"
    backup_root.mkdir(parents=True, exist_ok=False)
    replaced: list[str] = []
    created: list[str] = []
    files: dict[str, dict[str, Any]] = {}
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        _validate_archive_members(members)
        for member in members:
            if not member.isfile():
                continue
            relative = PurePosixPath(member.name).as_posix()
            source_existing = destination / relative
            _reject_symlink_path(source_existing, root=root)
            if source_existing.exists() and not source_existing.is_file():
                raise SystemOptimizationError(f"qidiclient static GIF target is not a file: {relative}")
            if source_existing.exists():
                stat = source_existing.stat()
                files[relative] = {
                    "mode": f"{stat.st_mode & 0o777:04o}",
                    "uid": stat.st_uid,
                    "gid": stat.st_gid,
                    "sha256": hashlib.sha256(source_existing.read_bytes()).hexdigest(),
                }
                backup = backup_root / relative
                backup.parent.mkdir(parents=True, exist_ok=True)
                _copy_backup(source_existing, backup)
                replaced.append(relative)
            else:
                created.append(relative)
    _sync_backup_dirs(backup_root, paths)
    return {
        "backup_dir": str(backup_root),
        "destination": spec.qidiclient_static_gifs.destination,
        "replaced": replaced,
        "created": created,
        "files": files,
        "restart_service": spec.qidiclient_static_gifs.restart_service,
    }



def _copy_backup(source: Path, backup: Path) -> None:
    """Copy `source` to `backup` and flush it, so a journal written next never names a backup a power cut emptied."""
    shutil.copy2(source, backup)
    with backup.open("rb") as handle:
        os.fsync(handle.fileno())


def _sync_backup_dirs(directory: Path, paths: RuntimePaths) -> None:
    """Flush `directory`'s folders and the folders above it up to printer_data, which the backup may have created."""
    for current, _, _ in os.walk(directory):
        fsync_directory(Path(current))
    for parent in directory.parents:
        fsync_directory(parent)
        if parent == paths.printer_data_root:
            break


def _apply_gifs(*, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run, preimage: dict[str, Any], restarts: _ServiceRestarts) -> None:
    archive_path = paths.installer_root / spec.qidiclient_static_gifs.archive
    destination = _map_path(root, spec.qidiclient_static_gifs.destination)
    replaced = list(preimage.get("replaced", []))
    created = list(preimage.get("created", []))
    metadata = preimage.get("files", {}) if isinstance(preimage.get("files"), dict) else {}
    _reject_symlink_path(destination, root=root)
    if not destination.exists() or not destination.is_dir():
        raise SystemOptimizationError(f"qidiclient access directory is missing: {spec.qidiclient_static_gifs.destination}")
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        _validate_archive_members(members)
        if _is_fake_root(root):
            archive.extractall(destination, members=members)
            _apply_fake_gif_metadata(destination=destination, replaced=replaced, metadata=metadata)
        else:
            tmp = Path(tempfile.mkdtemp(prefix="vo-static-gifs-"))
            try:
                archive.extractall(tmp, members=members)
                for relative in [*replaced, *created]:
                    source = tmp / relative
                    target = f"{spec.qidiclient_static_gifs.destination.rstrip('/')}/{relative}"
                    _reject_symlink_path(_map_path(root, target), root=root)
                    file_metadata = metadata.get(relative, {}) if isinstance(metadata.get(relative), dict) else {}
                    mode = str(file_metadata.get("mode", "0644"))
                    run_sudo_or_raise(["install", "-D", "-m", mode, str(source), target], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
                    if "uid" in file_metadata and "gid" in file_metadata:
                        run_sudo_or_raise(["chown", f"{file_metadata['uid']}:{file_metadata['gid']}", target], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    restarts.request(spec.qidiclient_static_gifs.restart_service)


def _apply_fake_gif_metadata(*, destination: Path, replaced: list[str], metadata: dict[str, Any]) -> None:
    for relative in replaced:
        file_metadata = metadata.get(relative, {}) if isinstance(metadata.get(relative), dict) else {}
        mode = file_metadata.get("mode")
        if mode is not None:
            (destination / relative).chmod(int(str(mode), 8))


def _restore_preimage_map(preimages: dict[str, Any], *, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path, sudo_password: str | None, run, restarts: _ServiceRestarts) -> None:
    for operation_id in reversed(list(preimages.keys())):
        preimage = preimages[operation_id]
        if operation_id == "dns":
            for item in reversed(preimage.get("files", [])):
                _restore_file_preimage(item, paths=paths, root=root, sudo_password=sudo_password, run=run)
        elif operation_id == "apt_sources":
            _restore_file_preimage(preimage["file"], paths=paths, root=root, sudo_password=sudo_password, run=run)
        elif operation_id.startswith("service_"):
            _restore_service(preimage, root=root, sudo_password=sudo_password, run=run)
        elif operation_id == "qidiclient_static_gifs":
            _restore_gifs(preimage, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        elif operation_id in GUARDED_FILE_PATCHES:
            _restore_guarded_file_preimage(operation_id, preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        elif operation_id == FILAMENT_CONFIG_OPERATION:
            _restore_filament_config_link(paths, spec)
        elif operation_id in STATIC_BUILDS:
            _restore_static_build(operation_id, preimage, root=root)
        elif operation_id == KLIPPER_TREE_OPERATION:
            _restore_klipper_tree(preimage, root=root)
        elif operation_id == MOONRAKER_SPEEDUPS_OPERATION:
            _restore_moonraker_speedups(preimage, root=root, restarts=restarts)
        elif operation_id == ZRAM_SWAP_OPERATION:
            _restore_zram_swap(preimage, root=root, sudo_password=sudo_password, run=run)
        elif operation_id == MOONRAKER_METADATA_OPERATION:
            _restore_file_preimage(preimage, paths=paths, root=root, sudo_password=sudo_password, run=run)
            restarts.request(MOONRAKER_SERVICE)
        elif operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
            _restore_rockchip(
                preimage,
                spec=None,
                paths=paths,
                root=root,
                sudo_password=sudo_password,
                run=run,
                require_desired_live=False,
                last_applied_mount_options=None,
            )



def _restore_guarded_file_preimage(operation_id: str, preimage: dict[str, Any], *, paths: RuntimePaths, root: Path, sudo_password: str | None, run, restarts: _ServiceRestarts) -> None:
    guarded = GUARDED_FILE_PATCHES[operation_id]
    target = _map_path(root, preimage["path"])
    _reject_symlink_path(target, root=root)
    if _file_backup_lost(preimage):
        return
    if guarded.binary is not None:
        if not target.is_file() or not guarded.binary.same_build(_sha256_file(target), preimage["sha256"]):
            raise SystemOptimizationRecoveryError(f"{guarded.label} changed during the transaction; preserving it for recovery.")
        _restore_guarded_file(guarded, preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        return
    original = Path(preimage["backup_path"]).read_bytes() if preimage.get("exists") else None
    if original is None and not target.exists():
        return
    expected = []
    for options in guarded.patch_variants:
        # A variant the package never makes from this original, such as a drop-in on an unrecognized unit.
        with suppress(InstallerError):
            expected.append(guarded.patched_with((original or b"").decode("utf-8"), **options).encode("utf-8"))
    if not target.is_file() or target.read_bytes() not in (original, *expected):
        raise SystemOptimizationRecoveryError(f"{guarded.label} changed during the transaction; preserving it for recovery.")
    _restore_guarded_file(guarded, preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)


def _restore_guarded_file(guarded: _GuardedFilePatch, preimage: dict[str, Any], *, paths: RuntimePaths, root: Path, sudo_password: str | None, run, restarts: _ServiceRestarts) -> None:
    if guarded.service_unit:
        run_sudo_ignore_failure(printer_disruption.systemctl(paths, "disable", "--now", "--no-reload", guarded.service_unit),
                                run=run, password=sudo_password or "")
        restarts.unit_removed(guarded.service_unit)
    _restore_file_preimage(preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, durable=guarded.binary is not None)
    unit = PurePosixPath(str(preimage.get("path", "")))
    if not preimage.get("exists") and unit.parent == PurePosixPath("/etc/systemd/system") and unit.suffix in {".service", ".timer"}:
        # A removed unit whose last run failed stays listed as failed until the next boot otherwise.
        run_sudo_ignore_failure(["systemctl", "reset-failed", unit.name], run=run, password=sudo_password or "")
    if guarded.service_unit:
        restarts.reload_units()
    elif guarded.restart_service:
        restarts.request(guarded.restart_service, required=not guarded.restart_optional)
    if guarded.reloads_units:
        restarts.reload_units()


def _file_matches_preimage(preimage: dict[str, Any], *, root: Path) -> bool:
    mapped = _map_path(root, str(preimage.get("path", "")))
    if not preimage.get("exists"):
        return not mapped.exists() and not mapped.is_symlink()
    if preimage.get("type") == "symlink":
        return mapped.is_symlink() and os.readlink(mapped) == preimage.get("target")
    if _file_backup_lost(preimage):
        return True
    if not mapped.is_file() or mapped.is_symlink():
        return False
    try:
        return _sha256_file(mapped) == preimage["sha256"]
    except (KeyError, OSError):
        return False


def _operation_matches_preimage(
    operation_id: str,
    *,
    preimage: dict[str, Any],
    spec: SystemOptimizationsSpec | None,
    paths: RuntimePaths,
    root: Path,
    run,
) -> bool:
    if operation_id == "dns":
        return all(_file_matches_preimage(item, root=root) for item in preimage.get("files", []))
    if operation_id == FILAMENT_CONFIG_OPERATION:
        link = paths.printer_data_root / str(preimage.get("path", ""))
        return not link.exists() and not link.is_symlink()
    if operation_id in STATIC_BUILDS:
        build = STATIC_BUILDS[operation_id]
        destination = _map_path(root, build.destination)
        if preimage.get("exists"):
            previous = _map_path(root, build.previous)
            return not previous.exists() and not previous.is_symlink() and build.installed_sha256(destination) is not None
        return not destination.exists() and not destination.is_symlink()
    if operation_id == KLIPPER_TREE_OPERATION:
        destination = _map_path(root, klipper_tree.TREE_ROOT)
        if preimage.get("exists"):
            previous = _map_path(root, klipper_tree.PREVIOUS)
            return not previous.exists() and not previous.is_symlink() and klipper_tree.read_marker(destination) is not None
        return not destination.exists() and not destination.is_symlink()
    if operation_id == MOONRAKER_SPEEDUPS_OPERATION:
        destination = _map_path(root, moonraker_speedups.DESTINATION)
        if preimage.get("exists"):
            previous = _map_path(root, moonraker_speedups.PREVIOUS)
            return not previous.exists() and not previous.is_symlink() and moonraker_speedups.installed_digest(destination) is not None
        return not destination.exists() and not destination.is_symlink()
    if operation_id == ZRAM_SWAP_OPERATION:
        destination = _map_path(root, zram_swap.DESTINATION)
        if preimage.get("exists"):
            previous = _map_path(root, zram_swap.PREVIOUS)
            return not previous.exists() and not previous.is_symlink() and zram_swap.installed_digest(destination) is not None
        return not destination.exists() and not destination.is_symlink()
    if operation_id in {"apt_sources", MOONRAKER_METADATA_OPERATION, *GUARDED_FILE_PATCHES}:
        item = preimage.get("file", preimage)
        return isinstance(item, dict) and _file_matches_preimage(item, root=root)
    if operation_id.startswith("service_"):
        current = _service_state(str(preimage.get("service", "")), root=root, run=run)
        return all(current.get(key) == preimage.get(key) for key in ("exists", "enabled", "active"))
    if operation_id == "qidiclient_static_gifs":
        destination = _map_path(root, str(preimage.get("destination", "")))
        files = preimage.get("files") if isinstance(preimage.get("files"), dict) else {}
        lost = set(_lost_gif_backups(preimage))
        try:
            return all(
                relative in lost
                or (
                    (destination / relative).is_file()
                    and _sha256_file(destination / relative) == str(files.get(relative, {}).get("sha256"))
                )
                for relative in preimage.get("replaced", [])
            ) and all(not (destination / relative).exists() for relative in preimage.get("created", []))
        except (OSError, AttributeError):
            return False
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        dropin = preimage.get("dropin")
        return isinstance(dropin, dict) and _file_matches_preimage(dropin, root=root) and tuple(
            str(item) for item in preimage.get("mount_options", [])
        ) == _root_mount_options(spec=spec.rockchip_root_sync if spec else _rockchip_spec_from_preimage(preimage), root=root, run=run)
    return False


def _restore_file_preimage(preimage: dict[str, Any], *, paths: RuntimePaths, root: Path, sudo_password: str | None, run, durable: bool = False) -> None:
    path = preimage["path"]
    mapped = _map_path(root, path)
    if not preimage.get("exists"):
        if _is_fake_root(root):
            mapped.unlink(missing_ok=True)
        else:
            _reject_parent_symlink_path(mapped, root=root)
            run_sudo_or_raise(["rm", "-f", path], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
        return
    if preimage.get("type") == "symlink":
        target = preimage["target"]
        if _is_fake_root(root):
            mapped.unlink(missing_ok=True)
            mapped.parent.mkdir(parents=True, exist_ok=True)
            mapped.symlink_to(target)
        else:
            _reject_parent_symlink_path(mapped, root=root)
            run_sudo_or_raise(["ln", "-sfn", target, path], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
        return
    if _file_backup_lost(preimage):
        return
    backup_path = Path(preimage["backup_path"])
    if _is_fake_root(root):
        # Replaced in one rename, as `install` and `mv` do on the printer.
        mapped.parent.mkdir(parents=True, exist_ok=True)
        staged = mapped.with_name(f"{mapped.name}.vo-restore-{_now_for_path()}.tmp")
        shutil.copy2(backup_path, staged)
        os.replace(staged, mapped)
        if durable:
            _sync_host_path(path, root=root, sudo_password=sudo_password, run=run)
    else:
        _reject_parent_symlink_path(mapped, root=root)
        tmp_path = f"{path}.vo-restore-{_now_for_path()}.tmp"
        try:
            run_sudo_or_raise(["install", "-D", "-m", preimage.get("mode", "0644"), str(backup_path), tmp_path], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
            if durable:
                _sync_host_path(tmp_path, root=root, sudo_password=sudo_password, run=run)
            run_sudo_or_raise(["mv", "-f", tmp_path, path], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
            if durable:
                _sync_host_path(str(PurePosixPath(path).parent), root=root, sudo_password=sudo_password, run=run)
            if "uid" in preimage and "gid" in preimage:
                run_sudo_or_raise(["chown", f"{preimage['uid']}:{preimage['gid']}", path], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
        finally:
            run_sudo_ignore_failure(["rm", "-f", tmp_path], run=run, password=sudo_password or "")


def _restore_service(preimage: dict[str, Any], *, root: Path, sudo_password: str | None, run) -> None:
    service = preimage["service"]
    if not preimage.get("exists", True):
        return
    enabled = preimage.get("enabled", "disabled")
    active = preimage.get("active", "inactive")
    current = _service_state(service, root=root, run=run)
    if not current.get("exists", True):
        return
    if enabled == "enabled":
        run_sudo_or_raise(["systemctl", "enable", service], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    else:
        run_sudo_or_raise(["systemctl", "disable", service], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    if active == "active":
        run_sudo_or_raise(["systemctl", "start", service], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    else:
        run_sudo_or_raise(printer_disruption.systemctl(None, "stop", service), messages.SYSTEM_RESTORE_FAILED, run=run,
                          password=sudo_password or "")


def _restore_gifs(preimage: dict[str, Any], *, root: Path, sudo_password: str | None, run, restarts: _ServiceRestarts) -> None:
    backup_dir = Path(preimage["backup_dir"])
    destination = _map_path(root, preimage["destination"])
    metadata = preimage.get("files", {}) if isinstance(preimage.get("files"), dict) else {}
    lost = set(_lost_gif_backups(preimage))
    for relative in preimage.get("replaced", []):
        backup = backup_dir / relative
        target = destination / relative
        if relative in lost:
            continue
        file_metadata = metadata.get(relative, {}) if isinstance(metadata.get(relative), dict) else {}
        mode = str(file_metadata.get("mode", "0644"))
        if _is_fake_root(root):
            target.parent.mkdir(parents=True, exist_ok=True)
            _reject_symlink_path(target, root=root)
            shutil.copy2(backup, target)
            target.chmod(int(mode, 8))
        else:
            _reject_symlink_path(target, root=root)
            restore_target = f"{preimage['destination'].rstrip('/')}/{relative}"
            run_sudo_or_raise(["install", "-D", "-m", mode, str(backup), restore_target], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
            if "uid" in file_metadata and "gid" in file_metadata:
                run_sudo_or_raise(["chown", f"{file_metadata['uid']}:{file_metadata['gid']}", restore_target], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    for relative in preimage.get("created", []):
        target = destination / relative
        if _is_fake_root(root):
            _reject_symlink_path(target, root=root)
            target.unlink(missing_ok=True)
        else:
            _reject_parent_symlink_path(target, root=root)
            run_sudo_or_raise(["rm", "-f", f"{preimage['destination'].rstrip('/')}/{relative}"], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    if preimage.get("restart_service"):
        restarts.request(str(preimage["restart_service"]))


def _lost_gif_backups(preimage: dict[str, Any]) -> list[str]:
    """Replaced GIFs whose backup is missing or no longer holds QIDI's file, such as after a power cut emptied it.
    They are left as they are; the install writes its still images over them."""
    backup_dir = Path(str(preimage.get("backup_dir", "")))
    files = preimage.get("files") if isinstance(preimage.get("files"), dict) else {}
    lost = []
    for relative in preimage.get("replaced", []):
        backup = backup_dir / relative
        metadata = files.get(relative)
        try:
            intact = (
                isinstance(metadata, dict)
                and not backup.is_symlink()
                and backup.is_file()
                and _sha256_file(backup) == metadata.get("sha256")
            )
        except OSError:
            intact = False
        if not intact:
            lost.append(relative)
    return lost


def _capture_file(path: str, *, paths: RuntimePaths, root: Path) -> dict[str, Any]:
    mapped = _map_path(root, path)
    preimage: dict[str, Any] = {"path": path, "exists": mapped.exists() or mapped.is_symlink()}
    if not preimage["exists"]:
        return preimage
    if mapped.is_symlink():
        preimage.update({"type": "symlink", "target": os.readlink(mapped)})
        return preimage
    backup_root = paths.printer_data_root / SYSTEM_BACKUP_DIR / _now_for_path() / "files"
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_path = backup_root / path.lstrip("/")
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    _copy_backup(mapped, backup_path)
    _sync_backup_dirs(backup_path.parent, paths)
    stat = mapped.stat()
    preimage.update({
        "type": "file",
        "backup_path": str(backup_path),
        "sha256": _sha256_file(backup_path),
        "mode": f"{stat.st_mode & 0o777:04o}",
        "uid": stat.st_uid,
        "gid": stat.st_gid,
    })
    return preimage


def _write_file_preserving_preimage(
    path: str,
    content: str,
    *,
    preimage: dict[str, Any],
    root: Path,
    sudo_password: str | None,
    run,
) -> None:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(content)
        tmp = handle.name
    try:
        _install_file_preserving_preimage(path, Path(tmp), preimage=preimage, root=root, sudo_password=sudo_password, run=run)
    finally:
        Path(tmp).unlink(missing_ok=True)


def _install_file_preserving_preimage(
    path: str,
    source: Path,
    *,
    preimage: dict[str, Any],
    root: Path,
    sudo_password: str | None,
    run,
) -> None:
    mapped = _map_path(root, path)
    mode = str(preimage.get("mode", "0644"))
    if _is_fake_root(root):
        mapped.parent.mkdir(parents=True, exist_ok=True)
        _reject_symlink_path(mapped, root=root)
        shutil.copyfile(source, mapped)
        mapped.chmod(int(mode, 8))
        return
    _reject_parent_symlink_path(mapped, root=root)
    if mapped.is_symlink():
        raise SystemOptimizationError(f"Refusing to write through symlink: {path}")
    run_sudo_or_raise(["install", "-D", "-m", mode, str(source), path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    if "uid" in preimage and "gid" in preimage:
        run_sudo_or_raise(["chown", f"{preimage['uid']}:{preimage['gid']}", path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _sha256_file(path: Path) -> str:
    # Hashed in pieces: the touchscreen app is about a fifth of the printer's memory.
    return qidiclient_firmware_popup.sha256_file(path)


def _binary_original(
    operation_id: str,
    guarded: _GuardedFilePatch,
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    root: Path,
    restore_preimages: dict[str, Any],
    created: list[dict[str, Any]],
    superseded: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Keep the ledger's restoration of a patched executable on QIDI's executable of the reviewed build the host has,
    whichever form it is in, and return it. A different reviewed build, such as one a QIDI package installed, is
    adopted with its own QIDI executable preserved. A file that is not a reviewed build is released and returns None."""
    path = guarded.file(spec)
    target = _map_path(root, path)
    owned = restore_preimages.get(operation_id)
    sha256 = _sha256_file(target) if target.is_file() and target.stat().st_size in guarded.binary.reviewed_sizes() else None
    stock = guarded.binary.stock_sha256(sha256) if sha256 is not None else None
    if stock is None:
        if owned is not None:
            superseded.append(restore_preimages.pop(operation_id))
        return None
    if owned is not None and owned.get("sha256") == stock:
        return owned
    if sha256 == stock:
        original = _capture_file(path, paths=paths, root=root)
    else:
        original = _capture_binary_original(guarded, path, paths=paths, root=root)
    created.append(original)
    if owned is not None:
        superseded.append(owned)
    restore_preimages[operation_id] = original
    return original


def _capture_binary_original(guarded: _GuardedFilePatch, path: str, *, paths: RuntimePaths, root: Path) -> dict[str, Any]:
    """Preserve QIDI's executable of the build a patched executable is a form of."""
    mapped = _map_path(root, path)
    backup_path = paths.printer_data_root / SYSTEM_BACKUP_DIR / _now_for_path() / "files" / path.lstrip("/")
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    sha256 = guarded.binary.write_original(mapped, backup_path)
    stat = mapped.stat()
    return {
        "path": path, "exists": True, "type": "file", "backup_path": str(backup_path), "sha256": sha256,
        "mode": f"{stat.st_mode & 0o777:04o}", "uid": stat.st_uid, "gid": stat.st_gid,
    }


def _discard_unreferenced_backups(preimages: list[dict[str, Any]], kept: dict[str, Any], paths: RuntimePaths) -> None:
    """Remove the backups of preimages that no kept preimage refers to, with directories left empty."""
    referenced = {item.get("backup_path") for item in kept.values() if isinstance(item, dict)}
    backup_root = (paths.printer_data_root / SYSTEM_BACKUP_DIR).resolve()
    for preimage in preimages:
        backup = preimage.get("backup_path")
        if not backup or backup in referenced:
            continue
        with suppress(OSError, ValueError):
            path = Path(backup).resolve()
            path.relative_to(backup_root)
            path.unlink(missing_ok=True)
            for parent in path.parents:
                if parent == backup_root or backup_root not in parent.parents:
                    break
                parent.rmdir()


def _sync_host_path(path: str, *, root: Path, sudo_password: str | None, run) -> None:
    """Flush a written file, or a directory after a rename in it, to the printer's storage."""
    if _is_fake_root(root):
        descriptor = os.open(_map_path(root, path), os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    else:
        run_sudo_or_raise(["sync", path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _guarded_file_needs_patch(
    guarded: _GuardedFilePatch, path: Path, *, spec: SystemOptimizationsSpec, root: Path, block_qidi_updates: bool | None = None,
) -> bool:
    if guarded.binary is not None:
        return guarded.binary.needs_patch(path, block=block_qidi_updates)
    text = path.read_bytes().decode("utf-8")
    return guarded.patched(text, spec=spec, root=root) != text


def _write_file(path: str, content: str, *, root: Path, sudo_password: str | None, run) -> None:
    mapped = _map_path(root, path)
    if _is_fake_root(root):
        mapped.parent.mkdir(parents=True, exist_ok=True)
        _reject_symlink_path(mapped, root=root)
        mapped.write_text(content, encoding="utf-8")
        return
    _reject_parent_symlink_path(mapped, root=root)
    if mapped.is_symlink():
        raise SystemOptimizationError(f"Refusing to write through symlink: {path}")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(content)
        tmp = handle.name
    try:
        run_sudo_or_raise(["install", "-D", "-m", "0644", tmp, path], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    finally:
        Path(tmp).unlink(missing_ok=True)


def _service_state(service: str, *, root: Path, run) -> dict[str, Any]:
    enabled = run(["systemctl", "is-enabled", service], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    active = run(["systemctl", "is-active", service], text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    enabled_raw = (enabled.stdout or "").strip()
    active_raw = (active.stdout or "").strip()
    missing_markers = ("not-found", "could not be found", "failed to get unit file state", "no such")
    combined = f"{enabled_raw}\n{active_raw}".lower()
    exists = not any(marker in combined for marker in missing_markers)
    return {
        "exists": exists,
        "enabled": _systemctl_state_text(enabled_raw, SYSTEMD_ENABLED_STATES),
        "active": _systemctl_state_text(active_raw, SYSTEMD_ACTIVE_STATES),
    }


def _systemctl_state_text(output: str, known_states: frozenset[str]) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    for line in reversed(lines):
        lowered = line.lower()
        if lowered in known_states:
            return lowered
    return lines[-1].lower() if lines else "unknown"


def _service_state_is_disabled(state: dict[str, Any]) -> bool:
    return (
        str(state.get("enabled", "")).lower() in SERVICE_DISABLED_ENABLED_STATES
        and str(state.get("active", "")).lower() in SERVICE_DISABLED_ACTIVE_STATES
    )


def _restart_service(service: str, *, paths: RuntimePaths, sudo_password: str | None, run, required: bool = False) -> None:
    # Klipper, Moonraker, and the touchscreen app are never restarted during a print (printer_disruption.py).
    command = printer_disruption.systemctl(paths, "try-restart" if service in TRY_RESTART_SERVICES else "restart", service)
    if required:
        run_sudo_or_raise(command, messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    else:
        run_sudo_ignore_failure(command, run=run, password=sudo_password or "")


class _ServiceRestarts:
    """Restarts each requested service once, after every host change in the transaction is in place."""

    def __init__(self, *, paths: RuntimePaths, root: Path, sudo_password: str | None, run, urlopen, reporter=None) -> None:
        self._paths = paths
        self._reporter = reporter
        self._root = root
        self._sudo_password = sudo_password
        self._run = run
        self._urlopen = urlopen
        self._pending: dict[str, bool] = {}
        self._removed: set[str] = set()
        self._reload = False

    def request(self, service: str, *, required: bool = False) -> None:
        # A unit removed earlier in this transaction can't be restarted. Restoration follows the ledger's order, so a
        # file the unit runs, such as the Box monitor script, can be restored after the unit itself.
        if service in self._removed:
            return
        self._pending[service] = self._pending.get(service, False) or required

    def unit_removed(self, service: str) -> None:
        self._pending.pop(service, None)
        self._removed.add(service)

    def unit_installed(self, service: str) -> None:
        self._removed.discard(service)

    def reload_units(self) -> None:
        self._reload = True

    def flush(self) -> None:
        pending, self._pending = self._pending, {}
        reload, self._reload = self._reload, False
        if reload:
            run_sudo_or_raise(["systemctl", "daemon-reload"], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=self._run, password=self._sudo_password or "")
        if MOONRAKER_SERVICE in pending:
            # QIDI's touchscreen app reports "Printer service failed to start" after about 50 s
            # without Moonraker and keeps showing it until the app restarts; the VO screen reconnects the same way.
            for unit in touchscreen.UNITS:
                pending.setdefault(unit, False)
        touchscreen_done = False
        for service in sorted(pending, key=_restart_rank):
            if service in touchscreen.UNITS:
                # Both apps restart as one step, on the app the operator chose.
                if not touchscreen_done:
                    touchscreen_done = True
                    self._restart_touchscreen({unit: pending[unit] for unit in touchscreen.UNITS if unit in pending})
                continue
            # A unit Valve Oil installs that isn't there, such as one a run stopped before writing whose script a
            # rollback restores, has nothing to restart.
            if not self._owned_unit_present(service):
                continue
            # A pending Klipper source activation restarts Klipper after this transaction.
            if service == KLIPPER_SERVICE and self._paths.restart_marker_path.exists():
                continue
            if self._reporter is not None:
                self._reporter.line(f"  Restarting {SERVICE_NAMES.get(service, service)}...")
            _restart_service(service, paths=self._paths, sudo_password=self._sudo_password, run=self._run,
                             required=pending[service])
            if service == MOONRAKER_SERVICE and not self._moonraker_answers() and pending[service]:
                raise SystemOptimizationError("Moonraker did not answer after its restart.")

    def _restart_touchscreen(self, requested: dict[str, bool]) -> None:
        # The install holds the touchscreen app stopped and starts the chosen one when it ends (install_screen.py).
        if touchscreen_held():
            return

        def sudo(command):
            return run_sudo(command, run=self._run, password=self._sudo_password or "", timeout=120)

        try:
            unit = touchscreen.restart(self._paths, run=self._run, sudo=sudo, root=self._root, units=tuple(requested))
        except touchscreen.TouchscreenError as exc:
            if any(requested.values()):
                raise SystemOptimizationError(str(exc)) from exc
            if self._reporter is not None:
                self._reporter.line(f"  ({exc})")
            return
        if unit is not None and self._reporter is not None:
            self._reporter.line(f"  Restarted {SERVICE_NAMES.get(unit, unit)}.")

    def _owned_unit_present(self, service: str) -> bool:
        for guarded in GUARDED_FILE_PATCHES.values():
            if guarded.service_unit == service:
                try:
                    return _map_path(self._root, guarded.file(None)).exists()
                except (AttributeError, TypeError):
                    return True
        return True

    def _moonraker_answers(self) -> bool:
        deadline = time.monotonic() + MOONRAKER_READY_TIMEOUT_SECONDS
        while True:
            try:
                with self._urlopen(server_info_url(self._paths.moonraker_url), timeout=5) as response:
                    response.read()
                return True
            except (OSError, ValueError):
                if time.monotonic() >= deadline:
                    return False
            time.sleep(1)


def _report_step(reporter, operation_id: str, spec: SystemOptimizationsSpec) -> None:
    if operation_id in STEP_LABELS:
        label = STEP_LABELS[operation_id]
    elif operation_id.startswith("service_"):
        service = _service_for_operation(operation_id, spec)
        label = f"Turning off {SERVICE_STEP_NAMES.get(service, service)}"
    elif operation_id in GUARDED_FILE_PATCHES:
        label = f"Updating the {GUARDED_FILE_PATCHES[operation_id].label}"
    else:
        label = f"Applying {operation_id}"
    reporter.line(f"  {label}...")


def _restart_rank(service: str) -> int:
    return RESTART_ORDER.index(service) if service in RESTART_ORDER else len(RESTART_ORDER)


def _reject_operation_unsafe_for_compare(operation_id: str, *, spec: SystemOptimizationsSpec, root: Path) -> None:
    if operation_id == "dns":
        resolv = _map_path(root, spec.dns.resolv_conf)
        head = _map_path(root, spec.dns.resolvconf_head)
        tail = _map_path(root, spec.dns.resolvconf_tail)
        for path in (resolv, head, tail):
            _reject_parent_symlink_path(path, root=root)
        for path in (head, tail):
            if path.exists() and path.is_symlink():
                raise SystemOptimizationError(f"Refusing to read through symlink: {path}")
        return
    if operation_id == "apt_sources":
        _reject_symlink_path(_map_path(root, spec.apt_sources.file), root=root)
        return
    if operation_id == "qidiclient_static_gifs":
        destination = _map_path(root, spec.qidiclient_static_gifs.destination)
        _reject_symlink_path(destination, root=root)
        archive_path = Path(spec.qidiclient_static_gifs.archive)
        if archive_path.exists():
            try:
                with tarfile.open(archive_path, "r:gz") as archive:
                    for member in archive.getmembers():
                        if member.isfile():
                            _reject_symlink_path(destination / member.name, root=root)
            except tarfile.TarError as exc:
                raise SystemOptimizationError("qidiclient static GIF archive could not be read.") from exc
        return
    if operation_id in GUARDED_FILE_PATCHES:
        _reject_symlink_path(_map_path(root, GUARDED_FILE_PATCHES[operation_id].file(spec)), root=root)
        return
    if operation_id == MOONRAKER_METADATA_OPERATION:
        _reject_symlink_path(_map_path(root, spec.moonraker_metadata_3mf.file), root=root)
        return


def _dry_run_needs_apply(operation_id: str, *, spec: SystemOptimizationsSpec, root: Path, run, block_qidi_updates: bool | None) -> bool:
    """Whether a run would apply the operation, judged on the file as the operations before it in the run leave it."""
    if operation_id == moonraker_used_extruders.OPERATION:
        _reject_operation_unsafe_for_compare(operation_id, spec=spec, root=root)
        guarded = GUARDED_FILE_PATCHES[operation_id]
        path = _map_path(root, guarded.file(spec))
        if path.exists():
            # A run applies the plate-selection patch first, and this patch expects the 3MF code as that one leaves it.
            text = _patched_moonraker_metadata_text(path.read_bytes().decode("utf-8"))
            return guarded.patched(text, spec=spec, root=root) != text
    return _operation_needs_apply(operation_id, spec=spec, root=root, run=run, block_qidi_updates=block_qidi_updates)


def _operation_needs_apply(operation_id: str, *, spec: SystemOptimizationsSpec, root: Path, run, block_qidi_updates: bool | None = None) -> bool:
    _reject_operation_unsafe_for_compare(operation_id, spec=spec, root=root)
    if operation_id == "dns":
        resolv = _map_path(root, spec.dns.resolv_conf)
        head = _map_path(root, spec.dns.resolvconf_head)
        tail = _map_path(root, spec.dns.resolvconf_tail)
        desired_tail = "".join(f"nameserver {server}\n" for server in spec.dns.fallback_nameservers)
        return not (
            resolv.is_symlink()
            and os.readlink(resolv) == spec.dns.target_symlink
            and (not head.exists() or head.read_text(encoding="utf-8") == "")
            and tail.exists()
            and tail.read_text(encoding="utf-8") == desired_tail
        )
    if operation_id == "apt_sources":
        path = _map_path(root, spec.apt_sources.file)
        return not path.exists() or path.read_text(encoding="utf-8") != spec.apt_sources.content
    if operation_id == "qidiclient_static_gifs":
        return not _gifs_match_archive(
            _map_path(root, spec.qidiclient_static_gifs.destination),
            Path(spec.qidiclient_static_gifs.archive),
        )
    if operation_id in GUARDED_FILE_PATCHES:
        guarded = GUARDED_FILE_PATCHES[operation_id]
        path = _map_path(root, guarded.file(spec))
        if not path.exists():
            if guarded.create_if_missing and guarded.binary is None:
                # Raises for a file the package doesn't create on this host.
                guarded.patched("", spec=spec, root=root)
            return guarded.create_if_missing
        return _guarded_file_needs_patch(guarded, path, spec=spec, root=root, block_qidi_updates=block_qidi_updates)
    if operation_id == MOONRAKER_METADATA_OPERATION:
        path = _map_path(root, spec.moonraker_metadata_3mf.file)
        return path.exists() and MOONRAKER_METADATA_PATCH_MARKER not in path.read_text(encoding="utf-8")
    if operation_id.startswith("service_"):
        service = _service_for_operation(operation_id, spec)
        state = _service_state(service, root=root, run=run)
        if not state.get("exists", True):
            return False
        return not _service_state_is_disabled(state)
    return True



def _classify_rockchip_operation(
    *,
    paths: RuntimePaths,
    spec: SystemRockchipRootSyncSpec,
    root: Path,
    prior_owned: bool,
    run,
) -> str:
    dropin = _map_path(root, spec.dropin)
    unit_file = _map_path(root, spec.unit_file)
    script = _map_path(root, spec.script)
    if _path_has_symlink_component(dropin, root=root):
        return "unsafe_path"
    if dropin.exists() or dropin.is_symlink():
        if dropin.is_symlink() or not dropin.is_file():
            return "conflicting_dropin"
        try:
            content = dropin.read_text(encoding="utf-8")
        except OSError:
            return "conflicting_dropin"
        if content != spec.dropin_content:
            return "conflicting_dropin"
        if not _exec_start_matches(_effective_exec_start(spec=spec, root=root, run=run), spec.desired_exec_start):
            return "conflicting_dropin"
        if _root_mount_has_sync(spec=spec, root=root, run=run):
            return "owned_mount_drift" if prior_owned else "desired_unowned_mount_drift"
        return "already_current_owned" if prior_owned else "already_current_unowned"
    if (
        unit_file.is_symlink()
        or script.is_symlink()
        or not unit_file.is_file()
        or not script.is_file()
    ):
        return "unsupported"
    try:
        unit_text = unit_file.read_text(encoding="utf-8")
        script_text = script.read_text(encoding="utf-8")
    except OSError:
        return "unsupported"
    if any(_active_shell_marker_position(unit_text, marker) is None for marker in spec.defective_unit_markers):
        return "unsupported"
    if any(_active_shell_marker_position(script_text, marker) is None for marker in spec.defective_script_markers):
        return "unsupported"
    positions = [_active_shell_marker_position(script_text, marker) for marker in spec.ordered_script_markers]
    if (
        any(position is None for position in positions)
        or positions != sorted(positions)
        or len(set(positions)) != len(positions)
    ):
        return "unsupported"
    if not _exec_start_matches(_effective_exec_start(spec=spec, root=root, run=run), spec.vendor_exec_start):
        return "unsupported"
    return "owned_reconcile" if prior_owned else "defective_stock"


def _active_shell_marker_position(text: str, marker: str) -> int | None:
    if marker.startswith("#!"):
        first = text.splitlines()[0].strip() if text.splitlines() else ""
        return 0 if first == marker else None
    exact_markers = {
        'CHIPNAME="rk3208"',
        "mount -o remount,sync /",
        "install_packages",
        "touch /usr/local/first_boot_flag",
        "ExecStart=/etc/init.d/rockchip.sh",
    }
    matches: list[int] = []
    for index, raw_line in enumerate(text.splitlines()):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        executable = line.split(" #", 1)[0].rstrip()
        if marker in exact_markers:
            if executable == marker or (
                marker == "install_packages" and executable.startswith("install_packages ")
            ):
                matches.append(index)
        elif marker in executable:
            matches.append(index)
    return matches[-1] if matches else None


def _capture_rockchip_preimage(
    *,
    paths: RuntimePaths,
    spec: SystemRockchipRootSyncSpec,
    root: Path,
    classification: str,
    run,
) -> dict[str, Any]:
    marker_path = paths.host_reboot_marker_path
    marker: dict[str, Any] = {"exists": marker_path.exists()}
    if marker["exists"]:
        read_host_reboot_marker(paths)
        if marker_path.is_symlink() or not marker_path.is_file():
            raise SystemOptimizationError("Host reboot marker is not a regular file.")
        marker.update(
            {
                "content": marker_path.read_text(encoding="utf-8"),
                "mode": f"{marker_path.stat().st_mode & 0o777:04o}",
            }
        )
    return {
        "classification": classification,
        "dropin": _capture_file(spec.dropin, paths=paths, root=root),
        "desired_dropin": spec.dropin_content,
        "unit": _rockchip_unit_state(spec=spec, root=root, run=run),
        "mount_options": list(_root_mount_options(spec=spec, root=root, run=run)),
        "marker": marker,
    }


def _apply_rockchip(
    *,
    spec: SystemRockchipRootSyncSpec,
    root: Path,
    sudo_password: str | None,
    run,
    classification: str,
) -> None:
    if classification != "desired_unowned_mount_drift":
        _install_rockchip_dropin(
            spec=spec,
            root=root,
            sudo_password=sudo_password,
            run=run,
        )
    run_sudo_or_raise(["systemctl", "daemon-reload"], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    run_sudo_ignore_failure(["systemctl", "reset-failed", spec.unit], run=run, password=sudo_password or "")
    run_sudo_or_raise(["systemctl", "start", spec.unit], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    run_sudo_or_raise(["mount", "-o", "remount,rw,async", spec.mount_target], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")


def _install_rockchip_dropin(
    *,
    spec: SystemRockchipRootSyncSpec,
    root: Path,
    sudo_password: str | None,
    run,
) -> None:
    mapped = _map_path(root, spec.dropin)
    if _is_fake_root(root):
        mapped.parent.mkdir(parents=True, exist_ok=True)
        _reject_symlink_path(mapped, root=root)
        atomic_write_text(mapped, spec.dropin_content, mode=0o644, force_mode=True)
        return
    _reject_parent_symlink_path(mapped, root=root)
    if mapped.is_symlink():
        raise SystemOptimizationError(f"Refusing to replace symlink: {spec.dropin}")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as handle:
        handle.write(spec.dropin_content)
        source = handle.name
    target_tmp = f"{spec.dropin}.vo-{_now_for_path()}.tmp"
    try:
        run_sudo_or_raise(["install", "-D", "-m", "0644", source, target_tmp], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
        run_sudo_or_raise(["mv", "-f", target_tmp, spec.dropin], messages.SYSTEM_OPTIMIZATIONS_FAILED, run=run, password=sudo_password or "")
    finally:
        Path(source).unlink(missing_ok=True)
        run_sudo_ignore_failure(["rm", "-f", target_tmp], run=run, password=sudo_password or "")


def verify_rockchip_postflight(
    *,
    spec: SystemRockchipRootSyncSpec,
    environ: dict[str, str],
    run=subprocess.run,
) -> dict[str, Any]:
    return _postflight_rockchip(spec=spec, root=_system_root(environ), run=run)


def _postflight_rockchip(*, spec: SystemRockchipRootSyncSpec, root: Path, run) -> dict[str, Any]:
    dropin = _map_path(root, spec.dropin)
    if dropin.is_symlink() or not dropin.is_file() or dropin.read_text(encoding="utf-8") != spec.dropin_content:
        raise SystemOptimizationError("Rockchip systemd drop-in did not reach desired state.")
    effective = _effective_exec_start(spec=spec, root=root, run=run)
    if not _exec_start_matches(effective, spec.desired_exec_start):
        raise SystemOptimizationError("Rockchip effective ExecStart did not reach the no-op command.")
    state = _rockchip_unit_state(spec=spec, root=root, run=run)
    if state.get("result") != "success" or state.get("exec_main_status") != 0:
        raise SystemOptimizationError("Rockchip service did not complete successfully.")
    if state.get("active") not in {"active", "inactive"}:
        raise SystemOptimizationError("Rockchip service active state is invalid after completion.")
    options = _root_mount_options(spec=spec, root=root, run=run)
    if "sync" in options:
        raise SystemOptimizationError("Root filesystem still has the sync mount option.")
    return {
        "dropin": spec.dropin,
        "exec_start": spec.desired_exec_start,
        "service": state,
        "mount_options": list(options),
    }


def _restore_rockchip(
    preimage: dict[str, Any],
    *,
    spec: SystemRockchipRootSyncSpec | None,
    paths: RuntimePaths,
    root: Path,
    sudo_password: str | None,
    run,
    require_desired_live: bool,
    last_applied_mount_options: tuple[str, ...] | None,
) -> bool:
    if spec is not None:
        _validate_rockchip_restore_preimage(preimage, spec=spec, paths=paths)
    dropin_preimage = preimage.get("dropin", {})
    dropin_path = str(dropin_preimage.get("path", spec.dropin if spec is not None else ""))
    desired = str(preimage.get("desired_dropin", spec.dropin_content if spec is not None else ""))
    if not dropin_path:
        raise SystemOptimizationError("Rockchip restore preimage is missing the drop-in path.")
    mapped = _map_path(root, dropin_path)
    if require_desired_live and (
        mapped.is_symlink() or not mapped.is_file() or mapped.read_text(encoding="utf-8") != desired
    ):
        return False
    if require_desired_live and tuple(_root_mount_options(spec=spec, root=root, run=run)) != last_applied_mount_options:
        return False
    mount_options = tuple(str(item) for item in preimage.get("mount_options", []))
    if not _safe_mount_options(mount_options):
        raise SystemOptimizationRecoveryError("Rockchip restore mount options are unsafe.")
    _restore_file_preimage(dropin_preimage, paths=paths, root=root, sudo_password=sudo_password, run=run)
    run_sudo_or_raise(["systemctl", "daemon-reload"], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    mount_target = spec.mount_target if spec is not None else "/"
    run_sudo_or_raise(["mount", "-o", "remount," + ",".join(mount_options), mount_target], messages.SYSTEM_RESTORE_FAILED, run=run, password=sudo_password or "")
    if spec is not None and tuple(_root_mount_options(spec=spec, root=root, run=run)) != mount_options:
        raise SystemOptimizationRecoveryError("Rockchip root mount restore could not be verified.")
    marker = preimage.get("marker", {})
    if marker.get("exists"):
        atomic_write_text(
            paths.host_reboot_marker_path,
            str(marker.get("content", "")),
            mode=int(str(marker.get("mode", "0600")), 8),
            force_mode=True,
        )
    else:
        clear_host_reboot_marker(paths)
    return True


def _safe_mount_options(options: tuple[str, ...]) -> bool:
    """Admit ordinary findmnt flags while rejecting remount control directives."""
    if not options or len(options) != len(set(options)):
        return False
    option_names = {item.split("=", 1)[0] for item in options}
    if len(option_names & {"ro", "rw"}) != 1 or {"sync", "async"} <= option_names:
        return False
    unsafe = {
        "remount", "bind", "rbind", "move", "source", "target", "loop",
        "offset", "sizelimit", "namespace", "shared", "rshared", "slave",
        "rslave", "private", "rprivate", "unbindable", "runbindable",
    }
    return not (option_names & unsafe) and all(
        re.fullmatch(r"[A-Za-z0-9_.:-]+(?:=[A-Za-z0-9_./:@%+~-]+)?", item)
        for item in options
    )


def _rockchip_spec_from_preimage(preimage: dict[str, Any]) -> SystemRockchipRootSyncSpec:
    dropin = str(preimage.get("dropin", {}).get("path", "/etc/systemd/system/rockchip.service.d/override.conf"))
    return SystemRockchipRootSyncSpec(
        id=ROCKCHIP_ROOT_SYNC_OPERATION,
        unit="rockchip.service",
        unit_file="/lib/systemd/system/rockchip.service",
        script="/etc/init.d/rockchip.sh",
        dropin=dropin,
        dropin_content=str(preimage.get("desired_dropin", "")),
        mount_target="/",
        defective_unit_markers=(),
        defective_script_markers=(),
        ordered_script_markers=(),
        vendor_exec_start="/etc/init.d/rockchip.sh",
        desired_exec_start="/bin/true",
    )


def _effective_exec_start(*, spec: SystemRockchipRootSyncSpec, root: Path, run) -> str:
    result = run(
        ["systemctl", "show", spec.unit, "--property=ExecStart", "--value"],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    return (result.stdout or "").strip() if result.returncode == 0 else ""


def _exec_start_matches(value: str, expected: str) -> bool:
    stripped = value.strip()
    if stripped == expected or stripped.startswith(f"{expected} "):
        return True
    return f"path={expected} " in stripped or f"argv[]={expected} " in stripped


def _rockchip_unit_state(*, spec: SystemRockchipRootSyncSpec, root: Path, run) -> dict[str, Any]:
    properties: dict[str, str] = {}
    for prop in ("ActiveState", "SubState", "Result", "ExecMainStatus"):
        result = run(
            ["systemctl", "show", spec.unit, f"--property={prop}", "--value"],
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if result.returncode != 0:
            raise SystemOptimizationError(f"Could not inspect {spec.unit} property {prop}.")
        properties[prop] = (result.stdout or "").strip()
    try:
        status = int(properties["ExecMainStatus"])
    except ValueError as exc:
        raise SystemOptimizationError("Rockchip service exit status is invalid.") from exc
    return {
        "exists": True,
        "active": properties["ActiveState"],
        "sub": properties["SubState"],
        "result": properties["Result"],
        "exec_main_status": status,
    }

def _root_mount_options(*, spec: SystemRockchipRootSyncSpec, root: Path, run) -> tuple[str, ...]:
    result = run(
        ["findmnt", "--noheadings", "--output", "OPTIONS", "--target", spec.mount_target],
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if result.returncode != 0:
        raise SystemOptimizationError("Could not inspect root mount options.")
    value = (result.stdout or "").strip()
    options = tuple(item.strip() for item in value.split(",") if item.strip())
    if not options:
        raise SystemOptimizationError("Root mount options are empty.")
    return options


def _root_mount_has_sync(*, spec: SystemRockchipRootSyncSpec, root: Path, run) -> bool:
    return "sync" in _root_mount_options(spec=spec, root=root, run=run)


def _async_mount_options(options: tuple[str, ...]) -> tuple[str, ...]:
    result = [item for item in options if item != "sync"]
    if "rw" not in result:
        result.insert(0, "rw")
    return tuple(result)


def _path_has_symlink_component(path: Path, *, root: Path) -> bool:
    try:
        _reject_parent_symlink_path(path, root=root)
    except SystemOptimizationError:
        return True
    return path.is_symlink()


def _is_optional_operation(operation_id: str) -> bool:
    """Whether the operation is an optional OS optimization rather than a change every install makes."""
    return operation_id in OPTIONAL_OPERATIONS or operation_id.startswith("service_")


def _selected_operation_ids(spec: SystemOptimizationsSpec, policy: dict[str, Any]) -> tuple[str, ...]:
    enabled = policy.get("system_optimizations") == "enabled"
    # The root filesystem loses its sync option first, so the file writes after it aren't synchronous.
    ids = [ROCKCHIP_ROOT_SYNC_OPERATION] if enabled else []
    # nginx switches to the package Fluidd, and serves Valve Oil UI, only after they are installed.
    ids += [
        MOONRAKER_METADATA_OPERATION,
        moonraker_used_extruders.OPERATION,
        MOONRAKER_CACHE_OPERATION,
        moonraker_klippy_apis.OPERATION,
        moonraker_spoolman.OPERATION,
        moonraker_allowed_services.OPERATION,
        KLIPPER_BOX_OPERATION,
        KLIPPER_PRINT_STATS_OPERATION,
        klipper_chelper.OPERATION,
        qidiclient_firmware_popup.OPERATION,
        restart_on_exit.MOONRAKER_OPERATION,
        restart_on_exit.KLIPPER_OPERATION,
        webcam_id.OPERATION,
        wifi_wait.OPERATION,
        wifi_wait.RULE_OPERATION,
        *service_priority.SERVICES,
        *cpu_tuning.FILES,
        # Valve Oil's Klipper, then the launcher, then the drop-in that runs it; restoration removes them the other way.
        KLIPPER_TREE_OPERATION,
        klipper_tree.LAUNCHER_OPERATION,
        klipper_tree.DROPIN_OPERATION,
        # The path files go after the packages they point at, so restoration removes them first.
        MOONRAKER_SPEEDUPS_OPERATION,
        moonraker_speedups.PATH_OPERATION,
        moonraker_speedups.KLIPPER_PATH_OPERATION,
        # The path file imports the module, so it goes after it and restoration removes it first.
        moonraker_fixes.MODULE_OPERATION,
        moonraker_fixes.PATH_OPERATION,
        FILAMENT_CONFIG_OPERATION,
        FLUIDD_BUILD_OPERATION,
        VALVE_OIL_UI_OPERATION,
        remote_screen.UNIT_OPERATION,
        remote_screen.SERVER_OPERATION,
        addons_service.UNIT_OPERATION,
        addons_service.SERVER_OPERATION,
        status_service.UNIT_OPERATION,
        status_service.SERVER_OPERATION,
        boot_screen.PLAYER_OPERATION,
        boot_screen.UNIT_OPERATION,
        vo_screen_service.CHECK_OPERATION,
        vo_screen_service.FALLBACK_UNIT_OPERATION,
        vo_screen_service.UNIT_OPERATION,
        vo_screen_service.QIDI_DROPIN_OPERATION,
        vo_screen_service.BACKLIGHT_RULE_OPERATION,
        box_config.MONITOR_OPERATION,
        box_config.UNIT_OPERATION,
        box_config.RULE_OPERATION,
        auto_update.SERVICE_OPERATION,
        auto_update.TIMER_OPERATION,
        remote_screen.NGINX_OPERATION,
    ]
    if enabled:
        ids.extend(["dns", "apt_sources", "qidiclient_static_gifs", adb_usb_only.OPERATION])
        ids.extend(f"service_{service}" for service in spec.services.disable)
        if policy.get("ai_detection") == "disable":
            ids.extend(f"service_{item.service}" for item in spec.services.optional_disable)
        # The unit goes after the modules it loads, so restoration stops it first.
        ids.extend([ZRAM_SWAP_OPERATION, zram_swap.UNIT_OPERATION, cpu_governor.OPERATION])
    # QIDI's bundle goes last: restoring it after nginx serves the build is outside transaction rollback.
    ids.extend(FLUIDD_BUNDLE_OPERATIONS)
    return tuple(ids)


def _policy_skipped_optional_service_operation_ids(
    spec: SystemOptimizationsSpec,
    policy: dict[str, Any],
    selected_ids: tuple[str, ...],
) -> tuple[str, ...]:
    if policy.get("ai_detection") == "disable":
        return ()
    selected = set(selected_ids)
    return tuple(
        operation_id
        for operation_id in (f"service_{item.service}" for item in spec.services.optional_disable)
        if operation_id not in selected
    )


def _service_for_operation(operation_id: str, spec: SystemOptimizationsSpec) -> str:
    service = operation_id.removeprefix("service_")
    services = set(spec.services.disable)
    services.update(item.service for item in spec.services.optional_disable)
    # Kept valid so ledgers from earlier package versions can still be restored and retired.
    services.update(operation.removeprefix("service_") for operation in adb_usb_only.RETIRED_SERVICE_OPERATIONS)
    if service not in services:
        raise SystemOptimizationError(f"Unknown service operation: {operation_id}")
    return service


def _desired(operation_id: str, spec: SystemOptimizationsSpec) -> dict[str, Any]:
    if operation_id == "dns":
        return {"resolv_conf": spec.dns.target_symlink, "fallback_nameservers": list(spec.dns.fallback_nameservers)}
    if operation_id == "apt_sources":
        return {"sha256": hashlib.sha256(spec.apt_sources.content.encode("utf-8")).hexdigest()}
    if operation_id == "qidiclient_static_gifs":
        return {"archive_sha256": spec.qidiclient_static_gifs.sha256}
    if operation_id == MOONRAKER_CACHE_OPERATION:
        return {"path": spec.moonraker_file_manager.file, "restart_service": spec.moonraker_file_manager.restart_service}
    if operation_id == FLUIDD_BOX_OPERATION:
        return {"path": spec.fluidd_box_filament_ids.file}
    if operation_id == FLUIDD_SERVICE_WORKER_OPERATION:
        return {"path": spec.fluidd_box_filament_ids.service_worker}
    if operation_id == KLIPPER_BOX_OPERATION:
        return {"path": spec.klipper_box_config.file, "restart_service": spec.klipper_box_config.restart_service}
    if operation_id == KLIPPER_PRINT_STATS_OPERATION:
        return {"path": spec.klipper_print_stats_manager.file, "restart_service": spec.klipper_print_stats_manager.restart_service}
    if operation_id == FILAMENT_CONFIG_OPERATION:
        return {"path": spec.fluidd_filament_config.link, "target": spec.fluidd_filament_config.target}
    if operation_id == FLUIDD_BUILD_OPERATION:
        return {"path": static_build.FLUIDD.destination, "version": spec.fluidd_build.version, "archive_sha256": spec.fluidd_build.sha256}
    if operation_id == VALVE_OIL_UI_OPERATION:
        return {"path": static_build.VALVE_OIL_UI.destination, "archive_sha256": spec.valve_oil_ui.sha256}
    if operation_id == MOONRAKER_SPEEDUPS_OPERATION:
        return {
            "path": moonraker_speedups.DESTINATION,
            "wheels_digest": moonraker_speedups.digest(wheel.sha256 for wheel in spec.moonraker_speedups.wheels),
        }
    if operation_id == ZRAM_SWAP_OPERATION:
        return {"path": zram_swap.DESTINATION, "modules_sha256": [module.sha256 for module in spec.zram_swap.modules]}
    if operation_id == KLIPPER_TREE_OPERATION:
        return {"path": klipper_tree.TREE_ROOT}
    if operation_id in (
        moonraker_klippy_apis.OPERATION, moonraker_spoolman.OPERATION, moonraker_allowed_services.OPERATION,
        moonraker_used_extruders.OPERATION, qidiclient_firmware_popup.OPERATION, klipper_chelper.OPERATION,
        moonraker_speedups.PATH_OPERATION,
        moonraker_speedups.KLIPPER_PATH_OPERATION, moonraker_fixes.MODULE_OPERATION, moonraker_fixes.PATH_OPERATION,
        restart_on_exit.MOONRAKER_OPERATION, restart_on_exit.KLIPPER_OPERATION,
        webcam_id.OPERATION, wifi_wait.OPERATION, wifi_wait.RULE_OPERATION, *service_priority.SERVICES, *cpu_tuning.FILES, zram_swap.UNIT_OPERATION, cpu_governor.OPERATION,
        adb_usb_only.OPERATION, remote_screen.UNIT_OPERATION, remote_screen.SERVER_OPERATION, remote_screen.NGINX_OPERATION,
        addons_service.UNIT_OPERATION, addons_service.SERVER_OPERATION,
        status_service.UNIT_OPERATION, status_service.SERVER_OPERATION,
        boot_screen.PLAYER_OPERATION, boot_screen.UNIT_OPERATION,
        vo_screen_service.CHECK_OPERATION, vo_screen_service.FALLBACK_UNIT_OPERATION, vo_screen_service.UNIT_OPERATION,
        vo_screen_service.QIDI_DROPIN_OPERATION, vo_screen_service.BACKLIGHT_RULE_OPERATION,
        box_config.MONITOR_OPERATION, box_config.UNIT_OPERATION, box_config.RULE_OPERATION,
        auto_update.SERVICE_OPERATION, auto_update.TIMER_OPERATION,
        klipper_tree.LAUNCHER_OPERATION, klipper_tree.DROPIN_OPERATION,
    ):
        guarded = GUARDED_FILE_PATCHES[operation_id]
        return {"path": guarded.file(spec), "restart_service": guarded.restart_service}
    if operation_id == MOONRAKER_METADATA_OPERATION:
        return {"path": spec.moonraker_metadata_3mf.file, "restart_service": spec.moonraker_metadata_3mf.restart_service}
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        rockchip = spec.rockchip_root_sync
        return {
            "dropin": rockchip.dropin,
            "dropin_sha256": hashlib.sha256(rockchip.dropin_content.encode("utf-8")).hexdigest(),
            "exec_start": rockchip.desired_exec_start,
            "mount_target": rockchip.mount_target,
            "sync": False,
        }
    if operation_id.startswith("service_"):
        return {"enabled": "disabled", "active": "inactive"}
    return {}


def _gifs_match_archive(destination: Path, archive_relative_path: Path) -> bool:
    archive_path = archive_relative_path
    if not archive_path.is_absolute():
        archive_path = Path(__file__).resolve().parents[1] / archive_relative_path
    try:
        for relative, expected in _archive_file_hashes(archive_path).items():
            target = destination / relative
            if not target.exists() or not target.is_file():
                return False
            if hashlib.sha256(target.read_bytes()).hexdigest() != expected:
                return False
    except (OSError, tarfile.TarError):
        return False
    return True


def _postflight_gifs(*, paths: RuntimePaths, spec: SystemOptimizationsSpec, root: Path) -> dict[str, Any]:
    archive_hashes = _archive_file_hashes(paths.installer_root / spec.qidiclient_static_gifs.archive)
    destination = _map_path(root, spec.qidiclient_static_gifs.destination)
    for relative, expected in archive_hashes.items():
        target = destination / relative
        if not target.exists() or not target.is_file():
            raise SystemOptimizationError(f"qidiclient static GIF was not installed: {relative}")
        actual = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual != expected:
            raise SystemOptimizationError(f"qidiclient static GIF hash mismatch: {relative}")
    return {"installed_sha256": archive_hashes}


def _archive_file_hashes(archive_path: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        _validate_archive_members(members)
        for member in members:
            if not member.isfile():
                continue
            extracted = archive.extractfile(member)
            if extracted is None:
                raise SystemOptimizationError("qidiclient static GIF archive member could not be read.")
            hashes[PurePosixPath(member.name).as_posix()] = hashlib.sha256(extracted.read()).hexdigest()
    return hashes



def _validate_qidiclient_archive(path: Path, sha256: str) -> None:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SystemOptimizationError("qidiclient static GIF archive is missing.") from exc
    if hashlib.sha256(data).hexdigest() != sha256:
        raise SystemOptimizationError("qidiclient static GIF archive checksum mismatch.")
    try:
        with tarfile.open(path, "r:gz") as archive:
            _validate_archive_members(archive.getmembers())
    except tarfile.TarError as exc:
        raise SystemOptimizationError("qidiclient static GIF archive could not be read.") from exc


def _validate_archive_members(members: list[tarfile.TarInfo]) -> None:
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise SystemOptimizationError("qidiclient static GIF archive contains an unsafe path.")
        if path.parts[0] not in QIDICLIENT_ARCHIVE_ROOTS:
            raise SystemOptimizationError("qidiclient static GIF archive contains an unexpected root.")
        if not (member.isfile() or member.isdir()):
            raise SystemOptimizationError("qidiclient static GIF archive contains an unsafe entry type.")


def _noninteractive_policy(
    prior_ledger: dict[str, Any] | None,
    cli_options: SystemOptimizationCliOptions,
) -> dict[str, str]:
    """Enable the OS optimizations whatever an earlier install chose, keeping its AI detection choice unless a flag overrides it."""
    if cli_options.disable_ai_detection:
        return {"system_optimizations": "enabled", "ai_detection": "disable"}
    if cli_options.keep_ai_detection:
        return {"system_optimizations": "enabled", "ai_detection": "keep_enabled"}
    prior_policy = prior_ledger.get("policy") if isinstance(prior_ledger, dict) else None
    disable = isinstance(prior_policy, dict) and prior_policy.get("ai_detection") == "disable"
    return {"system_optimizations": "enabled", "ai_detection": "disable" if disable else "keep_enabled"}


def system_ledger_needs_migration(ledger: dict[str, Any] | None) -> bool:
    return (
        isinstance(ledger, dict)
        and ledger.get("schema_version") != 2
        and isinstance(ledger.get("restore_preimages"), dict)
    )


def validate_legacy_system_ledger(
    ledger: dict[str, Any] | None,
    *,
    manifest: Manifest,
    paths: RuntimePaths,
    environ: dict[str, str],
) -> None:
    """Authenticate legacy recovery evidence without copying or rewriting it."""
    compacted = _prepare_legacy_system_ledger(
        ledger, manifest=manifest, paths=paths, environ=environ
    )
    legacy_gif = compacted.get("restore_preimages", {}).get("qidiclient_static_gifs")
    candidate = json.loads(json.dumps(compacted))
    candidate.get("restore_preimages", {}).pop("qidiclient_static_gifs", None)
    validate_system_ledger(candidate, manifest=manifest, paths=paths)
    if legacy_gif is not None:
        _validate_legacy_gif_preimage(
            legacy_gif,
            spec=manifest.system_optimizations,
            paths=paths,
            root=_system_root(environ),
        )


def migrate_legacy_system_ledger(
    ledger: dict[str, Any] | None,
    *,
    manifest: Manifest,
    paths: RuntimePaths,
    environ: dict[str, str],
    created_paths: list[Path] | None = None,
) -> dict[str, Any] | None:
    """Copy authenticated legacy evidence into managed storage after preflight."""
    if not system_ledger_needs_migration(ledger):
        return ledger
    compacted = _prepare_legacy_system_ledger(
        ledger, manifest=manifest, paths=paths, environ=environ
    )
    gif_preimage = compacted.get("restore_preimages", {}).get("qidiclient_static_gifs")
    if gif_preimage is not None:
        created = _materialize_legacy_gif_preimage(gif_preimage, paths=paths)
        if created_paths is not None:
            created_paths.append(created)
    validate_system_ledger(compacted, manifest=manifest, paths=paths)
    return compacted


def finalize_legacy_system_ledger_migration(paths: RuntimePaths) -> None:
    journal = paths.printer_data_root / LEGACY_MIGRATION_JOURNAL
    if not journal.exists():
        return
    try:
        target, _ = _load_legacy_migration_journal(paths, journal)
    except StateValidationError:
        atomic_delete(journal)
        return
    # The journal goes first: a power cut between the two leaves only a marker nothing reads.
    atomic_delete(journal)
    atomic_delete(target / LEGACY_MIGRATION_OWNER)


def recover_pending_legacy_system_ledger_migration(paths: RuntimePaths, state_path: Path) -> None:
    journal = paths.printer_data_root / LEGACY_MIGRATION_JOURNAL
    if not journal.exists():
        return
    try:
        target, _ = _load_legacy_migration_journal(paths, journal)
    except StateValidationError:
        # A cleanup a power cut stopped leaves a journal without its folder or marker. The journal only lets a run
        # remove a folder the migration made; without it nothing is removed, so dropping it never loses anything.
        atomic_delete(journal)
        return
    referenced = False
    if state_path.exists():
        state = load_installed_state(state_path)
        preimages = state.system_ledger.get("restore_preimages", {}) if isinstance(state.system_ledger, dict) else {}
        gif_preimage = preimages.get("qidiclient_static_gifs", {}) if isinstance(preimages, dict) else {}
        referenced = gif_preimage.get("backup_dir") == str(target / "gifs")
    atomic_delete(journal)
    if referenced:
        atomic_delete(target / LEGACY_MIGRATION_OWNER)
    else:
        shutil.rmtree(target, ignore_errors=True)


def _load_legacy_migration_journal(paths: RuntimePaths, journal: Path) -> tuple[Path, str]:
    try:
        payload = json.loads(journal.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "kind", "migration_id", "target"}:
            raise ValueError("invalid migration journal fields")
        migration_id = payload["migration_id"]
        if payload["schema_version"] != 1 or payload["kind"] != "legacy-system-ledger-gifs" or not isinstance(migration_id, str) or re.fullmatch(r"[0-9a-f]{32}", migration_id) is None:
            raise ValueError("invalid migration journal identity")
        managed_root = paths.printer_data_root / SYSTEM_BACKUP_DIR
        target = Path(payload["target"])
        expected = managed_root / f"{LEGACY_MIGRATION_PREFIX}{migration_id}"
        if target != expected or target.parent != managed_root or target.is_symlink() or not target.is_dir():
            raise ValueError("invalid migration target")
        if managed_root.is_symlink() or target.resolve().parent != managed_root.resolve():
            raise ValueError("unsafe migration target")
        marker = target / LEGACY_MIGRATION_OWNER
        owner = json.loads(marker.read_text(encoding="utf-8"))
        if not isinstance(owner, dict) or owner != {"kind": "legacy-system-ledger-gifs", "migration_id": migration_id} or marker.is_symlink():
            raise ValueError("invalid migration ownership marker")
        return target, migration_id
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise StateValidationError("Legacy system-ledger migration journal is invalid.") from exc


def discard_legacy_system_ledger_migration(paths: RuntimePaths, created_paths: list[Path]) -> None:
    journal = paths.printer_data_root / LEGACY_MIGRATION_JOURNAL
    for created in reversed(created_paths):
        if not journal.exists():
            break
        try:
            target, _ = _load_legacy_migration_journal(paths, journal)
        except StateValidationError:
            break
        if target == created:
            shutil.rmtree(target)
            atomic_delete(journal)


def _prepare_legacy_system_ledger(
    ledger: dict[str, Any] | None,
    *,
    manifest: Manifest,
    paths: RuntimePaths,
    environ: dict[str, str],
) -> dict[str, Any]:
    if not system_ledger_needs_migration(ledger) or manifest.system_optimizations is None:
        raise StateValidationError("Legacy system ledger cannot be migrated.")
    migrated = json.loads(json.dumps(ledger))
    root = _system_root(environ)
    for operation_id, preimage in migrated["restore_preimages"].items():
        _prepare_legacy_preimage(
            operation_id,
            preimage,
            spec=manifest.system_optimizations,
            paths=paths,
            root=root,
        )
    compacted = _compact_host_ledger(migrated)
    compacted["committed_transactions"] = {}
    return compacted


def _prepare_legacy_preimage(operation_id: str, preimage: Any, *, spec: SystemOptimizationsSpec, paths: RuntimePaths, root: Path) -> None:
    if operation_id == "dns" and isinstance(preimage, dict):
        for item, expected in zip(preimage.get("files", []), (spec.dns.resolv_conf, spec.dns.resolvconf_head, spec.dns.resolvconf_tail)):
            _prepare_legacy_file_preimage(item, expected_path=expected, paths=paths)
        return
    if operation_id == "apt_sources" and isinstance(preimage, dict):
        _prepare_legacy_file_preimage(preimage.get("file"), expected_path=spec.apt_sources.file, paths=paths)
        return
    if operation_id == MOONRAKER_METADATA_OPERATION:
        _prepare_legacy_file_preimage(preimage, expected_path=spec.moonraker_metadata_3mf.file, paths=paths)
        return
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION and isinstance(preimage, dict):
        _prepare_legacy_file_preimage(preimage.get("dropin"), expected_path=spec.rockchip_root_sync.dropin, paths=paths)
        return
    if operation_id == "qidiclient_static_gifs" and isinstance(preimage, dict):
        _validate_legacy_gif_preimage(preimage, spec=spec, paths=paths, root=root)
        old = Path(preimage["backup_dir"])
        for relative in preimage["replaced"]:
            preimage["files"][relative]["sha256"] = hashlib.sha256((old / relative).read_bytes()).hexdigest()


def _prepare_legacy_file_preimage(preimage: Any, *, expected_path: str, paths: RuntimePaths) -> None:
    if not isinstance(preimage, dict) or preimage.get("path") != expected_path or not preimage.get("exists") or preimage.get("type") != "file":
        return
    backup = Path(str(preimage.get("backup_path", "")))
    managed_root = (paths.printer_data_root / SYSTEM_BACKUP_DIR).resolve()
    try:
        backup.resolve().relative_to(managed_root)
    except (OSError, ValueError) as exc:
        raise StateValidationError("Legacy host file backup is not in the historical managed backup root.") from exc
    if backup.is_symlink() or not backup.is_file():
        raise StateValidationError("Legacy host file backup is not a regular file.")
    preimage["sha256"] = hashlib.sha256(backup.read_bytes()).hexdigest()


def _validate_legacy_gif_preimage(preimage: dict[str, Any], *, spec: SystemOptimizationsSpec | None, paths: RuntimePaths, root: Path) -> None:
    if spec is None:
        raise StateValidationError("Legacy GIF restoration preimage has no manifest specification.")
    required = {"backup_dir", "destination", "replaced", "created", "files", "restart_service"}
    if set(preimage) != required or preimage.get("destination") != spec.qidiclient_static_gifs.destination or preimage.get("restart_service") != spec.qidiclient_static_gifs.restart_service:
        raise StateValidationError("Legacy GIF restoration preimage is invalid.")
    replaced, created, files = preimage["replaced"], preimage["created"], preimage["files"]
    if not isinstance(replaced, list) or not isinstance(created, list) or not isinstance(files, dict) or len(set(replaced)) != len(replaced) or len(set(created)) != len(created) or set(replaced) & set(created) or set(files) != set(replaced):
        raise StateValidationError("Legacy GIF restoration preimage is invalid.")
    old = Path(preimage["backup_dir"])
    destination = _map_path(root, spec.qidiclient_static_gifs.destination)
    try:
        old.resolve().relative_to(destination.resolve())
    except (OSError, ValueError) as exc:
        raise StateValidationError("Legacy GIF backup is outside the historical destination.") from exc
    if old.parent != destination or not old.name.startswith(".gif-backup-") or old.is_symlink() or not old.is_dir():
        raise StateValidationError("Legacy GIF backup location is invalid.")
    for relative in [*replaced, *created]:
        pure = PurePosixPath(relative)
        if not isinstance(relative, str) or pure.is_absolute() or ".." in pure.parts or not pure.parts:
            raise StateValidationError("Legacy GIF restoration entry is invalid.")
    for relative in replaced:
        metadata = files[relative]
        if not isinstance(metadata, dict) or set(metadata) not in ({"mode", "uid", "gid"}, {"mode", "uid", "gid", "sha256"}):
            raise StateValidationError("Legacy GIF metadata is invalid.")
        _validate_file_metadata(metadata)
        source = old / relative
        if source.is_symlink() or not source.is_file():
            raise StateValidationError("Legacy GIF backup is invalid.")
        if "sha256" in metadata and hashlib.sha256(source.read_bytes()).hexdigest() != metadata["sha256"]:
            raise StateValidationError("Legacy GIF backup hash does not match.")


def _materialize_legacy_gif_preimage(preimage: dict[str, Any], *, paths: RuntimePaths) -> Path:
    old = Path(preimage["backup_dir"])
    migration_id = uuid.uuid4().hex
    managed_root = paths.printer_data_root / SYSTEM_BACKUP_DIR
    created_root = managed_root / f"{LEGACY_MIGRATION_PREFIX}{migration_id}"
    new = created_root / "gifs"
    owned = False
    journal = paths.printer_data_root / LEGACY_MIGRATION_JOURNAL
    try:
        managed_root.mkdir(parents=True, exist_ok=True)
        created_root.mkdir(exist_ok=False)
        owned = True
        atomic_write_text(
            created_root / LEGACY_MIGRATION_OWNER,
            json.dumps({"kind": "legacy-system-ledger-gifs", "migration_id": migration_id}, sort_keys=True) + "\n",
            mode=0o600,
            force_mode=True,
        )
        atomic_write_text(
            journal,
            json.dumps(
                {
                    "schema_version": 1,
                    "kind": "legacy-system-ledger-gifs",
                    "migration_id": migration_id,
                    "target": str(created_root),
                },
                sort_keys=True,
            ) + "\n",
            mode=0o600,
            force_mode=True,
        )
        new.mkdir()
        for relative in preimage["replaced"]:
            target = new / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            _copy_backup(old / relative, target)
            if hashlib.sha256(target.read_bytes()).hexdigest() != preimage["files"][relative]["sha256"]:
                raise StateValidationError("Migrated GIF backup hash does not match.")
        _sync_backup_dirs(new, paths)
        preimage["backup_dir"] = str(new)
        return created_root
    except BaseException:
        if owned and created_root.exists() and not created_root.is_symlink():
            shutil.rmtree(created_root)
        atomic_delete(journal)
        raise


def validate_system_ledger(
    ledger: dict[str, Any] | None,
    *,
    manifest: Manifest,
    paths: RuntimePaths,
) -> None:
    """Fail closed before host state can authorize a restoration."""
    if ledger is None:
        return
    if not isinstance(ledger, dict):
        raise StateValidationError("system_ledger must be a mapping.")
    spec = manifest.system_optimizations
    if spec is None:
        raise StateValidationError("system_ledger is not allowed without system optimization metadata.")
    allowed_ledger_fields = {
        "schema_version", "policy", "restore_preimages", "outcomes",
        "committed_transactions", "actions",
    }
    if set(ledger) - allowed_ledger_fields:
        raise StateValidationError("system_ledger contains unknown fields.")
    schema_version = ledger.get("schema_version")
    if schema_version is not None and schema_version != 2:
        raise StateValidationError("system_ledger schema version is invalid.")
    policy = ledger.get("policy")
    if not isinstance(policy, dict) or set(policy) != {"system_optimizations", "ai_detection"}:
        raise StateValidationError("system_ledger policy is invalid.")
    if policy["system_optimizations"] not in {"enabled", "disabled"} or policy["ai_detection"] not in {"disable", "keep_enabled", "unset"}:
        raise StateValidationError("system_ledger policy is invalid.")
    preimages = ledger.get("restore_preimages", {})
    outcomes = ledger.get("outcomes", {})
    if not isinstance(preimages, dict) or not isinstance(outcomes, dict):
        raise StateValidationError("system_ledger restoration records are invalid.")
    allowed = _host_operation_ids(spec)
    if any(not isinstance(operation_id, str) or operation_id not in allowed for operation_id in preimages):
        raise StateValidationError("system_ledger contains an unknown restoration operation.")
    if any(not isinstance(operation_id, str) or operation_id not in allowed for operation_id in outcomes):
        raise StateValidationError("system_ledger contains an unknown operation outcome.")
    for operation_id, preimage in preimages.items():
        _validate_host_preimage(operation_id, preimage, spec=spec, paths=paths)
    for operation_id, outcome in outcomes.items():
        if (
            not isinstance(outcome, dict)
            or not isinstance(outcome.get("status"), str)
            or set(outcome) - {"status", "desired", "postflight", "source", "transaction_id"}
            or ("source" in outcome and not isinstance(outcome["source"], str))
            or ("transaction_id" in outcome and (not isinstance(outcome["transaction_id"], str) or not outcome["transaction_id"]))
        ):
            raise StateValidationError(f"system_ledger outcome is invalid: {operation_id}")
    actions = ledger.get("actions")
    if actions is not None:
        if not isinstance(actions, list):
            raise StateValidationError("system_ledger legacy actions are invalid.")
        for action in actions:
            if not isinstance(action, dict) or action.get("id") not in allowed or set(action) - {"id", "status", "started_at", "completed_at", "preimage", "desired", "postflight", "source", "reconciled", "transaction_id"}:
                raise StateValidationError("system_ledger legacy action is invalid.")
    committed = ledger.get("committed_transactions", {})
    if not isinstance(committed, dict) or any(
        operation_id != ROCKCHIP_ROOT_SYNC_OPERATION
        or not isinstance(transaction_id, str)
        or not transaction_id
        for operation_id, transaction_id in committed.items()
    ):
        raise StateValidationError("system_ledger committed transactions are invalid.")


def _host_operation_ids(spec: SystemOptimizationsSpec) -> frozenset[str]:
    return frozenset(
        {
            "dns",
            "apt_sources",
            "qidiclient_static_gifs",
            MOONRAKER_METADATA_OPERATION,
            moonraker_used_extruders.OPERATION,
            MOONRAKER_CACHE_OPERATION,
            moonraker_klippy_apis.OPERATION,
            moonraker_spoolman.OPERATION,
            moonraker_allowed_services.OPERATION,
            FLUIDD_BOX_OPERATION,
            FLUIDD_SERVICE_WORKER_OPERATION,
            KLIPPER_BOX_OPERATION,
            KLIPPER_PRINT_STATS_OPERATION,
            klipper_chelper.OPERATION,
            qidiclient_firmware_popup.OPERATION,
            restart_on_exit.MOONRAKER_OPERATION,
            restart_on_exit.KLIPPER_OPERATION,
            webcam_id.OPERATION,
            wifi_wait.OPERATION,
            wifi_wait.RULE_OPERATION,
            MOONRAKER_SPEEDUPS_OPERATION,
            moonraker_speedups.PATH_OPERATION,
            moonraker_speedups.KLIPPER_PATH_OPERATION,
            moonraker_fixes.MODULE_OPERATION,
            moonraker_fixes.PATH_OPERATION,
            *service_priority.SERVICES,
            *cpu_tuning.FILES,
            ZRAM_SWAP_OPERATION,
            zram_swap.UNIT_OPERATION,
            cpu_governor.OPERATION,
            adb_usb_only.OPERATION,
            FILAMENT_CONFIG_OPERATION,
            *STATIC_BUILDS,
            KLIPPER_TREE_OPERATION,
            klipper_tree.LAUNCHER_OPERATION,
            klipper_tree.DROPIN_OPERATION,
            remote_screen.UNIT_OPERATION,
            remote_screen.SERVER_OPERATION,
            addons_service.UNIT_OPERATION,
            addons_service.SERVER_OPERATION,
            status_service.UNIT_OPERATION,
            status_service.SERVER_OPERATION,
            boot_screen.PLAYER_OPERATION,
            boot_screen.UNIT_OPERATION,
            vo_screen_service.CHECK_OPERATION,
            vo_screen_service.FALLBACK_UNIT_OPERATION,
            vo_screen_service.UNIT_OPERATION,
            vo_screen_service.QIDI_DROPIN_OPERATION,
            vo_screen_service.BACKLIGHT_RULE_OPERATION,
            box_config.MONITOR_OPERATION,
            box_config.UNIT_OPERATION,
            box_config.RULE_OPERATION,
            auto_update.SERVICE_OPERATION,
            auto_update.TIMER_OPERATION,
            remote_screen.NGINX_OPERATION,
            ROCKCHIP_ROOT_SYNC_OPERATION,
            *(f"service_{service}" for service in spec.services.disable),
            *(f"service_{item.service}" for item in spec.services.optional_disable),
            *adb_usb_only.RETIRED_SERVICE_OPERATIONS,
        }
    )


def _validate_host_preimage(
    operation_id: str,
    preimage: Any,
    *,
    spec: SystemOptimizationsSpec,
    paths: RuntimePaths,
) -> None:
    if not isinstance(preimage, dict):
        raise StateValidationError(f"system_ledger preimage is invalid: {operation_id}")
    if operation_id == "dns":
        files = preimage.get("files")
        expected = (spec.dns.resolv_conf, spec.dns.resolvconf_head, spec.dns.resolvconf_tail)
        if not isinstance(files, list) or len(files) != len(expected):
            raise StateValidationError("DNS restoration preimage is invalid.")
        for item, path in zip(files, expected):
            _validate_host_file_preimage(item, expected_path=path, paths=paths)
        return
    if operation_id == "apt_sources":
        _validate_host_file_preimage(preimage.get("file"), expected_path=spec.apt_sources.file, paths=paths)
        return
    if operation_id in GUARDED_FILE_PATCHES:
        _validate_host_file_preimage(preimage, expected_path=GUARDED_FILE_PATCHES[operation_id].file(spec), paths=paths)
        return
    if operation_id == FILAMENT_CONFIG_OPERATION:
        # The link is only ever created where nothing existed, so restoration is removal.
        if preimage != {"path": spec.fluidd_filament_config.link, "exists": False}:
            raise StateValidationError("QIDI filament config link restoration preimage is invalid.")
        return
    if operation_id == MOONRAKER_METADATA_OPERATION:
        _validate_host_file_preimage(preimage, expected_path=spec.moonraker_metadata_3mf.file, paths=paths)
        return
    if operation_id in STATIC_BUILDS:
        build = STATIC_BUILDS[operation_id]
        if preimage not in (build.preimage, build.update_preimage):
            raise StateValidationError(f"{build.name} build restoration preimage is invalid.")
        return
    if operation_id == KLIPPER_TREE_OPERATION:
        if preimage not in (klipper_tree.PREIMAGE, klipper_tree.UPDATE_PREIMAGE):
            raise StateValidationError("Valve Oil's Klipper restoration preimage is invalid.")
        return
    if operation_id == MOONRAKER_SPEEDUPS_OPERATION:
        if preimage not in (MOONRAKER_SPEEDUPS_PREIMAGE, MOONRAKER_SPEEDUPS_UPDATE_PREIMAGE):
            raise StateValidationError("Moonraker speedups restoration preimage is invalid.")
        return
    if operation_id == ZRAM_SWAP_OPERATION:
        if preimage not in (ZRAM_SWAP_PREIMAGE, ZRAM_SWAP_UPDATE_PREIMAGE):
            raise StateValidationError("Zram swap restoration preimage is invalid.")
        return
    if operation_id.startswith("service_"):
        expected_service = _service_for_operation(operation_id, spec)
        if set(preimage) != {"exists", "enabled", "active", "service"} or preimage.get("service") != expected_service:
            raise StateValidationError("Service restoration preimage is invalid.")
        if not isinstance(preimage["exists"], bool) or not all(isinstance(preimage[key], str) for key in ("enabled", "active")):
            raise StateValidationError("Service restoration preimage is invalid.")
        return
    if operation_id == "qidiclient_static_gifs":
        _validate_gif_preimage(preimage, spec=spec, paths=paths)
        return
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        try:
            _validate_rockchip_restore_preimage(preimage, spec=spec.rockchip_root_sync, paths=paths)
        except SystemOptimizationRecoveryError as exc:
            raise StateValidationError("Rockchip restoration preimage is invalid.") from exc
        return
    raise StateValidationError("Unknown system restoration operation.")


def _validate_host_file_preimage(preimage: Any, *, expected_path: str, paths: RuntimePaths) -> None:
    if not isinstance(preimage, dict) or preimage.get("path") != expected_path or not isinstance(preimage.get("exists"), bool):
        raise StateValidationError("Host file restoration preimage is invalid.")
    if not preimage["exists"]:
        if set(preimage) != {"path", "exists"}:
            raise StateValidationError("Absent host file restoration preimage is invalid.")
        return
    if preimage.get("type") == "symlink":
        if set(preimage) != {"path", "exists", "type", "target"} or not isinstance(preimage.get("target"), str):
            raise StateValidationError("Host symlink restoration preimage is invalid.")
        return
    required = {"path", "exists", "type", "backup_path", "sha256", "mode", "uid", "gid"}
    if set(preimage) != required or preimage.get("type") != "file":
        raise StateValidationError("Host file restoration preimage is invalid.")
    _validate_managed_backup(Path(str(preimage["backup_path"])), str(preimage["sha256"]), paths)
    _validate_file_metadata(preimage)


def _validate_managed_backup(backup: Path, expected_sha256: str, paths: RuntimePaths) -> None:
    """A backup must sit in the managed backup root under a valid hash. One that is missing or no longer matches,
    such as one a power cut emptied, isn't an error: it is never restored (_file_backup_lost)."""
    root = (paths.printer_data_root / SYSTEM_BACKUP_DIR).resolve()
    try:
        backup.resolve().relative_to(root)
    except (OSError, ValueError) as exc:
        raise StateValidationError("Host restoration backup escapes the managed backup root.") from exc
    if not _is_sha256(expected_sha256):
        raise StateValidationError("Host restoration backup is invalid.")


def _file_backup_lost(preimage: dict[str, Any]) -> bool:
    """A file preimage whose backup is missing or no longer holds the recorded file. Its file is left as it is: there
    is nothing trustworthy to put back, and refusing would leave every later run stopped."""
    if not preimage.get("exists") or preimage.get("type") == "symlink":
        return False
    try:
        backup = Path(str(preimage["backup_path"]))
        return backup.is_symlink() or not backup.is_file() or _sha256_file(backup) != preimage.get("sha256")
    except (KeyError, OSError):
        return True


def _validate_file_metadata(preimage: dict[str, Any]) -> None:
    try:
        mode = int(str(preimage["mode"]), 8)
    except (TypeError, ValueError) as exc:
        raise StateValidationError("Host restoration file mode is invalid.") from exc
    if not 0 <= mode <= 0o777 or any(
        not isinstance(preimage[key], int) or isinstance(preimage[key], bool) or preimage[key] < 0
        for key in ("uid", "gid")
    ):
        raise StateValidationError("Host restoration file metadata is invalid.")


def _is_sha256(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _validate_gif_preimage(preimage: dict[str, Any], *, spec: SystemOptimizationsSpec, paths: RuntimePaths) -> None:
    required = {"backup_dir", "destination", "replaced", "created", "files", "restart_service"}
    if set(preimage) != required or preimage.get("destination") != spec.qidiclient_static_gifs.destination or preimage.get("restart_service") != spec.qidiclient_static_gifs.restart_service:
        raise StateValidationError("GIF restoration preimage is invalid.")
    replaced, created, files = preimage["replaced"], preimage["created"], preimage["files"]
    if not isinstance(replaced, list) or not isinstance(created, list) or not isinstance(files, dict):
        raise StateValidationError("GIF restoration preimage is invalid.")
    if len(set(replaced)) != len(replaced) or len(set(created)) != len(created) or set(replaced) & set(created) or set(files) != set(replaced):
        raise StateValidationError("GIF restoration preimage is invalid.")
    backup_dir = Path(str(preimage["backup_dir"]))
    root = (paths.printer_data_root / SYSTEM_BACKUP_DIR).resolve()
    try:
        backup_dir.resolve().relative_to(root)
    except (OSError, ValueError) as exc:
        raise StateValidationError("GIF backup escapes the managed backup root.") from exc
    for relative in [*replaced, *created]:
        pure = PurePosixPath(relative)
        if not isinstance(relative, str) or pure.is_absolute() or ".." in pure.parts or not pure.parts:
            raise StateValidationError("GIF restoration entry is invalid.")
    for relative in replaced:
        metadata = files[relative]
        if not isinstance(metadata, dict) or set(metadata) != {"mode", "uid", "gid", "sha256"}:
            raise StateValidationError("GIF restoration metadata is invalid.")
        _validate_file_metadata({"mode": metadata["mode"], "uid": metadata["uid"], "gid": metadata["gid"]})
        if not _is_sha256(str(metadata["sha256"])):
            raise StateValidationError("GIF restoration metadata is invalid.")
        try:
            (backup_dir / relative).resolve().relative_to(root)
        except (OSError, ValueError) as exc:
            raise StateValidationError("GIF backup escapes the managed backup root.") from exc
        # A backup a power cut damaged isn't an error here: it is never restored (_lost_gif_backups).


def _ledger_with_policy(ledger: dict[str, Any] | None, policy: dict[str, str]) -> dict[str, Any]:
    return _compact_host_ledger(ledger, policy=policy)


def _compact_host_ledger(
    ledger: dict[str, Any] | None,
    *,
    policy: dict[str, str] | None = None,
    actions: list[dict[str, Any]] | None = None,
    restore_preimages: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Migrate legacy action history into one restoration record per operation."""
    prior = ledger if isinstance(ledger, dict) else {}
    preimages = dict(
        restore_preimages
        if restore_preimages is not None
        else prior.get("restore_preimages", {})
        if isinstance(prior.get("restore_preimages"), dict)
        else {}
    )
    historical_actions = actions
    if historical_actions is None:
        candidate = prior.get("actions")
        historical_actions = candidate if isinstance(candidate, list) else []
    outcomes: dict[str, dict[str, Any]] = {}
    prior_outcomes = prior.get("outcomes")
    if isinstance(prior_outcomes, dict):
        outcomes.update({key: value for key, value in prior_outcomes.items() if isinstance(key, str) and isinstance(value, dict)})
    for action in historical_actions:
        if not isinstance(action, dict) or not isinstance(action.get("id"), str):
            continue
        operation_id = action["id"]
        outcomes[operation_id] = {
            "status": str(action.get("status", "unknown")),
            "desired": action.get("desired"),
            "postflight": action.get("postflight"),
            "source": str(action.get("source", "legacy")),
        }
        if isinstance(action.get("transaction_id"), str) and action["transaction_id"]:
            outcomes[operation_id]["transaction_id"] = action["transaction_id"]
    for operation_id in preimages:
        outcomes.setdefault(operation_id, {"status": "legacy_unproven", "source": "legacy"})
    committed = prior.get("committed_transactions")
    committed_transactions = dict(committed) if isinstance(committed, dict) else {}
    for operation_id, outcome in outcomes.items():
        transaction_id = outcome.get("transaction_id")
        if isinstance(transaction_id, str) and transaction_id and outcome.get("status") in {"applied", "reconciled_unowned"}:
            committed_transactions[operation_id] = transaction_id
    selected_policy = policy if policy is not None else prior.get("policy")
    if not isinstance(selected_policy, dict):
        selected_policy = {"system_optimizations": "disabled", "ai_detection": "unset"}
    return {
        "schema_version": 2,
        "policy": dict(selected_policy),
        "restore_preimages": preimages,
        "outcomes": outcomes,
        "committed_transactions": committed_transactions,
    }


def _ledger_commits_transaction(ledger: dict[str, Any], operation_id: str, transaction_id: str) -> bool:
    committed = ledger.get("committed_transactions")
    if isinstance(committed, dict) and committed.get(operation_id) == transaction_id:
        return True
    actions = ledger.get("actions")
    return isinstance(actions, list) and any(
        isinstance(action, dict)
        and action.get("id") == operation_id
        and action.get("transaction_id") == transaction_id
        and action.get("status") in {"applied", "reconciled_unowned"}
        for action in actions
    )


def _replace_system_ledger(state: InstalledState, ledger: dict[str, Any]) -> InstalledState:
    return InstalledState(
        schema_version=state.schema_version,
        package_id=state.package_id,
        package_version=state.package_version,
        runtime_firmware=state.runtime_firmware,
        backup_label=state.backup_label,
        installed_at=state.installed_at,
        managed_tree=state.managed_tree,
        patch_ledger=state.patch_ledger,
        source_patches=state.source_patches,
        system_ledger=ledger,
    )


def _system_root(environ: dict[str, str]) -> Path:
    return Path(environ.get(SYSTEM_ROOT_ENV, "/"))


def _is_fake_root(root: Path) -> bool:
    return root != Path("/")


def _system_root_allowed(*, paths: RuntimePaths, environ: dict[str, str]) -> bool:
    return SYSTEM_ROOT_ENV in environ or paths.printer_data_root == DEFAULT_PRINTER_DATA_ROOT


def _map_path(root: Path, absolute: str) -> Path:
    if not _is_fake_root(root):
        return Path(absolute)
    return root / absolute.lstrip("/")



def _reject_symlink_path(path: Path, *, root: Path) -> None:
    _reject_parent_symlink_path(path, root=root)
    if path.exists() and path.is_symlink():
        raise SystemOptimizationError(f"Refusing to write through symlink: {path}")



def _reject_parent_symlink_path(path: Path, *, root: Path) -> None:
    if not _is_fake_root(root):
        current = Path("/")
        for part in path.parts[1:-1]:
            current = current / part
            if current.is_symlink():
                raise SystemOptimizationError(f"Refusing to write through symlink: {path}")
        return
    root_resolved = root.resolve()
    try:
        path.parent.resolve().relative_to(root_resolved)
    except ValueError as exc:
        raise SystemOptimizationError(f"Path escapes fake system root: {path}") from exc
    current = root
    for part in path.relative_to(root).parts[:-1]:
        current = current / part
        if current.exists() and current.is_symlink():
            raise SystemOptimizationError(f"Refusing to write through symlink: {path}")


def _validate_rockchip_restore_preimage(
    preimage: dict[str, Any],
    *,
    spec: SystemRockchipRootSyncSpec,
    paths: RuntimePaths,
) -> None:
    required = {"classification", "dropin", "desired_dropin", "unit", "mount_options", "marker"}
    if set(preimage) != required or preimage.get("desired_dropin") != spec.dropin_content:
        raise SystemOptimizationRecoveryError("Rockchip restore preimage has an invalid schema.")
    if preimage.get("classification") not in {
        "defective_stock",
        "owned_reconcile",
        "owned_mount_drift",
        "desired_unowned_mount_drift",
    }:
        raise SystemOptimizationRecoveryError("Rockchip restore classification is invalid.")
    dropin = preimage.get("dropin")
    if not isinstance(dropin, dict) or dropin.get("path") != spec.dropin or not isinstance(dropin.get("exists"), bool):
        raise SystemOptimizationRecoveryError("Rockchip restore drop-in preimage is invalid.")
    if dropin["exists"]:
        if dropin.get("type") != "file":
            raise SystemOptimizationRecoveryError("Rockchip restore drop-in type is invalid.")
        backup_value = dropin.get("backup_path")
        if not isinstance(backup_value, str):
            raise SystemOptimizationRecoveryError("Rockchip restore backup path is invalid.")
        backup = Path(backup_value)
        backup_root = (paths.printer_data_root / SYSTEM_BACKUP_DIR).resolve()
        try:
            backup.resolve().relative_to(backup_root)
        except (OSError, ValueError) as exc:
            raise SystemOptimizationRecoveryError("Rockchip restore backup escapes the managed backup root.") from exc
        if backup.is_symlink() or not backup.is_file() or not _is_sha256(str(dropin.get("sha256", ""))):
            raise SystemOptimizationRecoveryError("Rockchip restore backup is missing or unsafe.")
        try:
            if hashlib.sha256(backup.read_bytes()).hexdigest() != dropin["sha256"]:
                raise SystemOptimizationRecoveryError("Rockchip restore backup content is not recognized.")
        except OSError as exc:
            raise SystemOptimizationRecoveryError("Rockchip restore backup could not be read.") from exc
        mode = dropin.get("mode")
        try:
            parsed_mode = int(str(mode), 8)
        except (TypeError, ValueError) as exc:
            raise SystemOptimizationRecoveryError("Rockchip restore mode is invalid.") from exc
        if not 0 <= parsed_mode <= 0o777:
            raise SystemOptimizationRecoveryError("Rockchip restore mode is invalid.")
        if any(not isinstance(dropin.get(key), int) or isinstance(dropin.get(key), bool) or dropin[key] < 0 for key in ("uid", "gid")):
            raise SystemOptimizationRecoveryError("Rockchip restore ownership is invalid.")
    elif set(dropin) != {"path", "exists"}:
        raise SystemOptimizationRecoveryError("Absent Rockchip drop-in preimage contains unexpected fields.")
    options = preimage.get("mount_options")
    if not isinstance(options, list) or not options or any(
        not isinstance(option, str)
        or not option
        or "," in option
        or any(char.isspace() for char in option)
        for option in options
    ):
        raise SystemOptimizationRecoveryError("Rockchip restore mount options are invalid.")
    if not _safe_mount_options(tuple(options)):
        raise SystemOptimizationRecoveryError("Rockchip restore mount options are unsafe.")
    marker = preimage.get("marker")
    if not isinstance(marker, dict) or not isinstance(marker.get("exists"), bool):
        raise SystemOptimizationRecoveryError("Rockchip restore marker preimage is invalid.")
    if marker["exists"]:
        if set(marker) != {"exists", "content", "mode"} or not isinstance(marker.get("content"), str):
            raise SystemOptimizationRecoveryError("Rockchip restore marker content is invalid.")
        try:
            marker_mode = int(str(marker.get("mode")), 8)
        except (TypeError, ValueError) as exc:
            raise SystemOptimizationRecoveryError("Rockchip restore marker mode is invalid.") from exc
        if marker_mode != 0o600:
            raise SystemOptimizationRecoveryError("Rockchip restore marker mode is invalid.")
    elif set(marker) != {"exists"}:
        raise SystemOptimizationRecoveryError("Absent Rockchip marker preimage contains unexpected fields.")


def _write_host_journal(
    paths: RuntimePaths,
    *,
    operation_id: str,
    transaction_id: str,
    phase: str,
    preimage: dict[str, Any],
    preimages: dict[str, Any] | None = None,
    failure: str | None = None,
) -> None:
    payload = {
        "schema_version": 2,
        "operation": operation_id,
        "transaction_id": transaction_id,
        "phase": phase,
        "preimage": preimage,
        "preimages": preimages or {operation_id: preimage},
    }
    if failure is not None:
        # What made the transaction roll back, for the run that finishes the rollback.
        payload["failure"] = failure
    atomic_write_text(paths.printer_data_root / SYSTEM_JOURNAL, json.dumps(payload, sort_keys=True, indent=2) + "\n", mode=0o600, force_mode=True)



# Runs that may try a pending rollback before its journal is set aside: enough for a service that was briefly
# unavailable, not so many that a host QIDI's package changed for good stops every run.
JOURNAL_RECOVERY_ATTEMPTS = 3


def _load_pending_host_journal(path: Path, *, spec: SystemOptimizationsSpec, paths: RuntimePaths) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemOptimizationRecoveryError("System optimization journal is invalid.") from exc
    if not isinstance(payload, dict):
        raise SystemOptimizationRecoveryError("System optimization journal is invalid.")
    operation_id = payload.get("operation")
    transaction_id = payload.get("transaction_id")
    preimages = payload.get("preimages")
    if payload.get("schema_version") == 1:
        preimage = payload.get("preimage")
        preimages = {operation_id: preimage} if isinstance(operation_id, str) and isinstance(preimage, dict) else None
    if (operation_id not in _host_operation_ids(spec) or not isinstance(transaction_id, str) or not transaction_id or payload.get("phase") not in {"apply", "restore", "compensating", "captured"} or not isinstance(preimages, dict) or not preimages or any(key not in _host_operation_ids(spec) or not isinstance(value, dict) for key, value in preimages.items())):
        raise SystemOptimizationRecoveryError("System optimization journal is incomplete.")
    try:
        for key, preimage in preimages.items(): _validate_host_preimage(key, preimage, spec=spec, paths=paths)
    except (StateValidationError, SystemOptimizationRecoveryError) as exc:
        raise SystemOptimizationRecoveryError("System optimization journal is invalid.") from exc
    return payload, preimages


def _set_journal_aside(path: Path, reason: str, reporter) -> None:
    """Keep a journal no run can act on beside where it was, for diagnosis, so it stops no further run."""
    aside = path.with_name(f"{path.name}.set-aside-{_now_for_path()}")
    os.replace(path, aside)
    fsync_directory(path.parent)
    if reporter is not None:
        reporter.line(messages.SYSTEM_PENDING_ROLLBACK_SET_ASIDE.format(reason=reason, path=aside))


def _recover_pending_host_journal(
    *, paths: RuntimePaths, root: Path, sudo_password: str | None, run, ledger: dict[str, Any], spec: SystemOptimizationsSpec, restarts: _ServiceRestarts,
    reporter=None,
) -> tuple[str | None, bool]:
    """Finish a pending transaction; return the failure that left it pending, if recorded, and whether it finished.

    A journal that can't be read or acted on is set aside at once. A rollback that fails is tried again by the next
    runs and set aside after JOURNAL_RECOVERY_ATTEMPTS, leaving the host as it is."""
    path = _journal_path(paths)
    if not path.exists(): return None, False
    try:
        payload, preimages = _load_pending_host_journal(path, spec=spec, paths=paths)
    except SystemOptimizationRecoveryError as exc:
        _set_journal_aside(path, exc.message, reporter)
        return None, False
    failure = payload.get("failure") if isinstance(payload.get("failure"), str) else None
    earlier = f" The run that left it failed with: {failure}" if failure else ""
    # A journal is only cleared by explicit post-state verification, never legacy action text.
    for key in reversed(list(preimages)):
        preimage = preimages[key]
        if _operation_matches_preimage(key, preimage=preimage, spec=spec, paths=paths, root=root, run=run):
            continue
        try:
            _restore_preimage_for_operation(key, preimage, paths=paths, spec=spec, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        except BaseException as exc:
            if not isinstance(exc, Exception):
                raise
            _count_failed_recovery(path, payload, f"Pending host rollback failed: {_failure_text(exc)}", reporter, earlier, ledger, exc)
            return failure, False
        if not _operation_matches_preimage(key, preimage=preimage, spec=spec, paths=paths, root=root, run=run):
            _count_failed_recovery(path, payload, "Pending host rollback could not be verified.", reporter, earlier, ledger, None)
            return failure, False
    atomic_delete(path)
    return failure, True


def _count_failed_recovery(path: Path, payload: dict[str, Any], message: str, reporter, earlier: str, ledger: dict[str, Any], cause) -> None:
    """Record a failed rollback attempt; raise to stop this run, or set the journal aside after the last attempt."""
    attempts = payload.get("recovery_attempts")
    attempts = (attempts if isinstance(attempts, int) and not isinstance(attempts, bool) and attempts > 0 else 0) + 1
    if attempts >= JOURNAL_RECOVERY_ATTEMPTS:
        _set_journal_aside(path, message, reporter)
        return
    atomic_write_text(path, json.dumps({**payload, "recovery_attempts": attempts}, sort_keys=True, indent=2) + "\n", mode=0o600, force_mode=True)
    raise SystemOptimizationRecoveryError(f"{message}{earlier}", ledger) from cause


def _restore_preimage_for_operation(
    operation_id: str,
    preimage: dict[str, Any],
    *,
    paths: RuntimePaths,
    spec: SystemOptimizationsSpec,
    root: Path,
    sudo_password: str | None,
    run,
    restarts: _ServiceRestarts,
) -> None:
    if operation_id == "dns":
        for item in reversed(preimage["files"]):
            _restore_file_preimage(item, paths=paths, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id == "apt_sources":
        _restore_file_preimage(preimage["file"], paths=paths, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id.startswith("service_"):
        _restore_service(preimage, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id == "qidiclient_static_gifs":
        _restore_gifs(preimage, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        return
    if operation_id in GUARDED_FILE_PATCHES:
        _restore_guarded_file_preimage(operation_id, preimage, paths=paths, root=root, sudo_password=sudo_password, run=run, restarts=restarts)
        return
    if operation_id == FILAMENT_CONFIG_OPERATION:
        _restore_filament_config_link(paths, spec)
        return
    if operation_id in STATIC_BUILDS:
        _restore_static_build(operation_id, preimage, root=root)
        return
    if operation_id == KLIPPER_TREE_OPERATION:
        _restore_klipper_tree(preimage, root=root)
        return
    if operation_id == MOONRAKER_SPEEDUPS_OPERATION:
        _restore_moonraker_speedups(preimage, root=root, restarts=restarts)
        return
    if operation_id == ZRAM_SWAP_OPERATION:
        _restore_zram_swap(preimage, root=root, sudo_password=sudo_password, run=run)
        return
    if operation_id == MOONRAKER_METADATA_OPERATION:
        _restore_file_preimage(preimage, paths=paths, root=root, sudo_password=sudo_password, run=run)
        restarts.request(spec.moonraker_metadata_3mf.restart_service)
        return
    if operation_id == ROCKCHIP_ROOT_SYNC_OPERATION:
        _restore_rockchip(
            preimage,
            spec=spec.rockchip_root_sync,
            paths=paths,
            root=root,
            sudo_password=sudo_password,
            run=run,
            require_desired_live=False,
            last_applied_mount_options=None,
        )
        return
    raise SystemOptimizationRecoveryError("System optimization journal operation is invalid.")

def _settle_host_journal(paths: RuntimePaths, rockchip_journal: dict[str, Any] | None) -> None:
    """End an operation's journal, falling back to the Rockchip journal this transaction left pending."""
    if rockchip_journal is None:
        atomic_delete(_journal_path(paths))
    else:
        _write_host_journal(paths, **rockchip_journal)


def _clear_committed_rockchip_journal(paths: RuntimePaths, ledger: dict[str, Any]) -> None:
    path = _journal_path(paths)
    if not path.exists():
        return
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemOptimizationRecoveryError("System optimization journal is invalid after state persistence.") from exc
    if isinstance(payload, dict) and payload.get("operation") == ROCKCHIP_ROOT_SYNC_OPERATION:
        transaction_id = payload.get("transaction_id")
        if not isinstance(transaction_id, str) or not _ledger_commits_transaction(
            ledger, ROCKCHIP_ROOT_SYNC_OPERATION, transaction_id
        ):
            raise SystemOptimizationRecoveryError("Rockchip journal has no matching committed transaction.")
        atomic_delete(path)


def _journal_path(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / SYSTEM_JOURNAL


def _sudo_password(*, reporter, input_stream, environ: dict[str, str], run) -> str:
    return authenticate_sudo(run=run, environ=environ, reporter=reporter, input_stream=input_stream)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_for_path() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
