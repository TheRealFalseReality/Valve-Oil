## 0. Polar cooler detection

- [ ] 0.1 With a polar cooler attached to a Max 4 and then removed, compare what the printer reports (Klipper objects and pins, mainboard reports, USB devices, kernel messages), record the result in `openspec/observations/qidi-platform.md`, and settle in `design.md` whether Valve Oil detects the cooler or adds the `vo_polar_cooler_attached` setting.

## 1. Klipper

- [ ] 1.1 Add the one-print hand-off command and module, cleared on use, on another file's start, on print end, cancel, failed start, Klipper restart, and timeout; verify with Klipper module tests.
- [ ] 1.2 Have the start print's mesh and polar cooler steps read the hand-off first, update the start-print path contracts and generated views per `openspec/contracts/README.md`, and verify with the G-code flow harness tests for all three printers.

## 2. VO UI

- [ ] 2.1 Add the mesh and polar cooler choices to the print dialog (en, es, ru), sending the hand-off before the start and showing the polar cooler only when one is known to be attached, plus the Settings → Printer switch if 0.1 found no detection; verify with `ui` tests against the fake Moonraker, including a profile name that needs escaping.
- [ ] 2.2 Document the choices in `docs/` and add the `CHANGELOG.md` line; verify with the docs and changelog checks.

## 3. Hardware

- [ ] 3.1 On a Max 4, start one print with a saved mesh and the polar cooler off, then a slicer print, and confirm the second uses the printer's settings; run `python3 scripts/check_changed.py`.
