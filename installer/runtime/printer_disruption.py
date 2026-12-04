"""The commands that would end a print, each built only after Klipper says no print is running.

Stopping or restarting Klipper, Moonraker, or QIDI's touchscreen app, a firmware restart, and a host reboot all end a
print that is running. The installer checks that the printer is idle before it starts and holds its lock so no print
can start (vo_print_guard), but a check made earlier in a run says nothing about the moment a command runs: a step that
skipped the check, a path that ran before it, or a print started where the lock isn't held would lose the print.

So every such command is built by a function here, which first asks Klipper itself, through its API socket rather
than Moonraker (which may be stopped or restarting), whether a print is running, paused, or starting, and raises
ActivePrintError if one is. A Klipper that doesn't serve its socket, or isn't ready, can't be printing. A Klipper that
takes the connection and doesn't answer fails closed. `scripts/check_print_disruption.py` fails on any such command
built elsewhere without an `ensure_no_print` call before it in the same function.
"""
from __future__ import annotations

import os
import re
import urllib.parse
from pathlib import Path

from .errors import ActivePrintError, PrinterStateError
from .safety import print_in_progress

# The services whose stop or restart ends a print: Klipper runs it, and QIDI's touchscreen app restarts Klipper when it
# starts after Moonraker went away.
PRINTER_SERVICES = frozenset({"klipper", "moonraker", "qidi-client"})
# systemctl verbs that never stop a running unit; any other verb, and disable or mask with --now, is treated as a stop.
SAFE_VERBS = frozenset({"start", "enable", "disable", "mask", "unmask", "daemon-reload", "reset-failed", "show",
                        "is-active", "is-enabled", "is-failed", "status", "cat"})
SOCKET_TIMEOUT = 5.0


def ensure_no_print(paths=None, *, action: str, api=None) -> None:
    """Raise ActivePrintError when Klipper is printing, paused, or starting a print; PrinterStateError when a Klipper
    serving its API doesn't answer. `api` is an open closed_loop_firmware.KlipperAPI to ask instead of connecting."""
    from .closed_loop_firmware import KlipperAPI, KlipperError

    if api is not None:
        status = _status(api, KlipperError)
    else:
        status = None
        for path in klipper_sockets(paths):
            if not os.path.lexists(path):
                continue  # Klipper makes its socket as it starts
            client = KlipperAPI(path, timeout=SOCKET_TIMEOUT)
            try:
                client.connect()
            except (FileNotFoundError, NotADirectoryError, ConnectionRefusedError):
                continue  # no Klipper listens there
            except (OSError, KlipperError) as exc:
                # A Klipper took the connection and then didn't answer: it may be printing.
                client.close()
                raise PrinterStateError() from exc
            try:
                status = _status(client, KlipperError)
            finally:
                client.close()
            break
    if status is not None and print_in_progress(status):
        raise ActivePrintError(detail=action)


def _status(api, klipper_error) -> dict | None:
    """Print state objects from a connected Klipper; None when it isn't ready, so can't be printing."""
    try:
        info = api.call("info")
        if not isinstance(info, dict) or info.get("state") != "ready":
            return None
        status = api.query("print_stats", "virtual_sdcard", "pause_resume")
    except klipper_error as exc:
        raise PrinterStateError() from exc
    if (status.get("pause_resume") or {}).get("is_paused") is True:
        status = {**status, "print_stats": {**(status.get("print_stats") or {}), "state": "paused"}}
    return status


def klipper_sockets(paths=None) -> list[Path]:
    """Where a running Klipper may serve its API: each klippy process's `-a`, Moonraker's `klippy_uds_address`, and
    the default under printer_data."""
    printer_data = Path(getattr(paths, "printer_data_root", None) or Path.home() / "printer_data")
    config = Path(getattr(paths, "config_root", None) or printer_data / "config")
    found: list[Path] = []
    try:
        processes = list(Path("/proc").glob("[0-9]*/cmdline"))
    except OSError:
        processes = []
    for cmdline in processes:
        try:
            arguments = [part.decode(errors="replace") for part in cmdline.read_bytes().split(b"\0")]
        except OSError:
            continue
        if not any(os.path.basename(argument) == "klippy.py" for argument in arguments):
            continue
        for index, argument in enumerate(arguments):
            if argument in ("-a", "--api-server") and index + 1 < len(arguments):
                found.append(Path(arguments[index + 1]))
            elif argument.startswith("--api-server="):
                found.append(Path(argument.split("=", 1)[1]))
    try:
        match = re.search(r"^\s*klippy_uds_address\s*[:=]\s*(\S+)",
                          (config / "moonraker.conf").read_text(encoding="utf-8", errors="replace"), re.M)
        if match:
            found.append(Path(os.path.expanduser(match.group(1))))
    except OSError:
        pass
    found.append(printer_data / "comms/klippy.sock")
    return list(dict.fromkeys(found))


def _unit_name(unit: str) -> str:
    return unit.removesuffix(".service")


def stops_a_unit(args) -> bool:
    verb = next((arg for arg in args if not arg.startswith("-")), "")
    return verb not in SAFE_VERBS or (verb in ("disable", "mask") and "--now" in args)


def systemctl(paths, *args: str) -> list[str]:
    """`systemctl` with args; a stop, restart, kill, or reboot of the printer's services checks for a print first."""
    verb = next((arg for arg in args if not arg.startswith("-")), "")
    units = [arg for arg in args if not arg.startswith("-") and arg != verb]
    if stops_a_unit(args) and (not units or any(_unit_name(unit) in PRINTER_SERVICES for unit in units)):
        ensure_no_print(paths, action=" ".join(("systemctl", *args)))
    return ["systemctl", *args]


def reboot(paths) -> list[str]:
    """The host reboot command, once no print is running."""
    return systemctl(paths, "reboot")


def _moonraker_url(moonraker_url: str, path: str) -> str:
    parts = urllib.parse.urlsplit(moonraker_url)
    prefix = parts.path.removesuffix("/printer/objects/query")
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, f"{prefix}{path}", "", ""))


def klipper_restart_url(paths) -> str:
    """Moonraker's service restart, for {"service": "klipper"}, once no print is running."""
    ensure_no_print(paths, action="restart Klipper")
    return _moonraker_url(paths.moonraker_url, "/machine/services/restart")


def firmware_restart_url(paths) -> str:
    """Moonraker's FIRMWARE_RESTART, once no print is running."""
    ensure_no_print(paths, action="FIRMWARE_RESTART")
    return _moonraker_url(paths.moonraker_url, "/printer/firmware_restart")


def firmware_restart_script(api) -> str:
    """The FIRMWARE_RESTART G-code for an open Klipper API socket, once no print is running."""
    ensure_no_print(action="FIRMWARE_RESTART", api=api)
    return "FIRMWARE_RESTART"
