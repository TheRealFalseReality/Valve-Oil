# Valve Oil documentation

[← Back to the README](../README.md)

## Using it

- [Installing, updating, and uninstalling](install.md): dry run, boards Valve Oil doesn't support yet, OS optimizations, slicer start G-code, QIDI firmware updates, automatic updates
- [Print start and end](print-start.md): what's faster, saved bed mesh, minimum chamber temperature, exhaust fan at start and end and with a heated chamber, staggered heating, keeping filament loaded, long pauses, cleaning the nozzle outside a print
- [QIDI Box](qidi-box.md): load and unload speed, eject, stuck and failed loads, Box heater, editing QIDI's filament list, spool tags from Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, and OpenTag3D, writing spool tags, RS-485 Boxes
- [Spoolman](spoolman.md): setting it up, a spool for each Box slot
- [Fluidd](fluidd.md): installing this project's Fluidd build, the Printer screen service, restarting the touchscreen app. For using Fluidd itself, see [thelegendtubaguy/fluidd](https://github.com/thelegendtubaguy/fluidd).
- [Add-ons](addons.md): installing OctoEverywhere, Obico, Tailscale, ZeroTier, and other optional programs from Fluidd
- [Valve Oil UI](valve-oil-ui.md): this project's own web interface at `/valve-oil/`, alongside Fluidd, with everything Fluidd does on these printers and the Updates screen
- [The VO screen](vo-screen.md): Valve Oil's touchscreen app in place of QIDI's, switching between the two, and what happens when it can't run
- [Valve Oil's Klipper](klipper.md): upstream Klipper v0.14 with QIDI's changes, beside QIDI's Klipper and run in its place, with a switch back
- [Tools](tools.md): load-cell check, probe and bed screw helpers, external spool runout sensor, input shaper calibration, bed soak test
- [Settings and commands](settings.md): everything you can change, in one table

## When something's wrong

- [Fixes for QIDI bugs](fixes.md)
- [If something goes wrong](troubleshooting.md): firmware updates that didn't start or finish, an empty `printer.cfg`, backups, restore, Box link monitor, Diagnostics, reporting problems
- [Recovering a printer that won't boot](recovering-an-unbootable-printer.md): a printer that stops at the boot logo with no network, over USB with ADB or maskrom, and saving its logs
- [Board firmware](firmware.md): the toolhead accelerometer fix, the QIDI Box shutdown fix and spool tag reading, and the Max 4 mainboard closed-loop reply fix, all flashed by the installer, and the Max 4's closed-loop motor drivers

## Details

- [What the installer changes](under-the-hood.md)
- [Changelog](../CHANGELOG.md)
- [Community-supported printers](community-printers.md): what they are, and what adding a printer takes
- [Run the dev branch and help test releases](../DEVELOPMENT.md)
