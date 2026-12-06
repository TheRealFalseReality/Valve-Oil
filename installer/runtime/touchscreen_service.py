"""Valve Oil's native touchscreen service: runs vo_touchscreen.py on /dev/fb0 in place of QIDI's app.

Enabled by default on install, with an opt-out (--keep-stock-screen or the install prompt) that leaves QIDI's
touchscreen app untouched or restores it. The unit runs from the installed bundle (/home/qidi/valve-oil), so updates
and automatic updates keep the touchscreen in step with Valve Oil automatically.
"""
from __future__ import annotations

from pathlib import Path

from .auto_update import INSTALLED_BUNDLE
from .errors import InstallerError
from .naming import has_marker

UNIT_OPERATION = "touchscreen_unit"
DROPIN_OPERATION = "touchscreen_qidi_dropin"
UNIT = "vo-touchscreen.service"
UNIT_FILE = f"/etc/systemd/system/{UNIT}"
QIDI_DROPIN_FILE = "/etc/systemd/system/qidi-client.service.d/vo-touchscreen-disabled.conf"
APP_FILE = f"{INSTALLED_BUNDLE}/installer/system/vo_touchscreen.py"
APP_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_touchscreen.py"

UNIT_MARKER = "# vo:touchscreen-unit\n"
DROPIN_MARKER = "# vo:touchscreen-disable-qidi-client\n"

UNIT_CONTENT = UNIT_MARKER + f"""\
# Runs the native Valve Oil touchscreen app on /dev/fb0 in place of qidi-client. Installed by Valve Oil.
[Unit]
Description=Valve Oil touchscreen
After=moonraker.service network.target
Conflicts=qidi-client.service
ConditionPathExists={APP_FILE}

[Service]
Type=simple
WorkingDirectory={INSTALLED_BUNDLE}
Environment="MALLOC_TRIM_THRESHOLD_=65536"
Environment="MALLOC_ARENA_MAX=2"
Environment="PYTHONUNBUFFERED=1"
ExecStart=/home/qidi/moonraker-env/bin/python3 -m installer.system.vo_touchscreen --moonraker http://127.0.0.1:7125
Restart=always
RestartSec=3
# Off Klipper's CPUs (1 2) and behind print-critical services.
Nice=10
CPUAffinity=0 3
CPUQuota=90%
MemoryMax=128M

[Install]
WantedBy=multi-user.target
"""

DROPIN_CONTENT = DROPIN_MARKER + f"""\
# Prevents qidi-client from running while Valve Oil touchscreen is installed.
[Unit]
ConditionPathExists=!{UNIT_FILE}
"""


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_unit(current: str) -> str:
    if not APP_PAYLOAD.is_file():
        raise InstallerError(f"Valve Oil touchscreen app is missing from the package: {APP_PAYLOAD}")
    return _patch_created(current, UNIT_CONTENT, UNIT_MARKER, UNIT_FILE)


def patch_qidi_dropin(current: str) -> str:
    return _patch_created(current, DROPIN_CONTENT, DROPIN_MARKER, QIDI_DROPIN_FILE)
