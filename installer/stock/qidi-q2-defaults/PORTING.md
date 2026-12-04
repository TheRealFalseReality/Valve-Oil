# Q2 .04 stock macro integration map

Config-confirmed against the snapshot in [README.md](README.md). This is a source review, not a claim that a Valve Oil Q2 macro has run on hardware.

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

## What adding the Q2 needs from the installer

No new manifest structure. The existing per-firmware patch variants and the shared preflight cover the Q2's layout.

1. **Patches are scoped by firmware.** A patch applies only to the firmwares its `variants` list, which is how Max 4-only and Plus 5/Smart 5-only patches work today. A Q2 patch whose target is in `gcode_macro.cfg` or `KAMP_Settings.cfg` is a new entry with its own `id`, its own `file`, and variants listing only the Q2 firmware key. Where the Q2 has the same target as the other printers, add the Q2 firmware to the existing entry's variants. In the .04 snapshot, `filament_switch_sensor filament_switch_sensor` in `printer.cfg` already matches an existing variant's section hash, and `fila25` in `officiall_filas_list.cfg` already says `PA6-CF`, so neither of those needs a Q2 patch.
2. **Preflight stays shared.** It requires `bed_mesh.cfg`, `filament.cfg`, `kinematics.cfg` and `start_end.cfg`, which the Q2 doesn't have. Trim it to checks every printer passes (`printer.cfg`, `[save_variables]`, `[include klipper-macros-qd/*.cfg]`, all present on the Q2) and let each printer's guarded patches check its macro files, since a patch whose file or section is missing already refuses the install. Where a split-file check guards something no patch covers, such as `G29` in `bed_mesh.cfg` or `PRINT_START` in `start_end.cfg`, find what depends on it and cover that with a patch.
3. **Renames and command ownership differ.** Q2's stock `g28` wrapper renames the original to `G28.6245197`, and its homing helpers call that name. Its KAMP wrapper renames `BED_MESH_CALIBRATE` to `_BED_MESH_CALIBRATE`. Shared replacement/rename chains need explicit Q2 coverage so a wrapper is not renamed twice or routed recursively.
4. **Shared globals need an audited Q2 interface.** Common `start_end.cfg` and `filament.cfg` read `_km_globals`. Q2 instead supplies `PRINTER_PARAM` with its own fields. Inventory every shared variable/command dependency before choosing a Q2 adapter or shared-interface change. Missing values must not silently fall back to Max 4 or Plus 5 geometry.
5. **Stock reset paths also need coverage.** Legacy detection contains split-file markers; it is not evidence that an earlier experimental Q2 port can migrate safely. Keep unknown/unowned files preserved. A clean stock .04 Q2 is the test baseline, not an assumed legacy install.

## Q2 geometry and sequencing to retain in the first profile

These are config-confirmed facts, not permission to execute the moves without controlled testing:

- `PRINTER_PARAM` declares X/Y 270 mm and Z 260 mm. Use Q2 travel/limits from `printer.cfg`; these are not the Plus 5's dimensions.
- `_HOME_XY` calls `_HOME_Y`, `_HOME_X`, then `_HOME_Y`. The helpers use 0.9 A homing current, restore run current and perform axis-specific backoffs. Preserve Q2's sequence and original command mapping in the first profile; do not substitute another printer's optimized homing.
- `CUT_FILAMENT_1` presses at X -0.5, Y 0.5 with Q2's approach, repeated strokes and waits. The Plus 5's X -2/Y -2 cutter path is not a Q2 source.
- `MOVE_TO_TRASH` uses X 85 and a final Y 287.5 approach, with branches for a head already behind Y270. Preserve those branches and the narrow rear-area constraints rather than scaling a Plus 5 chute path.
- Stock `G29` clears the active mesh and selects `kamp` or `default` using its `k` variable, then records `profile_name` and calls `SAVE_CONFIG_QD` on a new calibration. The KAMP wrapper in the other file owns adaptive `BED_MESH_CALIBRATE`. Trace both paths when replacing mesh handling.

## Adding the printer

Follow [Adding a printer](../../../docs/community-printers.md#adding-a-printer). The Q2 goes into `installer/package.yaml` with `support: community` in the same change that brings its guarded patches, its macros in `installer/klipper/printers/q2/`, both slicer packs, its G-code path contracts and flow tests, and its recorded board firmware, with the owner's install, update, uninstall, restore, print start, homing and filament-change results. Keep QIDI's motion as the starting point, and qualify optimizations separately. The Q2C is out of scope.
