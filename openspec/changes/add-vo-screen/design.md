## Context

`qidiclient` draws the touchscreen with LVGL and holds `/dev/fb0` and the touch device. `take-over-qidi-app-duties` and `always-run-qidi-app-duties` moved everything else it did into Valve Oil's services, which run whichever app is on the screen, so stopping it loses nothing.

Every supported printer has an 800×480 panel with Goodix capacitive touch. The Max 4's framebuffer is 800×480 landscape; the Plus 5's and the Smart 5's are 480×800 with the panel mounted turned (read from `/sys/class/graphics/fb0` on each, 2026-12-06). The Plus 5's and Smart 5's glass is smaller than the Max 4's, so the same pixels are smaller under a finger; no printer reports its physical size. The host is four Cortex-A35 cores at about 1.1 GHz with about 480 MB of memory, and Klipper's main thread already uses about a quarter of a core while printing.

PR #497 built the VO screen in Python on the USB installer's drawing code, with the lifecycle below. Its branch at `fa7092c7` keeps that work: the choice and start checks (`installer/runtime/touchscreen.py`, `vo_screen_service.py`, `screen_switch.py`, `installer/system/vo_screen_check.py`), the switch's status-service endpoint and VO UI section, the Settings, Klipper-stopped, and sleep screens, and their tests. The rewrite may take any of it back where it still fits. None of it shipped.

Measured on the printers (2026-12-06), Home and Printing with the same Moonraker data:

| Plus 5 | Python, after partial redraw | Rust spike |
|---|---|---|
| CPU idle (about 1 update/s) | 4.1% of a core | 0.55% |
| CPU printing (4 updates/s) | 5.8% | 1.35% |
| CPU printing with a tap every 1.5 s | 16.9% | 2.25% |
| Memory (RSS) | 35 MB | 7.4 MB |
| Start to first Home frame | 3.0 s | 0.7 s |
| Tap to last byte on the panel | 194 ms | 16 ms |
| A frame where nothing changed | 14 to 17 ms | about 2 ms |

Python's floor is its own: 1.5 s and most of the 35 MB to import before drawing anything, and a frame's layout costs 14 ms or more even when nothing changed.

## Goals / Non-Goals

**Goals:** an operator can run a print, manage Box filament, and recover from an error without QIDI's app; the VO screen looks like VO UI; it never costs a print CPU or memory it needs and answers a tap at once; the operator chooses which app owns the screen, exactly one runs, and the screen is never blank; the VO screen holds no ownership VO UI doesn't.

**Non-Goals:** a switch in Fluidd or QIDI's app; per-printer feature lists in the screen; cloud slicing; AI detection; replacing VO UI; installing from a USB drive while the VO screen is on; matching the Python prototype's pixels.

## Decisions

### Names

The VO screen is the touchscreen app (`vo-screen.service`, "VO screen" in docs). VO UI is the web UI at `/valve-oil/`. The VO remote screen is the stream of the physical screen (`vo-remote-screen.service`, `/vo-remote-screen/`). Nothing else uses these names.

### A Rust program

The VO screen is one statically linked Rust program for `aarch64-unknown-linux-musl`, built in the release pipeline and carried in the installer bundle, with no runtime beyond the kernel. It talks to Moonraker over its Unix socket, to the status service over loopback HTTP, and to the framebuffer, backlight, and touch device directly. It starts no other process. The Python prototype is not shipped or kept as a reference.

The VO screen is the `screen` subcommand of `vo-services`, the program `vo-services-in-rust` builds from the `rust/` workspace for Valve Oil's background services. That change sets where the source lives, how it is built and checked, and how the installer puts the program on the printer.

The spike that measured the numbers above used `serde_json` and `flate2` and plain threads, with no async runtime. The program records each frame as drawing steps and draws and writes to the panel only where the steps changed, which the Python prototype showed cuts the work most frames need to nothing.

### Looks like VO UI

The VO screen takes VO UI's look, not its own: the colors, type, spacing, corner radii, and components of VO UI's dark theme (`ui/src/styles.css`), and the same layout of a thing that appears in both, such as a Box slot, a heater, or the print card. A mockup of each screen is drawn at 800×480 and shown at the size of each printer's glass, and nothing is built until the operator has approved it. Touch targets are sized in millimetres on the smallest glass, not in pixels.

