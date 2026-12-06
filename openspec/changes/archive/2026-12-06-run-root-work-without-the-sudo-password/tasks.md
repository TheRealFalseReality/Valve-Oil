## 1. Inventory

- [x] 1.1 Check every supported QIDI firmware (Max 4, Plus 5, Smart 5) for anything that uses the `qidi` password (QIDI's app, scripts, Moonraker's `[machine]` settings, sudoers); record it in `openspec/observations/qidi-platform.md`.

## 2. Root without the password

- [x] 2.1 Add the root helper: `bootstrap.py` started as root forks it before switching to the printer's user, and `sudo.py` sends its commands to it; verify with tests of the helper's commands (input, output, timeouts, stopping, new sessions), `authenticate_sudo` not asking, and runs started as `qidi` still using sudo.
- [x] 2.2 Start unattended runs as root: the update check unit and the QIDI firmware update unit run as root; the status service starts **Update now**, **Uninstall**, and the Wi-Fi scan, and the add-ons service its jobs, through `systemd-run`; an update's new installer starts through the helper; keep the print checks; verify with tests and `scripts/check_print_disruption.py`.

## 3. Password change

- [x] 3.1 Add the password change to the status service and its Valve Oil UI form (en, es, ru), checking the current password first; verify with tests that a wrong current or weak new password changes nothing and that the password never reaches logs, status, or support bundles.
- [x] 3.2 Document the password change and how unattended runs get root in `docs/`; verify with the docs check.

## 4. Release

- [x] 4.1 Test on a Max 4, Plus 5, and Smart 5: change the password, then run an automatic update, **Update now**, an add-on change, the Wi-Fi scan, and uninstall; add the `CHANGELOG.md` section and run `python3 scripts/check_changed.py`.
