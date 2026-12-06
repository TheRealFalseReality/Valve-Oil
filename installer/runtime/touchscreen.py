"""The touchscreen: which app the operator chose, and every stop, start, and restart of it the package makes.

Two apps can own the touchscreen: QIDI's (qidi-client.service) and the VO screen (vo-screen.service, installed by
vo_screen_service.py). While Valve Oil is installed both stay installed and enabled, and each runs a start check
(installer/system/vo_screen_check.py) that lets only the chosen one start, so any start of the other, from Fluidd's
service control, a QIDI firmware update, or a reboot, is skipped and leaves the running app alone.

The choice is CHOICE_FILE in printer_data, {"use": "valve_oil" | "qidi", "changed_at", "source"}, written whole and
flushed. Without it, or when it can't be read, the VO screen is chosen. The install prompt, --use-vo-screen and
--keep-stock-screen, and the switch (screen_switch.py) write it; nothing else keeps a copy.

The app that should run, chosen_unit, is the VO screen while it is chosen, installed, and hasn't fallen back this boot
(FALLBACK_FILE, written by its OnFailure= unit), and QIDI's app otherwise. Code that stops the touchscreen for a while
stops whichever app runs (stop) and, when it ends, starts the chosen app only when one was running (start). A restart
restarts the chosen app when it runs; an app running that isn't chosen gives way to the chosen one, since restarting it
would stop it and its start check would then skip it, leaving the screen with neither.

Shell code run as root (the install's watcher) starts the touchscreen with START_SHELL, which asks for both apps and
lets the start checks pick one.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

from . import printer_disruption
from .fs_atomic import atomic_delete, atomic_write_text

VO_SCREEN = "vo-screen.service"
QIDI_APP = "qidi-client.service"
# Every touchscreen app, in the order they start; the board flashes stop them in the reverse order.
UNITS = (VO_SCREEN, QIDI_APP)
CHOICE_FILE = ".vo_screen.json"  # in printer_data
VALVE_OIL, QIDI = "valve_oil", "qidi"
CHOICES = (VALVE_OIL, QIDI)
# Who wrote the choice: the install's prompt or flag, VO UI, the VO screen, or the console.
SOURCES = ("install", "ui", "screen", "console")
FALLBACK_FILE = "/run/vo-screen-fallback.json"
# Run as root: start the chosen app. The VO screen's unit may not exist; the start checks pick one of the two.
START_SHELL = f"systemctl start {VO_SCREEN} 2>/dev/null; systemctl start {QIDI_APP}"
RUNNING_STATES = frozenset({"active", "activating", "reloading"})
CHECK_PROGRAM = Path(__file__).resolve().parents[1] / "system/vo_screen_check.py"

Sudo = Callable[[list], subprocess.CompletedProcess]


class TouchscreenError(Exception):
    pass


@lru_cache(maxsize=1)
def check_program():
    """The start check the units run, loaded from the bundle, so the installer decides as systemd will."""
    spec = importlib.util.spec_from_file_location("vo_screen_check", CHECK_PROGRAM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def choice_path(printer_data_root: Path) -> Path:
    return Path(printer_data_root) / CHOICE_FILE


def read_choice(printer_data_root: Path) -> str:
    """The operator's choice; the VO screen when none is recorded or the record can't be read."""
    try:
        data = json.loads(choice_path(printer_data_root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return VALVE_OIL
    use = data.get("use") if isinstance(data, dict) else None
    return use if use in CHOICES else VALVE_OIL


def write_choice(printer_data_root: Path, use: str, source: str) -> None:
    if use not in CHOICES or source not in SOURCES:
        raise ValueError(f"not a touchscreen choice: {use} from {source}")
    record = {"use": use, "changed_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
              "source": source}
    atomic_write_text(choice_path(printer_data_root), json.dumps(record, sort_keys=True) + "\n", mode=0o644)


def remove_choice(printer_data_root: Path) -> None:
    path = choice_path(printer_data_root)
    if path.exists() or path.is_symlink():
        atomic_delete(path)


def system_root(environ=None) -> Path:
    from .auto_update import SYSTEM_ROOT_ENV

    value = (environ or {}).get(SYSTEM_ROOT_ENV)
    return Path(value) if value else Path("/")


def _at(root: Path, path: str) -> Path:
    return Path(root) / path.lstrip("/")


def read_fallback(root: Path = Path("/")) -> dict | None:
    """The VO screen's fallback this boot: {reason, result, exit_status, error, at}, or None."""
    path = _at(root, FALLBACK_FILE)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def installed(root: Path = Path("/")) -> bool:
    """The VO screen's unit and its checked copy are in place."""
    return check_program().installed(str(root))


def chosen_unit(paths, root: Path = Path("/")) -> str:
    """The app that should be on the touchscreen now, as the start checks decide it."""
    if read_choice(paths.printer_data_root) == VALVE_OIL and installed(root) and read_fallback(root) is None:
        return VO_SCREEN
    return QIDI_APP


def running(run, root: Path = Path("/")) -> tuple[str, ...]:
    """The touchscreen apps running now."""
    found = []
    for unit in UNITS:
        if unit == VO_SCREEN and not _at(root, check_program().UNIT_FILE).is_file():
            continue  # not installed, so not running
        try:
            result = run(["systemctl", "show", unit, "--property=ActiveState"], capture_output=True, text=True,
                         timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if (result.stdout or "").strip().split("=", 1)[-1] in RUNNING_STATES:
            found.append(unit)
    return tuple(found)


def stop(paths, *, run, sudo: Sudo, root: Path = Path("/")) -> tuple[str, ...]:
    """Stop whichever touchscreen app runs, for work that needs the screen; the apps that were running.
    TouchscreenError when one wouldn't stop."""
    stopped = []
    for unit in reversed(running(run, root)):
        if sudo(printer_disruption.systemctl(paths, "stop", unit)).returncode:
            raise TouchscreenError(f"Could not stop {unit}.")
        stopped.append(unit)
    return tuple(stopped)


def start(paths, *, sudo: Sudo, root: Path = Path("/"), was_running: Iterable[str] | None = None) -> str | None:
    """Start the chosen app, when an app was running before the work (was_running), or always when that is None.
    Returns the unit started, or None. TouchscreenError when it wouldn't start."""
    if was_running is not None and not tuple(was_running):
        return None
    unit = chosen_unit(paths, root)
    if sudo(["systemctl", "start", unit]).returncode:
        raise TouchscreenError(f"Could not start {unit}.")
    return unit


def restart(paths, *, run, sudo: Sudo, root: Path = Path("/"), units: Iterable[str] = UNITS) -> str | None:
    """Restart the chosen app if it runs and is one of `units`, whose files or connections changed. An app running
    that isn't chosen gives way to the chosen one whatever `units` holds. Nothing starts when no app runs. Returns the
    unit (re)started, or None. TouchscreenError when a command fails."""
    now = running(run, root)
    if not now:
        return None
    chosen = chosen_unit(paths, root)
    others = [unit for unit in now if unit != chosen]
    if not others:
        if chosen not in tuple(units):
            return None
        if sudo(printer_disruption.systemctl(paths, "restart", chosen)).returncode:
            raise TouchscreenError(f"Could not restart {chosen}.")
        return chosen
    for unit in others:
        if sudo(printer_disruption.systemctl(paths, "stop", unit)).returncode:
            raise TouchscreenError(f"Could not stop {unit}.")
    if chosen not in now and sudo(["systemctl", "start", chosen]).returncode:
        raise TouchscreenError(f"Could not start {chosen}.")
    return chosen
