## Why

A field Max 4 slipped X and Y on 2026-11-30 after Klipper's main loop was blocked for 0.71 s (the same mechanism as issue #454). Klipper used about 54% of a core for the whole print, against 13% before it, so every busy moment started from a high baseline. The print's QIDI Studio overhang fan setting sent 33,978 `M106` commands, and each one cost about 70 µs on a Mac (an estimated 0.7 ms on the printer). That is mostly Klipper re-parsing the two extended commands the macro emits with Python's `shlex`, plus the blank lines it renders. Every print move also pays for a Valve Oil per-move hook that computes the bed mesh Z it doesn't need, for a mesh QIDI's config never fades, and for speed-only `G1 F` lines that build a move the toolhead then drops.

None of this alone explains a 0.71 s block (PR #458 logs the stacks of the next one), and the slip a block causes belongs to change `harden-xy-against-step-underruns`. Lowering the per-command cost lowers the baseline every block starts from, and the same research found two per-layer console messages and a gap in the cancel cooldown worth fixing with it.

## What Changes

- The part fan's `M106` and `M107` run in Python when Valve Oil's macros are the ones installed, and fall back to the macros for everything else.
- Any part-fan speed command ends the cancel cooldown, including `SET_FAN_SPEED` from Fluidd's and Valve Oil UI's fan sliders. `M106` and `M107` stop writing the cooldown variable on every call.
- `M106` renders no blank lines for the part-fan path, so the macro fallback is cheaper too.
- Klipper parses extended command parameters without `shlex` when they hold no quotes, backslashes, `#`, or `;`. A command a Valve Oil wrapper passes on is parsed only once. Blank lines from macros are skipped before dispatch. Valve Oil's Klipper gets these in its source, and QIDI's Klipper gets them as guarded patches.
- A `G1` with only `F` sets the speed without queuing a move when the toolhead is where G-code last put it.
- The Box chute-exit move hook checks Y before it asks the bed mesh for a position.
- The bed mesh fades out by 10 mm, as a saved setting operators can turn off.
- `SET_PRESSURE_ADVANCE` replies and logs only when it changes a value or is asked for the values. The disabled timelapse's per-layer message stays off unless an operator turns on Fluidd's **Verbose Gcode** switch.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-behavior`: part-fan commands in Python, the cancel cooldown ending on any part-fan command, cheaper command parsing, speed-only moves, bed mesh fade, and quieter per-layer commands.

## Impact

- `installer/klipper/macros/cooling.cfg` and `cancel.cfg` (`M106`, `M107`). The `M106` P3 lines `cooling.path.json` checks stay word for word.
- A new Valve Oil Klipper module for the part-fan commands, listed in `installer/package.yaml` `extra_modules`.
- Valve Oil's Klipper: `klippy/gcode.py`, `klippy/extras/gcode_move.py`, `klippy/kinematics/extruder.py`.
- `installer/klipper/extras/klipper_fixes.py`: guarded patches of the same functions in QIDI's Klipper.
- `installer/klipper/extras/box_flow_recovery.py` (`_ChuteExit`).
- A bed mesh fade setting, its module code, and Settings → Printer in Valve Oil UI.
- `docs/settings.md`, `docs/under-the-hood.md`, `CHANGELOG.md`, and the G-code flow and Klipper module tests.
