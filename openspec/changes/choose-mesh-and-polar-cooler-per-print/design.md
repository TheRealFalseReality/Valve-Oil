## Context

`_VO_PREPARE_PRINT_MESH` (`installer/klipper/macros/bed_mesh.cfg`) loads the saved mesh named by `vo_start_bed_mesh_profile`, or calibrates a fresh adaptive `kamp` mesh when it is empty. The start print runs the polar cooler from QIDI's `enable_polar_cooler` saved variable (`installer/klipper/macros/cooling.cfg`), which QIDI's own screen sets. The slicer's start G-code calls the start macro, so a print started from VO UI has no way to pass options through the file itself. VO UI starts a file through Moonraker's `printer.print.start`.

## Goals / Non-Goals

**Goals:** a per-print choice that never changes the printer's settings and never leaks into another print.

**Non-Goals:** a full-bed mesh option; per-print timelapse; changing how slicer prints choose their mesh.

## Decisions

### A one-print hand-off held in Klipper

VO UI sends a Valve Oil command naming the file, the mesh (adaptive or a saved profile), and the polar cooler choice, then starts the file. A small Valve Oil Klipper module holds the choice in memory. The start print asks the module first. When the file being started matches, it uses the choice and clears it. When it doesn't match, it clears it and uses the settings.

The module also clears the choice when a print ends, is cancelled, or fails to start, when Klipper restarts, and after a short time with no print start, so a choice that wasn't used can't reach a later print.

The command checks that a named profile exists before it holds the choice, and VO UI escapes the profile name as it does for other G-code values.

Alternatives: writing the settings at print start would carry the choice into every later print, slicer prints included, which the owner rejected. Saving the hand-off in saved variables would survive a Klipper restart, but a choice that outlives the print it was made for is the failure this design avoids.

### The dialog

The mesh choice lists adaptive first, then the profiles Klipper reports, starting on the one `vo_start_bed_mesh_profile` names. The polar cooler choice appears only when Valve Oil knows a cooler is attached, starting from `enable_polar_cooler`.

### Knowing a polar cooler is attached

Every stock Max 4 and Plus 5 configuration defines `[output_pin polar_cooler]` on `PA14` as a plain on/off output, so Klipper reports the object whether or not a cooler is plugged in, and there is no feedback from the pin. The Smart 5 defines none. QIDI's own app shows its polar cooler checkbox without knowing either (`openspec/observations/qidi-box/state-and-commands.md`).

Task 1.1 attaches a real cooler and compares what the printer reports with and without it (Klipper objects and pins, mainboard reports, USB devices, kernel messages). If something reliably shows it, Valve Oil uses that. If nothing does, a `vo_polar_cooler_attached` setting in Settings → Printer, off by default, says it is attached, and printers whose Klipper has no `output_pin polar_cooler` never show the setting.

## Risks / Trade-offs

- [The start print's G-code path changes on all three printers] → update the path contracts and the G-code flow harness tests first, as `openspec/contracts/README.md` requires.
- [A start from another source arrives between the hand-off and VO UI's start] → the hand-off names the file and is cleared when another file starts.
