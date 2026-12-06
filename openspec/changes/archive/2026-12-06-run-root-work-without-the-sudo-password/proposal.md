## Why

Valve Oil's unattended work that needs root runs as the `qidi` user and sudos with QIDI's public default password. That covers automatic updates, the QIDI firmware update that continues after a restart, **Update now**, **Uninstall**, add-on changes from Valve Oil UI, and the Wi-Fi scan. An operator who changes that password breaks all of them. Operators should be able to change the password and have Valve Oil keep working.

## What Changes

- Valve Oil's unattended runs start as root through `systemd-run`, which QIDI's firmware lets `qidi` use without a password. That firmware rule already gives `qidi` root, so Valve Oil adds no new way to it.
- An installer run started as root keeps a root helper and switches to the printer's user as today. Its privileged steps go to the helper instead of sudo.
- Nothing uses or stores the password for unattended work.
- Valve Oil UI lets the operator change the `qidi` password, asking for the current one first. A password changed over SSH with `passwd` works the same way.
- Installs and updates the operator runs over SSH as `qidi` keep asking for the password as they do today.

## Capabilities

### New Capabilities

- `privileged-operations`: how Valve Oil does work that needs root without the `qidi` password, and the operator changing that password.

### Modified Capabilities

None.

## Impact

- `installer/runtime/bootstrap.py` and `installer/runtime/sudo.py`: the root helper.
- The update check unit and the QIDI firmware update unit run as root, and an update's new installer starts as root.
- `installer/system/vo_status.py` and `installer/system/vo_addons.py`: their runs start through `systemd-run`, and the status service gets the password change.
- `ui/`: a password change in Settings.
- `docs/` (install, Valve Oil UI, troubleshooting) and `CHANGELOG.md`.
