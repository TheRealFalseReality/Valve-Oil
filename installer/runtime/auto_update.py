"""The hourly update check and automatic updates.

Every install schedules the check (vo-auto-update.timer and its service), as a guarded host change in
system_optimizations.py, and only uninstall removes it. Each run finds what is waiting for the printer (a newer release,
the release's QIDI firmware update, boards not on their pinned firmware) and publishes it to the status file
(update_check.py). The enrollment marker in printer_data is the only switch: without it a run only checks and
publishes; with it, a run on an idle printer installs the newer release, or starts the waiting firmware update, or
flashes the boards that need it. Switching writes or removes the marker, without sudo, and takes effect at the next
check. An update window (update_window.py) limits the hours an enrolled run acts in; outside it the run only checks and
publishes, and the work waits for the window. A run about to change the printer while the chamber light is off keeps it
off through the Klipper starts that follow.
"""
from __future__ import annotations

import hashlib
import json
import os
import pwd
import re
import shutil
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Callable, Mapping

import yaml

from .box_enablement import (
    SavedVariablePersistenceError,
    maybe_repair_saved_variables,
    verify_pending_saved_variable_expectations,
)
from . import earlier_names, messages, printer_disruption, safety, update_window
from .errors import (
    ActivePrintError,
    FirmwareDetectionError,
    InstallerError,
    KlipperNotReadyError,
    PreflightTargetsError,
    PrinterStateError,
)
from .firmware import detect_firmware, firmware_key, supported_printer
from .fs_atomic import atomic_write_text
from .models import RuntimePaths
from .path_safety import ensure_external_path_has_no_symlink_components
from .postflight import verify_install_postflight
from .process_restart import ProcessRestartError, restart_entries, restart_pending
from .manifest import ManifestValidationError, load_manifest
from .state_file import StateValidationError, load_installed_state
from .naming import (
    has_marker,ARCHIVE_NAME, BUNDLE_ROOT_NAME, CACHE_DIRECTORY, LEGACY_BUNDLE_ROOT_NAME, LEGACY_CACHE_DIRECTORIES,
                     REPOSITORY_URL)
from .sudo import run_installer, run_sudo_ignore_failure as _run_sudo_ignore_failure

DEFAULT_ARCHIVE_URL = f"{REPOSITORY_URL}/releases/latest/download/{ARCHIVE_NAME}"
DEFAULT_CHECKSUM_URL = f"{DEFAULT_ARCHIVE_URL}.sha256"
EXPERIMENTAL_FILE = ".vo_experimental_updates"
DEV_ARCHIVE_NAME = "valve-oil-dev.tar.gz"
DEFAULT_DEV_ARCHIVE_URL = f"{REPOSITORY_URL}/releases/download/prerelease/{DEV_ARCHIVE_NAME}"
DEFAULT_DEV_CHECKSUM_URL = f"{DEFAULT_DEV_ARCHIVE_URL}.sha256"
LOCK_HELD_ENV = "VO_INSTALLER_LOCK_HELD"
# Who asked for an install's QIDI firmware update, as its status-file run kind: "automatic", "update_now", or by default
# "install" (firmware_update.py).
KIND_ENV = "VO_FIRMWARE_UPDATE_KIND"
STATE_FILE = "config/vo_auto_update_state.json"
ENROLLMENT_FILE = ".vo_auto_update_enrolled"
SERVICE_NAME = "vo-auto-update.service"
TIMER_NAME = "vo-auto-update.timer"
SYSTEMD_DIR = Path("/etc/systemd/system")
SYSTEM_ROOT_ENV = "VO_SYSTEM_ROOT"
URL_OVERRIDE_ENVIRONMENT = (
    "VO_AUTO_UPDATE_ARCHIVE_URL",
    "VO_AUTO_UPDATE_CHECKSUM_URL",
    "VO_AUTO_UPDATE_DEV_ARCHIVE_URL",
    "VO_AUTO_UPDATE_DEV_CHECKSUM_URL",
    "VO_INSTALLER_ARCHIVE_URL",
    "VO_INSTALLER_CHECKSUM_URL",
)
# A release bundle is downloaded and unpacked here, in the printer user's home and never /tmp, which QIDI's firmware
# package empties; one directory per run, removed when the run's bundle is in place or the run fails.
STAGING_DIRECTORY = f"{CACHE_DIRECTORY}/auto-update"
STAGING_PREFIX = "run-"
UrlOpenFn = Callable[..., object]
RunFn = Callable[..., subprocess.CompletedProcess]

