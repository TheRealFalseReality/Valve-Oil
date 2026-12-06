## 0. Dependencies

- [x] 0.1 `take-over-qidi-app-duties` (PR #433) is merged to `dev`, so stopping `qidi-client` loses no duty; verify with `git log origin/dev` and its archived change.
- [ ] 0.2 The release that renames the remote screen's route to `/vo-remote-screen/` is published; verify the release notes and that `installer/runtime/remote_screen.py` serves the new route.
- [ ] 0.3 PR #503 (update check, Wi-Fi list) is merged, and `choose-mesh-and-polar-cooler-per-print` and `continue-from-another-slot-after-runout` have shipped in VO UI; record the status-service endpoints and Klipper commands the VO screen calls in this file's group 4 tasks.

## 1. Remove the prototype

- [x] 1.1 Delete `installer/system/vo_touchscreen.py`, `installer/system/touchscreen/vo-touchscreen.service`, and `scripts/deploy_touchscreen.sh`, and revert the "earlier package version" ledger fixture change in `installer/tests/host/test_system_optimization_flow.py`; verify `git grep -n vo-touchscreen` finds nothing outside this change and `python3 scripts/check_changed.py` passes.

## 2. Measure the drawing

- [ ] 2.1 Build Home and Printing in `installer/system/vo_screen/` on `touch_canvas`/`touch_ui`, and measure CPU, memory, and touch response during a print on a Max 4, a Plus 5, and a Smart 5; record the numbers in `design.md`.
- [ ] 2.2 Record the Smart 5 panel's size and rotation in `openspec/observations/qidi-platform.md`, and close the open question in `design.md`.

## 3. Screen choice and lifecycle

- [x] 3.1 Add the choice file (`~/printer_data/.vo_screen.json`), the start check both apps run, the `vo-screen.service` unit (as `qidi`, `video`/`input` groups, checked copy under `/usr/local/lib/vo-screen/`, CPU and memory limits), the `qidi-client` drop-in, and the backlight udev rule as guarded host patches with ledger and uninstall restore; verify with installer host tests that install leaves exactly one app enabled to start and uninstall leaves only QIDI's app.
- [x] 3.2 Route every stop and start of the touchscreen through one helper that acts on the chosen app (screen hold and hand-back, the restart after Moonraker, uninstall, QIDI firmware updates and their boot resume, board flashing, the boot animation's end); verify with tests for each path with each app chosen, and that `scripts/check_print_disruption.py` passes.
- [x] 3.3 Add the switch as an installer operation and a status-service endpoint with `blocked_by` (print running, paused, or starting; installer lock; pending QIDI firmware update); verify with status-service and installer tests, including a power cut between stopping one app and starting the other.
- [x] 3.4 Add the switch to VO UI with en, es, and ru strings; verify with `ui` tests and the fake status service.
- [x] 3.5 Add the fallback (`OnFailure=` unit, record under `/run`, `qidi-client` allowed while it exists) and the VO UI warning with the VO screen's last error; verify with tests for a crash loop and an unsupported panel.
- [x] 3.6 Have the installer read the choice instead of the ledger's `policy["touchscreen"]`, write it from the install prompt and `--keep-stock-screen`, reject both flags on uninstall, and restart the VO screen after the bundle settles and after an update rollback; verify with tests for a new install, an update, an automatic update, a change of settings, a USB install, and a failed update.
- [x] 3.7 Document the choice, the switch, the fallback, and USB installs (switch to QIDI's app or uninstall first) in a new `docs/vo-screen.md` that defines VO screen, VO UI, and VO remote screen, and in `docs/under-the-hood.md` and `docs/settings.md`; verify with the docs check in `scripts/check_changed.py`.

## 4. Screens

- [x] 4.1 Moonraker connection and printer model: one connection with thread-safe request ids, subscribing to the fields the screens use, heaters, fans, and tools built from the objects Klipper reports; verify with unit tests against a fake Moonraker for a Max 4, Plus 5, and Smart 5 configuration.
- [x] 4.2 Home, Files, the pre-print screen with VO UI's one-print choices, the print start stages from `print_stats_manager.sub_status`, Printing, Tune, paused with VO UI's runout continue, and finished; verify with tests that each command matches what VO UI sends and that per-print choices leave the saved defaults unchanged.
- [x] 4.3 Box slots, slot setup, load, unload, and drying, using VO UI's filament lists and slot logic; verify a slot set on the screen reads the same in VO UI.
- [x] 4.4 Move, homing, temperatures, fans, and presets with VO UI's guards (moves, motors off, and SAVE_CONFIG refused while printing; cancel and cool-down confirmed) and VO UI's preset shape; verify with tests for each guard and for a VO UI preset with an aux fan.
- [x] 4.5 The Klipper-stopped screen and Settings: updates, update check, uninstall, the switch, and the Wi-Fi list through the status service; display settings in Moonraker's database; verify with tests that the VO screen starts no subprocess.
- [ ] 4.6 Sleep as a static frame that moves at most once a minute, and waking on touch; verify CPU while asleep during a print.
- [ ] 4.8 Calibration tools from VO UI's Tune → Calibrate and Bed mesh, offered only when Klipper has them, with results from Klipper's status; verify with tests that each tool sends VO UI's command.
- [ ] 4.9 The time zone, once VO UI sets it through the status service in its own change; verify the VO screen sends VO UI's request.
- [ ] 4.10 Joining a Wi-Fi network, once `join-wifi-network` ships in VO UI; verify the VO screen sends VO UI's request.
- [ ] 4.7 Document each screen in `docs/vo-screen.md`; verify with the docs check.

## 5. Hardware validation

- [ ] 5.1 Print from the VO screen on a Max 4, a Plus 5, and a Smart 5, including pause, runout, cancel, and a Klipper stop.
- [ ] 5.2 Connect and remove a Box with the VO screen on the touchscreen.
- [ ] 5.3 Switch both ways from the VO screen and from VO UI; reboot, update Valve Oil, let an automatic update run, and apply a QIDI firmware update with each app chosen; confirm the chosen app returns each time and never both run.
- [ ] 5.4 Make the VO screen fail to start and confirm QIDI's app takes the screen and VO UI shows why; uninstall and confirm QIDI's app returns.

## 6. Release

- [ ] 6.1 Bump the package version if needed and add the `CHANGELOG.md` section; run `python3 scripts/check_changed.py` and `openspec validate --all --strict`.

## Workflow follow-up

- Archive this change after release.
