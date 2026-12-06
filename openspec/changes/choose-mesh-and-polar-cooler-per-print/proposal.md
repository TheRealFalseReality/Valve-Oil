## Why

The start print's bed mesh (adaptive or a saved mesh) and the Max 4's polar cooler are printer-wide settings today, set in Settings → Printer and on QIDI's screen. Operators should choose them when they start a print, the way they match a file's filaments to Box slots, without changing what every later print does.

## What Changes

- VO UI's print dialog offers the bed mesh for this print, adaptive or any mesh saved in Klipper by name, and, on printers known to have a polar cooler attached, whether to run it. There is no full-bed option.
- Valve Oil offers the polar cooler only where it knows one is attached. Klipper can't tell today, because the cooler's pin is defined on every Max 4 and Plus 5 whether or not one is plugged in, so the change first checks with a real cooler for anything the printer reports, and otherwise adds a **Polar cooler attached** switch in Settings → Printer, off by default.
- The dialog starts from the printer's settings, and the choice applies only to the print it starts. Prints started from a slicer or another UI, and later prints, keep using the settings.
- The VO screen's print setup offers the same choices through the same Klipper command once this ships.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: the start print uses a bed mesh and polar cooler choice made for that one print, ahead of the printer's settings.

## Impact

- `installer/klipper/`: a command that holds a choice for the next print start of a named file, and the start print's mesh and polar cooler steps reading it first.
- `openspec/contracts/gcode-paths/` start-print contracts and their generated views, per `openspec/contracts/README.md`.
- `ui/`: the print dialog and, if detection isn't possible, the Settings → Printer switch, with en, es, and ru strings.
- `docs/` and `CHANGELOG.md`.
