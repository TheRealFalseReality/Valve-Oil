## 1. Panels

- [ ] 1.1 Measure the visible screen area of the Max 4, Plus 5, and Smart 5 and record it, with each framebuffer's size and orientation, in `openspec/observations/qidi-platform.md`; set the smallest touch target in millimetres from the smallest glass.

## 2. Mockups

Each screen is drawn at 800×480 in VO UI's dark theme, shown at each printer's glass size, and built only after the operator approves it. Record each approval here.

- [ ] 2.1 The frame: navigation rail, top bar, toasts, and confirm dialogs.
- [ ] 2.2 Home between prints.
- [ ] 2.3 Files.
- [ ] 2.4 Print setup: Box slots or the external spool for each filament, the bed mesh, and the polar cooler.
- [ ] 2.5 Print start stages.
- [ ] 2.6 Printing.
- [ ] 2.7 Tune.
- [ ] 2.8 Paused, with continuing from another slot after a runout.
- [ ] 2.9 Finished.
- [ ] 2.10 Box: slots, slot setup, load and unload, and drying.
- [ ] 2.11 Control: move and home, heaters and presets, and fans.
- [ ] 2.12 Settings: the touchscreen (brightness, sleep, the switch), updates and uninstall, and the network with joining Wi-Fi.
- [ ] 2.13 Klipper stopped.
- [ ] 2.14 Sleep.

## 3. Build

- [ ] 3.1 The Rust program's source, its cross-build for `aarch64-unknown-linux-musl` into the installer bundle, and its tests and lints in `scripts/check_changed.py`.
- [ ] 3.2 Moonraker connection, status, the printer model from what Klipper reports, and drawing only where a frame changed; verify the budget on Home and Printing on a printer before building the other screens.
- [ ] 3.3 Each approved screen, with VO UI's commands, guards, and confirmations; verify with tests that each command matches what VO UI sends.

## 4. Choice and lifecycle

- [ ] 4.1 The choice file, both apps' start checks with QIDI's drop-in restart settings, the `vo-screen.service` unit and fallback, the backlight udev rule, and every stop and start of the touchscreen through one helper, as guarded host patches with uninstall restore; the branch of PR #497 at `fa7092c7` has a working version to start from.
- [ ] 4.2 The switch as an installer operation and a status-service endpoint with `blocked_by`, and in VO UI's Settings with en, es, and ru strings.
- [ ] 4.3 The install prompt, `--use-vo-screen`, and `--keep-stock-screen`, and the docs: a VO screen page defining VO screen, VO UI, and VO remote screen, `docs/settings.md`, and `docs/under-the-hood.md`.

## 5. On the printers

- [ ] 5.1 Measure CPU, memory, tap latency, and start time against the budget on a Max 4, a Plus 5, and a Smart 5, idle and during a print.
- [ ] 5.2 Print from the VO screen on each, including pause, runout, cancel, and a Klipper stop.
- [ ] 5.3 Connect and remove a Box with the VO screen on the touchscreen.
- [ ] 5.4 Switch both ways from the VO screen and from VO UI; reboot, update Valve Oil, let an automatic update run, and apply a QIDI firmware update with each app chosen; confirm the chosen app returns each time and never both run.
- [ ] 5.5 Make the VO screen fail to start and confirm QIDI's app takes the screen and VO UI shows why; uninstall and confirm QIDI's app returns.

## 6. Release

- [ ] 6.1 Bump the package version if needed and add the `CHANGELOG.md` section; run `python3 scripts/check_changed.py` and `openspec validate --all --strict`.

## Workflow follow-up

- Archive this change after release.
