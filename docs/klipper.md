# Valve Oil's Klipper

[← Back to the documentation](README.md)

Valve Oil installs its own Klipper beside QIDI's. It is upstream Klipper v0.14 with QIDI's changes for these printers and Valve Oil's fixes, and it is the Klipper that runs on the printers and firmware below. QIDI's Klipper stays installed and unchanged, and you can go back to it at any time.

An install or update chooses Valve Oil's Klipper when it installs it and no Klipper has been chosen yet, and says so. It runs from the restart that ends the install. If you chose QIDI's Klipper, it stays chosen.

## What changes

- Klipper's main loop does about half the work while printing, because v0.14 generates motor steps on separate threads. Klipper as a whole uses more processor time than before, spread over more cores.
- Motion is the same as with QIDI's Klipper to within a few microsteps, Z moves are identical, and the QIDI Box, load cell, closed-loop motors, lights and 3MF printing work as they do with QIDI's Klipper.
- Klipper sends the boards motor steps 1.95 to 2.2 seconds ahead of when they run, and plans moves up to 2.5 seconds ahead, as QIDI's Klipper keeps 2 to 3 seconds. Upstream Klipper v0.14 sends steps only 0.45 to 0.7 seconds ahead. QIDI's mainboards run steps that arrive late all at once instead of stopping, so on the Max 4 a hold-up of Klipper's main loop longer than the steps already sent made the X and Y motors slip ([issue #454](https://github.com/thelegendtubaguy/valve-oil/issues/454), [issue #469](https://github.com/thelegendtubaguy/valve-oil/issues/469)). A pause, a cancel, or a speed or flow change takes effect after the moves already planned, up to 2.5 seconds of them, as with QIDI's Klipper.
- Upstream fixes and features since QIDI's August 2024 Klipper come with it, among them input shaper calibration that sweeps as it shakes.
- `PROBE` reports `Result: at X,Y estimate contact at z=…` instead of `Result is z=…`, and `PROBE` and `PROBE_ACCURACY` give the height where the nozzle touches the bed, so their values read higher by the probe's `z_offset` (0.05 mm on the Max 4, 0.075 mm on the Plus 5, 0.11 mm on the Smart 5). Range and standard deviation are the same. Bed meshes, Z offsets and homing don't change.
- `BED_MESH_CALIBRATE` writes its table of probe points to `klippy.log` instead of the console.

## Which printers

It runs on the firmware whose QIDI modules were checked against it:

| Printer | QIDI firmware |
|---|---|
| QIDI Max 4 | `01.01.07.01`, `01.01.07.02` |
| QIDI Plus 5 | `01.01.02.01`, `01.01.02.02` |
| QIDI Smart 5 | `01.01.02.01` |

On other firmware it isn't installed, and QIDI's Klipper runs.

Some printers carry compiled modules an earlier QIDI image left in `~/klipper/klippy`, such as `heater_feng.cpython-39-aarch64-linux-gnu.so` found on a Max 4 with `01.01.07.01`. Where Valve Oil's Klipper has its own module of the same name, as it has `heater_feng`, the compiled one doesn't stop it from installing or starting, and it never uses it. Those files are left where they are.

If your firmware is in the table but QIDI's modules in `~/klipper/klippy` aren't the ones Valve Oil's Klipper was checked with, as with another module an older firmware left behind, the installer says `QIDI's Klipper modules on this printer aren't the ones Valve Oil's Klipper was checked with; Klipper stays QIDI's.`, and the rest of the install carries on. It writes what differs to `vo_klipper_modules.json` in Fluidd's **Logs** and prints a link to a prefilled [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml). Open it and attach that file so a release can support your printer. The file goes away once an install finds modules it was checked with.

## Turning it on and off

In the [Valve Oil UI](valve-oil-ui.md), open **Settings**, then **Klipper**, and choose **Valve Oil's Klipper** or **QIDI's Klipper**. In Fluidd's console:

- `VO_KLIPPER` says which Klipper is chosen and which is running.
- `VO_KLIPPER USE=VALVE_OIL` switches to Valve Oil's Klipper.
- `VO_KLIPPER USE=QIDI` switches back to QIDI's.

Switching restarts Klipper, as `FIRMWARE_RESTART` does. It isn't possible during a print, or while Valve Oil is installing or updating. If a print starts in the second between switching and the restart, Klipper isn't restarted, and Valve Oil UI says to restart Klipper once no print is running. Your settings, saved variables, bed meshes and macros are shared by both, so nothing needs setting up again.

## If it doesn't start

Every time Klipper starts, QIDI's Klipper runs instead of Valve Oil's when:

- QIDI's firmware, or QIDI's modules in its Klipper, changed since Valve Oil's Klipper was installed, as after a QIDI firmware update from the touchscreen;
- a QIDI firmware update is in progress;
- Valve Oil is installing or updating while Valve Oil's Klipper isn't ready, so that the install can run; Valve Oil's starts again when it ends;
- Valve Oil's Klipper is missing, incomplete, or its files changed since they were installed;
- Valve Oil's Klipper didn't stay ready in three starts in a row.

Valve Oil's Klipper stays chosen, and a printer warning says why QIDI's is running. Updating or reinstalling Valve Oil installs Valve Oil's Klipper for the new firmware when it is supported. To try again, choose Valve Oil's Klipper again; to stop trying, choose QIDI's.

Over SSH, choosing QIDI's Klipper in `~/printer_data/.vo_klipper.json` and restarting Klipper goes back to QIDI's Klipper, and later updates keep it:

```bash
echo '{"use": "qidi"}' > ~/printer_data/.vo_klipper.json
curl -X POST "http://127.0.0.1:7125/machine/services/restart?service=klipper"
```

## Uninstalling

Uninstalling Valve Oil goes back to QIDI's Klipper and removes Valve Oil's. See [what the installer changes](under-the-hood.md#valve-oils-klipper) for the files involved.
