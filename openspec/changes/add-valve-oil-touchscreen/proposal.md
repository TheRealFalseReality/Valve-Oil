## Why

QIDI's touchscreen app is closed, and this project can only work around it: patched instructions to stop false notices, a restart button for when it freezes, and reminders about toggles that no longer match the services behind them. It hides Klipper's real error behind an error code and knows nothing about what Valve Oil adds: the faster print start's stages, Box slots matched to a file's filaments, tag reading for other brands, or the calibration tools. A touchscreen app of this project's own can show all of that, in the branding the USB installer's screens introduce.

## What Changes

- Add the VO screen, Valve Oil's touchscreen app, for the Max 4, Plus 5, and Smart 5. It is on by default after install. VO UI is the web UI; VO remote screen is the stream of the physical screen into VO UI and Fluidd. The three names mean those three things everywhere in the code and docs.
- The operator switches the touchscreen between QIDI's app and the VO screen from the VO screen or VO UI. Fluidd and QIDI's app offer no switch. Exactly one of the two apps runs at a time, and the choice holds across reboots, Valve Oil updates and automatic updates, QIDI firmware updates, and power cuts.
- When the VO screen can't run, QIDI's app takes the screen until the next boot, and VO UI says why. The screen is never left blank.
- The VO screen is a UI like VO UI, with the same ownership. It reads and controls the printer only through Moonraker, Klipper commands, and Valve Oil's status service, offers a feature only when the printer reports having it, and uses the same commands, guards, and confirmations as VO UI. Updates, uninstall, the switch, the time zone, and Wi-Fi are status-service actions both UIs call.
- It shows temperatures, loaded filament, and the last print; lists files and starts, pauses, resumes, tunes, and cancels prints; shows the print start as named stages; shows and sets QIDI Box slots; moves the toolhead and sets heaters and fans; shows Klipper's real stop reason with one recovery action; and opens the calibration tools.
- QIDI's app stays on the printer so the switch and uninstall can return the screen to it.
- The one-print mesh and polar cooler choices and continuing after a runout come from `choose-mesh-and-polar-cooler-per-print` and `continue-from-another-slot-after-runout`, built in VO UI first. The VO screen offers them once they ship, and offers no print option VO UI doesn't.
- This ships after three other changes: `take-over-qidi-app-duties` (PR #433), which moves the work QIDI's app does besides drawing into Valve Oil; the release that renames the remote screen's route to `/vo-remote-screen/`; and the VO UI change that adds the system actions above to VO UI and its status service first.

## Capabilities

### New Capabilities

- `valve-oil-screen`: the VO screen, the operator's choice between it and QIDI's app, keeping the screen from going blank, and what the VO screen shows and controls.

### Modified Capabilities

- `installer-lifecycle`: restarts that today name QIDI's touchscreen app start the app the operator chose, and Fluidd's control of QIDI's app leaves the VO screen alone while it is chosen.

## Impact

- A new `installer/system/vo_screen/` package and its `vo-screen.service`, built on the USB installer's drawing and touch code (`installer/runtime/touch_canvas.py`, `touch_ui.py`). The prototype `installer/system/vo_touchscreen.py` from PR #497 is replaced, and `scripts/deploy_touchscreen.sh` and its unit file are removed.
- `installer/runtime/`: the screen choice, both apps' start conditions, the switch operation, the fallback, and every place that stops or starts the touchscreen (install, update, uninstall, QIDI firmware updates, board flashing, the boot animation).
- `installer/system/vo_status.py` and `ui/`: the switch in VO UI and its status-service endpoint.
- `docs/` (a new VO screen page, `settings.md`, `under-the-hood.md`) and `CHANGELOG.md`.
