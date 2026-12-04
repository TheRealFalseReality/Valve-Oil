# Tools

[← Back to the README](../README.md)

Run these from Fluidd's console or macro controls after installing and restarting Klipper.

| Command | What it does |
|---|---|
| [`VO_TEST_PROBE CONFIRM=1`](#nozzle-load-cell-check) | Checks that the nozzle load cell responds to light pressure. No motion. |
| `VO_PROBE_ACCURACY_CENTER [SAMPLES=20]` | Homes, moves to the bed center (`X195 Y195` on the Max 4) at `Z10`, and runs Klipper's `PROBE_ACCURACY`. |
| `VO_CORNER_BED_SCREW_CHECK` | Homes, runs `Z_TILT_ADJUST`, then `SCREWS_TILT_CALCULATE`. |
| `SCREWS_TILT_CALCULATE` | Klipper's bed screw adjustment helper. |
| `VO_RESET_TOOL_MAPPINGS` | Restores QIDI Box tool-to-slot mappings to T0 → 1A, T1 → 1B, and so on. Idle only. |
| [`VO_FILAMENT_SENSOR ENABLE=0`](#external-spool-runout-sensor) | Stops the external spool's runout sensor from pausing prints. |
| [`VO_BOX_MOTION`](qidi-box.md#load-and-unload-speed) | Shows or sets QIDI Box load and unload speeds. |
| [`VO_BED_SOAK BED=100 CHAMBER=60`](#bed-soak-test) | Measures how long the bed and chamber take to reach temperature and the bed to stop moving. |
| [`SHAPER_CALIBRATE SWEEPING_PERIOD=0`](#input-shaper-calibration) | Input shaper calibration with QIDI's resonance test instead of the newer sweeping one, for one run. |

## Nozzle load-cell check

`VO_TEST_PROBE CONFIRM=1` checks that the nozzle load cell responds to light pressure. It does not move, home, heat, or change calibration. In Fluidd's macro controls, enter `1` in the `CONFIRM` field.

**Before you start:** the printer must be idle with all heaters off, and the nozzle and bed below 40 °C. Make sure you can reach the nozzle and it's clear of the bed. **Do not home to prepare for this test.**

Follow the console prompts. It takes about 40 seconds:

1. Leave the nozzle alone through `DO NOT TOUCH` and `Measuring...`.
2. At `GET READY TO PRESS`, get ready. At `PRESS`, press lightly upward on the nozzle and hold.
3. When told to stop pressing, let go and leave the nozzle alone through `DO NOT TOUCH` and `Measuring...`.

The result is one of:

- `RESPONSE_DETECTED`: the readings look correct.
- `NO_RELIABLE_RESPONSE`: the sensor did not respond as expected.
- `INCONCLUSIVE`: there was not enough difference between pressing and not pressing to tell, or the test stopped early.

> [!WARNING]
> **A detected response does not verify the homing trigger or certify safe homing.** For any other result, do not press harder, and do not home or probe until the cause is understood. `QUERY_PROBE` cannot check this sensor. `VO_PROBE_ACCURACY_CENTER` and `VO_CORNER_BED_SCREW_CHECK` both home, so they are not safe tests for a suspected failed sensor.

## External spool runout sensor

```gcode
VO_FILAMENT_SENSOR ENABLE=0
VO_FILAMENT_SENSOR ENABLE=1
```

`ENABLE=0` stops the external spool from pausing the print when its runout sensor trips. The toolhead sensor still reports its events and the external spool's runout status. `ENABLE=1` turns automatic pausing back on. The setting goes back to enabled when Klipper restarts. QIDI Box runout handling stays on either way.

> [!WARNING]
> With `ENABLE=0`, ignore filament-runout warnings on the printer screen. Don't interact with them; the print continues, and the warning only reports the sensor event.

The console shows when the toolhead sensor trips and whether it will pause.

![Filament sensor console output](../.github/images/vo-filament-sensor-console.png)

## X/Y step-loss monitor

On the Max 4, X and Y are driven by QIDI's closed-loop motors. When one slips, for example when the toolhead hits a curled part or a belt binds, the rest of the print is shifted and QIDI's software doesn't notice. The step-loss monitor checks both motors about twice a second while X and Y are homed and pauses the print when one slips. Printers without closed-loop X/Y motors, such as the Plus 5 and Smart 5, aren't affected.

It's **on by default**. To turn it off, run this in Fluidd's console, or set it back to `1` to turn it on again. Neither needs a restart.

```gcode
SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0
```

**When a motor slips:**

- During a print, the print pauses. The console shows a message such as `!! The stepper_x motor slipped 14 step cycles (10.9 mm of belt): the toolhead is no longer where Klipper thinks it is. Home X and Y before moving it again. The print is paused.`, and Fluidd's warning banner shows how far each motor has slipped since X and Y were homed.
- During print start, before the first layer, the print is cancelled instead.
- With no print running, the console shows the same message without pausing.
- The warning stays until X and Y are homed again. Homing X and Y keeps the print's bed mesh.
- **Resume** after a slip homes X and Y first, from the chute where the pause parked. The layers after it can sit up to about a millimetre off the ones before. To avoid that, run `VO_STEP_LOSS_CORRECT` (below) before **Resume**, and the resume won't home.

The monitor catches a slip of one step cycle (0.78 mm of belt) or more, up to about a second after it happens. The pause waits for the G-code line that's running to finish, so a long command, such as a QIDI Box filament change, runs to its end first. Filament cuts aren't checked, since pressing the cutter can make the motors report a slip that didn't move the toolhead.

### Correcting the position after a slip

A slipped motor reports exactly how far it fell behind, so Klipper's position can be moved to where the toolhead really is without homing. That's more exact than homing again, which can land up to about 1 mm off on the Max 4.

Recovery is **off by default** and needs the step-loss monitor on as well:

```gcode
SAVE_VARIABLE VARIABLE=vo_step_loss_recovery VALUE=1
```

With it on, the first slip in a print doesn't pause it. The nozzle retracts and lifts, Klipper's X/Y position is corrected by the slip, and the print carries on from where it was. The console says what it corrected.

What it can't fix:

- **What printed before it stopped.** About 1 to 3 seconds of printing lands out of place and stays in the part as a scar.
- **Whatever made the motor slip.** It will likely happen again, so recovery runs once per print. A second slip, a slip during the recovery, or motors that don't answer pause the print as without recovery.

During print start, a slip still cancels the print.

Outside a print, run `VO_STEP_LOSS_CORRECT` to correct the position after a slip instead of homing. It doesn't move the toolhead.

## Input shaper calibration

Input shaper calibration, from `SHAPER_CALIBRATE` or the printer's screen, runs the newer resonance test from upstream Klipper. It adds a slow back-and-forth on top of QIDI's shaking, which gives steadier results on a printer with some friction in its rails or belts. On a printer in good shape both tests give about the same answer.

**What's different:**

- The toolhead wanders up to about 20 mm either side of the test point along the axis being tested. The test takes as long as before, about two minutes per axis.
- The console says which test ran.
- On the Plus 5 and Smart 5 the newer test shakes a little less hard, to stay within what the printer's motors can do. The console says `ACCEL_PER_HZ lowered from 150 to 147` on the Plus 5 or `ACCEL_PER_HZ lowered from 150 to 94` on the Smart 5.

To run QIDI's test instead, for example to compare the two:

```gcode
SAVE_VARIABLE VARIABLE=vo_resonance_sweep VALUE=0
```

Set it back to `1` for the newer test. It applies from the next calibration, including the one on the printer's screen, without a restart.

For a single run, add these to `SHAPER_CALIBRATE` or `TEST_RESONANCES`:

| Parameter | Default | What it does |
|---|---|---|
| `SWEEPING_PERIOD=` | `1.2`, or `0` while `vo_resonance_sweep` is `0` | Seconds for each slow back-and-forth. `0` runs QIDI's test. |
| `SWEEPING_ACCEL=` | `400` | Acceleration of the slow back-and-forth, in mm/s². |
| `ACCEL_PER_HZ=` | `accel_per_hz` in `printer.cfg`, `150` on the Max 4 and Plus 5, lowered for the newer test on the Plus 5 and Smart 5 | How hard the toolhead shakes, in mm/s² per Hz tested. Applies to both tests. |

If you set `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, or `FREQ_END` so high that the test would go over the printer's `max_accel`, it stops before the toolhead moves and says so. Lower one of them.

## Bed soak test

The bed and frame keep moving for a while after the bed reaches temperature. If the bed is still moving after print start's mesh, the first layer changes. The bed soak test measures how long your printer takes at the temperatures you print at, so you know how long to let it heat before printing. It only reports. Print start doesn't change.

Run it from the **Bed soak** card under **Bed mesh** on Fluidd's Tune page, Valve Oil UI's Tune screen, or the console:

```gcode
VO_BED_SOAK BED=100 CHAMBER=60
```

| Parameter | Default | What it does |
|---|---|---|
| `BED=` | required | Bed temperature. |
| `CHAMBER=` | off | Chamber temperature, on a printer with a chamber heater. |
| `PROBE_COUNT=` | `5` | Mesh size, 3 to 11 points a side. A 5×5 mesh takes about 2 minutes on the Max 4, a 9×9 about 6½. |
| `TIME_LIMIT=` | `90` | Minutes after the heaters turn on before the test ends, at most 240. |
| `STOP_WHEN_SETTLED=` | `1` | `1` ends the test once the bed has stopped moving and the chamber is at temperature or stopped warming. `0` runs to the time limit. |
| `KEEP_HEATING=` | `0` | `1` leaves the bed and chamber heating when the test ends, so you can print straight after. |

Start it with the bed and chamber cool, since the first mesh is the reference. The printer heats the nozzle to 140 °C, homes, wipes the nozzle, levels, and measures a mesh of the whole bed. Then it turns on the bed and chamber heaters and measures mesh after mesh until the end.

The results count from when the heaters turned on:

- **Bed at temperature** is when print start would stop waiting for the bed.
- **Chamber at temperature** is when print start would stop waiting for the chamber, or the highest temperature it reached if it stopped warming first.
- **Bed stopped moving** is when the bed stopped moving more than 2 µm a minute.
- **Ready to print** is the later of the chamber reaching temperature and the bed stopping moving.

Each mesh also shows how far the bed has moved up or down since the first mesh, how much its shape has changed, and how fast it was still moving. Points the probe had to retry, or that jump out of line with their neighbours, are marked and left out. If that happens in more than one mesh, the results show a warning. Check the build plate for debris and run the test again.

Stop the test with **Stop** on the card, which turns the heaters off at once, or `VO_BED_SOAK_STOP`, which waits for the mesh in progress. It also ends if a print starts, a heater's target is changed, or homing or probing fails. When it ends, the heaters turn off unless you asked to keep them on, and the mesh you had loaded before is loaded again. It saves no mesh profile.

Each run is saved in `vo_bed_soak/` in Fluidd's configuration files. The card's **Past runs** tab lists, compares, and deletes them.

Fluidd's Bed mesh card also marks the points that needed a retry in the last mesh measured, including print start's, while that mesh is loaded.
