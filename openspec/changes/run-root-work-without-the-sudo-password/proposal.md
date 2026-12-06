## Why

Every Valve Oil service that needs root runs as the `qidi` user and sudos with QIDI's public default password: automatic updates, **Update now** and **Uninstall** from Valve Oil UI, and the Wi-Fi scan. An operator who changes that password breaks all of them, and an operator who keeps it leaves root open to anything that runs as `qidi`. Operators should be able to change the password and have Valve Oil keep working.

## What Changes

- Add a small root-owned Valve Oil service that does Valve Oil's unattended privileged work when Valve Oil's status service asks: install a release, uninstall, scan Wi-Fi, and switch the touchscreen app. It runs only code it verified itself, from root-owned copies, and takes only a fixed set of requests.
- Valve Oil's services stop using sudo and the password. Nothing stores the password.
- Valve Oil UI lets the operator change the `qidi` password, asking for the current one first. A password changed over SSH with `passwd` works the same way, since Valve Oil no longer needs it.
- Installs and updates run by the operator over SSH keep asking for the password as they do today.

## Capabilities

### New Capabilities

- `privileged-operations`: how Valve Oil does work that needs root without the `qidi` password, and the operator changing that password.

### Modified Capabilities

None.

## Impact

- A new root service and its unit, installed and removed like the other package services.
- `installer/system/vo_status.py`, `installer/runtime/auto_update.py`, `installer/runtime/sudo.py`, and the Wi-Fi scan: requests go to the root service instead of sudo.
- `ui/`: a password change in Settings.
- `docs/` (install, Valve Oil UI, under-the-hood, security notes) and `CHANGELOG.md`.
