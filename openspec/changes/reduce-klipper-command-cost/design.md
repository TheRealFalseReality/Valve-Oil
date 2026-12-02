## Context

The numbers below come from benchmarks on a Mac with the repository's own `klippy` modules, Valve Oil's macros parsed by Klipper's config reader, and the field print's G-code (640,566 commands over 285 layers). Printer figures assume Python on the printer is about 10× slower than the Mac. That factor is a guess, and nothing here was timed on a printer. The benchmark scripts are kept outside the repository (`/tmp/m106_bench`, `/tmp/macro_overhead`, `/tmp/m106bench`, `/tmp/hotpath_survey` on the developer's machine).

Where one part-fan `M106 S<n>` spends its 70 µs on the Mac:

| Part | µs |
|---|---|
| Parsing the emitted `SET_GCODE_VARIABLE` (mostly `shlex`) and running it | 26.0 |
| Parsing the emitted `SET_FAN_SPEED` (mostly `shlex`) and running it | 20.1 |
| 13 rendered blank lines, each dispatched to `cmd_default` | 11.5 |
| Jinja render, context, and the top-level line | 7.6 |
| Fan work after the lookahead | 1.5 |

Per print, on the field G-code:

| Change | Mac µs per call, before → after | Printer s per print (est.) |
|---|---|---|
| Part-fan `M106` in Python | 70 → 2.5 | ~23 |
| `SET_GCODE_VARIABLE` gone from `M106` (macro fallback) | 70 → 43 | ~10 |
| `M106` blank lines trimmed (macro fallback) | 43 → 34 | ~4 |
| `shlex` fast path and parse once | 34 → 17 for the macro; `SET_VELOCITY_LIMIT` 16.4 → 4.8; an `EXCLUDE_OBJECT` pair 26.6 → 3.7 | ~13 with the macro |
| Blank lines skipped before dispatch | 0.9 → ~0.1 per blank line | ~1 |
| `_ChuteExit` checks Y first | 2.1 → ~0.1 per move | ~12 |
| Speed-only `G1 F` returns early | 11.3 → 1.95 on 55,565 lines | ~5 |
| Bed mesh fade by 10 mm | 5.2 per move above 10 mm → close to 0 | up to ~31 on a tall print |

The `M106` rows overlap. With the Python path the macro rows only matter for commands the fast path passes to the macro.

Measured on the test Max 4 (2026-12-01, Valve Oil's Klipper, nothing moved). Python there is about 75–100× slower than on the Mac, not 10×: the same full batch run took 9.5 s of CPU on the Mac and 914 s on the printer, and `M106` cost 70 µs against 5.3 ms. Per command, through Moonraker on the idle printer, with idle CPU taken off:

| Command | 26.11.28.1 | This change |
|---|---|---|
| `M106 S<n>` | 5,296 µs | 613 µs |
| `M107` | 4,288 µs | 497 µs |
| `SET_FAN_SPEED FAN=cooling_fan` | 1,404 µs | 947 µs |
| `SET_PRESSURE_ADVANCE`, same values | 5,680 µs | 1,089 µs |

The field print's 33,978 `M106` drop from about 180 s to about 21 s. The whole field print in Klipper's batch mode on the printer's CPU (moves, parsing, and step generation, without the Valve Oil macros) took 914 s of CPU before, 864 s with this change, and 686 s with this change and fade by 10 mm. Fade is the largest single saving, about 177 s.

## Goals / Non-Goals

**Goals:**
- Lower the main-thread cost of the commands a print streams, without changing what any command does.
- Keep every saving working on both Valve Oil's Klipper and QIDI's Klipper, and skip a patch cleanly when QIDI's code differs.
- Close the fan-slider gap in the cancel cooldown.

**Non-Goals:**
- Finding the 0.71 s block. PR #458's stack logging does that.
- Keeping a stall from slipping X and Y (step lead, underrun detection, garbage collection during motion). Change `harden-xy-against-step-underruns` covers those. This change only lowers the load every stall starts from.
- Motion planning and step generation, which the field log suggests are most of the 54%, but which were not measured.
- `SET_GCODE_VARIABLE`'s own parsing cost (`ast.literal_eval`, `json.dumps`, the dict copy). After this change no hot command emits it.

## Decisions

### Part-fan `M106` and `M107` in Python, in front of the macros

A new Valve Oil module wraps the `M106` and `M107` handlers at `klippy:ready`, the same handler-wrap pattern as `velocity_limit.py` and `print_guard.py`. It goes ahead only when the handler is `gcode_macro M106`'s (or `M107`'s) own and the macro text matches the text Valve Oil ships, by hash, as `klipper_fixes.py` checks its originals. Otherwise it logs why and leaves the macros alone. An operator's own `[gcode_macro M106]` therefore keeps working. It also stands down when `SET_FAN_SPEED` isn't Klipper's own registration, fan_generic's mux command inside Klipper's parameter lambda. Every handler `register_command` and `register_mux_command` make runs the one lambda code object each method holds, so the check compares code objects and accepts no wrapper of any shape. A `[gcode_macro SET_FAN_SPEED]` with `rename_existing`, or another module's wrapper, saw every part fan `M106` and `M107` through the macros' `SET_FAN_SPEED`, and keeps seeing them. Each fast `M106` and `M107` also checks that `SET_FAN_SPEED` is still the handler seen at `klippy:ready`, so a wrapper added later gets the macros again.

The fast path handles only:
- `M106` with no `P` or `P0` and an `S` that is a plain number, when `fan_generic cooling_fan` exists. It sets the fan to `S/255`, clamped as the macro's `SET_FAN_SPEED` is, and ends the cancel cooldown.
- `M107` with no parameters. While the cooldown is holding it does nothing, as the macro does. Otherwise it turns the part fan off and ends the cooldown.

Everything else goes to the macro unchanged, including `M106` with no `S`, `P2`, `P3`, `P4`, and any `S` that is not a plain number, because Jinja's `|float` turns text like `Sabc` into 0 and that behaviour stays in one place.

The macros stay the documented behaviour, so `cooling.path.json`, the Valve Oil UI's `M106 P3` exhaust button, and the flow tests keep their meaning. The module is not part of `klipper_fixes.py`, which returns early on Valve Oil's Klipper.

A test runs the same command list with and without the module and expects the same fan speeds, cooldown state, and console output. The flow-test stand-in fan needs `set_speed_from_command`, and `part_fan_at_wipes` (`test_box_flows.py`) reads the stand-in fan instead of `SET_FAN_SPEED` lines.

Alternative considered: replacing `M106` with a Python command outright. That fails Klipper start when any `[gcode_macro M106]` exists, breaks the contract's `source_macro`, and the Valve Oil UI only sends `M106 P3` when the macro exists.

### Any part-fan speed command ends the cancel cooldown

Today only `M106` and `M107` end the cooldown, by writing `_VO_CANCEL_COOLDOWN.active` on every call. Fluidd's and Valve Oil UI's fan sliders send `SET_FAN_SPEED FAN=cooling_fan`, so a slider change during the cooldown can be turned off again before the nozzle reaches 170 °C. That contradicts the spec's "an operator fan command keeps the fan where it set it".

The same module wraps `SET_FAN_SPEED`'s entry for `cooling_fan`. When the cooldown is active, it sets `active` to 0 the way `SET_GCODE_VARIABLE` does (a new variables dict), then runs the original. `M106` and `M107` reach the fan through that command or through the fast path, so both drop their `SET_GCODE_VARIABLE` line. The cooldown macro itself sends `M106 S255` and sets `active` to 1 afterwards, and the cooldown check ends it with `M107`, so its behaviour is unchanged.

The rule is "any part-fan command ends it", with no attempt to tell an operator's command from a macro's. That is what `M106` and `M107` already do. A task checks every Valve Oil caller that sets the part fan while a cooldown can be active, the Box wipe hold in particular, and keeps today's outcome for each.

Every Valve Oil macro and module that sets the part fan uses `M106` or `M107`, which ended the cooldown already, except `vo_box_flow_recovery`'s wipe hold, which sends `SET_FAN_SPEED FAN=cooling_fan` around each chute wipe and when it puts the fan back. After a cancel, a heated Box unload's hold would then end the cancel's cooldown and put the fan back to the cooldown's full speed, with nothing left to turn it off. The hold's own fan changes run inside `vo_part_fan.keep_cooldown()`, so they leave the cooldown as before. A flow test covers it.

Alternative considered: dropping the variable and having the cooldown check turn the fan off only if it's still at full. It can't tell an operator's `M106 S255` from its own, and QIDI's fan reports the applied speed where Valve Oil's reports the requested one.

### Blank lines in `M106`

The part-fan branch renders no blank line, and the other branches render fewer. Each command stays on its own line. `{%-` on both sides can glue two commands together (the P2 branch, for example), so trimming is per tag and a flow test checks the rendered text. The P3 lines `cooling.path.json` requires stay word for word, so the contract and its generated views don't change.

### Extended parameters without `shlex`

`_get_extended_params` builds a pure-Python `shlex` tokenizer for every extended command, about 16–20 µs each on the Mac. When the parameter text holds none of `'`, `"`, `\`, `#`, or `;`, splitting on runs of space, tab, CR, and LF gives the same tokens as `shlex`. That split matched `shlex` on about 670,000 strings, including every string up to 5 characters from a 12-character set. Other text still goes to `shlex`. The split uses those four characters and not `str.split()`, which also splits on Unicode whitespace that `shlex` keeps.

The parsed parameters are marked on the command, and a later `_get_extended_params` on the same command returns at once. A Valve Oil wrapper's "original" from `register_command(name, None)` is already the parsing wrapper, so `SET_VELOCITY_LIMIT`, the `EXCLUDE_OBJECT_*` wrappers, and others parse twice today. A wrapper that builds a new command parses it as before.

QIDI's `_get_extended_params` is a regex plus `shlex.split`, already without comment handling, so its fast path needs only the quote and backslash check. It is a guarded `_replace` in `klipper_fixes.py`. `register_command` looks the method up on each call, so the patch reaches commands registered before it.

### Blank lines skipped before dispatch

In `_process_commands`, a line that is empty after `strip()` is skipped when `need_ack` is false and the printer is ready. That is exactly what `cmd_default` does with it today. Nothing can register `''` as a command, and the conditions keep the "not ready" error and the serial `ok` unchanged. No module or QIDI `.so` overrides `cmd_default` or `_process_commands`, and `vo_cancel_probing`'s wrapper is added at connect, after a class patch. QIDI's `_process_commands` differs from v0.14, so it gets its own guarded `_replace`.

### Speed-only `G1`

A `G1` with no axis word today runs the whole transform chain and builds a zero-length move the toolhead drops. It also moves the toolhead back to G-code's position if something moved it without resetting `gcode_move`. That matters when the next command is `G1 E`, which would otherwise carry the travel with it.

So `gcode_move` keeps G-code's position and the toolhead's commanded position after each `G0`/`G1` it sends. A `G0`/`G1` with no axis word sets the speed and returns early only when both still equal those copies, since `G92`, `SET_GCODE_OFFSET`, and `RESTORE_GCODE_STATE` can change G-code's position without a move. Otherwise it runs as today. QIDI's small-extrusion accumulator (`SET_EXTRUDER_ENABLE`, which QIDI's `virtual_sdcard` turns on around outer walls for fuzzy skin in extrusion mode) drops a whole move, XY included, when its extrusion is under `e_d`, and a move with no extrusion resets it. So a `G0`/`G1` sent while it's on records nothing, and a speed-only one while it's on runs as today. On QIDI's Klipper `gcode_move` is loaded before `vo_klipper_fixes`, so the patch also re-registers `G0` and `G1` when they are still QIDI's own bound method.

What each transform does with a speed-only move (task 1.3). `bed_mesh` moves from its last position to the same point, a move of no length. `exclude_object` does depend on them. Once a part is cancelled, the move after `EXCLUDE_OBJECT_START` or `EXCLUDE_OBJECT_END` enters or leaves it, and leaving sets the retract compensation (`extruder_adj`) from the positions at that move. When a speed-only `G1` was that move, skipping it took the next travel along another path and retracted 0.6 mm where it had retracted 0.8 mm (a review's batch-mode reproduction). So a speed-only `G1` is only skipped while `exclude_object`'s transform isn't loaded. It loads when the first part is cancelled and stays until the next print, even if every part is un-cancelled, because its offsets stay too. A speed-only `G1` also goes through once after `reset_last_position()`, which reads the position back through the transforms (`BED_MESH_OFFSET`, a mesh load, `ACTIVATE_EXTRUDER`). Klipper's `z_thermal_adjust` picks up a temperature change there and applies it on the next move, which a review showed the skipped `G1 F` no longer did. Valve Oil's Klipper clears the sent position in `reset_last_position()`. QIDI's patch keeps the `last_position` list it sent from, which only `reset_last_position()` replaces, so it needs no patch of that method. `_ChuteExit` needs Y to cross `rear_y`, which a move of no length can't. QIDI's tool-change transform drops every move. `prime_handoff` wraps the `G1` handler, so it still sees every `G1`, and a speed-only one doesn't extrude. A randomized comparison of moves and speeds with outside toolhead moves matched the old `cmd_G1` on both Klippers. The copy is a 4-float list slice per move, about 0.1 µs. A task checks each move transform (`bed_mesh`, `exclude_object` with Box `drops_moves`, `_ChuteExit`, `prime_handoff`) for anything that depends on seeing speed-only moves. QIDI's `cmd_G1` gets a guarded patch.

### `_ChuteExit` checks Y first

`_ChuteExit.move` calls `next_transform.get_position()` on every move, which runs the bed mesh's `calc_z`. The mesh changes only Z, so `toolhead.commanded_pos[1] > self.rear_y >= newpos[1]` gives the same answer for Y. The hook tests that first and calls `get_position()` only when it passes, and only when the transform below it is the toolhead or Klipper's `BedMesh`.

`BedMesh.get_position()` also refreshes the mesh's own last position from the toolhead's. Calling it before every move hid a toolhead move made without `gcode_move` hearing of it, such as a direct `toolhead.move()`. Upstream Klipper relies on the `toolhead:set_position` and `toolhead:manual_move` events for that, as Valve Oil did before `_ChuteExit`, so such a move now splits the next print move from the mesh's older position, as upstream does.

### Bed mesh fade as a saved setting

QIDI's `[bed_mesh]` sets no `fade_end`, so Klipper splits and adjusts every move of the print. A saved variable `vo_bed_mesh_fade_end`, default `10`, with `0` turning fade off, is applied to the bed mesh by a Valve Oil module (`vo_bed_mesh_fade`) at `klippy:connect`, before any mesh is loaded. `fade_start` stays at Klipper's default of 1 mm, and the fade target stays Klipper's default, the mesh's average.

Klipper's range check doesn't turn fade off. `set_mesh` raises `Mesh extends outside of the fade range` and drops the mesh when a point is further from Z0 than the fade distance, which would fail a print start's mesh. At 10 mm the distance is 9 mm, far beyond any probed mesh. A height below 5 mm, other than 0, is raised to 5 mm, leaving 4 mm. The furthest point seen in a field log was 1.5 mm below Z0 (issue #368). A `fade_start`, `fade_end`, or `fade_target` an operator set in `printer.cfg` leaves the fade as configured there. `fade_target` counts because Klipper checks it only while fade is on and refuses a mesh whose Z range doesn't hold it.

A saved setting rather than a `printer.cfg` patch keeps QIDI's stock value untouched and lets operators turn it off from Settings → Printer. Like `vo_box_heater_pwm_cycle_time`, it takes effect when Klipper next restarts. Fade changes how a print's upper layers follow the bed, so it is listed in `CHANGELOG.md` as a print change and not only a speed-up.

### Per-layer messages

`SET_PRESSURE_ADVANCE` writes a `klippy.log` line and a console reply each time, and the field print's slicer sent the same value 285 times. It still applies every call, but it replies and logs only when the value or smoothing time changes or when called with neither parameter. An unchanged call still sets the values `klippy.log` starts each new file with, without logging them, so a print whose first call repeats the config's value still has them at the top of the next file. That goes into Valve Oil's `extruder.py` and a guarded patch for QIDI's.

Valve Oil already patches `TIMELAPSE_TAKE_FRAME`'s `variable_verbose` to `False`, and the field printer's config shows it off. Yet the log has "Timelapse: disabled, take frame ignored" at every layer. Something sets it back to `True` at runtime through `_SET_TIMELAPSE_SETUP VERBOSE=`, most likely Moonraker's timelapse component pushing its saved settings when Klipper connects. The first task confirms the source.

What the sources say so far. QIDI's Moonraker (Max 4 01.01.07.01 SOC package) runs `_SET_TIMELAPSE_SETUP ... VERBOSE={gcode_verbose}` at every Klipper ready and after a settings change. Its built-in default for `gcode_verbose` is `False`, the stock `moonraker.conf` sets no `[timelapse]` option for it, and the package's database backup has no `timelapse` namespace. QIDI's touchscreen client posts only `enabled` to `/machine/timelapse/settings`. So the component sends `VERBOSE=True` only when its database holds `gcode_verbose: true`, which Fluidd's timelapse settings write. The component's default isn't what turned it on, so "set it off while it holds the default" doesn't apply as written. The printer's `timelapse` database entry has to be read before 6.2 is built. Valve Oil then sets that saved setting to off once, only while it still holds the component's default, so an operator who turned verbose on keeps it.

## Risks / Trade-offs

- Part-fan behaviour lives in Python and in the macro → the hash check stands the module down when the macro changes, and the equivalence test fails when the two drift. Every `M106` or `M107` edit needs the shipped hash updated, which the test enforces.
- The `shlex` fast path could split something differently → it only runs on text without the characters that change `shlex`'s output, and the equivalence fuzz runs in the test suite.
- A speed-only `G1` could miss a return move → it returns early only when the toolhead is exactly where `gcode_move` last sent it.
- Bed mesh fade changes print output above 1 mm → off with one setting, listed in the changelog, and heights below 5 mm are raised to 5 mm so Klipper's fade range check doesn't refuse a probed mesh.
- Ending the cooldown on any part-fan `SET_FAN_SPEED` could end it for a Valve Oil caller that didn't intend to → the caller audit task, and a flow test for each.

## Migration Plan

Ships in the next release. Every QIDI Klipper patch is guarded and logged as applied or skipped like the other upstream fixes. Turning `vo_bed_mesh_fade_end` to `0` and restarting Klipper restores today's mesh behaviour. There is no state to migrate.
