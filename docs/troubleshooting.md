# If something goes wrong

[← Back to the README](../README.md)

## The printer stops at the boot logo

If the touchscreen stays on the boot logo and the printer never joins the network, over Wi-Fi or Ethernet, see [Recovering a printer that won't boot](recovering-an-unbootable-printer.md). It gets the printer booting again over USB without wiping it, and saves its logs on the way.

## The installer stopped

Read the installer's output first. It says why it stopped, and when a check fails before it writes anything, nothing was changed. Each run also saves a log in `~/printer_data/logs`, such as `valve-oil-install-20261117-091402.log`, which the installer names when it stops. Attach it when you [report a problem](#reporting-a-problem).

**`[Errno 13] Permission denied: '/home/qidi/printer_data/.vo_installer.lock'`** or **`Could not validate previous package version.`** after an earlier run with `sudo`: install the current version, with or without `sudo`. It gives those files back to `qidi` before it starts.

**Klipper is stopped with an error,** such as `... is not a valid config section`:

- **A new install** refuses to start and changes nothing, with `Klipper isn't ready (error: ...), so nothing was installed.` Valve Oil isn't installed yet, so the error comes from the printer as it is. Fix it using the error Fluidd or the touchscreen shows, then run the installer again.
- **An update over an installed Valve Oil** may be what fixes the error, so it installs its Klipper files and restarts Klipper first. If Klipper still doesn't start, it puts its files back, changes nothing else, and stops with `Klipper still did not start with Valve Oil's files, so they were put back and nothing else was changed.` Fix the error shown in Fluidd and run the installer again.

Automatic updates and **Update now** don't install anything while Klipper isn't ready. They say `Klipper isn't ready; fix the error Fluidd shows, or run the Valve Oil installer`.

**`This release of Valve Oil doesn't support a board on this printer yet, so nothing was installed.`** Open the prefilled support issue link the installer printed above that line, and submit it. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet). If it says a Box `is listed in box.cfg but is not connected`, connect that Box, or remove it in the touchscreen's Box setup, and run the installer again.

**The install or uninstall was cut off** by a power cut or the printer restarting. Run the same command again. It finishes from wherever the stopped run got to. If an uninstall says `An earlier install stopped before it finished`, run the installer again first, then uninstall. If the next run says an earlier run left system changes it couldn't roll back, attach `~/printer_data/.vo_system_journal.json.set-aside-<time>` when you [report a problem](#reporting-a-problem).

