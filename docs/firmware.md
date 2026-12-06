# Board firmware

[← Back to the README](../README.md)

Valve Oil puts its own firmware on the printer's boards, with fixes for QIDI's: the toolhead board (THR) on every printer, the mainboard on the Max 4, and each USB QIDI Box. Every install and update, automatic ones included, flashes each board that doesn't have it yet, without asking. A board that already has it is left alone.

| Board | QIDI Max 4 | QIDI Plus 5 | QIDI Smart 5 |
|---|---|---|---|
| Toolhead board (THR) | [Valve Oil's](#toolhead-accelerometer-fix), `02.02.01.08-valve-oil.1` | [Valve Oil's](#toolhead-accelerometer-fix), `02.02.01.08-valve-oil.1` | [Valve Oil's](#toolhead-accelerometer-fix), `02.02.01.09-valve-oil.1` |
| Mainboard | [Valve Oil's](#mainboard-closed-loop-reply-fix), `02.01.01.12-valve-oil.1` | QIDI's, `02.01.01.12` | QIDI's, `02.01.01.110`, [left alone](#mainboard-closed-loop-reply-fix) |
| USB QIDI Box | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.1` | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.1` | [Valve Oil's](#qidi-box-firmware), `02.03.01.21-valve-oil.1` |
| Closed-loop X/Y motor drivers | [QIDI's, updated with a QIDI firmware update](#closed-loop-motor-drivers) | none | none |

The versions are what each board reports in Fluidd and `klippy.log`. Valve Oil's are QIDI's version followed by `-valve-oil.` and a revision number that goes up with each new build.

## How boards are flashed

Each board is flashed only while the printer is idle with every heater target at zero. Klipper and the touchscreen stop for about a minute while it happens. **Keep the printer and every Box powered on until it finishes.** Closing the SSH session or pressing Ctrl-C doesn't stop it.

Valve Oil flashes only bootloaders and firmware it recognizes. It keeps a copy of QIDI's firmware under `~/printer_data/` first, and reads the result back to check it. A board it can't flash safely, for example because a heater is on, keeps its firmware. The install still finishes, says why, and the next install tries again.

The THR and mainboard firmware are built for the newest QIDI firmware Valve Oil supports. On an older QIDI firmware, they're flashed once Valve Oil has [updated the QIDI firmware](install.md#qidi-firmware-updates). USB Boxes are flashed on any supported firmware.

A board whose bootloader or firmware Valve Oil doesn't recognize is never flashed. On a new install that stops the install; on an update it gets a printer warning with a prefilled support issue. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

[Uninstalling](install.md#uninstall) Valve Oil puts QIDI's firmware back on each board. To put it back on one board while Valve Oil stays installed, use that board's `restore` below.

## Toolhead accelerometer fix

QIDI's toolhead board (THR) firmware reads its accelerometer incorrectly, which affects input shaper calibration. That's true of the THR firmware on every supported printer and QIDI firmware. Valve Oil's THR firmware fixes it.

> [!IMPORTANT]
> **After the THR is flashed, run input shaper calibration before bed leveling or printing.** Your saved calibration stays in use, but it was measured with QIDI's firmware. Fluidd shows the warning `Run input shaper calibration.` until a new calibration is saved. Run input shaper calibration on its own, since the screen's calibration page runs bed leveling first when both are checked.

**If your board isn't supported:** see [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

To check or change the THR's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./thr-firmware.sh status    # which firmware the THR runs
./thr-firmware.sh install   # flash Valve Oil's THR firmware
./thr-firmware.sh restore   # put QIDI's stock THR firmware back
```

`install` and `restore` ask you to type `FLASH`, and need an idle printer with every heater target at zero. `restore` also works after an uninstall that couldn't put QIDI's firmware back. After a restore, the next install, or the next update check with automatic updates on, flashes Valve Oil's THR firmware again. For a THR with no backup of QIDI's firmware, see [Restore the stock THR firmware](../firmware/README.md#restore-the-stock-thr-firmware).

### If a THR flash is interrupted

Valve Oil finishes a THR flash that something interrupts, such as the installer being stopped, the SSH session closing, or the printer losing power.

- While the installer is still running, it finishes the flash before it goes on.
- Otherwise, turn the printer off with its power switch, wait 10 seconds, and turn it on again. Valve Oil finishes the flash before Klipper and the touchscreen start. `./install.sh` and `./thr-firmware.sh install` or `restore` finish it too. Until then, Klipper can't reach the THR, and the installer's other commands stop with `A THR firmware flash didn't finish`.
- If Valve Oil's firmware can't be put on, the THR gets QIDI's firmware back, and the next install or update tries again.

**Keep the printer powered on while the THR is flashed.** It takes a few seconds, once per printer. On most printers, Valve Oil finishes the flash after a power cut. Some THR bootloaders only listen for a few seconds after power-on, and on those a power cut at the wrong moment can leave the THR needing a programmer on its SWD pins. Which bootloaders do what is in [THR-only operations](../firmware/FLASHING.md).

<a id="qidi-box-shutdown-fix"></a>

## QIDI Box firmware

QIDI's USB Box firmware turns every Klipper shutdown of the Box, such as an emergency stop or a heater safety limit, into a restart. Klipper then reports `Lost communication with MCU 'mcu_boxN'` instead of the reason, and every other Box drops too. The Valve Oil Box firmware keeps the Box connected, so Klipper shows what actually happened.

It also lets the Box [read Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, and OpenTag3D spool tags](qidi-box.md#spool-tags) and [write spool tags](qidi-box.md#writing-spool-tags). QIDI's own spool tags read as before.

**When it's flashed:** after the rest of each install and update. A USB Box connected later is picked up by the next update check. With [automatic updates](install.md#automatic-updates) on, the check flashes it while the printer is idle. With them off, a printer warning says to run the installer. RS-485 Boxes have no firmware to flash.

A Box whose bootloader or firmware isn't supported yet is left as it is. Fluidd and Valve Oil UI show the warning `Box N can't get the Valve Oil Box firmware yet.` with a link to a prefilled [support issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=printer-support.yml). Attach `vo_box_firmware_box<N>.json` from **Logs** if the form says the report was too long for the link. If the warning also says to update that Box from the touchscreen's firmware page, try that first. A Box can ship with its board maker's firmware, such as `KLP_MCU_MKS_V1_1.1.1`, which QIDI's update replaces.

To check or change a Box's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./box-firmware.sh status    # which firmware each Box runs
./box-firmware.sh install   # flash it to every USB Box (or --box N)
./box-firmware.sh restore   # put QIDI's stock Box firmware back
```

`install` and `restore` ask you to type `FLASH`. A Box you put back on QIDI's firmware with `restore` stays on it through installs and update checks until you install the next Valve Oil release, or until you run `./box-firmware.sh install` for it.

**If a flash fails:** see [Valve Oil QIDI Box firmware](../firmware/BOX_FIRMWARE.md).

## Mainboard closed-loop reply fix

On the Max 4, the mainboard passes Klipper the answers from the closed-loop X and Y motor drivers. QIDI's mainboard firmware delays most of those answers by about 70 ms. Valve Oil's passes them on straight away, about ten times faster. The [X/Y step-loss monitor](tools.md#xy-step-loss-monitor) and QIDI's own motor checks work with either. Homing takes as long as before.

**When it's flashed:** on the Max 4, by every install and update. On an older QIDI firmware, it's flashed after Valve Oil has [updated the QIDI firmware](install.md#qidi-firmware-updates).

**On the Plus 5,** whose motors aren't closed-loop, the mainboard keeps QIDI's firmware. Valve Oil flashes QIDI's image only if a QIDI firmware it delivers changes the mainboard's version.

**On the Smart 5,** the mainboard is a different chip with no closed-loop drivers. Valve Oil neither reads nor flashes it, and `./mainboard-firmware.sh` stops without touching it.

To check or change the mainboard's firmware yourself, run these over SSH from the installer folder:

```sh
cd ~/valve-oil
./mainboard-firmware.sh status    # which firmware the mainboard runs
./mainboard-firmware.sh install   # flash Valve Oil's firmware (QIDI's on the Plus 5)
./mainboard-firmware.sh restore   # put QIDI's stock mainboard firmware back
```

The script asks you to type `FLASH`. After `restore` on the Max 4, the next install, or the next update check with automatic updates on, flashes Valve Oil's mainboard firmware again.

**If a flash fails:** see [Mainboard firmware](../firmware/MAINBOARD_FIRMWARE.md).

## Closed-loop motor drivers

The Max 4's closed-loop X and Y motor drivers have their own firmware. Valve Oil has no build of its own for them. When a [QIDI firmware update](install.md#qidi-firmware-updates) changes their version, Valve Oil updates them with QIDI's driver firmware from that package, as QIDI's update does. It does them first, one at a time, about a minute each, and turns the X and Y motors off, so home the printer afterwards.

- **A driver is updated only when it reports exactly what Valve Oil expects.** If either driver reports anything else, neither is touched and the rest of the update goes ahead. The update's result and the **Valve Oil** section in Fluidd and Valve Oil UI name the driver, with a **Report this board** link. Update them from the touchscreen's firmware page, which still works.
- **A driver that doesn't take its firmware after three tries stops the update** before QIDI's package is installed. See [The closed-loop motor driver update failed](troubleshooting.md#the-closed-loop-motor-driver-update-failed).
- **Keep the printer powered on.** If the power goes off during a driver update, the update tries that driver again when the printer starts.
