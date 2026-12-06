## Why

QIDI's touchscreen app is closed, hides Klipper's real errors behind codes, and knows nothing of what Valve Oil adds. Valve Oil needs a touchscreen app of its own, the VO screen. PR #497 built one in Python with its switch and lifecycle, and on the printer it was too slow to use: about 15% of a core idle before a partial-redraw rework and 4 to 6% after it, 35 MB of memory, 3 seconds to its first frame, and close to 200 ms from a tap to the screen. Some of its screens also don't look like VO UI, so the two feel like different products. This change starts the VO screen again from what that work taught, as a Rust program whose every screen is designed and approved as a mockup first.

## What Changes

- Add the VO screen, Valve Oil's touchscreen app, for the Max 4, Plus 5, and Smart 5, as one Rust program. VO UI is the web UI; VO remote screen is the stream of the physical screen into VO UI and Fluidd. The three names mean those three things everywhere in the code and docs.
- Every screen is drawn as a mockup at each printer's screen size, in VO UI's look, and approved before it is built. The VO screen reads as the same product as VO UI.
- The VO screen meets a performance budget on the printer, set from a Rust spike measured on the Plus 5.
- The operator switches the touchscreen between QIDI's app and the VO screen from the VO screen or VO UI. Exactly one of the two runs, the choice holds across reboots, updates, QIDI firmware updates, and power cuts, and when the VO screen can't run QIDI's app takes the screen until the next boot.
- The VO screen is a UI like VO UI with the same ownership. It reads and controls the printer only through Moonraker, Klipper commands, and Valve Oil's status service, with VO UI's commands, guards, and confirmations, and offers only what VO UI offers.

## Capabilities

### New Capabilities

- `valve-oil-screen`: the VO screen, the operator's choice between it and QIDI's app, keeping the screen from going blank, how it looks and performs, and what it shows and controls.

### Modified Capabilities

- `installer-lifecycle`: restarts that name QIDI's touchscreen app start the app the operator chose, and Fluidd's control of QIDI's app leaves the VO screen alone while it is chosen.

## Impact

- A Rust program for the VO screen, cross-built for aarch64 Linux into the installer bundle, and its checks in `scripts/check_changed.py`.
- `installer/runtime/` and `installer/system/`: the screen choice, both apps' start checks, the switch, the fallback, and every place that stops or starts the touchscreen.
- `installer/system/vo_status.py` and `ui/`: the switch in VO UI and its status-service endpoint.
- `docs/` (a VO screen page, `settings.md`, `under-the-hood.md`) and `CHANGELOG.md`.
