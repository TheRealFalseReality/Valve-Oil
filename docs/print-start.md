# Print start and end

[← Back to the README](../README.md)

Prints sliced with this project's [start G-code](install.md#slicer-start-g-code) use Valve Oil's start. Files sliced with QIDI's stock G-code still print the stock way.

## What's faster

- **Homing:** print preparation doesn't home anything twice. On the Max 4, X and Y home at 65 mm/s instead of 50 and back off less than QIDI's 100 mm, Y 30 mm and X 20 mm, and QIDI's closed-loop homing checks stay in place.
- **Leveling and bed mesh:** the moves between probe points run at your printer's top speed instead of 150 mm/s (565 on the Max 4, 400 on the Plus 5), at its full acceleration (30000 mm/s² on the Max 4, 20000 on the Plus 5) instead of QIDI's 10000. Saving the new mesh no longer freezes Klipper for over two seconds.
- **Filament handling:** less fixed waiting around the cutter, chute wipes, and saving settings. The [QIDI Box](qidi-box.md#load-and-unload-speed) loads and unloads faster.
- **Filament stays loaded** between prints, so the next print with the same slot skips the unload and reload. See [below](#end-of-print-filament).
- **Filament changes** to a slot that's already loaded skip heating to the filament-change temperature and waiting to cool back down, saving about 25 seconds per change.

The start also cleans the nozzle at the rear chute and scrapes it on the rear of the bed before leveling, homes Z again after leveling on the Max 4 and Plus 5, and draws the front prime line just ahead of your print when there's room.

The prime line ends with a 0.8 mm retract, so the nozzle doesn't ooze on the way to your print, which can be across the bed. Klipper puts it back right before the print first extrudes, after that travel, so the print's first line starts where it should instead of a few millimetres late. This comes with Valve Oil's start G-code for OrcaSlicer and QIDI Studio; see [Slicer start G-code](install.md#slicer-start-g-code).

### No input shaper calibration

If an axis has no input shaper, for example because no calibration is saved, Klipper gives it QIDI's stock calibration for your printer; on the Max 4, that's EI at 54.4 Hz on X and MZV at 36.2 Hz on Y. It's applied at startup and after every X/Y home, before the toolhead moves to home Z. Nothing is written to `printer.cfg`, so your own calibration replaces QIDI's as soon as it runs.

Until a calibration is saved for both axes, homing keeps acceleration at QIDI's 10000 mm/s² instead of raising it to 30000, so leveling and bed mesh moves run at QIDI's acceleration. Fluidd shows a red banner on every page, and the console warns at startup and after every home: `WARNING: No input shaper calibration is saved. Valve Oil is utilizing Qidi's default shaper and limiting acceleration during homing and meshing to 10000 mm/s².` A calibration you've just run counts as saved before `SAVE_CONFIG`, so the next home goes back to full acceleration without a restart. While an axis has no input shaper at all, before the next home applies QIDI's, or for good if `printer.cfg` has no `[input_shaper]` section, the warning says `Input shaping is off.` instead, with the same acceleration limit.

Without any input shaping, moves at full speed and acceleration shake the toolhead hard enough that some printers may skip belts or lose position. QIDI's calibration is close on most printers but not tuned to yours, so run input shaper calibration when possible. Run it on its own: the touchscreen's calibration page runs bed leveling first when both are checked. Accelerations your slicer sets during a print are not limited, and no slicer G-code changes are needed.

## Reuse a saved bed mesh

By default, each print start measures a fresh adaptive mesh over the area being printed. To load a saved Klipper bed-mesh profile instead, save its exact name:

```gcode
SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='"default"'
```

To go back to a fresh mesh each print:

```gcode
SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='""'
```

This works with files you've already sliced. The console says which one the start is using. The profile must exist, or Klipper stops the print start.

## Bed mesh fade

The bed mesh follows the bed in full up to 1 mm and fades out by 10 mm. Above 10 mm the toolhead moves flat, at the mesh's average height, and Klipper no longer splits each move along the mesh, which took time on every move of a print. QIDI's configuration applied the mesh at every height. This is Klipper's own `fade_start` and `fade_end`.

Set the height with `vo_bed_mesh_fade_end`, or **Bed mesh fade height** in Valve Oil UI's [Settings → Printer](valve-oil-ui.md#printer-settings). It takes effect when Klipper next restarts. `0` applies the mesh at every height again:

```gcode
SAVE_VARIABLE VARIABLE=vo_bed_mesh_fade_end VALUE=0
```

Heights above `0` and below `5` count as `5`. Klipper refuses to load a mesh with a point further from Z0 than the fade distance, and a print start's mesh would fail. A `fade_start`, `fade_end`, or `fade_target` set in `printer.cfg`'s `[bed_mesh]` leaves the fade as `printer.cfg` has it, and the setting isn't used.

## Minimum chamber temperature

Needs OrcaSlicer 2.4.2 or later with this project's start G-code.

Set the filament profile's chamber **Target** and **Minimal** temperatures. With Target `60°C` and Minimal `50°C`, leveling and printing begin once the chamber reaches `50°C`, while heating continues toward `60°C`. The first tool's filament sets the minimum, and a minimum above the target is capped at the target.

A Minimal of `0`, QIDI Studio, and older start G-code all keep the usual wait for 3 °C below the target.

## Exhaust fan at print start and end

With no chamber target, print start turns the exhaust fan on at full speed after the purge or nozzle cleaning. With this project's OrcaSlicer start G-code, it turns off again before the print begins. During the print it runs only when a filament in the print has **Activate air filtration** and **During print** on, at the highest of those filaments' **During print** speeds. After the print, it runs at the **On completion** speed only when the last filament has **Activate air filtration** and **On completion** both on. QIDI Studio sets the exhaust fan for the print itself, and its end G-code doesn't run the exhaust after the print.

## Exhaust fan while heating the chamber

Turning on the exhaust fan (`M106 P3`) no longer turns off the chamber heater. QIDI's turned it off, so a filament profile with its exhaust fan (air filtration) on during the print stopped heating the chamber as soon as the exhaust fan came on, without saying so. The heater now keeps its target, and when the exhaust fan turns on while the chamber heats, the console warns:

`WARNING: Exhaust fan turned on at 40% while the chamber heater is set to 60°C. The heater stays on. If your filament profile turned it on, turn off the profile's exhaust fan (air filtration) to heat the chamber fully.`

The exhaust pulls heat out of the chamber. If the chamber stays more than 5 °C below its target for long, or stops gaining while it heats, Klipper stops the print with `Heater chamber not heating at expected rate`. Before that can happen, the exhaust fan is turned off, and the console warns:

`WARNING: Exhaust fan turned off. The chamber is at 54°C against its 60°C target and isn't keeping up; if it stays more than 5°C below for long, Klipper stops the print with 'Heater chamber not heating at expected rate'. The print file can't turn it back on during this print; the console, Fluidd, Valve Oil UI, or the touchscreen can.`

The fan is turned off when a chamber that had held at 4 °C below its target or warmer stays colder than that for 10 seconds, when the chamber has been far enough below the 5 °C band for long enough to use half of what Klipper allows, or when one that's still heating has gone 4 minutes without gaining 1 °C, half the 8 minutes Klipper allows. The chamber sensor wanders by about a tenth of a degree between readings, so a chamber sitting at the edge of the band, or at 4 °C below its target, doesn't turn the fan off.

For the rest of that print, the print file's requests to turn the exhaust on are skipped while the chamber heater is on, with a console note. Those come from the filament profile's air filtration, which doesn't know the chamber fell behind. The end-of-print exhaust still runs, since the chamber heater is off by then. The exhaust slider in Valve Oil UI or Fluidd, `M106 P3` in the console, and the touchscreen still turn it on, and it's turned off again if the chamber falls behind. The next print starts fresh. For filaments that need a heated chamber, turn off the exhaust fan in the filament profile.

## Staggered heating

Off by default. Heats the bed, then the chamber, then the nozzle, with a pause between stages:

```gcode
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating VALUE=1
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating_dwell_seconds VALUE=10
```

The pause is in seconds; `0` keeps the order without pausing. With a [minimum chamber temperature](#minimum-chamber-temperature), the nozzle starts heating once the chamber reaches the minimum. Turn it off with:

```gcode
SAVE_VARIABLE VARIABLE=vo_staggered_start_heating VALUE=0
```

Needs files sliced with the current start G-code from this repo or the OrcaCloud bundle.

## End-of-print filament

After a completed print, the Box filament stays loaded. The installer turns this on unless you've already chosen, and updates keep your choice.

The next print reuses it only if it starts from the same slot and that slot's filament and vendor haven't changed since. Otherwise the Box unloads and loads as usual.

To cut and unload after each print the way QIDI does:

```gcode
SAVE_VARIABLE VARIABLE=vo_keep_loaded_between_prints VALUE=0
```

To keep filament loaded again:

```gcode
SAVE_VARIABLE VARIABLE=vo_keep_loaded_between_prints VALUE=1
```

This works with files you've already sliced and survives Klipper restarts.

## Stopping a print

When you stop or cancel a print from Fluidd, the touchscreen, or the console (`CANCEL_PRINT`), the nozzle heater turns off and the part fan runs at 100% straight away. The bed then drops 20 mm, or to the bottom of its travel if that's closer, and the toolhead moves into the waste chute, on the Max 4, Plus 5, and Smart 5. The part fan keeps running until the nozzle is below 170°C, then turns off. QIDI's cancel kept the nozzle heating at the print's temperature through a slow lift to Z200 (Z100 on the Smart 5) and turned it off only after parking.

A cancel never homes. It moves only the axes Klipper has homed, so if X and Y aren't homed the toolhead stays where it is, and if Z isn't homed the bed stays put and the toolhead goes to the chute at its current height, which can take the nozzle across the top of the print. A print resumed after a power loss counts as homed, so cancelling it drops the bed and parks at the chute too. QIDI's park on the Plus 5 and Smart 5 skipped its lift after a power-loss resume and left the nozzle sitting on the print.

If a new print starts while the nozzle cools, or you turn the part fan off or change its speed, from the console or with a fan slider in Fluidd or Valve Oil UI, the fan is left as the print or you set it.

Cancelling from Fluidd or Valve Oil UI while print start meshes the bed ends the mesh before its next probe touch, within a few seconds, and the cancel then parks as above. The mesh used to run to its last point first, minutes on a large mesh, with the nozzle still touching down on the bed. Heating in print start already stopped at once. `CANCEL_PRINT` typed in the console still waits for the command running to finish.

## Long pauses

A print left paused for 72 hours is cancelled, as Fluidd's **Cancel** does, and the console says why. QIDI's pause turns the heaters off at 72 hours, and before this the print stayed paused after that. Moving the toolhead during the pause starts the count again.

To change how long, in hours:

```gcode
SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24
```

It applies from the next pause.

When a paused print's time runs out, or the printer has sat idle for 12 hours with no print paused, QIDI's idle timeout turns the heaters and the part fan off. The console now says `Nothing has run for 12 hours, so the heaters and the part fan are off.`, with the hours it waited, and `klippy.log` records it. QIDI's message, `Pause Timeout: Turn off heaters`, read as if a print had been paused even when the printer was just idle.

## Cleaning the nozzle outside a print

QIDI's `CLEAR_NOZZLE` heats the nozzle, purges at the chute, and wipes it, and leaves the nozzle at 140 °C for the print start or bed calibration that called it. Run on its own, from Fluidd's macros or the console, it now turns the nozzle heater off when it ends, or when it stops with an error, and the console says so. Inside a print, print start, or calibration it keeps QIDI's 140 °C. Before, the nozzle stayed at 140 °C until something turned it off or the 12-hour idle timeout did.

## Z offset

Your Z offset, including adjustments made on the touchscreen during a print, is kept through the start's homing, leveling, and mesh. Cancelling a print during its start no longer wipes the saved offset to `0`; the console shows `Z offset not saved` instead.
