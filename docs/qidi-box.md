# QIDI Box

[← Back to the README](../README.md)

The **QIDI Box** card in [this project's Fluidd](fluidd.md) shows every Box's slots, the filament path, and tool mapping, and controls loading, the Box heater, and Box settings. See [thelegendtubaguy/fluidd](https://github.com/thelegendtubaguy/fluidd) for how to use it.

This page covers what Valve Oil changes for the Box.

## Tool mapping

A normal print end restores the default tool mapping, T0 → 1A, T1 → 1B, and so on. `VO_RESET_TOOL_MAPPINGS` restores it while the printer is idle.

### Printing from the external spool by tool number

A print that starts on a tool with no slot on your connected USB Boxes prints from the external spool. With one Box that's T4 and up, and a tool mapped to the external spool counts too. Print start turns **Use QIDI Box** off for that print, as QIDI's touchscreen does when you choose the external spool. A normal print end turns it back on. After a cancelled or failed print, the next print that starts on a Box slot turns it back on, unless you set **Use QIDI Box** yourself in between. A tool change during a print to a tool with no Box slot still fails and pauses the print.

With no Box attached, USB or RS-485, print start turns **Use QIDI Box** off and prints from the external spool. Without this, QIDI's code paused the print with `QDE_004_029`, `Unable to recognize the loaded filament`. It stays off after the print. When you attach a Box, turn **Use QIDI Box** on again on the touchscreen, in Fluidd, or in Valve Oil UI.

## Tool changes outside a print

`T0` through `T15`, also the tool buttons in Fluidd's Tool card, are QIDI's print-time tool change. They cut, unload, and load without heating the nozzle. They now run only while a print is running or paused. Otherwise nothing moves and the console says:

```text
T4 not run: QIDI's tool change runs only during a print. To load a slot, use Load on the QIDI Box card or LOAD_FILAMENT_CONTROL SLOT=<n>.
```

**Load** on the QIDI Box card heats the nozzle for the slot's filament and swaps out whatever is loaded.

## Box heater

Box heater targets can be set from Fluidd, up to 65 °C, the Box's advertised maximum.

Each Box's processor temperature shows in Fluidd's temperature card as **Box1 MCU** through **Box4 MCU**. These sensors have no limits, so they never stop a print.

### Box heater switching speed

The Box heater switches on and off 10 times a second. If that makes lights on the same circuit flicker, make it switch faster, as `pwm_cycle_time` does for the bed and chamber heaters. The value is in seconds and applies to every USB Box:

```text
SAVE_VARIABLE VARIABLE=vo_box_heater_pwm_cycle_time VALUE=0.02
FIRMWARE_RESTART
```

Values from `0.01` to `0.1` work, and anything else keeps `0.1`. If you've shortened `pwm_cycle_time` for the bed or chamber, the same value is a good start. To go back, save `0.1` and restart Klipper. RS-485 Boxes aren't changed.

### Turning spools while the Box heats

With this on, while a Box's heater has a target, each of its empty slots turns its spool back 25 mm every 5 minutes, one slot at a time, so the spool sits in the heat on a different side. A print doesn't pause or slow for it.

- Only empty slots turn. Put the spool on the rollers without feeding its filament. A slot with filament parked at the hub or loaded to the toolhead never turns.
- Nothing turns while a print is paused, while the Box loads, unloads, or changes tools, or while QIDI's drying runs on that Box.
- It's off until you turn on **Turn spools while heating** in the QIDI Box card's settings, or run `SAVE_VARIABLE VARIABLE=vo_box_spool_roll VALUE=1`. `VALUE=0` turns it off again.

### Box fans on a warm printer

QIDI runs a USB Box's two fans while the Box heats or a slot motor is on, and while the Box air is above 35 °C. A Box sitting near 35 °C, as on top of a printer with a hot chamber, kept switching its fans on and off. The fans now keep running until the air is 0.5 °C lower.

On a printer whose chamber keeps the Box warm, a higher temperature stops the fans running all print. Both settings apply to every USB Box without a restart:

- `SAVE_VARIABLE VARIABLE=vo_box_fan_threshold VALUE=40` starts the fans above 40 °C. From `35` to `45`. Some filaments soften in a warmer Box with no air moving.
- `SAVE_VARIABLE VARIABLE=vo_box_fan_hysteresis VALUE=1` keeps them running until the air is 1 °C below that. From `0`, QIDI's behaviour, to `2`.

Heating and slot motors still run the fans. RS-485 Boxes are unchanged.

### Printing while a Box dries

A print doesn't start while QIDI's timed drying runs on a USB Box. It stops with `Box 2 is drying. Stop drying before starting a print.` Drying can't start during a print either, and stops with `Box drying can't start during a print. Set the Box heater target instead.` QIDI's drying stops the print for about 20 seconds every 5 minutes to turn the spools, and a turn while the printer homes or probes shuts Klipper down with `Internal error on command:"RUN_STEPPER"`.

To keep the Box warm through a print, set its heater target (Valve Oil UI's **Heat**). [Turning spools while the Box heats](#turning-spools-while-the-box-heats) can turn the empty slots' spools without pausing the print.

### Box humidity

Each QIDI Box measures its humidity. QIDI calls below 40 % normal, below 60 % high, and anything above that too high.

When a print takes a Box slot, at print start and at each tool change, Valve Oil checks the slot's filament. If it's a type that takes up moisture and its Box is at 40 % or above, the console says so:

```text
Box 1 is at 52 % humidity with Generic PETG (PETG) in 1C, at or above the 40 % warning level. PETG takes up moisture, which can cause stringing, bubbles, and weak parts. The print goes on; dry the filament before printing it again.
```

Fluidd and Valve Oil UI show **Box 1 is too humid for its filament.** until that Box's humidity falls below the warning level or the next print starts. It only warns. The print never waits or stops for it, and Valve Oil never starts drying by itself. To dry the filament, use **Dry** on the Box card or the touchscreen between prints.

- Filaments that warn: nylon (PA, PA6, PA12, PAHT, PPA, UltraPA), PET and PETG, TPU, TPE, TPEE, PEBA, PVA, BVOH, PC, and PPS, with their `-CF`, `-GF`, and other kinds. PLA, ABS, and ASA don't warn.
- The external spool and tool changes outside a print aren't checked.
- `SAVE_VARIABLE VARIABLE=vo_box_humidity_threshold VALUE=50` warns at 50 % instead. From `10` to `90`.
- `SAVE_VARIABLE VARIABLE=vo_box_humidity_warning VALUE=0` turns the check off, and `VALUE=1` back on.

`VO_BOX_HUMIDITY` shows each Box's humidity and temperature, how long it has been at or above the warning level, whether it's drying, and both settings.

## Load and unload speed

A load pushes filament from the spool to the Box hub, then fast toward the toolhead, then slowly until the toolhead filament sensor trips. An unload has the extruder pull the filament back, then the Box pulls it back to the hub and its parked position.

The installer saves this project's defaults unless you've already saved any of these settings, in which case yours are kept. Change them in the QIDI Box card, or with `VO_BOX_MOTION` in the console. `VO_BOX_MOTION` with no parameters shows the current settings.

**Max 4.** The fast push and the unload to the hub each run in two stages.

| Parameter | What it sets | This project | QIDI | Allowed |
|---|---|---|---|---|
| `HUB_SPEED` | Speed from the spool to the Box hub, in mm/s. All slots only. | QIDI's | 85 | 10–150 |
| `FAST_LENGTH` | How far the fast push goes, in mm | 950 | 930 | 100–2000 |
| `FAST_SPEED_1` | Speed of the first fast stage, in mm/s | 85 | 85 | 10–150 |
| `FAST_SPEED_2` | Speed of the second fast stage, in mm/s | 65 | 65 | 10–150 |
| `APPROACH_SPEED` | Speed for the rest of the way to the toolhead sensor, in mm/s | 25 | 10 | 2–40, below both fast speeds |
| `LOAD_ACCEL` | Load acceleration | QIDI's | 100 | 20–400 |
| `UNLOAD_EXTRUDER_LENGTH` | How far the extruder pulls filament back before the Box takes over, in mm. All slots only. | 55 | 120 | 20–300 |
| `UNLOAD_SPEED_1`, `UNLOAD_SPEED_2` | Speeds of the two stages back to the hub, in mm/s | 65, 85 | 65, 85 | 10–150, must differ |
| `UNLOAD_ACCEL` | Unload acceleration | QIDI's | 100 | 20–400 |
| `PARK_SPEED` | Speed from the hub back to the parked position, in mm/s. All slots only. | QIDI's | 80 | 10–150 |

**Plus 5.** The fast push and the pull back to the hub are each one move, and every setting applies to all slots. QIDI's 720 mm fast push stopped about 125 mm short of the toolhead sensor, so this project pushes 850 mm.

| Parameter | What it sets | This project | QIDI | Allowed |
|---|---|---|---|---|
| `HUB_SPEED` | Speed from the spool to the Box hub, in mm/s | QIDI's | 85 | 10–150 |
| `FAST_LENGTH` | How far the fast push goes before the approach, in mm | 850 | 720 | 100–2000 |
| `FAST_SPEED` | Speed of the fast push, in mm/s | QIDI's | 100 | 10–150 |
| `APPROACH_SPEED` | Speed for the rest of the way to the toolhead sensor, in mm/s | QIDI's | 25 | 2–40 |
| `LOAD_ACCEL` | Acceleration of the fast push | QIDI's | 100 | 20–400 |
| `UNLOAD_EXTRUDER_LENGTH` | How far the extruder pulls filament back before the Box takes over, in mm | QIDI's | 100 | 20–300 |
| `UNLOAD_SPEED` | Speed back to the hub, in mm/s | QIDI's | 100 | 10–150 |
| `UNLOAD_ACCEL` | Acceleration back to the hub | QIDI's | 50 | 20–400 |
| `PARK_SPEED` | Speed from the hub back to the parked position, in mm/s | QIDI's | 80 | 10–150 |

**Smart 5.** The settings are off, and the Box loads and unloads at QIDI's values until a Smart 5 Box load has been measured.

```gcode
VO_BOX_MOTION HUB_SPEED=120 PARK_SPEED=120
```

Settings take effect on the next load or unload. The command refuses a combination the Box can't run and says why. If a saved setting is invalid, or a QIDI firmware update changes how the Box moves filament, the Box uses QIDI's motion and the console says why.

- **One setting back to QIDI's:** `PARAM=vendor`, for example `HUB_SPEED=vendor`.
- **Everything back to QIDI's,** including slot settings: `VO_BOX_MOTION RESET=1`. Updates won't reapply this project's defaults after that.

### Per-slot settings

On the Max 4, the fast push, approach, and unload settings can also be set for one slot. For example, to load slot 2 more gently:

```gcode
VO_BOX_MOTION SLOT=2 FAST_SPEED_1=60 FAST_SPEED_2=60 APPROACH_SPEED=8
```

Slots are numbered from 0, so 1A is slot 0 and 2A is slot 4. `SLOT=2 FAST_SPEED_1=global` makes slot 2 follow the all-slots setting again, and `SLOT=2 RESET=1` clears all of slot 2's settings.

### Choosing values

- **`FAST_LENGTH`** is used exactly as set. The fast push stops at the toolhead sensor, so setting it past the sensor brings filament to the toolhead at full speed. On a Max 4, filament reached the sensor 1001–1016 mm into the push, and on a Plus 5 about 845 mm.
- **`UNLOAD_EXTRUDER_LENGTH`** is how far the extruder pulls after its first 30 mm, before the Box takes over. How far the filament needs to clear the sensor varies between printers. If the sensor hasn't cleared by then, the extruder pulls up to 20 mm more before the unload [stops](#filament-caught-at-the-toolhead). If unloads stop that way and the filament comes out freely by hand, raise this setting, or set it back to QIDI's with `VO_BOX_MOTION UNLOAD_EXTRUDER_LENGTH=vendor`.

## Eject

QIDI's eject parks the toolhead over the waste chute, homing X and Y first if needed. When the eject only needs the Box to pull filament back, because nothing is fed past the hub or another slot's filament is loaded, the toolhead now stays where it is. Either way the eject turns the hotend and the extruder motor off afterward.

## Cutting the filament

`VO_CUT_FILAMENT`, and **Cut** on the QIDI Box card, cuts the filament at the toolhead without heating the nozzle, for example to free Box filament caught in the hub. It homes X and Y first if needed, then runs the same cutter moves as a filament change. The piece below the cut stays in the hotend until the next load pushes it out.

- The nozzle heater isn't changed. During the cut, the extruder may pull back with the nozzle cold but not push forward.
- It's refused while a print is running or paused, or while the Box is busy, including while a failed Box step waits for `FLOW_RETRY` or `FLOW_STOP`.

Every other cut, by hand, while paused, or in a filament change, also moves the toolhead off the cutter even if the cut stops with an error. If the toolhead is already stuck, see [The toolhead is stuck in the filament cutter](troubleshooting.md#the-toolhead-is-stuck-in-the-filament-cutter).

### Unloading and ejecting cold

QIDI's Box unload and eject first heat the nozzle to the top of the filament's range, 280 °C for some ASA. Between prints, Valve Oil runs the same steps without heating, from the touchscreen, Valve Oil UI, Fluidd, or the console:

```gcode
UNLOAD_FILAMENT_CONTROL SLOT=1
EJECT_FILAMENT_CONTROL SLOT=1
```

`COLD=1` asks for a cold unload and says why when it can't be one. `COLD=0` heats the nozzle as QIDI does. **Unload** and **Eject** on the QIDI Box card send `COLD=1` unless a print is paused. With no heat there's no ooze, so QIDI's wait and nozzle wipe at the end are skipped.

- While a print is running or paused, unloads heat as QIDI's do.
- The external spool's unload still heats.
- If a cold unload keeps failing, for example because the cut didn't go all the way through, **Stop** it, then unload from the console with `COLD=0`.

## Nozzle wipes after loads and unloads

After a load's purge, and after an unload that heated the nozzle, QIDI's Box code turns the nozzle off and wipes it at the waste chute. The part fan now runs at full speed from the first wipe until the load, unload, or tool change finishes, so the ooze cools and breaks off on the wiper. Between prints it keeps running until the nozzle is below 170 °C, then goes back to the speed it had. Nothing waits for it, and heating the nozzle or starting a print puts the fan back at once.

## Moving a slot by hand

`VO_BOX_SLOT_JOG` moves a slot's filament toward the toolhead or back toward the spool, for example to back filament off the hub or work a tangle loose:

```gcode
VO_BOX_SLOT_JOG SLOT=1 DISTANCE=-10
```

The QIDI Box card in Fluidd has **In** and **Out** buttons that jog the selected slot 10 mm.

`DISTANCE` is in mm, positive toward the toolhead, up to 1500 either way. `SPEED` is optional, 20 mm/s by default, up to 100. Slots are numbered from 0, so 1B is slot 1.

- The slot moves whatever its sensors read. The extruder doesn't turn, so jogging filament that's in the extruder pushes or pulls against its gears.
- A jog is refused while printing or while the Box is moving filament. It works while a print is paused and while a failed Box step waits, for example to free filament after [an unload stops](#filament-caught-at-the-toolhead).
- Jogging out past the slot's inlet sensor takes the filament out of the feeder, and jogging in won't grab it again. Push it back into the inlet by hand and the Box loads it as newly inserted filament.

## Editing QIDI's filament list

On Max 4 firmware `01.01.07.01` and later, the Vendor and Filament lists on the touchscreen and in Fluidd come from QIDI's filament files. Fluidd's **Filaments** page edits the list for the 0.4 mm nozzle, `filament-0.4.json`, the one Klipper and the touchscreen read:

- **Add** or **Duplicate** a filament, then set its vendor, name, type, nozzle temperatures, Box heating limit, chamber temperature, and whether it's a support material. A new vendor name adds that vendor. The new filament takes its other settings from the filament you duplicated, or from Generic's filament of the same type.
- **Edit** changes the same fields of any filament. Its ID stays, because Box slots refer to filaments by ID. **Remove** names any Box slot set to the filament before deleting it.
- The maximum nozzle temperature can't be above the printer's nozzle limit, the `max_temp` of its `[extruder]` (375 °C on the Max 4 and Plus 5). QIDI's Box loads and unloads, and on newer firmware QIDI's print start flush, heat to the filament's maximum, so a higher one would stop them with an error.
- Changes are saved straight away. Klipper, the Box, and the touchscreen use them after **Restart Klipper and touchscreen** on the page, or a reboot.
- **Export** downloads the list, and **Import** puts filaments from an exported file back.

The installer adds a `qidi_filament_config` folder to Fluidd's configuration files, linked to QIDI's filament files. The other nozzle sizes' files are there too and can be edited by hand. Keep them valid JSON, as a missing comma or bracket can break the touchscreen's filament list. Uninstall removes the link but never your edits.

> [!WARNING]
> These are QIDI's own files, not copies. Firmware updates replace them and remove your changes, so **Export** the list before updating and **Import** it afterwards. They aren't part of the installer's backups. The [spool brands' filaments](#anycubic-elegoo-bambu-lab-and-creality-filaments) come back by themselves.

### Filaments the nozzle can't reach

When Klipper starts, it takes out of every nozzle size's list each filament whose maximum is above the printer's nozzle limit, since loading it would stop with an error. On the Smart 5, at 315 °C, that's QIDI's PAHT-CF, PAHT-GF, UltraPA-CF25, PET-CF, PET-GF, PPS-CF, and PPS-GF, and 7 of the [spool brands' filaments](#anycubic-elegoo-bambu-lab-and-creality-filaments). The Max 4 and Plus 5 lose none. The touchscreen shows the change after the next restart.

The filaments taken out are kept in `~/printer_data/.vo_removed_filaments.json` and go back when you uninstall.

## Spool tags

With the [Valve Oil Box firmware](firmware.md#qidi-box-firmware), which the installer puts on every USB Box, the Box reads **Anycubic**, **Elegoo**, **Bambu Lab**, **Creality**, **TigerTag**, and **OpenTag3D** spool tags as well as QIDI's. They read as QIDI spools do, when you insert filament or with **Read RFID** on the touchscreen. Boxes on QIDI's firmware read only QIDI tags.

- A tag sets the slot to that brand's filament in QIDI's list, such as **Anycubic PLA High Speed**, **Elegoo Rapid PLA+**, **Bambu PLA Basic**, or **Creality Hyper PLA**. If the list has no such filament, the slot gets the brand's plain filament of that type, then Generic's, then QIDI's. A two-color Bambu Lab spool sets both colors. TigerTag and OpenTag3D tags name their brand, so a TigerTag spool from Polymaker sets the Polymaker filament. A filament you added yourself with the same name is used instead of this project's.
- Creality, TigerTag, and OpenTag3D support follows their published formats and hasn't been tried on real spools yet. If one doesn't read, [send a report](#spools-that-dont-read).
- Tags the Box can't read, such as OpenPrintTag, leave the slot's filament as it was.
- Each reader serves two slots, 1A with 1B and 1C with 1D. A spool may need a full turn before it reads.
- With [Spoolman](spoolman.md#spools-with-tags), a tag also brings its spool to the slot.

<a id="anycubic-elegoo-and-bambu-lab-filaments"></a>

### Anycubic, Elegoo, Bambu Lab, and Creality filaments

Klipper adds 30 Anycubic, 32 Elegoo, 49 Bambu Lab, and 34 Creality filaments to [QIDI's filament list](#editing-qidis-filament-list) when it starts, if they're missing, so you can pick them with or without tags. Their names and nozzle temperatures come from the vendors' slicer profiles, and their Box and drying settings from QIDI's filament of the same type. QIDI's filaments and yours are never changed. The touchscreen offers them for a print by their type, so an Anycubic PLA+ slot can print a PLA file (see [Touchscreen greying out filament of the right type](fixes.md#touchscreen-greying-out-filament-of-the-right-type)). After a firmware update replaces QIDI's list, they're added again once Valve Oil is reinstalled.

Bambu Lab's are listed under QIDI's **Bambu** vendor. Their IDs start with `QFX` (Anycubic), `QFY` (Elegoo), `QFZ` (Bambu Lab), and `QFW` (Creality). Uninstall leaves them in the list, since Box slots may use them.

It also adds Polymaker ASA under QIDI's own ID for it, `QFL23`, which QIDI's list on the printer leaves out. Without it, a slot holding it shows as Unknown.

When a Box slot or the external spool holds a filament whose ID isn't in the printer's list, a printer warning names the slot and the ID. Choose the slot's filament again to clear it.

### Writing spool tags

With the Valve Oil Box firmware, you can write a filament to a spool's RFID tag, so the Box sets the slot from it like a QIDI spool. Use it for spools with no tag, blank tags you stick on yourself, or an empty QIDI spool's tag. MIFARE Classic 1K, NTAG213, NTAG215, and NTAG216 work.

On the Box card in [Valve Oil UI](valve-oil-ui.md), or the QIDI Box card in Fluidd, select the slot and use **Write spool tag** beside the pencil. Pick the vendor, filament, and up to four colors.

- **Spool on an empty slot's rollers, filament not fed:** the Box turns the spool backward until its tag passes the reader, at most about one and a half turns.
- **Filament fed from the slot:** turn the spool slowly backward by hand for up to a minute.

The tag has to be on the side of the spool facing the reader, so turn the spool over if it isn't. Any filament in the printer's list can be written, including ones you added.

Only blank tags, tags in QIDI's layout (QIDI's spools, and tags other apps wrote for QIDI), and tags Valve Oil wrote are written. Tags holding other brands' data, Bambu Lab tags, and locked tags are left alone, and the dialog says why. A parked spool on the same reader is never written.

The commands behind it, for macros:

```gcode
VO_BOX_RFID_WRITE SLOT=2
VO_BOX_RFID_WRITE SLOT=2 FILAMENT=QFY08 COLORS=E5484D
```

Without `FILAMENT=` and `COLORS=` it writes the slot's saved filament and color. `NAME=0` leaves the name off, and `SECONDS=` (5 to 300, default 60) sets how long it waits when you turn the spool by hand. `VO_BOX_RFID_TEST SLOT= ACTION=SCAN` lists every tag a slot's reader sees, for diagnosing.

### Spools that don't read

When the Box reads a tag it doesn't recognize, Klipper saves it as `vo_rfid_<reason>_<reader>_<time>.json` in its log folder (Fluidd: **Logs**). To read a tag on purpose, put the spool in a slot without feeding its filament and run:

```gcode
VO_BOX_RFID_REPORT SLOT=7
```

Slots are numbered from 0, so 2D is slot 7. Turn the spool slowly by hand until it reports, within 60 seconds (`SECONDS=` up to 300). Attach the saved `vo_rfid_report_<slot>_<time>.json` to a [spool tag issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=spool-tag.yml) to get that brand supported. Reports never include the tag's serial number.

## Filaments missing from QIDI's list

If a Box slot or the external spool has a saved filament that isn't in QIDI's list, such as `None`, QIDI's load shut Klipper down with `Internal error on command:"LOAD_FILAMENT_CONTROL"`. The load now uses QIDI PLA Basic temperatures and the console names the saved filament. Choose the slot's filament again to clear it.

Setting the external spool to a filament that isn't in QIDI's list is refused with `External spool filament not changed`.

## Stuck Box loads

If a slot's filament sits at the Box hub but no slot is recorded as loaded, QIDI's load stops with `无法识别到已进料耗材` ("can't identify the loaded filament") and `Step BOX_UNLOAD failed. Pausing flow.` on every retry. This can happen when a Box disconnects while it feeds new filament to the hub.

The printer now remembers which slot fed the hub. When it can tell, the load unloads that slot and carries on. Otherwise the console lists the slots with filament. Follow the filament from the hub back to its slot, then save that slot and continue:

```gcode
SAVE_VARIABLE VARIABLE=last_load_slot VALUE='"slot1"'
FLOW_RETRY
```

Slots are numbered from 0, so `slot0` is 1A, `slot1` is 1B, and `slot4` is 2A. Include the `vo_box_loaded_slot` lines from `klippy.log` when [reporting a problem](troubleshooting.md#reporting-a-problem).

## Failed Box loads and unloads

When a step of a Box load, unload, or eject fails, QIDI pauses it with a line such as `Step BOX_LOAD failed. Pausing flow.`, usually after an error such as `Code:QDE_004_006; Message:Extruder loading failure.` The nozzle stays hot. The touchscreen offers no way out, but the QIDI Box card in Fluidd does, and so does the console:

- **`FLOW_RETRY`** heats the nozzle again and repeats the failed step.
- **`FLOW_STOP`** ends the paused flow. With no print running or paused, it also turns the nozzle off.

With QIDI's code, `FLOW_STOP` never finished and only a Klipper restart got the printer back. It now finishes straight away. A step that ends with an error, such as `Communication timeout during homing` from a Box motor, is now paused like a failed step, so Retry and Stop work. A load, unload, or eject outside a print also switches to absolute positioning first, which stops `Move out of range` failures after something left relative positioning on.

### Failed tool changes during a print

When a step of a filament change during a print fails, the print pauses, and **Resume** finishes the change and carries on. A step that ended with an error, such as `Error during homing b_endstop: Communication timeout during homing`, used to cancel the print. It now pauses it too, and the console says which step failed and why. Only a Klipper shutdown, such as a lost Box connection, still ends the print.

### Filament caught at the toolhead

An unload pulls the filament back with the extruder until the toolhead filament sensor clears. While the sensor still detected filament, QIDI kept pulling, shaking, and retrying for more than 400 mm and about a minute and a half, grinding the filament, before `Code:QDE_004_008; Message:Extruder unloading failure.`

The unload now stops once the extruder has pulled 20 mm past the pull-back without the sensor clearing, and the console says so, for example `Box unload of 1D stopped: the toolhead filament sensor still detects filament after the extruder pulled it back 105 mm, ...`. Something is holding the filament, at the toolhead (a cutter blade that hasn't sprung back, a swollen cut end) or in the Box (a slot feeder that won't turn). Free it, then:

- During a print, **Resume** tries the tool change again.
- Otherwise, **Retry** (`FLOW_RETRY`) repeats the unload, or **Stop** (`FLOW_STOP`) ends it.

The slot can be [jogged](#moving-a-slot-by-hand) meanwhile, for example `VO_BOX_SLOT_JOG SLOT=2 DISTANCE=-20` to pull 1C back, or **Out** on the Box card.

When Klipper didn't move the extruder at all, the message says so instead, and names the [cancelled part](#filament-changes-inside-a-cancelled-part) when that's why. Include the `vo_box_flow_recovery` lines from `klippy.log` when you report an unload that stopped.

### Filament changes inside a cancelled part

Klipper drops every move while a print is inside a part you've cancelled. OrcaSlicer marks where a part ends only when the next part starts, so a filament change right after a cancelled part ran without the toolhead or extruder. There was no cut, pull-back, or purge, and the unload stopped as if filament were [caught at the toolhead](#filament-caught-at-the-toolhead).

Moves now go through during a filament change and while the print is paused. The cancelled part's own lines are still skipped. This works with any slicer and with files already sliced.

### A slot that runs out during a tool change

When the loaded slot runs out and the print then changes tool, a bug in QIDI's Box code stops it with `'BoxExtruderStepper' object has no attribute 'loaded_stepper'`. The print is paused, and the console now says which slot ran out, for example `T3 paused the print: 1C ran out of filament. ...`. **Resume** loads the new tool's slot and carries on. Put filament in the slot that ran out before the print needs it again.

### Filament stopped between the hub and the toolhead

A load that gets filament to the Box hub but not to the toolhead, for example because the tube is longer than `FAST_LENGTH` allows for, leaves it in the tube. QIDI's Unload then did nothing but report success, and its Eject heated the nozzle first.

With no print running or paused, **Unload** and **Eject** of that slot now pull its filament back out of the hub without heating the nozzle:

- **Unload** parks the filament in the Box, ready to load again.
- **Eject** pulls it out of the slot's feeder.

If the printer can't tell which slot's filament is at the hub, nothing moves and the console says why.

### Unloading the external spool with a Box attached

With a Box attached, the external spool's **Unload**, in Fluidd's and Valve Oil UI's Box cards, is there while the toolhead sensor detects filament, the hub sensor detects none, and no print is running or paused. It heats the nozzle, cuts the filament, and pulls it out of the extruder, as the touchscreen's external spool unload does.

When the external spool was fed by hand after a Box load, QIDI's unload did nothing and said `传感器状态错误，请先清理耗材。` ("sensor state error, clear the filament first"). The unload now records the external spool as loaded first. This needs a USB Box.

## Resuming a paused print

Pausing turns the nozzle off. With the Box, **Resume** now moves the toolhead to the waste chute and heats the nozzle back up before QIDI's resume reloads the filament. QIDI's resume cut first, so after a long pause it stopped with `Extrude below minimum temp`.

## When a slot runs out during a print

When a slot runs out and QIDI's automatic reload doesn't take over, the print pauses. The print card on Valve Oil UI's Home then says which slot ran out and lists every Box slot that holds filament, each with its material. A slot holding the same filament, matched on color, filament, and vendor as automatic reload matches them, comes first. Pick a slot to continue the print from it. The printer heats the nozzle at the waste chute, loads that slot, purges, and carries on. The tool uses that slot for the rest of the print, so later tool changes load it too.

To carry on from the slot that ran out, put a new spool in it. It then shows on the card, and **Resume** also loads it. A slot of a different material is listed too, so check the material before picking it.

If the slot doesn't load, the print stays paused, the tool keeps the slot it had, and the card shows QIDI's reason, such as `QDE_004_006`. See [Failed Box loads and unloads](#failed-box-loads-and-unloads), then pick a slot again.

From the console, `VO_RUNOUT_CONTINUE SLOT=<n>` does the same, with slots counted from 0 (1A is 0, 1D is 3, 2A is 4). It's refused unless the print is paused because a Box slot ran out and the slot has filament at its inlet.

## Runouts during Box loads and unloads

A runout during a Box unload inside a resume or the print-start load used to be handled minutes later, once new filament was loaded. The print paused for nothing, or an idle printer homed and reported `Auto reload failed`. The runout is now handled only if the toolhead sensor still reports no filament and the print is still running.

## Connecting, disconnecting, and moving Boxes

QIDI's touchscreen app restarted Klipper whenever the USB Boxes it found changed, including a Box board briefly resetting. It could restart several times in a row, turn the heaters off, and restart during a print. It numbered Boxes by USB port, so a Box moved to another port took another Box's slots.

With Valve Oil:

- **A Box keeps its number,** and so its slots and tool mapping, on any USB port.
- **`box.cfg` changes only when the Boxes do.** Boxes dropping off USB and coming back leave it as it is.
- **A new Box** gets the lowest free number. While a Box is disconnected, the Boxes after it move up, and they get their numbers back when it returns.
- **Klipper restarts only while the printer is idle,** and the heaters are never turned off for it. Otherwise a printer warning says `A USB Box was connected or disconnected.`, and Klipper restarts once the printer is idle.

This applies to the touchscreen apps of Max 4 firmware `01.01.07.01` and `01.01.07.02`, Plus 5 firmware `01.01.02.01` and `01.01.02.02`, and Smart 5 firmware `01.01.02.01`. A `box.cfg` you've edited out of QIDI's layout is left as it is. RS-485 Boxes aren't affected.

## Box disconnects

See [Fixes](fixes.md#qidi-box-disconnects) for what this project changes, and [Troubleshooting](troubleshooting.md#box-link-monitor) to record why a Box drops.

## RS-485 Boxes

Max 4 firmware `01.01.07.01` and later, and Plus 5 and Smart 5 firmware `01.01.02.01` and later, support Boxes, buffers, and filament racks that connect over RS-485 through a USB adapter. This project hasn't been tested with RS-485 hardware yet, so it watches for it:

- **If you have RS-485 hardware,** the console asks you to open a [GitHub issue](https://github.com/thelegendtubaguy/valve-oil/issues) once per Klipper start. Attach `vo_box485_report.json` and `vo_box485.log` from the `logs` folder in Fluidd. Chip ids and USB serial numbers are replaced with codes that can't be traced back to your hardware. Nothing about how the hardware works is changed.
- **To write the report yourself,** run `VO_RS_BOX_REPORT`.
- **Without RS-485 hardware,** nothing is written. QIDI's `Can not find 485 device` log line is normal with USB Boxes. A newly connected adapter can take up to 30 seconds to be found.

> [!WARNING]
> Don't put a USB Box's id from `box.cfg` into `[box485] serial_port` in `printer.cfg`. It stops the `Can not find 485 device` lines, but QIDI's RS-485 code then takes that Box's connection and the Box drops. Set `serial_port` back to `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`.
