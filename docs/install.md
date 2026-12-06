# Installing, updating, and uninstalling

[← Back to the README](../README.md)

## Install

SSH into your printer as `qidi@<your printer's ip>` and run:

```bash
/bin/bash -c "$(curl -fsSL https://github.com/thelegendtubaguy/valve-oil/releases/latest/download/install-latest.sh)"
```

Running it with `sudo` works the same, and the installer doesn't ask for the password again. Without `sudo`, it runs as `qidi` and asks for the [`qidi` password](#the-qidi-password) when a step needs `sudo` and the password isn't QIDI's default. The same goes for `restore.sh`, `auto-update.sh`, and `box-firmware.sh`.

Before writing anything, the installer checks the printer, its firmware (see [Supported printers](../README.md#supported-printers)), its state, and free space, and backs up your configuration. It needs Python 3.9, which every supported printer has. On a [community-supported printer](community-printers.md), it tells you that releases may ship without being tested on it.

A new install needs a printer that works on QIDI's firmware as it is. If Klipper isn't ready, for example stopped with a config error, the installer shows Klipper's error and installs nothing. Fix the error first. See [Klipper is stopped with an error](troubleshooting.md#the-installer-stopped).

The installer then reads the bootloader and firmware of the toolhead board (THR), the mainboard, and each USB QIDI Box, without changing them. Klipper and the touchscreen stop for under a minute while it does. An update reads only the boards that aren't on Valve Oil's firmware yet. A new install on a board this release doesn't support is refused. See [Boards Valve Oil doesn't support yet](#boards-valve-oil-doesnt-support-yet).

On an older QIDI firmware this release updates from, it updates the QIDI firmware first, without asking, and that update installs Valve Oil itself. See [QIDI firmware updates](#qidi-firmware-updates).

The installer asks all its questions first, shows a summary of what it will do, and asks `Install now?`. Answer `N` and nothing changes. After `Y`, it needs nothing more from you. It asks about:

- **Automatic updates**, while they're off. See [Automatic updates](#automatic-updates).
- **Using the VO screen**, Valve Oil's touchscreen app, on a new install. See [The VO screen](vo-screen.md).

It doesn't ask about the rest:

- **QIDI Box support:** a new install that finds QIDI Boxes turns Box support on. Later installs leave it as you set it.
- **Tool-to-slot mappings:** a tool with no slot gets the slot with its number. Mappings you've set are kept.
- **Restarting Klipper:** every install ends by restarting Klipper once the printer is idle.
- **Rebooting:** when the [OS optimizations](#os-optimizations) need it, the printer reboots a few seconds after the install finishes.
- **QIDI's AI detection:** every install turns it off. See [QIDI's AI detection](settings.md#qidis-ai-detection).

### Install from a USB drive

The USB installer starts from QIDI's touchscreen app, so with the [VO screen](vo-screen.md#installing-from-a-usb-drive) on the touchscreen, switch to QIDI's app first.

You can install from the touchscreen with a USB drive, without SSH or a computer at the printer:

1. Download `valve-oil-usb-<version>.zip` from the [latest release](https://github.com/thelegendtubaguy/valve-oil/releases/latest).
2. Extract it to the top folder of a FAT32 USB drive. The drive then has a `QD_Update` folder and a `valve-oil` folder. The same drive works on the Max 4, the Plus 5, and the Smart 5.
3. Plug the drive into the printer. On the touchscreen, open **Firmware → Offline Update** and choose the Valve Oil package.
4. QIDI's app installs the package and restarts. The touchscreen then shows Valve Oil's installer, which reads the printer's boards before it shows what it found. On the Smart 5 that takes about two minutes.
5. Answer its questions, check the summary, and tap **Install**. Nothing changes before that tap. **Quit** on any screen before it gives the touchscreen back to QIDI's app.
6. The install runs by itself. Keep the printer, and every QIDI Box, on.
7. When it's done, take the drive out. The printer restarts by itself. Leaving the drive in is harmless.

The installer saves its log on the drive as `valve-oil-install.log`, and on the printer in `~/printer_data/logs`. **Log** on any screen shows its last lines.

QIDI's Offline Update empties QIDI's update folder, `/home/qidi/update`. The Valve Oil package puts QIDI's files back from the drive, whether you install or quit. On a QIDI firmware the drive has no copies for, the touchscreen says the folder was emptied and how to get QIDI's files back.

On an older QIDI firmware this release updates from, the [QIDI firmware update](#qidi-firmware-updates) runs first, from QIDI's package on the drive, with no network needed. That's why the download is about 600 MB.

On a printer that already has Valve Oil, the drive offers **Update** when it has a newer release, **Change settings**, and, when Valve Oil is up to date, **Install again** and **Restore a backup**. Uninstalling isn't on the drive. See [Uninstall](#uninstall).

### Logs

Every install, update, and uninstall saves a log in `~/printer_data/logs`, such as `valve-oil-install-20261117-091402.log`. Download it from Fluidd's **Logs**. When a run fails, the installer names its log. The newest 10 are kept.

### The touchscreen at boot

The touchscreen shows the Valve Oil logo at power-on instead of QIDI's, with an oil drop animation until the touchscreen app starts. If the installer doesn't recognize the printer's boot partition, it says `Kept QIDI's boot logo:` and why, and leaves QIDI's logo. [Uninstall](#uninstall) puts QIDI's logo back.

### The touchscreen during an install

While an install or update has Klipper stopped, the touchscreen shows Valve Oil's install screen with the step it's on, and can't be used. **Don't turn the printer off.** The touchscreen app you chose, QIDI's or the [VO screen](vo-screen.md), starts again when the install ends, whether it worked or not. If a board's firmware write can't be verified, the touchscreen stays on the install screen until you run the rescue command the installer printed.

An install restarts Klipper once the printer is idle, without asking. If a print or a heater has started by then, it leaves Klipper alone and says so.

At the end, without asking, it flashes [Valve Oil's board firmware](firmware.md) to each board that doesn't have it yet: the THR, the Max 4's mainboard, and each USB Box. Klipper and the touchscreen stop for a minute or two while it does. Keep the printer and every Box powered on until the installer finishes. **After the THR is flashed, run input shaper calibration before bed leveling or printing.**

While Valve Oil is installed, the touchscreen no longer offers QIDI's online firmware updates. Valve Oil delivers them instead. See [QIDI's own firmware updates](#qidis-own-firmware-updates).

After installing, close every Fluidd tab and open Fluidd again.

### Boards Valve Oil doesn't support yet

Valve Oil only flashes board bootloader and firmware builds it recognizes. When it finds one it doesn't:

- **On a new install**, nothing is installed and no board is changed. The installer names the board, such as `THR: its bootloader is not supported yet (bootloader SHA-256 …). Nothing was installed and the board was not changed.`, and prints a link to a prefilled support issue. Open it and submit it. A new install is also refused when a Box listed in the touchscreen's Box setup isn't connected (connect it, or remove it in the Box setup), or when the boards can't be read because Klipper isn't ready.
- **On an update**, an unsupported THR or mainboard keeps its firmware, and so does the other one of the two. Everything else updates, except the QIDI firmware. A printer warning, such as `The THR can't get Valve Oil's firmware yet.`, links to the prefilled issue. Once a release supports the board, the next install or automatic update flashes it.
- **An unsupported USB Box** keeps its firmware, with the warning `Box N can't get the Valve Oil Box firmware yet.`, and the rest of the install goes ahead. See [QIDI Box firmware](firmware.md#qidi-box-firmware).

An install after an uninstall counts as new.

### Dry run

To see what the installer would do without changing anything:

```bash
/bin/bash -c "$(curl -fsSL https://github.com/thelegendtubaguy/valve-oil/releases/latest/download/install-latest.sh)" -- --dry-run
```

A dry run reads no board and stops nothing. When a [QIDI firmware update](#qidi-firmware-updates) is waiting, it says what the update would do and anything that would keep it from starting.

### OS optimizations

Every install and update applies these. Each release is tested with them on. Uninstall asks whether to undo them.

- Fallback DNS servers `1.1.1.1` and `8.8.8.8`, on Max 4 firmware `01.01.06.03` only. Later QIDI firmware adds its own.
- The printer's package sources pointed at Debian's official servers.
- Unused services turned off: `xl2tpd`, `bluetooth`, and [QIDI's AI detection](settings.md#qidis-ai-detection), `algo_app`, on the Max 4, which runs it on the printer.
- [ADB](#adb) taken off the network.
- A fix for a broken QIDI boot service that left the printer's storage in slow synchronous mode.
- Compressed swap in memory ([zram](#zram-swap)), so the printer doesn't run out of memory.
- The CPU at full speed, so Klipper's short bursts of work don't start slowed down.
- Still images instead of animations on the touchscreen.

When an install turns on zram, the CPU setting, the service priorities, or the storage fix, the printer reboots by itself a few seconds after the install finishes, to confirm they start at boot. It never reboots while a print is running or paused or a heater is on. If the install left Klipper not ready, it says `The printer was not restarted:` and why, and the reboot waits for the next install. An automatic update reboots only once the printer has been idle for 10 minutes.

### The files the printer starts from

QIDI's touchscreen app can leave the printer unable to boot. On a printer without the `mkfs.fat` formatting tool, **Format External Storage** unpacks QIDI's own copy of `dosfstools` over the system and replaces the `/sbin` link with a folder. The printer keeps running, but the next time it starts it stops at the boot logo, with no network, SSH, or ADB. If yours is already stuck there, see [Recovering a printer that won't boot](recovering-an-unbootable-printer.md).

Every install and update checks for this first:

- When a folder has replaced `/sbin`, `/bin`, or `/lib`, the installer repairs it and says `Repaired /sbin` in its log.
- When it finds damage it can't repair, it installs nothing and says what it found. **Don't restart or switch off the printer then.** Follow [Recovering a printer that won't boot](recovering-an-unbootable-printer.md).
- When `dosfstools` isn't properly installed, the installer installs QIDI's package for it, so the touchscreen app never unpacks it again.

Uninstall keeps both. No reboot Valve Oil starts goes ahead while the printer wouldn't start again. It says `The printer was not restarted, because it wouldn't start again:` and what it found. Running the installer repairs it.

### Zram swap

The Max 4 has 486 MB of memory and no swap. When memory runs out, Klipper stalls, and a stall during a print can end it with `MCU 'mcu' shutdown: Missed scheduling of next digital out event`, often right when a print is cancelled. Zram gives the printer 256 MB of compressed swap in memory, which stops those stalls.

QIDI's kernel has no zram, so Valve Oil carries its own modules, built for the kernels of the Max 4, Plus 5, and Smart 5. After a QIDI update that changes the kernel, the printer runs without zram until a Valve Oil release supports it. To check that zram is on, run `cat /proc/swaps` over SSH and look for `/dev/zram0`.

### ADB

QIDI's system runs ADB (Android Debug Bridge) as `root`, with no password, on TCP port 5555 of every network the printer joins. Anyone who can reach the printer can run commands on it as root, and changing the `qidi` password doesn't stop them.

The installer takes ADB off the network. ADB over the USB-C port of the board inside the printer keeps working, as a way back onto a printer that has lost its network. Plug a cable from that port into a computer and run `adb shell`. A Mac's USB-C port may not see the board through a USB-C to USB-C cable. Use a USB-A port, or a USB-C to USB-A adapter.

To check that ADB is off the network, run `sudo ss -tlnp | grep 5555` over SSH. It should print nothing.

### The `qidi` password

The printer's `qidi` user comes with QIDI's default password, `qiditech`, which is the same on every QIDI printer. Valve Oil doesn't need it for what it does by itself. Automatic updates, **Update now**, **Uninstall**, add-on installs, and the Wi-Fi scan keep working after you change it, because they start as root through `systemd-run`, which QIDI's system lets `qidi` use without a password.

Change it in Valve Oil UI under **Settings → Password**, which asks for the current one first, or with `passwd` over SSH. After that, the installer and Valve Oil's scripts run over SSH as `qidi` ask for the new one when they need `sudo`.

A new password protects SSH logins and `sudo`. Programs already running on the printer as `qidi` can still get root without it, as QIDI's system allows.

### What QIDI's touchscreen app still does

QIDI's touchscreen app does much more than draw the screen, and two programs doing one job get in each other's way, as the app did with `box.cfg`. So Valve Oil does the app's background work on the printer and its network itself, and the app no longer does it. Its work with QIDI's cloud is done by nothing: Valve Oil [keeps the printer off QIDI's servers](settings.md#qidis-cloud). The app still draws the screen and does everything you do on it, including the offer to resume a print after a power cut. Its account screen shows **LAN Only Mode**.

Valve Oil now:

- **Records each print's progress** for resuming after a power cut, as the app did, so the touchscreen's resume offer and QIDI's resume work as before.
- **Resumes a print after a lost connection to a board,** a heater that didn't heat at the expected rate, or a full move queue, past the print's first layer, by restarting Klipper's firmware and resuming as the app did. When the restart ends with `Failed automated reset of MCU`, as when a Box's USB link dropped without the Box losing power, Valve Oil restarts Klipper's firmware once more, which the app didn't.
- **Mounts USB drives** at `USB` in the file list, with the app's settings, and unmounts them when they're removed. QIDI's other USB mounter, which mounted a drive again each time the system saw it, is switched off.
- **Keeps `MCU_ID.cfg` naming the mainboard,** and removes `SAVE_CONFIG`'s `printer-*.cfg` backups, at startup and when the mainboard connects, as the app did.
- **Saves the number of USB Boxes** for QIDI's Box macros.
- **Answers what QIDI's software asks the app for** through Moonraker: the print files, the official filament list, and the app's list of errors.
- **Announces the printer on the network,** so QIDI Studio finds it.

The touchscreen app also no longer reports the printer to QIDI's cloud, checks QIDI's servers for firmware updates, starts QIDI's P2P remote access, pauses a print for QIDI's AI detection, or runs `ntpdate`, which isn't installed on these printers. Nothing pauses for AI detection, since Valve Oil [keeps it off](settings.md#qidis-ai-detection).

This applies to the touchscreen apps of Max 4 firmware `01.01.07.01` and `01.01.07.02`, Plus 5 firmware `01.01.02.01` and `01.01.02.02`, and Smart 5 firmware `01.01.02.01`. With any other app, as after a QIDI firmware update until Valve Oil is installed again, the app does all of this itself and Valve Oil does none of it; the printer is kept off QIDI's servers either way. Uninstall puts QIDI's app back, which takes all of it back. Valve Oil's side logs to `journalctl -u vo-qidi-agent`.

## Slicer start G-code

> [!TIP]
> In OrcaSlicer 2.4.0 or later, subscribe to the [OrcaCloud bundle](https://cloud.orcaslicer.com/b/49f26b9c2101), which covers the Max 4 and the Plus 5. Your slicer then gets updates by itself, with nothing to copy and paste.

Otherwise, copy the machine G-code into your slicer by hand from the folder for your slicer and printer:

| Slicer | QIDI Max 4 | QIDI Plus 5 | QIDI Smart 5 |
|---|---|---|---|
| OrcaSlicer | [`orcaslicer_gcode/max4/`](../orcaslicer_gcode/max4/) | [`orcaslicer_gcode/plus5/`](../orcaslicer_gcode/plus5/) | [`orcaslicer_gcode/smart5/`](../orcaslicer_gcode/smart5/) |
| QIDI Studio | [`qidistudio_gcode/max4/`](../qidistudio_gcode/max4/) | [`qidistudio_gcode/plus5/`](../qidistudio_gcode/plus5/) | [`qidistudio_gcode/smart5/`](../qidistudio_gcode/smart5/) |

The two do the same thing. Only their placeholder syntax differs.

## Updating

Run the install command again, or press **Update now** in the **Valve Oil** section of Fluidd's Settings or on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen. Updates keep your settings. Both places show the installed release, the QIDI firmware, each board's firmware, and what's waiting. While something is waiting, a printer warning says so and what installs it.

The installer won't install, update, or uninstall while a print is running or paused, or while any heater, including the chamber and the Box dryers, has a target. It says `Cannot continue while a heater is on.` Turn the heaters off and run it again.

### QIDI firmware updates

Each Valve Oil release brings the printer to one QIDI firmware, the newest it supports:

| Printer | Valve Oil updates it to | From |
|---|---|---|
| QIDI Max 4 | `01.01.07.02` | `01.01.06.03`, `01.01.06.04`, `01.01.06.05`, `01.01.07.01` |
| QIDI Plus 5 | `01.01.02.02` | `01.01.02.01` |
| QIDI Smart 5 | `01.01.02.01` | nothing older yet |

On an older firmware, any install or update, automatic ones included, updates the QIDI firmware first, without asking. It says what it will do before it starts. It downloads QIDI's package from this project's mirror ([Max 4](https://github.com/thelegendtubaguy/Qidi-Max4-Defaults/releases), [Plus 5](https://github.com/thelegendtubaguy/Qidi-Plus5-Defaults/releases), [Smart 5](https://github.com/thelegendtubaguy/Qidi-Smart5-Defaults/releases)), installs it, flashes the boards that need it, and installs Valve Oil for the new firmware. On the Max 4 it also updates the [closed-loop X/Y motor drivers](firmware.md#closed-loop-motor-drivers) when QIDI's package changes their firmware.

**It takes 10 to 30 minutes, and the printer can't be used.** The touchscreen shows **Updating Firmware**, and Fluidd can't reach the printer for part of it. **Don't turn the printer off.** It carries on if your SSH session disconnects, and continues by itself if the power goes off, but a board that loses power while it's being flashed may not come back by itself.

**Afterwards, home the printer and run input shaper calibration before bed leveling or printing.**

**Your configuration.** QIDI's package replaces the config folder with QIDI's stock files, as a QIDI update from the touchscreen does. Valve Oil backs up your configuration first, then puts back your saved calibration (the `SAVE_CONFIG` block with bed mesh, input shaper, PID, and offsets) and your saved variables. Other changes you made to the config folder, such as your own macro files or edits to `printer.cfg` or `moonraker.conf`, aren't put back. They're in the [backup](troubleshooting.md#restore-a-backup).

**If it doesn't start,** it says `The firmware update did not start:` and why, then `Nothing was changed; it is tried again at the next install or update check.`, and Valve Oil installs for the current firmware as usual. It won't start while a print is running or paused, a heater is on, or a board needs recovery, or without enough free space (about 2.1 GB on the Max 4). When space is short, it first clears files the printer doesn't need, such as old rotated logs and download caches, but never your prints or timelapses. See [The firmware update didn't start](troubleshooting.md#the-firmware-update-didnt-start).

**The `qidi` password.** Automatic updates and **Update now** start the update without it. An install over SSH as `qidi` uses the password you entered, or QIDI's default. See [The `qidi` password](#the-qidi-password).

**If it stopped part way,** run `./install.sh` again. It continues the update once nothing is printing and no heater is on, or shows how it went if it already finished. Until then, other installer commands stop with `A QIDI firmware update is in progress or did not finish; run ./install.sh to follow or finish it before anything else`. See [A QIDI firmware update stopped part way](troubleshooting.md#a-qidi-firmware-update-stopped-part-way).

**China-region printers.** The mirror holds QIDI's global (`NA`) packages. On a printer that came with China-region firmware, the update installs the `NA` package, including its global network settings.

### QIDI's own firmware updates

While Valve Oil is installed, the touchscreen doesn't offer QIDI's online firmware updates, so a QIDI update can't remove Valve Oil or move the printer to firmware Valve Oil doesn't support yet. The touchscreen's **Update** for single boards, such as the closed-loop motor drivers, still works. This applies to the touchscreen apps Valve Oil has reviewed: Max 4 `01.01.07.01` and `01.01.07.02`, Plus 5 `01.01.02.01` and `01.01.02.02`, and Smart 5 `01.01.02.01`. Uninstalling Valve Oil brings QIDI's online updates back.

An update from a USB drive, or from a `QD_Mandatory_Update.zip` file, still installs QIDI's package. It's the way back onto a printer that can no longer be reached over the network. It removes much of Valve Oil, so run the install command again afterwards. Valve Oil keeps its record of what it changed outside the config folder, so a later [uninstall](#uninstall) still undoes everything.

### Automatic updates

The update check runs 5 minutes after the printer starts or an install finishes, then every hour.

- **Off:** it only looks. When something is waiting, the printer warning says `Automatic updates are off, so run the Valve Oil installer to install it.` Install it with the install command or **Update now**.
- **On:** it installs what's waiting by itself while the printer is idle, with Klipper ready, no print running or paused, and every heater target 0. That includes new Valve Oil releases, the [QIDI firmware update](#qidi-firmware-updates), and board firmware, such as for a newly connected USB Box. Klipper and the touchscreen stop while boards are read or flashed. Keep the printer and every Box powered on while an update runs. When something can't install yet, the warning says `Automatic updates are on, but it hasn't been installed yet:` and why.

Turn automatic updates on or off with the **Automatic updates** switch in Fluidd's **Valve Oil** settings or on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen, by answering the installer's question, or over SSH:

```bash
~/valve-oil/auto-update.sh --enable    # turn automatic updates on
~/valve-oil/auto-update.sh --disable   # turn them off
~/valve-oil/auto-update.sh --status    # whether they're on, the update window, the last check, and what's waiting
~/valve-oil/auto-update.sh --run       # check now; installs only with automatic updates on
~/valve-oil/auto-update.sh --run --check-only   # check now and install nothing, as Check now does
```

**Check now**, on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen, runs the check straight away instead of waiting for the next hour. It only looks, with automatic updates on or off, so it installs nothing and the printer can keep printing. The screen then shows what's waiting, and **Update now** installs it. Automatic updates still install it at their next check. It can't start while another check, an update, or an uninstall runs, and **Update now** and **Uninstall** can't start until it finishes.

Automatic updates don't need the `qidi` password, so they keep working after you [change it](#the-qidi-password).

#### Experimental updates

**Receive experimental updates**, on Valve Oil UI's **Updates** screen, switches the update check and **Update now** from releases to the development builds published from the `dev` branch. It's off by default. **Automatic updates** still decides whether the check installs anything. Development builds haven't had a release's testing. See [Running the dev branch](../DEVELOPMENT.md).

Turning it off installs nothing older. The development build stays until a stable release at least as new is out. An update never installs a Valve Oil older than the one installed. Uninstall turns experimental updates off.

#### Update window

An **Update window** sets the hours automatic updates start in, such as 02:00 to 05:00. Outside it, the hourly check still shows what's waiting but installs nothing. A window can run past midnight, such as 22:00 to 04:00. An update starts within the window's first hour and may run past its end. Each check does one step, so when a release, QIDI firmware, and board firmware are all waiting, a short window can spread them over several nights. **Update now** and `./install.sh` ignore the window.

The window is read in your timezone. The first install looks it up from the printer's public internet address (`ipapi.co`, or `worldtimeapi.org` if that doesn't answer). Setting a window in Fluidd or Valve Oil UI saves your browser's timezone when none is saved yet, and **Use <timezone>** switches to the browser's. Without a timezone, the window is read in UTC.

Set the window under the **Automatic updates** switch in Fluidd's **Valve Oil** settings or on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen, or over SSH:

```bash
~/valve-oil/auto-update.sh --window 2-5                 # 02:00 to 05:00
~/valve-oil/auto-update.sh --window 22-4                # 22:00 to 04:00, past midnight
~/valve-oil/auto-update.sh --window any                 # any hour
~/valve-oil/auto-update.sh --timezone America/Chicago   # the timezone the window is read in
```

#### The chamber light

Stock `printer.cfg` turns the chamber light on whenever Klipper starts, and an update restarts Klipper. When the light is off as an automatic update starts, Valve Oil keeps it off through the update and the restarts that follow. It may come on for a few seconds while Klipper starts.

## Uninstall

```bash
~/valve-oil/install.sh --uninstall --plain
```

Or fetch the latest installer and uninstall with it:

```bash
/bin/bash -c "$(curl -fsSL https://github.com/thelegendtubaguy/valve-oil/releases/latest/download/install-latest.sh)" -- --uninstall
```

Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen also has **Uninstall**, which runs the same uninstall without the questions. It undoes the OS optimizations unless you turn that off, and restarts the printer if that needs it.

Uninstall puts back everything an install changed in QIDI's own files, including QIDI's Fluidd, Moonraker and Klipper files, and touchscreen app, so the touchscreen offers QIDI's firmware updates again. It removes the [VO screen](vo-screen.md) and gives the touchscreen back to QIDI's app. It turns automatic updates off. It asks whether to also undo the [OS optimizations](#os-optimizations) (`--keep-system-optimizations` keeps them without asking), and whether to restart the printer when that needs it (`--reboot-host` answers yes). Every question comes before anything is removed. Files you changed after installing are left alone and listed.

Uninstall also puts QIDI's firmware back on the THR, the Max 4's mainboard, and the USB Boxes, first, before it removes anything else. That can add up to ten minutes. **Keep the printer powered on until it finishes.** A Box on firmware Valve Oil didn't flash keeps it, and the QIDI firmware version stays as it is. A board it can't restore keeps its firmware, and the uninstall names the command to run later. If a write to a board can't be verified, the uninstall stops there and says what to run first. See [Board firmware](firmware.md).

Uninstall can't run while a [QIDI firmware update](#qidi-firmware-updates) is unfinished.