# ---- the units --------------------------------------------------------------------------------------------------------
# Host changes every install makes (system_optimizations.GUARDED_FILE_PATCHES), like the status service's. They run the
# installed bundle in the printer user's home, which installs keep current (settle_installed_bundle).
SERVICE_OPERATION = "auto_update_service"
TIMER_OPERATION = "auto_update_timer"
SERVICE_FILE = str(SYSTEMD_DIR / SERVICE_NAME)
TIMER_FILE = str(SYSTEMD_DIR / TIMER_NAME)
INSTALLED_BUNDLE = Path("/home/qidi") / BUNDLE_ROOT_NAME
SERVICE_MARKER = "# vo:auto-update-service\n"
TIMER_MARKER = "# vo:auto-update-timer\n"
SERVICE_CONTENT = SERVICE_MARKER + f"""\
# Valve Oil's update check: shows what is waiting, and installs it only when automatic updates are on. Installed by
# Valve Oil.
[Unit]
Description=Valve Oil update check
Wants=network-online.target
After=network-online.target
ConditionPathExists={INSTALLED_BUNDLE}/auto-update.sh

[Service]
Type=oneshot
WorkingDirectory={INSTALLED_BUNDLE}
UnsetEnvironment={' '.join(URL_OVERRIDE_ENVIRONMENT)}
ExecStart={INSTALLED_BUNDLE}/auto-update.sh --run
"""
TIMER_CONTENT = TIMER_MARKER + """\
# Runs Valve Oil's update check 5 minutes after the printer starts or Valve Oil is installed, and then hourly.
# OnActiveSec, not OnBootSec: a timer started later than OnBootSec after boot, with a run recorded from an earlier
# boot, would not run its service again until the next boot. Installed by Valve Oil.
[Unit]
Description=Run Valve Oil's update check hourly

[Timer]
OnActiveSec=5min
OnUnitActiveSec=1h
Persistent=true

[Install]
WantedBy=timers.target
"""
# The units releases up to 26.11.12.2 wrote, without a marker, under their earlier names (earlier_names). An install
# since 26.11.15.1 recorded one as its own unit's preimage, which an uninstall puts back under the current name.
LEGACY_SERVICE = earlier_names.UNMARKED_AUTO_UPDATE_SERVICE
LEGACY_TIMER = earlier_names.UNMARKED_AUTO_UPDATE_TIMER


class UpdateChannel(str, Enum):
    STABLE = "release"
    EXPERIMENTAL = "dev"


class AutoUpdateError(InstallerError):
    pass


class OlderReleaseError(AutoUpdateError):
    """A downloaded bundle older than the installed release, refused before it replaced the installed bundle."""


@dataclass(frozen=True)
class AutoUpdateRunResult:
    action: str
    checksum: str | None = None


def patch_service(current: str) -> str:
    return _patch_unit(current, SERVICE_CONTENT, SERVICE_MARKER, LEGACY_SERVICE, SERVICE_FILE)


def patch_timer(current: str) -> str:
    return _patch_unit(current, TIMER_CONTENT, TIMER_MARKER, LEGACY_TIMER, TIMER_FILE)


def _patch_unit(current: str, desired: str, marker: str, legacy: re.Pattern, name: str) -> str:
    if current == "" or has_marker(current, marker) or legacy.fullmatch(current):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def _ours(text: str, marker: str, legacy: re.Pattern) -> bool:
    return has_marker(text, marker) or legacy.fullmatch(text) is not None


