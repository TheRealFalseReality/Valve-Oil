## Why

When a QIDI Box slot runs out mid-print and QIDI's automatic reload finds no matching slot, the print pauses and the operator can only refill that slot or cancel. Often another slot already holds usable filament. Operators should be able to continue the print from it.

## What Changes

- While a print is paused because a Box slot ran out, VO UI shows which slot ran out and suggests a loaded slot holding the same filament.
- The operator can continue from any loaded slot, or load a new spool into the empty slot and continue from it.
- The rest of the print uses the chosen slot for that tool.
- The VO screen offers the same through the same Klipper command once this ships.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: continuing a print paused by a Box slot runout from another loaded slot.

## Impact

- `installer/klipper/`: one Valve Oil command that continues a runout pause from a given slot through QIDI's Box load and Valve Oil's resume.
- `ui/`: the paused print card, with en, es, and ru strings.
- `docs/` and `CHANGELOG.md`.
