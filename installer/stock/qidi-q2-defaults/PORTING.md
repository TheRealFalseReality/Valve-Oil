# Q2 .04 stock macro integration map

Config-confirmed against the pinned public snapshot in [README.md](README.md), at Valve Oil development base `5441c4850ca150ad15c2fc56c17afc7ba7ab2534`. This is a source review, not a claim that a Valve Oil Q2 macro has run on hardware. Implementation progress is recorded below.

## Stock locations

Paths below are relative to `firmwares/01.01.03.04/config/`. Section names are matched case-insensitively for this inventory. Line numbers describe this pinned snapshot.

| Function | Q2 stock section | File and line |
|---|---|---|
| Print start | `gcode_macro PRINT_START` | `klipper-macros-qd/gcode_macro.cfg:253` |
| Print end | `gcode_macro PRINT_END` | `klipper-macros-qd/gcode_macro.cfg:460` |
| Cancel | `gcode_macro CANCEL_PRINT` | `klipper-macros-qd/gcode_macro.cfg:492` |
| Resume | `gcode_macro RESUME` | `klipper-macros-qd/gcode_macro.cfg:677` |
| Resume flow | `gcode_macro RESUME_PRINT` | `klipper-macros-qd/gcode_macro.cfg:598` |
| Cut | `gcode_macro CUT_FILAMENT_1` | `klipper-macros-qd/gcode_macro.cfg:908` |
| Waste chute | `gcode_macro MOVE_TO_TRASH` | `klipper-macros-qd/gcode_macro.cfg:209` |
| Fan control | `gcode_macro M106` | `klipper-macros-qd/gcode_macro.cfg:727` |
| Fan off | `gcode_macro M107` | `klipper-macros-qd/gcode_macro.cfg:764` |
| Homing override | `homing_override` | `klipper-macros-qd/gcode_macro.cfg:411` |
| Mesh selection | `gcode_macro G29` | `klipper-macros-qd/gcode_macro.cfg:1035` |
| Adaptive mesh wrapper | `gcode_macro BED_MESH_CALIBRATE` | `klipper-macros-qd/KAMP_Settings.cfg:46` |
| Temperature wait | `gcode_macro M109` | `klipper-macros-qd/gcode_macro.cfg:1013` |
| Filament sensor | `filament_switch_sensor filament_switch_sensor` | `printer.cfg:50` |

The Q2 has no stock `_km_globals`, `_km_apply_print_offset`, `m109.0`, or `TRY_RESUME_PRINT` section. Their absence does not prove the equivalent functionality is absent: some vendor commands can be compiled. Shared macros must not assume these names or another printer's variable schema are available.

## Installer integration gaps

1. **Preflight is currently shared.** `installer/package.yaml` requires `bed_mesh.cfg`, `filament.cfg`, `kinematics.cfg` and `start_end.cfg`. The Q2 has none of those files. `PrinterSpec` selects a stock snapshot and macro folder, but has no per-printer preflight file/section/line set. Adding only `support: community` would leave Q2 preflight invalid.
2. **Patch locations are not variant locations.** `PatchSpec` and `SectionPatchSpec` carry their file and section outside their firmware variants. Expected/desired values or section hashes can vary, but that alone cannot redirect a split-file target into Q2's monolithic macro file. The same physical target must be used consistently by preflight, classification, state ledger, install, uninstall and stock recovery. A path rewrite only at write time would break that correspondence.
3. **Renames and command ownership differ.** Q2's stock `g28` wrapper renames the original to `G28.6245197`, and its homing helpers call that name. Its KAMP wrapper renames `BED_MESH_CALIBRATE` to `_BED_MESH_CALIBRATE`. Shared replacement/rename chains need explicit Q2 coverage so a wrapper is not renamed twice or routed recursively.
4. **Shared globals need an audited Q2 interface.** Common `start_end.cfg` and `filament.cfg` read `_km_globals`. Q2 instead supplies `PRINTER_PARAM` with its own fields. Inventory every shared variable/command dependency before choosing a Q2 adapter or shared-interface change. Missing values must not silently fall back to Max 4 or Plus 5 geometry.
5. **Stock reset paths also need coverage.** Legacy detection contains split-file markers; it is not evidence that the prior experimental Q2 port can migrate safely. Keep unknown/unowned files preserved. The verified clean .04 Q2 is the initial test baseline, not an assumed legacy install.

## Q2 geometry and sequencing to retain in the first profile

These are config-confirmed facts, not permission to execute the moves without controlled testing:

- `PRINTER_PARAM` declares X/Y 270 mm and Z 260 mm. Use Q2 travel/limits from `printer.cfg`; these are not the Plus 5's dimensions.
- `_HOME_XY` calls `_HOME_Y`, `_HOME_X`, then `_HOME_Y`. The helpers use 0.9 A homing current, restore run current and perform axis-specific backoffs. Preserve Q2's sequence and original command mapping in the first profile; do not substitute another printer's optimized homing.
- `CUT_FILAMENT_1` presses at X -0.5, Y 0.5 with Q2's approach, repeated strokes and waits. The Plus 5's X -2/Y -2 cutter path is not a Q2 source.
- `MOVE_TO_TRASH` uses X 85 and a final Y 287.5 approach, with branches for a head already behind Y270. Preserve those branches and the narrow rear-area constraints rather than scaling a Plus 5 chute path.
- Stock `G29` clears the active mesh and selects `kamp` or `default` using its `k` variable, then records `profile_name` and calls `SAVE_CONFIG_QD` on a new calibration. The KAMP wrapper in the other file owns adaptive `BED_MESH_CALIBRATE`. Trace both paths when replacing mesh handling.

## Next implementation and validation boundary

The next change should define explicit printer-scoped preflight and patch-target selection, with existing models retaining their exact current targets. Exercise missing, ambiguous and user-modified Q2 targets, partial installation, uninstall and restore using the existing lifecycle test suite before enabling Q2 admission. This map does not choose a new manifest schema or waive hash guards.

After that, add the Q2 profile, dependency/rename coverage, both slicer packs and Q2 G-code path/flow tests. Keep QIDI's original settings as the initial motion baseline; qualify optimizations separately under the printer-behavior rules. Mainboard physical admission evidence and the owner acceptance matrix remain outstanding. No installation, firmware flashing or live motion was performed for this mapping.

## Preparation progress

The optional `printers[].preflight` set now replaces shared file/section/line checks for that printer's firmware. Omission keeps the shared defaults. The paths use the same containment and symlink guards; patch validation is separate and unchanged. No Q2 printer entry or alternate checks are activated yet. Patch-target location selection and the other integration gaps above remain outstanding.

The optional `printers[].patches` set now supplies a complete replacement for shared `set_options` and `delete_sections`, parsed using the same path, variant and uniqueness guards. Targets stay explicit in the existing patch format; they are not translated at write time. Selection, file safety, reserve/rollback coverage, cumulative-envelope validation and calibration protection account for the printer's targets. Uninstall continues to use the physical targets recorded in the ledger. No override is activated in the production manifest; Q2-specific guarded patches and hardware acceptance still need to be supplied.