def systemd_dir(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    root = env.get(SYSTEM_ROOT_ENV)
    return Path(root) / "etc/systemd/system" if root else SYSTEMD_DIR


def check_scheduled(environ: dict[str, str] | None = None) -> bool:
    """Whether this package's timer is installed."""
    try:
        return _ours((systemd_dir(environ) / TIMER_NAME).read_text(encoding="utf-8"), TIMER_MARKER, LEGACY_TIMER)
    except OSError:
        return False


def auto_updates_configured(environ: dict[str, str] | None = None) -> bool:
    directory = systemd_dir(environ)
    return (directory / TIMER_NAME).exists() or (directory / SERVICE_NAME).exists()


def adopt_legacy_enrollment(paths: RuntimePaths, environ: dict[str, str] | None = None) -> bool:
    """Before an install replaces them: units an earlier release wrote only when automatic updates were turned on,
    without the enrollment marker it wrote alongside, mean automatic updates are on. Returns True when it enrolled."""
    if auto_update_enrolled(paths):
        return False
    directory = systemd_dir(environ)
    for name in (earlier_names.EARLIER_AUTO_UPDATE_TIMER, TIMER_NAME):
        try:
            if LEGACY_TIMER.fullmatch((directory / name).read_text(encoding="utf-8")):
                _write_enrollment(paths)
                return True
        except OSError:
            continue
    return False


def remove_auto_update_units(*, environ: dict[str, str] | None, run: RunFn, password: str | None) -> None:
    """Uninstall: stop and remove the check's units where the install's own restore left them, such as an earlier
    release's units or a run that found nothing installed. Units this package doesn't recognize are left alone."""
    directory = systemd_dir(environ)
    fake_root = directory != SYSTEMD_DIR
    owned = []
    for name, marker, legacy in ((TIMER_NAME, TIMER_MARKER, LEGACY_TIMER), (SERVICE_NAME, SERVICE_MARKER, LEGACY_SERVICE)):
        try:
            if _ours((directory / name).read_text(encoding="utf-8"), marker, legacy):
                owned.append(name)
        except OSError:
            continue
    if not owned:
        return
    if fake_root:
        for name in owned:
            (directory / name).unlink()
        return
    if TIMER_NAME in owned:
        _run_sudo_ignore_failure(printer_disruption.systemctl(None, "disable", "--now", TIMER_NAME), run=run, password=password or "")
    for name in owned:
        _run_sudo_ignore_failure(["rm", "-f", str(directory / name)], run=run, password=password or "")
    _run_sudo_ignore_failure(["systemctl", "daemon-reload"], run=run, password=password or "")
    _run_sudo_ignore_failure(["systemctl", "reset-failed", *owned], run=run, password=password or "")


def settle_installed_bundle(paths: RuntimePaths, environ: dict[str, str]) -> None:
    """On the printer, make the bundle this install runs from the one the check and "update now" run, in the printer
    user's home, when the install was started from anywhere else, and retire the folder earlier releases used."""
    if environ.get(SYSTEM_ROOT_ENV) or paths.printer_data_root != INSTALLED_BUNDLE.parent / "printer_data":
        return
    home = paths.printer_data_root.parent
    target = home / BUNDLE_ROOT_NAME
    try:
        if paths.bundle_root.resolve() != target.resolve():
            from .bootstrap import copy_bundle

            copy_bundle(paths.bundle_root, target, pwd.getpwuid(os.getuid()))
        retire_legacy_bundle(home)
    except (OSError, KeyError):
        pass


def retire_legacy_bundle(home: Path) -> None:
    """Put a link to ~/valve-oil in place of ~/tltg-optimized-macros, where releases up to 26.11.12.2 installed, so
    commands and units that name the earlier folder run the installed bundle. Called once ~/valve-oil holds this
    install's bundle; a process still running from the earlier folder, such as the install itself when it was started
    there, then reads the same files through the link. The cache folders under their earlier names go too."""
    for name in LEGACY_CACHE_DIRECTORIES:
        cache = home / name
        if cache.is_dir() and not cache.is_symlink():
            shutil.rmtree(cache, ignore_errors=True)
    legacy, target = home / LEGACY_BUNDLE_ROOT_NAME, home / BUNDLE_ROOT_NAME
    if legacy.is_symlink() or not legacy.is_dir() or not (target / "install.sh").is_file():
        return
    retired = legacy.with_name(f".{legacy.name}.{os.getpid()}.retired")
    os.rename(legacy, retired)
    try:
        os.symlink(BUNDLE_ROOT_NAME, legacy)
    except OSError:
        os.rename(retired, legacy)
        raise
    shutil.rmtree(retired, ignore_errors=True)


# ---- the switch -------------------------------------------------------------------------------------------------------


def apply_auto_update_answer(*, paths: RuntimePaths, reporter, answer: bool | None, environ=None) -> None:
    """Turn automatic updates on or off as the operator answered before the run (install_flow.py); None leaves them as
    they are."""
    if answer is None:
        return
    enrolled = auto_update_enrolled(paths)
    if answer and not enrolled:
        enable_auto_updates(paths=paths, reporter=reporter, environ=environ)
    elif not answer and enrolled:
        disable_auto_updates(paths=paths, reporter=reporter, environ=environ)
    elif not answer:
        reporter.line(messages.AUTO_UPDATE_NOT_ENABLED)


def enable_auto_updates(*, paths: RuntimePaths, reporter, environ: dict[str, str] | None = None) -> None:
    _write_enrollment(paths)
    for line in auto_update_status_lines(paths, environ):
        reporter.line(line)


def disable_auto_updates(*, paths: RuntimePaths, reporter, environ: dict[str, str] | None = None) -> None:
    _remove_enrollment(paths)
    for line in auto_update_status_lines(paths, environ):
        reporter.line(line)


def auto_update_status_lines(paths: RuntimePaths, environ: dict[str, str] | None = None) -> list[str]:
    """What is true now: whether automatic updates are on, whether the check is scheduled, and what it last found."""
    from . import valve_oil_status

    lines = [messages.AUTO_UPDATE_ON if auto_update_enrolled(paths) else messages.AUTO_UPDATE_OFF]
    settings = update_window.load_settings(paths)
    if settings.window is None:
        lines.append(f"Update window: any time (timezone {settings.zone_label()}).")
    else:
        lines.append(f"Update window: {settings.window_label()}"
                     + ("" if settings.in_window() else ", outside it now") + ".")
    if not check_scheduled(environ):
        lines.append(messages.AUTO_UPDATE_NOT_SCHEDULED)
    status = valve_oil_status.load_status(paths)
    if status.check.at:
        lines.append(f"Last update check: {status.check.at}"
                     + (f" (failed: {status.check.message})" if status.check.result == "failed" else "") + ".")
        names = {valve_oil_status.RELEASE: "Valve Oil", valve_oil_status.FIRMWARE: "QIDI firmware"}
        for item in status.pending:
            what = (f"{names[item.kind]} {item.version or ''}".strip() if item.kind in names
                    else f"board firmware for {item.board}")
            if item.reinstall:
                what += ", installed again"
            reasons = "; ".join(blocker.message for blocker in item.blocked_by)
            lines.append(f"Waiting: {what}" + (f" (not yet: {reasons})" if reasons else "") + ".")
        if not status.pending and status.check.result == "ok":
            lines.append("Nothing is waiting.")
    return lines


# ---- the check --------------------------------------------------------------------------------------------------------


def run_auto_update_check(
    *,
    paths: RuntimePaths,
    reporter,
    environ: dict[str, str] | None = None,
    urlopen: UrlOpenFn = urllib.request.urlopen,
    run: RunFn = subprocess.run,
    enrolled: bool | None = None,
    recovery_required: bool = False,
    latest: tuple[str, str | None] | AutoUpdateError | None = None,
    act: bool = True,
    **seams,
) -> AutoUpdateRunResult:
    """One update check: publish what is waiting, then, on an enrolled idle printer, do it.

    A printer that is not enrolled is only checked: nothing is installed, reconciled, flashed, stopped, or rebooted,
    and its checksum state records the latest release. With `act` false (a check the operator asked for) an enrolled
    printer is only checked too, publishing why the waiting work hasn't run, and its checksum state is left for its
    next automatic run, which decides from it. `recovery_required` publishes and stops. `seams` reach
    update_check (firmware update start and board tools). `latest` is prefetch_latest_release's answer when the caller
    fetched it before taking the installer lock.
    """
    from . import update_check, valve_oil_status

    env = os.environ if environ is None else environ
    enrolled = auto_update_enrolled(paths) if enrolled is None else enrolled
    if not update_check.installed(paths, enrolled=enrolled):
        reporter.line(messages.AUTO_UPDATE_NOT_INSTALLED)
        return AutoUpdateRunResult(action="not-installed")
    settings = update_window.load_settings(paths)
    in_window = settings.in_window()
    if act and enrolled and not recovery_required and in_window:
        _complete_pending_activation(paths, reporter=reporter, urlopen=urlopen)
    channel = selected_update_channel(paths)
    try:
        if latest is None:
            latest = fetch_latest_release(release_checksum_url(env, channel), urlopen=_release_opener(urlopen))
        if isinstance(latest, AutoUpdateError):
            raise latest
        checksum, latest_version = latest
    except AutoUpdateError:
        reporter.line(messages.AUTO_UPDATE_SKIPPED_CHECKSUM_UNAVAILABLE)
        update_check.publish_failed(paths, enrolled=enrolled, message=messages.AUTO_UPDATE_CHECKSUM_FETCH_FAILED)
        return AutoUpdateRunResult(action="skipped-checksum-unavailable")
    state = _read_state(paths)
    installed_version = installed_release(paths)
    installed_channel = installed_release_channel(paths)
    changed = _release_changed(state, channel=channel, checksum=checksum, latest_version=latest_version,
                               installed_version=installed_version, installed_channel=installed_channel)
    # An enrolled printer's next automatic run decides from what the last check recorded (_release_changed), so a check
    # that only looks records nothing there.
    records = act or not enrolled
    if records:
        record_available_build(paths, checksum, channel)
    refused_version = state.get("refused_version") if state.get("refused_checksum") == checksum else None
    if isinstance(refused_version, str) and version_key(refused_version) is not None:
        # This archive was downloaded and found older than the installed release; discover leaves it out until the
        # feed publishes another archive or the installed release changes.
        latest_version = refused_version
    elif channel == UpdateChannel.EXPERIMENTAL:
        # The prerelease tag is mutable and its .sha256 doesn't name a version. Its verified checksum is its identity.
        latest_version = f"dev-{checksum[:12]}"
    try:
        reconciliation_required = _installation_requires_reconciliation(paths)
    except AutoUpdateError:
        update_check.publish_failed(paths, enrolled=enrolled, message=messages.AUTO_UPDATE_STATE_UNREADABLE)
        raise
    found = update_check.discover(
        paths, enrolled=enrolled, latest_version=latest_version, reconciliation_required=reconciliation_required,
        release_changed=changed,
        source_change=installed_channel is not None and installed_channel != channel.value,
        urlopen=urlopen, recovery_required=recovery_required,
        outside_window=None if in_window else settings.window_label(), **seams)
    update_check.publish(paths, found, urlopen=urlopen)

    if not enrolled:
        write_state(paths, checksum, channel=channel)
        reporter.line(messages.AUTO_UPDATE_CHECKED_NOT_ENROLLED)
        return AutoUpdateRunResult(action="checked", checksum=checksum)
    if not act:
        reporter.line(messages.AUTO_UPDATE_CHECKED_ONLY)
        return AutoUpdateRunResult(action="checked", checksum=checksum)
    if recovery_required:
        return AutoUpdateRunResult(action="recovery-required", checksum=checksum)
    if not in_window:
        reporter.line(messages.AUTO_UPDATE_SKIPPED_OUTSIDE_WINDOW.format(window=settings.window_label()))
        return AutoUpdateRunResult(action="skipped-outside-window", checksum=checksum)

    if found.release_waiting:
        if found.printer_blockers:
            return _skipped(reporter, found, checksum)
        update_window.hold_lights_if_off(paths, urlopen=urlopen)
        # A new build or release, or the current one installed again: drifted installation state.
        updating = changed or found.newer_release
        reporter.line(messages.AUTO_UPDATE_AVAILABLE if updating else messages.AUTO_UPDATE_RECONCILING)
        record = valve_oil_status.begin_run(paths, kind="automatic", step="install",
                                            step_label=f"Installing Valve Oil {found.latest_version or ''}".strip())
        try:
            run_latest_installer(
                paths=paths,
                archive_url=release_archive_url(env, channel),
                expected_checksum=checksum,
                urlopen=urlopen,
                run=run,
                environ={**env, KIND_ENV: "automatic"},
            )
        except OlderReleaseError as exc:
            # Nothing was installed, and run_latest_installer recorded the archive so later checks don't fetch it again.
            valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.FAILED, message=exc.message)
            valve_oil_status.clear_pending(paths, kind=valve_oil_status.RELEASE)
            reporter.line(exc.message)
            return AutoUpdateRunResult(action="skipped-older-release", checksum=checksum)
        except BaseException as exc:
            message = getattr(exc, "message", None) or messages.AUTO_UPDATE_INSTALLER_FAILED
            valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.FAILED, message=message)
            update_check.mark_failed(paths, valve_oil_status.RELEASE, message)
            raise
        write_state(paths, checksum, channel=channel)
        record_installed_build(paths, checksum, channel)
        valve_oil_status.clear_pending(paths, kind=valve_oil_status.RELEASE)
        valve_oil_status.finish_run(paths, record.id, state=valve_oil_status.SUCCEEDED, message=messages.AUTO_UPDATE_COMPLETE)
        reporter.line(messages.AUTO_UPDATE_COMPLETE)
        return AutoUpdateRunResult(action="updated" if updating else "reconciled", checksum=checksum)

    if found.printer_blockers:
        return _skipped(reporter, found, checksum)
    try:
        maybe_repair_saved_variables(paths=paths, reporter=reporter, urlopen=urlopen)
    except SavedVariablePersistenceError:
        reporter.line(messages.AUTO_UPDATE_SKIPPED_UNKNOWN_STATE)
        return AutoUpdateRunResult(action="skipped-unknown-printer-state", checksum=checksum)
    # A hold an earlier run wrote outlasts this one, as for the reboot that run's install scheduled.
    earlier_hold = update_window.lights_hold_path(paths).exists()
    held = update_window.hold_lights_if_off(paths, urlopen=urlopen)
    applied = update_check.apply(paths, found, reporter=reporter, environ=dict(env), urlopen=urlopen, run=run, **seams)
    if applied is None:
        if held and not earlier_hold:
            update_window.release_lights(paths)
        reporter.line(messages.AUTO_UPDATE_ALREADY_CURRENT)
        return AutoUpdateRunResult(action="already-current", checksum=checksum)
    return AutoUpdateRunResult(action=applied, checksum=checksum)