**`A QIDI firmware update is in progress or did not finish; run ./install.sh to follow or finish it before anything else`:** run `~/valve-oil/install.sh`. See [A QIDI firmware update stopped part way](#a-qidi-firmware-update-stopped-part-way).

## The USB installer

**The Valve Oil package isn't listed under Firmware → Offline Update.** The drive must be formatted FAT32, with the `QD_Update` folder at its top level as the zip has it. Each printer lists only its own package, named `QD_MAX4_…` on the Max 4, `QD_PLUS5_…` on the Plus 5, and `S5_…` on the Smart 5.

**QIDI's app came back after the package installed, and Valve Oil's installer never appeared.** The installer can take several minutes to appear while the touchscreen app restarts and Klipper gets ready. If it never does, the drive has a log of why in `valve-oil/logs`, and the printer has one in `~/printer_data/logs`.

**The touchscreen says QIDI's update files are missing.** QIDI's Offline Update empties `/home/qidi/update` before it runs any package, and the drive had no copy of QIDI's files for this printer's firmware. Nothing else was changed. Extract QIDI's firmware files for your printer and version into `/home/qidi/update`, or run the Offline Update with QIDI's own package.

**Install stopped.** The screen names the step that didn't finish, why, and what state the printer was left in. The log is on the drive as `valve-oil-install.log`. **Try again** runs the install again, and **Quit** gives the touchscreen back to QIDI's app.

**The printer wasn't restarted.** The installer found that the printer would stop at its boot logo if it restarted. Don't turn the printer off. Run `~/valve-oil/install.sh` over SSH, which repairs it, then tap **Try again**, or see [Recovering a printer that won't boot](recovering-an-unbootable-printer.md).

## QIDI firmware updates

How the update runs is in [QIDI firmware updates](install.md#qidi-firmware-updates).

### The firmware update didn't start

The installer, the printer warning, and the **Valve Oil** section in Fluidd and Valve Oil UI give the reason after `The firmware update did not start:`. Nothing on the printer changed, and the update is tried again at the next install, or the next update check with automatic updates on.

| Reason | What to do |
|---|---|
| `a print is running or paused`, `a heater is set to a temperature`, or `Klipper didn't report whether the printer is idle` | Wait until the printer is idle, with every heater off, and Klipper is ready. |
| `The firmware update needs <N> MiB free in /home/qidi.` or `there isn't enough free space on the printer` | The update already removed old logs and QIDI's leftover download. Free up more space in `/home/qidi`, such as large G-code files, timelapse videos, or old `vo-macros-before-…zip` backups in `~/printer_data/`. `df -h /home/qidi` shows the free space. On the Max 4 the update needs about 2.1 GB. |
| `The firmware package could not be downloaded from this project's mirror` or `the firmware download couldn't be reached` | Check that the printer is online and can reach `github.com`. A partial download resumes next time. |
| `The downloaded firmware package does not match its pinned size and SHA-256.` | Try again. The bad download is deleted. If it keeps happening, [report it](#reporting-a-problem). |
| `sudo needs the qidi password, which isn't QIDI's default; run ./install.sh over SSH and enter it` | An install that couldn't ask for the [`qidi` password](install.md#the-qidi-password), such as `./install.sh --yes`, started the update. Run `./install.sh` over SSH and enter the password when asked, or run it with `sudo`. |
| `a board's bootloader or firmware isn't supported yet`, or `the THR firmware can't be updated for QIDI firmware … by this release` | Report the board with the link in its printer warning. |
| What to run first, such as `a mainboard firmware write wasn't verified; run ./mainboard-firmware.sh rescue first`, or `an earlier installer or firmware operation needs recovery first; run the Valve Oil installer to see what is needed` | Finish that first. See the board's [rescue](#a-board-flash-couldnt-be-verified), or [Restore a backup](#restore-a-backup). |
| `the printer's firmware is now …` | The QIDI firmware changed between the check and the start. Run the installer again. |

### A QIDI firmware update stopped part way

The touchscreen shows `The firmware update didn't finish. Don't turn the printer off. Open Fluidd on a computer to see what to do next.`, and Fluidd shows `A QIDI firmware update didn't finish.` with what to do. Once nothing prints and no heater is on, continue it by running `~/valve-oil/install.sh` over SSH, or with **Update now**. It continues from the step where it stopped.

What it says, and what to do:

- **`Installing QIDI firmware … failed`** or **`The board firmware could not be updated (…); no board was written.`**: run `./install.sh` to try again.
- **`A board firmware write could not be verified`**: the board may hold part of an image. See [A board flash couldn't be verified](#a-board-flash-couldnt-be-verified), then run `./install.sh` to finish the update.
- **`The mainboard was not found on USB`**: check that the printer is fully powered, then run `./install.sh`.
- **`The mainboard still runs firmware …, which the Klipper in QIDI firmware … can't use`**: update the mainboard from the touchscreen's firmware page, then run `./install.sh`.
- **`QIDI firmware … and the board firmware are installed, but installing Valve Oil for it failed`**: run `./install.sh` again.
- **`The firmware update stopped continuing at boot after 3 attempts`**: run `./install.sh` to continue it, and [report it](#reporting-a-problem) if it stops again.
- **`Not carried over:`** after a finished update, or **`The saved calibration could not be restored`**: that part of your saved calibration isn't in the new `printer.cfg`. Copy what you need by hand from `config/printer.cfg` in the backup the message names, or calibrate again. Don't restore that whole backup with `./restore.sh`, because it holds the old firmware's stock config files.
- **`This release can't continue the firmware update`**: another Valve Oil release started it. Run the command the message gives, which installs that release and finishes it.

The update's log is `~/.cache/valve-oil/firmware-update/update.log`, with QIDI's package output in `qidi-package.log` beside it.

### A board flash couldn't be verified

The board may hold part of an image. Klipper and the touchscreen stay stopped, and other installer commands refuse to run until the board is rescued. **Don't turn the printer off.** Run the command the installer printed, from `~/valve-oil`:

- Mainboard: `./mainboard-firmware.sh rescue`. See [If a flash fails](../firmware/MAINBOARD_FIRMWARE.md#if-a-flash-fails).
- USB Box: `./box-firmware.sh rescue --box N`. See [If a flash fails](../firmware/BOX_FIRMWARE.md#if-a-flash-fails).
- THR: nothing to run. Turn the printer off with its power switch, wait 10 seconds, and turn it on again. Valve Oil finishes the THR firmware as the printer starts. `./install.sh` finishes it too. See [If a THR flash is interrupted](firmware.md#if-a-thr-flash-is-interrupted).

If this happened during a QIDI firmware update, run `./install.sh` after the rescue to finish the update.

### The closed-loop motor drivers weren't updated

On the Max 4, a QIDI firmware update updates the closed-loop motor drivers only when both report exactly the firmware and hardware Valve Oil expects. The update's result and the **Valve Oil** section say which driver didn't and what it reported. Update them from the touchscreen's firmware page. If they should have been updated, use **Report this board** to open a support issue. See [Closed-loop motor drivers](firmware.md#closed-loop-motor-drivers).

### The closed-loop motor driver update failed

On the Max 4, the update stopped with `The closed-loop motor driver update failed:` and why. QIDI's firmware wasn't installed and the other driver wasn't touched. Klipper may say it can't reach the driver that failed. Run `./install.sh` again to retry, or update the motor drivers from the touchscreen's firmware page. If it keeps failing, open the support issue the result links. If it also says Valve Oil couldn't reset the motor drivers' connection, turn the printer off and on before using it. Don't print until both drivers report their firmware again.

## The touchscreen says "Printer service failed to start"

QIDI's touchscreen shows `Printer service failed to start` (`QDC_400_005_015_001`) when it couldn't reach Moonraker for a while, and keeps showing it after Moonraker is back. If Fluidd loads and shows the printer, restart the touchscreen app from Fluidd's power menu (see [Restart the touchscreen app](fluidd.md#restart-the-touchscreen-app)), or reboot the printer.

If Fluidd can't connect either, Moonraker isn't running. Over SSH, `systemctl status moonraker` shows why, and the end of `~/printer_data/logs/moonraker.log` usually names the error.

## The touchscreen says "Update failed. Please ensure the MCU is properly connected"

QIDI's touchscreen shows `Update failed. Please ensure the MCU is properly connected, then click "Restart Firmware" or retry the update.` (`QDC_100_005_000_001`) when Klipper reports `Can not update MCU 'mcu' config as it is shutdown`. Nothing was being flashed. Klipper restarted while a heater was on, and the board running that heater shut down. Press **Restart Firmware** on the touchscreen, or run `FIRMWARE_RESTART` from Fluidd's console.

## Klipper says `Option 'serial' in section 'mcu' must be specified`

Klipper shows this, and the touchscreen shows it under `QDC_100_005_000_001`, when `~/printer_data/config/printer.cfg` is empty. A factory reset isn't needed. Over SSH, put back `printer.cfg` from the newest backup of a Valve Oil install or update, and run the installer again, which puts back its own changes to the file:

```bash
cd ~/printer_data && ls -t vo-macros-before-*.zip | head -1
unzip -p <that backup>.zip config/printer.cfg > config/printer.cfg
cd ~/valve-oil && ./install.sh
```

Then press **Restart Firmware** on the touchscreen, or run `FIRMWARE_RESTART` from Fluidd's console. Calibration saved since that backup, such as an input shaper result, isn't in it, so run it again.

## The toolhead is stuck in the filament cutter

If a cut stopped with the toolhead pressed against the cutter, homing Y can catch on it. Turn the motors off with `M84`, or turn the printer off, slide the toolhead away from the cutter by hand, then home. On the Max 4 and Plus 5 the cutter is at the front left, so slide the toolhead right. On the Smart 5 it's at the front right, so slide it left.

## A filament change without a QIDI Box doesn't stop for a new spool

A filament change you add in the slicer, such as OrcaSlicer's **Change filament** on a layer, switches to another tool. With no USB Box, or with **Use QIDI Box** off, nothing loads the new tool's filament, so the printer purges at the chute and goes on with the filament already loaded. To swap the spool by hand partway through a print, add a pause at that layer instead (OrcaSlicer's **Add pause**). When the print pauses, unload and load from the touchscreen, Fluidd, or Valve Oil UI, then resume.

## The camera doesn't show in Fluidd

QIDI's `makerbase-webcam.service` can write an empty `device:` line into `~/printer_data/config/crowsnest.conf` at boot, and then Fluidd shows no camera. Run `sudo systemctl restart makerbase-webcam` over SSH. The camera comes back about 30 seconds later. If it still doesn't, `systemctl status crowsnest` and the end of `~/printer_data/logs/crowsnest.log` show why.

## Restore a backup

Every install and uninstall saves a backup `.zip` of your configuration under `/home/qidi/printer_data/`, named `vo-macros-before-optimize-...zip` or `vo-macros-before-uninstall-...zip`.

Restore interactively over SSH:

```bash
cd ~/valve-oil && ./restore.sh
```

Restore a specific backup:

```bash
cd ~/valve-oil && ./restore.sh --backup /home/qidi/printer_data/<backup-name>.zip
```

Restore refuses while a print is running or paused, or a heater is on. It stops Klipper, puts the backup's files back, and starts Klipper again. It uses `sudo` with QIDI's default password, `qiditech`, and asks for yours if it has been changed.

If restore completed and the recovery sentinel is still present, clear it with:

```bash
cd ~/valve-oil && ./install.sh --clear-recovery-sentinel
```

To remove everything instead, see [Uninstall](install.md#uninstall).

## Box link monitor

When a Box drops with `Lost communication with MCU 'mcu_boxN'`, nothing records why by default. The Box link monitor does. It's **off by default**. Turn it on from Fluidd's console:

```gcode
SAVE_VARIABLE VARIABLE=vo_box_link_monitor VALUE=1
```

It writes `printer_data/logs/vo_box_link.log`, which the [support bundle](#reporting-a-problem) includes. Set the variable back to `0` to stop recording. Both take effect without a restart.

**To find out why a Box dropped:**

1. Turn the Box off and on before printing.
2. After a drop, use `RESTART` or restart the Klipper service, not `FIRMWARE_RESTART`, so the monitor reads the Box before Klipper restarts it.

### Reading the log

The `reset-reason mcu_boxN` lines give the most serious reset each Box has had since it was turned on:

- `PowerOn`: nothing but power-on, or a power dip.
- `Software`: Klipper restarted the Box with `FIRMWARE_RESTART`, and nothing more serious happened.
- `IndependentWatchdog`: the Box's firmware stopped responding and its watchdog restarted it at least once.

## Diagnostics

**Diagnostics**, on the Diagnostics tab of Valve Oil UI's [System](valve-oil-ui.md#diagnostics) screen, checks the printer's `klippy.log` for faults Valve Oil knows, and says what each one means and what to do. Pick how far back to look: since Klipper last started, the last 24 hours, or the whole log. **Download report** saves what it found, to attach to an issue. **Download support bundle** downloads the [support bundle](#reporting-a-problem), which includes the last report.

Each finding says whether it needs you:

- **Needs attention:** it happened, and the Valve Oil release installed now doesn't fix it.
- **Fixed by the release installed now:** it happened on an earlier release.
- **Valve Oil repaired it:** it happened, and Valve Oil repaired it each time before it failed anything.
- **For reference:** QIDI's error codes, with the lines before each.

To check a log someone sent, run `python3 scripts/check_klippy_log.py klippy.log` from a copy of this repository. It also takes a support bundle's zip.

### Box unload stopped inside a cancelled part

A filament change ran inside a part you'd cancelled, and its moves were dropped, so the filament wasn't cut or pulled back. The current release lets a filament change's moves through a [cancelled part](qidi-box.md#filament-changes-inside-a-cancelled-part). If Diagnostics says it needs attention, update Valve Oil. To free the filament, see [Filament caught at the toolhead](qidi-box.md#filament-caught-at-the-toolhead).

### Box slot step clock

The Box's slot motor timing got out of step with Klipper's, so an unload pulled that slot back late or in bursts and the toolhead sensor never cleared. Diagnostics names the slot and how far off it was. It also shows **A slot's step clock was reset during a Box feed** when a load or unload homed another slot while the Box was feeding.

The current release lines the timing back up before each unload, so this needs nothing from you. If Diagnostics says it needs attention, update Valve Oil. Until then, restarting Klipper clears it until the next print start.

### The Box switched off a slot motor Klipper had on

The Box switched off a slot motor that Klipper still had on, so Klipper's next move of that slot didn't move the filament. If a load, unload, or jog of that slot didn't move the filament, run it again. [Report it](#reporting-a-problem) with the support bundle.

### The Box fed a slot during a Valve Oil move

The Box fed a slot, or switched its motor off, while Valve Oil was moving that slot: a [jog](qidi-box.md#moving-a-slot-by-hand), a spool turn, a spool tag read, or a Box load or unload move. The slot's filament may not be where either expected. Check the slot before its next load, and [report it](#reporting-a-problem) with the support bundle.

### The Box fed a slot while Klipper was moving it

The Box's auto-feed drove a slot's motor while Klipper was moving that slot, fed again after auto-feed was aborted, or the abort dropped Klipper's moves for that slot. Diagnostics says which. Check the slot's filament before its next load. If a load or unload stopped around that time, free the filament and run it again. [Report it](#reporting-a-problem) with the support bundle.

### Toolhead load-cell readings lost

Two parts of QIDI's code asked the toolhead's load cell for a reading at the same moment, and both lost it (`Data error, discard the data value=999.9` in `klippy.log`). A Box load around that time can stop with `QDE_004_024`, the filament failed to enter the extruder, whether or not it did. Check the filament at the nozzle and run the load again. [Report it](#reporting-a-problem) if it recurs.

### A board stopped taking Klipper's commands

A board, usually the toolhead board (THR), stopped taking Klipper's commands for several seconds while it went on sending its reports. On the THR the nozzle cools, and Klipper shuts down with an error that names something else, such as `Heater extruder not heating at expected rate`, `Probing failed due to printer shutdown`, or `MCU 'THR' shutdown: Missed scheduling of next digital out event`. The console says so, for example `THR took no commands from Klipper for about 42 s`.

Turn the printer off and reseat the board's cable at both ends. If it keeps happening, [report it](#reporting-a-problem) with the support bundle and say where the toolhead was each time.

### Box unload stopped with filament at the toolhead

An unload pulled the filament back and the toolhead filament sensor still detected it. If Diagnostics also shows a [slot step clock](#box-slot-step-clock) or a [cancelled part](#box-unload-stopped-inside-a-cancelled-part), that's the cause. Otherwise see [Filament caught at the toolhead](qidi-box.md#filament-caught-at-the-toolhead).

### QIDI error codes

Diagnostics lists every error code QIDI's Box code reported, `Code:QDE_004_008; Message:Extruder unloading failure.` for example, with the lines before it. The Box's codes:

| Code | Means |
|---|---|
| `QDE_004_001` | A slot didn't load to the Box hub; check the slot's filament and reload it |
| `QDE_004_003` | A slot didn't unload; unload it again |
| `QDE_004_005` | Load the slot named first |
| `QDE_004_006`, `QDE_004_024` | The filament didn't reach, or enter, the extruder |
| `QDE_004_008`, `QDE_004_009`, `QDE_004_025` | The extruder didn't unload; see [Box unload stopped with filament at the toolhead](#box-unload-stopped-with-filament-at-the-toolhead) |
| `QDE_004_013` | The Box detected filament wrapping around a spool |
| `QDE_004_016` | A slot ran out |
| `QDE_004_019` | Check that the PTFE tube isn't bent |
| `QDE_004_023` | Automatic reload after a runout failed |

## Reporting a problem

Open a [GitHub issue](https://github.com/thelegendtubaguy/valve-oil/issues/new/choose) and pick the form that fits. Each form asks for the printer details below, and for the logs that show what happened.

The quickest way is **Open an issue** under **Report a problem**, in the **Valve Oil** section of Fluidd's Settings or on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen. It downloads a support bundle, `valve-oil-support-<printer>-<time>.zip`, then opens the bug report form with the printer details filled in. Drag the zip into the form's **Logs and files**. **Download support bundle** on Valve Oil UI's [Diagnostics](valve-oil-ui.md#diagnostics) tab downloads the same bundle on its own.

The bundle holds the printer's logs, the output of the last update, add-on change, and QIDI firmware update, the last [Diagnostics](#diagnostics) report, and the printer details. Logs can show the printer's network addresses, so look through it before you attach it. It doesn't include what the installer printed over SSH, so paste that in yourself.

For a board Valve Oil doesn't support yet, use the link in the installer's output or in the board's printer warning instead. It opens the support form with the board's report filled in.

### Printer details

SSH into the printer, paste this whole block, and copy everything it prints into the issue. It only reads files; it changes nothing and works whether or not Valve Oil is installed.

```bash
python3 - <<'PY'
import json, os, re, subprocess
def run(*cmd):
    try: return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception as exc: return f"unavailable ({exc.__class__.__name__})"
home = os.path.expanduser("~")
state = os.path.join(home, "printer_data/config/vo_state.yaml")
try:
    text = open(state).read()
    print("Valve Oil:", re.search(r"^  version: *'?([0-9.]+)", text, re.M).group(1),
          "installed", re.search(r"^installed_at: *'?([^'\n]+)", text, re.M).group(1))
except Exception:
    print("Valve Oil: not installed")
try:
    for name, part in json.load(open("/home/qidi/update/firmware_manifest.json")).items():
        print(f"{name}: {part.get('version')} ({part.get('file')})")
except Exception as exc:
    print("Firmware manifest: unreadable", exc.__class__.__name__)
try:
    print("USB Boxes in box.cfg:", len(re.findall(r"^\[mcu mcu_box", open(os.path.join(home, "printer_data/config/box.cfg")).read(), re.M)))
except OSError:
    print("USB Boxes in box.cfg: no box.cfg")
print("Kernel:", run("uname", "-rv"))
print("Auto-updates:", "on" if os.path.isfile(os.path.join(home, "printer_data/.vo_auto_update_enrolled")) else "off")
print("zram:", "on" if "zram" in open("/proc/swaps").read() else "off")
print("AI detection:", run("systemctl", "is-active", "algo_app.service") or "unknown")
print("THR fix backups:", "yes" if os.path.isdir(os.path.join(home, "printer_data/.vo_thr_firmware_backups")) else "no")
try:
    import urllib.request
    q = "http://127.0.0.1:7125/printer/objects/query?print_stats=state&webhooks=state,state_message"
    s = json.load(urllib.request.urlopen(q, timeout=5))["result"]["status"]
    print("Klipper:", s["webhooks"]["state"], "/", s["print_stats"]["state"])
except Exception as exc:
    print("Klipper: no answer from Moonraker", exc.__class__.__name__)
PY
```

It prints the installed Valve Oil version, QIDI's firmware versions for every board, how many USB Boxes `box.cfg` lists, the kernel, whether automatic updates, zram, and QIDI AI detection are on, whether Valve Oil has saved toolhead board firmware backups, and Klipper's state.

### Logs

- **Support bundle:** **Report a problem → Open an issue**, in Valve Oil UI's **Updates** screen or Fluidd's **Settings → Valve Oil**, downloads `valve-oil-support-<printer>-<time>.zip`. It holds most of the logs below. See [Reporting a problem](#reporting-a-problem).
- **`klippy.log`:** in Fluidd, open **Configuration**, switch the file list to **logs**, and download `klippy.log`, or copy `~/printer_data/logs/klippy.log` over SSH. Get it right after the problem, before restarting Klipper again, since each restart starts a new log. If it's too big to attach, zip it.
- **Installer log:** each install, update, and uninstall saves `valve-oil-<run>-<date>.log` in `~/printer_data/logs`. The USB installer also saves it on the drive as `valve-oil-install.log`.
- **Installer output:** copy everything the installer printed, from the command to the end. For more detail, run it again with `--debug`, for example `~/valve-oil/install.sh --debug`.
- **Automatic update output:** `journalctl -u vo-auto-update.service --since "2 days ago"`.
- **QIDI firmware update output:** `~/.cache/valve-oil/firmware-update/update.log` and `qidi-package.log` beside it, and `journalctl -u vo-firmware-update.service --since "2 days ago"`.
- **Update now output:** `~/.cache/valve-oil/status/job.log`, the log **Show log** shows in Fluidd and Valve Oil UI.
- **Check now output:** `~/.cache/valve-oil/status/check.log`, from the last **Check now** on Valve Oil UI's Updates screen.
- **`moonraker.log`:** `~/printer_data/logs/moonraker.log`, for Fluidd or file upload problems.
- **The sliced file**, for print problems: attach the `.gcode` or `.gcode.3mf`, zipped.
