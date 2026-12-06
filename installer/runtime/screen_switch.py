"""The touchscreen switch: put the app the operator chose, QIDI's or the VO screen, on the touchscreen.

VO UI and the VO screen ask the status service (POST api/screen), which runs this in its own session as
`bootstrap.py screen --use valve_oil|qidi`, as it runs Update now. It refuses while a print is running, paused, or
starting, while another installer run holds the lock, while a QIDI firmware update is pending, and while an unfinished
installer or board operation needs recovery (which keeps the touchscreen stopped on purpose), and refuses the VO screen
while it isn't installed.

It stops the touchscreen app that runs, writes the choice, and starts the chosen app (touchscreen.py). The choice is
replaced whole, so a power cut at any point leaves the old choice or the new one, and the next boot starts the one
recorded: both apps stay enabled, and each one's start check reads the choice. Choosing the VO screen while it has
fallen back to QIDI's app clears the fallback, so it is tried again.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from . import messages, printer_disruption, touchscreen
from .errors import ActivePrintError, InstallerError, LockAcquisitionError, PrinterStateError
from .install_screen import recovery_records
from .locking import acquire
from .safety import FIRMWARE_UPDATE_MARKER
from .sudo import SudoError, authenticate_sudo, run_sudo


class ScreenSwitchRefused(InstallerError):
    def __init__(self, codes: list[str]):
        super().__init__(messages.VO_SCREEN_SWITCH_REFUSED.format(
            reasons="; ".join(messages.VO_SCREEN_SWITCH_BLOCKERS[code] for code in codes)))
        self.codes = codes


def blockers(paths, use: str, *, root: Path) -> list[str]:
    """Why the touchscreen can't be switched to `use` now, read without taking the lock."""
    codes = []
    try:
        printer_disruption.ensure_no_print(paths, action="switch the touchscreen app")
    except ActivePrintError:
        codes.append("printing")
    except PrinterStateError:
        codes.append("printer_state_unknown")
    if (paths.printer_data_root / FIRMWARE_UPDATE_MARKER).exists():
        codes.append("firmware_update_pending")
    if any(record.exists() for record in recovery_records(paths)):
        codes.append("recovery_required")
    if use == touchscreen.VALVE_OIL and not touchscreen.installed(root):
        codes.append("vo_screen_unavailable")
    return codes


def switch(paths, *, use: str, source: str, reporter, environ, input_stream=None, run=subprocess.run) -> str:
    """Switch the touchscreen to `use`; the unit running it afterwards. ScreenSwitchRefused, or InstallerError when
    a step fails, in which case the app that ran is started again."""
    root = touchscreen.system_root(environ)
    try:
        with acquire(paths.lock_path):
            codes = blockers(paths, use, root=root)
            if codes:
                raise ScreenSwitchRefused(codes)
            fallback = touchscreen.read_fallback(root)
            if (touchscreen.read_choice(paths.printer_data_root) == use and fallback is None
                    and touchscreen.running(run, root) == (touchscreen.chosen_unit(paths, root),)):
                return touchscreen.chosen_unit(paths, root)
            password = None if root != Path("/") else authenticate_sudo(run=run, environ=environ, reporter=reporter,
                                                                        input_stream=input_stream)

            def sudo(command):
                return run_sudo(command, run=run, password=password or "", timeout=120)

            touchscreen.stop(paths, run=run, sudo=sudo, root=root)
            try:
                touchscreen.write_choice(paths.printer_data_root, use, source)
                if use == touchscreen.VALVE_OIL:
                    _clear_fallback(root=root, sudo=sudo)
            finally:
                # The choice on disk, new or old, decides which app starts.
                unit = touchscreen.start(paths, sudo=sudo, root=root)
            return unit
    except LockAcquisitionError as exc:
        raise ScreenSwitchRefused(["installer_busy"]) from exc
    except (SudoError, touchscreen.TouchscreenError, OSError) as exc:
        raise InstallerError(messages.VO_SCREEN_SWITCH_FAILED.format(reason=getattr(exc, "message", None) or exc)) from exc


def _clear_fallback(*, root: Path, sudo) -> None:
    """The VO screen is tried again: its fallback record goes, and systemd forgets its failed starts."""
    if root != Path("/"):
        (root / touchscreen.FALLBACK_FILE.lstrip("/")).unlink(missing_ok=True)
    elif sudo(["rm", "-f", touchscreen.FALLBACK_FILE]).returncode:
        raise touchscreen.TouchscreenError("The VO screen's fallback record could not be cleared.")
    sudo(["systemctl", "reset-failed", touchscreen.VO_SCREEN])


def main(*, paths, reporter, use: str, source: str, environ, input_stream=None, run=subprocess.run) -> int:
    try:
        unit = switch(paths, use=use, source=source, reporter=reporter, environ=environ, input_stream=input_stream,
                      run=run)
    except InstallerError as exc:
        reporter.line(exc.message)
        return 1
    reporter.line(messages.VO_SCREEN_SWITCHED[touchscreen.VALVE_OIL if unit == touchscreen.VO_SCREEN
                                              else touchscreen.QIDI])
    return 0