def _release_changed(state: dict[str, object], *, channel: UpdateChannel, checksum: str, latest_version: str | None,
                     installed_version: str | None, installed_channel: str | None) -> bool:
    """Whether the selected feed's archive is another build than the installed one.

    Switching feeds counts as a change; update_check.discover still leaves out a release older than the installed one.
    Without a recorded checksum for the installed build (a manual install, or one an earlier updater recorded over),
    a stable release is compared by version, and a dev build by whether the feed changed since the last check."""
    if installed_channel is not None and installed_channel != channel.value:
        return True
    installed_checksum = state.get("installed_checksum") if state.get("installed_version") == installed_version else None
    if isinstance(installed_checksum, str) and installed_checksum:
        return installed_checksum != checksum
    if channel == UpdateChannel.STABLE and latest_version and installed_version:
        return latest_version != installed_version
    previous = state.get("available_checksum") if state.get("available_channel") == channel.value else None
    if previous is None and channel == UpdateChannel.STABLE:
        previous = state.get("latest_checksum")
    return previous not in (None, checksum)


def _skipped(reporter, found, checksum: str) -> AutoUpdateRunResult:
    if any(blocker.code in ("printing", "heaters_on") for blocker in found.printer_blockers):
        reporter.line(messages.AUTO_UPDATE_SKIPPED_ACTIVE_PRINT)
        return AutoUpdateRunResult(action="skipped-active-print", checksum=checksum)
    if any(blocker.code == "klipper_not_ready" for blocker in found.printer_blockers):
        reporter.line(messages.AUTO_UPDATE_SKIPPED_KLIPPER_NOT_READY)
        return AutoUpdateRunResult(action="skipped-klipper-not-ready", checksum=checksum)
    reporter.line(messages.AUTO_UPDATE_SKIPPED_UNKNOWN_STATE)
    return AutoUpdateRunResult(action="skipped-unknown-printer-state", checksum=checksum)