### Performance budget

On every printer, with the service's `Nice=`, CPU quota, and CPU pinning: at most 1% of a core idle and 2% while printing, at most 10 MB resident, a tap shown on the panel within 20 ms, and the first frame within 1 s of starting. The spike meets each with room.

### One choice, two apps

The operator's choice lives in `~/printer_data/.vo_screen.json` (`{"use": "valve_oil" | "qidi", "changed_at", "source"}`), written whole and flushed. A missing or unreadable file means the VO screen. The install prompt and `--keep-stock-screen` write it, and every installer run reads it.

While Valve Oil is installed both services stay installed and enabled, and each runs a check before it starts that skips the app that isn't chosen. `Conflicts=` is not used, because with it any start of `qidi-client` (Fluidd's service control, a QIDI firmware update, Valve Oil's own restarts) stops the VO screen and then skips `qidi-client`, leaving the screen blank. Every place the package stops or starts the touchscreen goes through one helper that acts on the chosen app: the installer's screen hold, the restart after Moonraker, uninstall, QIDI firmware updates and their boot resume, board flashing, and the boot animation's end.

On systemd 247, `ExecCondition=` exiting 1 to 254 skips a start without failing the unit, but `Restart=always`, which QIDI's unit has, restarts a skipped start every `RestartSec`, forever. Valve Oil's drop-in on `qidi-client.service` sets `Restart=on-failure` with `RestartForceExitStatus=0 SIGHUP SIGINT SIGTERM SIGPIPE`, which restarts the app after every exit `always` restarts on and leaves a skipped start stopped (measured with transient units on a Max 4).

### The switch

The switch is an installer operation that the status service starts, as for Update now. VO UI and the VO screen ask for it. It refuses while a print is running, paused, or starting, while an installer run holds the lock, or while a QIDI firmware update is pending, and reports why as `blocked_by`. It stops the running app, writes the choice, and starts the chosen app. A power cut at any point leaves the old choice or the new one, and the next boot starts whichever is recorded.

### Never blank

The VO screen's unit restarts on failure with a start limit. When the limit is hit, an `OnFailure=` unit records the fallback under `/run` and starts `qidi-client`, whose check allows it while that record exists. The choice stays on the VO screen, VO UI shows the VO screen's last error, and the next boot tries it again. A panel the VO screen can't draw on exits with status 78, which the unit doesn't restart, so QIDI's app takes the screen at once.

### Runs without root

The VO screen runs as `qidi` with the `video` and `input` groups, from a copy of its binary that only root can change, installed and restarted only after the bundle settles. A udev rule gives the `video` group the backlight's brightness file. The unit sets `Nice=`, a CPU quota, a memory ceiling, and CPU affinity off Klipper's cores.

### Same ownership as VO UI

The VO screen calls the same Moonraker methods, Klipper commands, and status-service actions as VO UI, with the same guards: moves, homing, motors off, and SAVE_CONFIG refused while printing, cancel and cool-down confirmed. It builds heater, fan, and tool controls from what Klipper reports, not from printer models. Updates, uninstall, the switch, and Wi-Fi go through the status service. Print-start and runout stages come from `print_stats_manager.sub_status`. The VO screen's own settings (brightness, sleep) are kept in Moonraker's database in VO UI's `valve_oil_ui` namespace.

### USB installs

The USB installer runs from QIDI's Offline Update page. With the VO screen on, an operator switches to QIDI's app or uninstalls Valve Oil first, and the docs say so.

## Risks / Trade-offs

- [A second language in the project] → one program with few dependencies, built by one command in the release pipeline, with its own tests in `scripts/check_changed.py`.
- [The VO screen takes CPU or memory from a print] → the budget above, measured on each printer before release, and the unit's limits.
- [Two programs on the framebuffer] → the start checks allow one app; every package path acts on the chosen app.
- [The VO screen drifts from VO UI] → screens are built from approved mockups in VO UI's look, and a feature reaches the VO screen only after VO UI has it.
- [QIDI firmware updates change `qidi-client.service`] → the drop-in lives in its own directory, and the installer and the hourly update check put it back like the other guarded host patches.

## Open Questions

- Each printer's visible screen size, for touch-target sizes.
