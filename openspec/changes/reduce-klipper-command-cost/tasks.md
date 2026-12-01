## 1. Confirm before building

- [ ] 1.1 Find what sets `TIMELAPSE_TAKE_FRAME`'s `verbose` back to `True` at runtime on a printer where `timelapse.cfg` has it `False`, and where that setting is saved.
- [ ] 1.2 List every Valve Oil caller that sets the part fan while a cancel cooldown can be active, the Box wipe hold first, and write down today's outcome for each.
- [ ] 1.3 Check `bed_mesh`, `exclude_object` with Box `drops_moves`, `_ChuteExit`, and `prime_handoff` for anything that depends on seeing speed-only `G1` moves.
- [ ] 1.4 Run `/tmp/macro_overhead/bench.py` on an idle printer to replace the 10× estimate with a measured factor.

## 2. Part fan and cancel cooldown

- [ ] 2.1 Add the part-fan module: the `SET_FAN_SPEED FAN=cooling_fan` hook that ends the cooldown, and the `M106`/`M107` fast path with the shipped-macro hash check. List it in `installer/package.yaml` `extra_modules`.
- [ ] 2.2 Drop the `SET_GCODE_VARIABLE ... active VALUE=0` lines from `M106` and `M107`, and trim `M106`'s blank lines, keeping the P3 lines word for word.
- [ ] 2.3 Tests: same results with and without the module, an operator's own `M106` turns the fast path off, a slider change during the cooldown stays, and each caller from 1.2 keeps its outcome. Give the flow-test fan stand-in `set_speed_from_command` and have `part_fan_at_wipes` read it.

## 3. Command parsing

- [ ] 3.1 Valve Oil's `gcode.py`: the no-`shlex` split, parse once per command, and blank lines skipped before dispatch.
- [ ] 3.2 `klipper_fixes.py`: guarded patches of QIDI's `_get_extended_params` and `_process_commands`, listed as applied or skipped.
- [ ] 3.3 Tests: the split against `shlex` over a generated corpus, a wrapped command parsed once, and blank lines while not ready or with an acknowledgement.

## 4. Moves

- [ ] 4.1 Valve Oil's `gcode_move.py`: keep the toolhead's commanded position after each sent move, and return early from a speed-only `G1` when it matches. Guarded patch of QIDI's `cmd_G1`.
- [ ] 4.2 `box_flow_recovery.py`: `_ChuteExit.move` tests `commanded_pos[1] > rear_y >= newpos[1]` before `get_position()`.
- [ ] 4.3 Tests: speed-only `G1` then `G1 E` after an outside toolhead move, the chute exit with and without a mesh, and the transforms from 1.3.

## 5. Bed mesh fade

- [ ] 5.1 Apply `vo_bed_mesh_fade_end` to the bed mesh at Klipper start, before any mesh loads, on both Klippers.
- [ ] 5.2 Add the setting to Valve Oil UI Settings → Printer and `docs/settings.md`.
- [ ] 5.3 Tests: default 10, `0` off, and Klipper's range check.

## 6. Per-layer messages

- [ ] 6.1 `SET_PRESSURE_ADVANCE` replies and logs only on a change or a bare query, in Valve Oil's `extruder.py` and as a guarded patch of QIDI's.
- [ ] 6.2 Set the timelapse verbose setting from 1.1 to off once, only while it holds the default.

## 7. Validation and release

- [ ] 7.1 Print the field G-code (`gear-knob`, QIDI Studio overhang fan) on a Max 4 on Valve Oil's Klipper and on QIDI's, and compare Klipper's CPU while printing and `Reactor busy` lines with the 26.11.29.1 log.
- [ ] 7.2 Cancel a print and move the Fluidd fan slider during the cooldown.
- [ ] 7.3 `CHANGELOG.md` entry under the unreleased version, calling out the bed mesh fade as a print change; `docs/under-the-hood.md` for the new module and patches.
- [ ] 7.4 Run `run_installer_core_tests.py`, `check_gcode_paths.py --write` then without, `format_klipper_configs.py`, `check_identifiers.py`, `check_installer_known_versions.py`, the Valve Oil UI checks, and `openspec validate --all --strict`.