def _complete_pending_activation(paths: RuntimePaths, *, reporter, urlopen: UrlOpenFn) -> None:
    """Enrolled printers only: finish a Klipper restart an earlier install left pending while the printer was busy."""
    try:
        verify_pending_saved_variable_expectations(paths, urlopen=urlopen, earlier_run_reporter=reporter)
    except SavedVariablePersistenceError as exc:
        raise AutoUpdateError("Pending saved-variable verification could not be verified.") from exc
    if not paths.restart_marker_path.exists():
        return
    try:
        safety.ensure_klipper_ready(paths.moonraker_url, urlopen=urlopen)
    except KlipperNotReadyError:
        # Nothing restarts or updates a Klipper that isn't ready; the update check publishes why it waits.
        reporter.line(messages.AUTO_UPDATE_SKIPPED_KLIPPER_NOT_READY)
        return
    except PrinterStateError:
        pass  # read again below, which fails the check as before
    try:
        manifest = load_manifest(paths.installer_root / "package.yaml")
        safety.ensure_printer_idle(paths.moonraker_url, urlopen=urlopen)
        update_window.hold_lights_if_off(paths, urlopen=urlopen)
        restart_pending(
            paths,
            allowed_entries=restart_entries(manifest),
            urlopen=urlopen,
        )
        verify_pending_saved_variable_expectations(paths, urlopen=urlopen, earlier_run_reporter=reporter)
        reporter.line("Klipper service process restarted and verified.")
    except (
        ActivePrintError,
        PrinterStateError,
        ProcessRestartError,
        ManifestValidationError,
        SavedVariablePersistenceError,
    ) as exc:
        raise AutoUpdateError("Pending Klipper process activation could not be verified.") from exc


# ---- the latest release -----------------------------------------------------------------------------------------------

# GitHub answers releases/latest/download/<asset> with a redirect to releases/download/v<version>/<asset>.
_RELEASE_TAG = re.compile(r"/releases/download/v?(\d+(?:\.\d+)+)/")


