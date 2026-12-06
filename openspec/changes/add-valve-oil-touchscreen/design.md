## Context

`qidiclient` runs as root, pinned to CPU 0, holds `/dev/fb0` and `/dev/input/event0`, and draws with LVGL. Besides drawing it writes Box configuration, keeps power-loss resume, mounts USB drives, installs QIDI firmware, and sets the clock. `take-over-qidi-app-duties` (PR #433) moves that work into Valve Oil services, so after it lands `qidiclient` only draws and stopping it loses nothing.

The screen is 800×480 landscape on the Max 4 and Plus 5; the Plus 5's framebuffer is 480×800 with the picture turned 90° counterclockwise. The host has four cores and 486 MB of memory, and Klipper's main thread already uses about a quarter of a core while printing. `qidiclient` holds 38 to 72 MB.

Valve Oil already draws to the framebuffer without third-party modules: `installer/runtime/touch_canvas.py` and `touch_ui.py` (the USB installer's front end) with images rendered at build time, and `update_screen.py` for the update screens.

PR #497 holds a contributor's prototype, `installer/system/vo_touchscreen.py`, wired in as `vo-touchscreen.service`. A review on 2026-12-05 kept about 40% of its 9,360 lines and found defects in the rest: moves and motors-off allowed during a print, heaters left on by an abandoned heated mesh, fan objects no printer has, root shell commands in the UI, a service running as root from files the `qidi` user can write, and switch paths that leave the screen blank. It is a source of reviewed logic, not the base.

## Goals / Non-Goals

**Goals:** an operator can run a print, manage Box filament, and recover from an error without QIDI's app; the operator chooses which app owns the screen; exactly one app runs and the screen is never blank; the VO screen never costs a print CPU or memory it needs; the VO screen holds no ownership VO UI doesn't.

**Non-Goals:** a switch in Fluidd or QIDI's app; per-printer feature lists in the screen; cloud slicing; AI detection; replacing VO UI; installing from a USB drive while the VO screen is on.

## Decisions

### Names

The VO screen is the touchscreen app: `vo-screen.service`, `installer/system/vo_screen/`, "VO screen" in docs. VO UI is the web UI at `/valve-oil/`. The VO remote screen is the stream of the physical screen (`vo-remote-screen.service`, `/vo-remote-screen/` after its rename release). Nothing else uses these names.

### One choice, two apps

The operator's choice lives in `~/printer_data/.vo_screen.json` (`{"use": "valve_oil" | "qidi", "changed_at", "source"}`), written whole and flushed like `.vo_klipper.json`. A missing or unreadable file means the VO screen. The install prompt and `--keep-stock-screen` write it, and every installer run reads it; the installer ledger keeps no copy of the choice.

While Valve Oil is installed both services stay installed and enabled, and each checks the choice before it starts. The VO screen's unit, and a Valve Oil drop-in on `qidi-client.service`, run a small check that exits non-zero for the app that isn't chosen, so systemd skips its start. `Conflicts=` is not used, because with it any start or restart of `qidi-client` (Fluidd's service control, a QIDI firmware update, Valve Oil's own restarts) stops the VO screen and then skips `qidi-client`, leaving the screen blank. With the conditions alone, a start of the app that isn't chosen is skipped and the running app is untouched.

Every place the package stops or starts "the touchscreen" goes through one helper that acts on the chosen app: the installer's screen hold and hand-back, the restart after Moonraker, uninstall, QIDI firmware updates (including the resume at boot), board flashing, and the boot animation's end, which today waits for a `qidiclient` process. A path stops the app only if it was running and starts it again only then.

Alternatives: keeping the choice in the installer ledger (the prototype's `policy["touchscreen"]`) splits it from what systemd sees and lets the screen's own switch be undone by the next update; conditioning `qidi-client` on the VO unit file existing (the prototype's drop-in) makes uninstalling the VO screen the only way back.

### The switch

The switch is an installer operation, like update-now: VO UI and the VO screen ask the status service, which starts it with sudo. It refuses while a print is running, paused, or starting, while an installer run holds the lock, or while a QIDI firmware update is pending, and reports why as `blocked_by`. It stops the running app, writes the choice, and starts the chosen app. A power cut at any point leaves the old choice or the new one, and the next boot starts whichever is recorded.

### Never blank

The VO screen's unit restarts on failure with a start limit. When the limit is hit, an `OnFailure=` unit records the fallback under `/run` and starts `qidi-client`, whose check allows it while that record exists. The choice stays on the VO screen, VO UI shows that the VO screen failed and the last error from its log, and the next boot tries the VO screen again because `/run` is cleared. A panel whose size or rotation the VO screen doesn't know fails the same way, so a community-supported printer falls back to QIDI's app instead of drawing wrongly.

### Runs without root

The VO screen runs as `qidi` with the `video` and `input` groups, like the remote screen service, from a checked copy under `/usr/local/lib/vo-screen/` with `python3 -I`, like the status service. A udev rule gives the `video` group the backlight's brightness file. The installer replaces the copy and restarts the service only after the bundle settles, and a rolled-back update restarts it on the restored copy, so it never runs code from a bundle that was swapped out under it.

Settled while building it:

- The copy is written by `vo_screen_service.settle_app` after `settle_installed_bundle`, from the bundle the install ran, and again by the update check after it puts a failed update's bundle back. It isn't a ledger operation. Like the static builds it only ever replaces nothing or its own copy, so its restore is removal, which uninstall does by the copy's marker. A directory there without the marker is left alone, and the VO screen then counts as not installed.
- The copy holds the `vo_screen` package, `touch_ui.py`, `touch_canvas.py`, `update_screen.py`, `qr_code.py`, `installer/runtime/__init__.py`, the `installer/system/touchscreen/` images, and a generated `installer/__init__.py`, so no other `installer` package on the import path wins. A marker records the digest of every file. The copy is staged beside its place, compiled as root, and moved in with two renames, so the start check never sees half a copy.
- The unit runs `python3 -E -s -B -m installer.system.vo_screen` with the copy as its working directory. `-I` would drop the working directory from the import path, which `-m` needs, and `-E -s` keep the environment and the user's packages out as `-I` does.
- The VO screen exits 78 (`EX_CONFIG`) for a panel it can't draw on. The unit doesn't restart it for that exit (`RestartPreventExitStatus=`), so QIDI's app takes the screen at once.
- On systemd 247, `ExecCondition=` exiting 1 to 254 skips the start without failing the unit, but `Restart=always` restarts a skipped start every `RestartSec`. QIDI's drop-in sets `Restart=on-failure` with `RestartForceExitStatus=0 SIGHUP SIGINT SIGTERM SIGPIPE`, which restarts the app after every exit `always` restarts on and leaves a skipped start stopped (measured on the Max 4). `OnFailure=` of a service with `Restart=` fires only once the start limit is reached. The start check catches its own errors, letting QIDI's app start and keeping the VO screen from starting, and QIDI's drop-in lets QIDI's app start when the check program is missing.
- The boot animation knows the VO screen by `installer.system.vo_screen` in its process's command line, and ends as soon as it runs.

### Same ownership as VO UI

The VO screen calls the same Moonraker methods, Klipper commands, and status-service actions as VO UI, with the same guards. Toolhead moves, homing, motors off, and SAVE_CONFIG are refused while printing, and cancel and cool-down ask first. It builds heater, fan, and tool controls from the objects and configuration Klipper reports, not from printer models. Per-print choices are the ones VO UI's print dialog offers (`choose-mesh-and-polar-cooler-per-print`), sent through the same one-print Klipper command. Presets are VO UI's presets, with its stored shape and G-code. Print-start and runout stages come from Klipper's `print_stats_manager.sub_status`, and calibration results from Klipper's structured status, not from console text. Display settings (brightness, sleep) are kept in Moonraker's database in VO UI's `valve_oil_ui` namespace. The VO screen reaches the status service on loopback, where VO UI reaches it through nginx, and starts no subprocess.

Workflows that must survive the screen restarting, such as continuing after a runout (`continue-from-another-slot-after-runout`), run in Klipper, and the VO screen starts and watches them.

### Drawing

Each screen is its own module in `installer/system/vo_screen/`, drawn with `touch_canvas` and `touch_ui` widgets, with icons and the wordmark rendered at build time into the existing image bundle. Touch handling registers an action with each button instead of parsing button ids. Only changed regions are redrawn; the sleep screen is a static frame that moves at most once a minute. Moonraker is reached over one connection with request ids that are safe across threads, subscribing only to the fields the screens use.

### USB installs

The USB installer runs from QIDI's Offline Update page. With the VO screen on, an operator who needs it switches the touchscreen to QIDI's app, or uninstalls Valve Oil. The docs say so; the VO screen offers no USB install.

## Risks / Trade-offs

- [A `qidiclient` duty is missed and something stops working days later] → this change ships only after PR #433, and each duty is tested with the VO screen on before release.
- [Two programs on the framebuffer] → the start conditions allow one app; every package path acts on the chosen app; the boot animation hands over to either.
- [The VO screen takes CPU or memory from a print] → the unit's CPU quota, memory ceiling, CPUs, and priority, and a measured print with it running before release.
- [QIDI firmware updates change `qidi-client.service`] → the drop-in lives in its own directory, and the installer and the hourly update check put it back like the other guarded host patches.
- [A second UI to maintain beside VO UI] → features exist in VO UI and its services first; the VO screen only presents them.

## Migration Plan

The prototype's `vo-touchscreen.service`, its drop-in, and `scripts/deploy_touchscreen.sh` never shipped in a release. A test printer that ran the deploy script is cleaned up by hand before installing this change.

## Open Questions

- What other QIDI SOC packages do to `qidi-client.service`. Max 4 `01.01.07.01`'s `postinst` force-enables it only while migrating `/home/mks` to `/home/qidi`, never starts or stops it, leaves its drop-in directory alone, and cleans only `printer_data/config` and `printer_data/model`. Both apps stay enabled under this design, so a forced enable changes nothing. The Max 4 `01.01.07.02`, Plus 5, and Smart 5 packages are unread.
- The Smart 5 panel's size and rotation.
- What "Z all the way up" stops at.
- The wording of every screen. The font is Montserrat, as in the USB installer.
