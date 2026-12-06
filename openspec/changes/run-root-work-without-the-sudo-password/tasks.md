## 1. Inventory

- [ ] 1.1 Check every supported QIDI firmware (Max 4, Plus 5, Smart 5) for anything that uses the `qidi` password (QIDI's app, scripts, Moonraker's `[machine]` settings, sudoers); record it in `openspec/observations/qidi-platform.md`.

## 2. Root service

- [ ] 2.1 Add the root service, its socket, and its fixed request set, installed and removed as a guarded package service; verify with installer host tests for install, update, and uninstall, and tests that send every request with hostile arguments.
- [ ] 2.2 Download, verify, and unpack releases into root-owned directories, and run installs and uninstall only from there; verify with tests that a changed `~/valve-oil` is never run as root.
- [ ] 2.3 Move automatic updates, the status service's update and uninstall, and the Wi-Fi scan from sudo to the root service, keeping the print checks; verify with tests and `scripts/check_print_disruption.py`.

## 3. Password change

- [ ] 3.1 Add the password change request and its Valve Oil UI form (en, es, ru), checking the current password first; verify with tests that the password never reaches logs, status, or support bundles.
- [ ] 3.2 Document the password change and the root service in `docs/`; verify with the docs check.

## 4. Release

- [ ] 4.1 Test on a Max 4, Plus 5, and Smart 5: change the password, then run an automatic update, **Update now**, the Wi-Fi scan, and uninstall; add the `CHANGELOG.md` section and run `python3 scripts/check_changed.py`.