class _RecordedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.urls.append(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def release_urlopen(url, timeout=20):
    """urlopen that keeps the redirects it followed, which name the latest release's tag."""
    handler = _RecordedRedirects()
    response = urllib.request.build_opener(handler).open(url, timeout=timeout)
    response.vo_redirects = tuple(handler.urls)
    return response


def _release_opener(urlopen: UrlOpenFn) -> UrlOpenFn:
    return release_urlopen if urlopen is urllib.request.urlopen else urlopen


def fetch_latest_release(checksum_url: str, *, urlopen: UrlOpenFn = release_urlopen) -> tuple[str, str | None]:
    """The latest release's archive checksum, and its version when the download's redirects name it."""
    try:
        with urlopen(checksum_url, timeout=20) as response:
            body = response.read().decode("utf-8", errors="replace")
            geturl = getattr(response, "geturl", None)
            urls = (*getattr(response, "vo_redirects", ()), geturl() if callable(geturl) else "")
    except (OSError, urllib.error.URLError, UnicodeDecodeError) as exc:
        raise AutoUpdateError(messages.AUTO_UPDATE_CHECKSUM_FETCH_FAILED) from exc
    first = body.strip().split()[0] if body.strip() else ""
    if len(first) != 64 or any(char not in "0123456789abcdefABCDEF" for char in first):
        raise AutoUpdateError(messages.AUTO_UPDATE_CHECKSUM_INVALID)
    version = next((match.group(1) for match in map(_RELEASE_TAG.search, (url or "" for url in urls)) if match), None)
    return first.lower(), version


def prefetch_latest_release(environ: Mapping[str, str], *, channel: UpdateChannel = UpdateChannel.STABLE,
                            urlopen: UrlOpenFn = urllib.request.urlopen) -> tuple[str, str | None] | AutoUpdateError:
    """The latest release, or why it couldn't be read, for an update check to fetch before it takes the installer lock.
    An installer run holding the lock stops print starts (vo_print_guard), and the fetch can wait 20 s on the network;
    finding an update while a print starts is harmless, as installing it waits for the lock and an idle printer."""
    try:
        return fetch_latest_release(release_checksum_url(environ, channel), urlopen=_release_opener(urlopen))
    except AutoUpdateError as exc:
        return exc


def fetch_latest_checksum(checksum_url: str, *, urlopen: UrlOpenFn = urllib.request.urlopen) -> str:
    return fetch_latest_release(checksum_url, urlopen=urlopen)[0]


def version_key(version: str | None) -> tuple[int, ...] | None:
    if not version or not re.fullmatch(r"\d+(?:\.\d+)*", version):
        return None
    return tuple(int(part) for part in version.split("."))


def newer_release(latest: str | None, installed: str | None) -> bool:
    latest_key, installed_key = version_key(latest), version_key(installed)
    return latest_key is not None and installed_key is not None and latest_key > installed_key


def older_release(latest: str | None, installed: str | None) -> bool:
    """Whether the latest release is known to be older than the installed one: a release withdrawn after printers
    updated to it, a build newer than any release, or a stable release after leaving dev builds. It isn't installed;
    run_latest_installer refuses it before it replaces the installed bundle."""
    latest_key, installed_key = version_key(latest), version_key(installed)
    return latest_key is not None and installed_key is not None and latest_key < installed_key


# ---- installing a release ---------------------------------------------------------------------------------------------


def staging_root(paths: RuntimePaths) -> Path:
    return paths.printer_data_root.parent / STAGING_DIRECTORY


def run_latest_installer(
    *,
    paths: RuntimePaths,
    archive_url: str,
    expected_checksum: str,
    urlopen: UrlOpenFn,
    run: RunFn,
    environ: dict[str, str],
) -> None:
    """Download, verify, and unpack the latest release under the installer's cache in the printer user's home, put it
    in place of the installed bundle, remove the download, and run the bundled installer noninteractively.

    The cache is outside /tmp, which a QIDI firmware update the installer starts empties. Keep the previous bundle
    until the candidate succeeds, restore it on failure, and remove the staging directory when the run finishes.
    """
    # An install that stopped before it retired the earlier folder leaves the update check running from there.
    if paths.bundle_root.name not in (BUNDLE_ROOT_NAME, LEGACY_BUNDLE_ROOT_NAME):
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
    stage = _new_stage(paths)
    previous_bundle = None
    installed_version = installed_release(paths)
    installed_state = _installed_state_bytes(paths)
    try:
        archive_path = stage / "bundle.tar.gz"
        extract_root = stage / "extract"
        _download_archive(archive_url, archive_path, urlopen=urlopen)
        _verify_archive_checksum(archive_path, expected_checksum)
        _extract_validated_archive(archive_path, extract_root)
        staged_bundle = extract_root / BUNDLE_ROOT_NAME
        if not (staged_bundle / "install.sh").is_file():
            raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
        staged_version = _bundle_version(staged_bundle)
        if older_release(staged_version, installed_version):
            # Its installer would refuse the newer installed state; refuse it here, before the bundle is replaced.
            _record_refused_build(paths, expected_checksum, staged_version)
            raise OlderReleaseError(messages.AUTO_UPDATE_OLDER_RELEASE.format(version=staged_version,
                                                                              installed=installed_version))
        previous_bundle = _replace_bundle(staged_bundle, paths.bundle_root, previous=stage / "previous")
        archive_path.unlink()
        result = run_installer(
            ["/bin/sh", str(paths.bundle_root / "install.sh"), "--yes", "--plain"],
            run=run,
            cwd=str(paths.bundle_root),
            text=True,
            env={**os.environ, **environ, LOCK_HELD_ENV: "1"},
        )
        if result.returncode != 0:
            raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
    except BaseException:
        # Only an installer that failed before it changed the installed state gets the previous bundle back; one that
        # failed after leaves the installed release's own bundle in place for the next check.
        if previous_bundle is not None and _installed_state_bytes(paths) == installed_state:
            _restore_bundle(previous_bundle, paths.bundle_root, failed=stage / "failed")
            # Imported from the restored bundle, this release's own: the VO screen goes back to its copy of it.
            from . import vo_screen_service

            vo_screen_service.settle_app(paths, environ=environ, run=run)
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def _installed_state_bytes(paths: RuntimePaths) -> bytes | None:
    try:
        manifest = load_manifest(paths.installer_root / "package.yaml")
        return (paths.printer_data_root / manifest.state_file).read_bytes()
    except (ManifestValidationError, OSError):
        return None


def _bundle_version(bundle: Path) -> str | None:
    """A downloaded bundle's package version, read without validating its manifest against this (older) runtime."""
    for name, keys in (("RELEASE_METADATA.yaml", ("package_version",)), ("installer/package.yaml", ("package", "version"))):
        try:
            value = yaml.safe_load((bundle / name).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, yaml.YAMLError):
            continue
        for key in keys:
            value = value.get(key) if isinstance(value, dict) else None
        if isinstance(value, str) and version_key(value) is not None:
            return value
    return None


def _new_stage(paths: RuntimePaths) -> Path:
    """A fresh run directory under the cache, after removing what an interrupted run left there."""
    root = staging_root(paths)
    home = paths.printer_data_root.parent
    try:
        ensure_external_path_has_no_symlink_components(root=home, target=root)
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        for leftover in root.iterdir():
            if leftover.name.startswith(STAGING_PREFIX) and not leftover.is_symlink():
                shutil.rmtree(leftover, ignore_errors=True)
        return Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=root))
    except (OSError, InstallerError) as exc:
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED) from exc


def _replace_bundle(staged: Path, bundle_root: Path, *, previous: Path) -> Path | None:
    """Put the staged bundle in place of the installed one in one rename where the kernel can swap two directories;
    otherwise move the old one aside first. The old bundle ends up under the run directory, which is removed."""
    from .qidi_package import exchange_paths

    try:
        if bundle_root.exists() and not bundle_root.is_symlink() and exchange_paths(staged, bundle_root):
            return staged  # the old bundle is at `staged` now
    except OSError:
        pass  # not on the same filesystem
    if bundle_root.exists() or bundle_root.is_symlink():
        shutil.move(str(bundle_root), previous)
    try:
        shutil.move(str(staged), bundle_root)
    except OSError:
        if previous.exists():
            shutil.move(str(previous), bundle_root)
        raise
    return previous if previous.exists() else None


def _restore_bundle(previous: Path, bundle_root: Path, *, failed: Path) -> None:
    """A child installer failed before its caller records success; leave the working bundle in place for recovery."""
    from .qidi_package import exchange_paths

    try:
        if bundle_root.exists() and not bundle_root.is_symlink() and exchange_paths(previous, bundle_root):
            return
    except OSError:
        pass
    if bundle_root.exists() or bundle_root.is_symlink():
        shutil.move(str(bundle_root), failed)
    shutil.move(str(previous), bundle_root)


def _download_archive(archive_url: str, archive_path: Path, *, urlopen: UrlOpenFn) -> None:
    try:
        with urlopen(archive_url, timeout=60) as response, archive_path.open("wb") as handle:
            shutil.copyfileobj(response, handle, 1 << 20)
    except (OSError, urllib.error.URLError) as exc:
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FETCH_FAILED) from exc


def _verify_archive_checksum(archive_path: Path, expected_checksum: str) -> None:
    digest = hashlib.sha256()
    with archive_path.open("rb") as handle:
        while chunk := handle.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest().lower() != expected_checksum.lower():
        raise AutoUpdateError(messages.AUTO_UPDATE_CHECKSUM_INVALID)


def _extract_validated_archive(archive_path: Path, extract_root: Path) -> None:
    extract_root.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            _validate_archive_members(members)
            archive.extractall(extract_root, members=members)
    except (tarfile.TarError, OSError) as exc:
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED) from exc


def _validate_archive_members(members: list[tarfile.TarInfo]) -> None:
    has_install_sh = False
    for member in members:
        path = PurePosixPath(member.name)
        if path.is_absolute() or ".." in path.parts:
            raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
        if not path.parts or path.parts[0] != BUNDLE_ROOT_NAME:
            raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
        if not (member.isfile() or member.isdir()):
            raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)
        if member.name == f"{BUNDLE_ROOT_NAME}/install.sh" and member.isfile():
            has_install_sh = True
    if not has_install_sh:
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED)


def release_checksum_url(environ: Mapping[str, str], channel: UpdateChannel = UpdateChannel.STABLE) -> str:
    if channel == UpdateChannel.EXPERIMENTAL:
        return environ.get("VO_AUTO_UPDATE_DEV_CHECKSUM_URL") or DEFAULT_DEV_CHECKSUM_URL
    return environ.get("VO_AUTO_UPDATE_CHECKSUM_URL") or environ.get("VO_INSTALLER_CHECKSUM_URL") or DEFAULT_CHECKSUM_URL


def release_archive_url(environ: Mapping[str, str], channel: UpdateChannel = UpdateChannel.STABLE) -> str:
    if channel == UpdateChannel.EXPERIMENTAL:
        return environ.get("VO_AUTO_UPDATE_DEV_ARCHIVE_URL") or DEFAULT_DEV_ARCHIVE_URL
    return environ.get("VO_AUTO_UPDATE_ARCHIVE_URL") or environ.get("VO_INSTALLER_ARCHIVE_URL") or DEFAULT_ARCHIVE_URL


def current_user() -> str:
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "qidi")


# ---- state ------------------------------------------------------------------------------------------------------------


def _read_state(paths: RuntimePaths) -> dict[str, object]:
    path = state_path(paths)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def write_state(paths: RuntimePaths, checksum: str, *, channel: str = "release") -> None:
    path = state_path(paths)
    state = _read_state(paths)
    state.update({"latest_checksum": checksum, "latest_channel": UpdateChannel(channel).value})
    atomic_write_text(
        path,
        json.dumps(state, sort_keys=True, indent=2) + "\n",
        mode=0o644,
    )


def remove_state(paths: RuntimePaths) -> None:
    path = state_path(paths)
    try:
        path.unlink()
    except FileNotFoundError:
        return


def _write_enrollment(paths: RuntimePaths) -> None:
    atomic_write_text(enrollment_path(paths), "1\n", mode=0o600)


def _remove_enrollment(paths: RuntimePaths) -> None:
    try:
        enrollment_path(paths).unlink()
    except FileNotFoundError:
        return


def auto_update_enrolled(paths: RuntimePaths) -> bool:
    path = enrollment_path(paths)
    return path.is_file() and not path.is_symlink()


def installed_release(paths: RuntimePaths, manifest=None) -> str | None:
    """The release the installed state records, or None when there is none (never installed, or QIDI's firmware
    package deleted the config folder)."""
    try:
        manifest = manifest or load_manifest(paths.installer_root / "package.yaml")
        state_path_ = paths.printer_data_root / manifest.state_file
        if not state_path_.is_file() or state_path_.is_symlink():
            return None
        return load_installed_state(state_path_).package_version
    except (ManifestValidationError, StateValidationError, OSError):
        return None


def _installation_requires_reconciliation(paths: RuntimePaths) -> bool:
    try:
        manifest = load_manifest(paths.installer_root / "package.yaml")
        detected = detect_firmware(paths.firmware_manifest_path)
    except (ManifestValidationError, FirmwareDetectionError) as exc:
        raise AutoUpdateError(messages.AUTO_UPDATE_INSTALLER_FAILED) from exc

    detected_firmware = firmware_key(manifest, detected)
    installed_state_path = paths.printer_data_root / manifest.state_file
    if not installed_state_path.is_file() or installed_state_path.is_symlink():
        return True
    try:
        installed_state = load_installed_state(installed_state_path)
    except StateValidationError:
        return True
    if (
        installed_state.package_id != manifest.package.id
        or installed_state.package_version != manifest.package.version
        or installed_state.runtime_firmware != detected_firmware
        or supported_printer(manifest, detected) is None
    ):
        return True
    try:
        verify_install_postflight(
            paths=paths,
            manifest=manifest,
            detected_firmware=detected_firmware,
        )
    except PreflightTargetsError:
        return True
    return False


def current_auto_update_checksum(paths: RuntimePaths) -> str | None:
    value = _read_state(paths).get("latest_checksum")
    return value if isinstance(value, str) and len(value) == 64 else None


def experimental_updates(paths: RuntimePaths) -> bool:
    """Independent of checksum state, including older stable installers that replace that state."""
    return (paths.printer_data_root / EXPERIMENTAL_FILE).is_file()


def selected_update_channel(paths: RuntimePaths) -> UpdateChannel:
    return UpdateChannel.EXPERIMENTAL if experimental_updates(paths) else UpdateChannel.STABLE


def set_experimental_updates(paths: RuntimePaths, enabled: bool) -> None:
    path = paths.printer_data_root / EXPERIMENTAL_FILE
    if enabled:
        atomic_write_text(path, "1\n", mode=0o644)
    else:
        path.unlink(missing_ok=True)


def installed_release_channel(paths: RuntimePaths) -> str | None:
    """The installed release's channel, "release" or "dev": as its successful install recorded it, or, when an earlier
    updater wrote over that record, as the bundle in place says for the same version. None when neither says."""
    version = installed_release(paths)
    if version is None:
        return None
    state = _read_state(paths)
    value = state.get("installed_channel") if state.get("installed_version") == version else None
    if value is None:
        metadata = _bundle_metadata(paths, version)
        value = metadata.get("channel")
    return value if isinstance(value, str) and value in {"release", "dev"} else None


def _bundle_metadata(paths: RuntimePaths, version: str | None) -> dict:
    """The installed bundle's RELEASE_METADATA.yaml when it is for `version`; otherwise empty."""
    try:
        metadata = yaml.safe_load((paths.bundle_root / "RELEASE_METADATA.yaml").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, yaml.YAMLError):
        return {}
    if not isinstance(metadata, dict) or version is None or metadata.get("package_version") != version:
        return {}
    return metadata


def _write_state_fields(paths: RuntimePaths, fields: dict[str, object]) -> None:
    state = _read_state(paths)
    state.update(fields)
    atomic_write_text(state_path(paths), json.dumps(state, sort_keys=True, indent=2) + "\n", mode=0o644)


def record_available_build(paths: RuntimePaths, checksum: str, channel: str) -> None:
    try:
        _write_state_fields(paths, {"available_checksum": checksum, "available_channel": str(UpdateChannel(channel).value)})
    except OSError:
        pass  # only shown on the Updates screen; the next check records it again


def _record_refused_build(paths: RuntimePaths, checksum: str, version: str | None) -> None:
    """An archive refused as older than the installed release, so checks don't download it again."""
    try:
        _write_state_fields(paths, {"refused_checksum": checksum, "refused_version": version})
    except OSError:
        pass


def record_installed_build(paths: RuntimePaths, checksum: str | None = None, channel: str | None = None) -> bool:
    """Record the installed build after a successful install: its version, archive checksum when the updater knows it,
    channel, commit, and build id. Best effort: the install has already finished, so a failure here only leaves the
    record out, and readers fall back to the bundle's RELEASE_METADATA.yaml."""
    version = installed_release(paths)
    metadata = _bundle_metadata(paths, version)
    if channel is None:
        channel = metadata.get("channel")
    channel = str(UpdateChannel(channel).value) if channel in {"release", "dev"} else None
    commit, build_id = metadata.get("git_short_sha"), metadata.get("build_id")
    try:
        _write_state_fields(paths, {
            "installed_version": version,
            "installed_checksum": checksum,
            "installed_channel": channel,
            "installed_commit": commit if isinstance(commit, str) and re.fullmatch(r"[0-9a-f]{7,40}", commit) else None,
            "installed_build_id": build_id if isinstance(build_id, str) and re.fullmatch(r"[A-Za-z0-9._+-]{1,128}", build_id) else None,
        })
    except OSError:
        return False
    return True


def state_path(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / STATE_FILE


def enrollment_path(paths: RuntimePaths) -> Path:
    return paths.printer_data_root / ENROLLMENT_FILE
