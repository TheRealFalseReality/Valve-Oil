## Why

crowsnest's ustreamer captures every frame the camera sends, 10 to 15 a second, even with nobody watching. With no viewer connected on 2026-12-06, the USB camera driver's kernel worker took 16.9% of a core on the Smart 5 (1280x720) and 10.5% on the Max 4 (1920x1080), plus 2.5 to 2.9% for ustreamer. That is more than Moonraker uses at idle. With ustreamer's `--slowdown` the same printers measured 1.9% and 1.3%. These boards have no CPU to spare, during prints least of all.

## What Changes

- crowsnest starts ustreamer with `--slowdown`, through a guarded `custom_flags: --slowdown` in `crowsnest.conf`'s `[cam 1]`. With no stream client, the camera captures about one frame a second. A stream viewer gets full capture again within a tenth of a second.
- The installer's guarded option patches can add an option QIDI's config doesn't have. Install adds it, and uninstall removes it while it still holds the value install set.
- QIDI's camera entry in Moonraker (`qidi`, `mjpegstreamer-adaptive`) is switched to `mjpegstreamer` while it is still QIDI's. Snapshot-polling viewers would show one frame a second, because snapshots don't wake ustreamer. Uninstall switches it back while it is still as install left it.
- While a print runs with Moonraker's timelapse enabled, Valve Oil holds a headers-only stream client, so ustreamer captures at full rate and each timelapse frame is current. Timelapse frames are snapshots, which would otherwise be up to a second old.
- crowsnest restarts after install and uninstall when its running ustreamer's `--slowdown` differs from `crowsnest.conf`. It never restarts during a print.

## Capabilities

### New Capabilities
None.

### Modified Capabilities
- `installer-lifecycle`: adds the camera's capture while nobody watches, the camera entry Valve Oil serves, and the guarded option QIDI's config doesn't have.

## Impact

- `installer/package.yaml` (`crowsnest_slowdown`) and `installer/supported_upgrade_sources.yaml`.
- The patch engine (`klipper_cfg.py`, `patches.py`, `manifest.py`, `runner.py`, `uninstall.py`, `preflight.py`, `postflight.py`).
- `installer/runtime/camera.py`, with a new record file `~/printer_data/.vo_camera_entry.json`.
- `installer/system/vo_camera_keeper.py`, a helper run by `vo-qidi-agent.service`, installed through `qidi_agent.py`.
- Fluidd, Valve Oil UI, phone apps, Obico, and Moonraker's timelapse all read the camera. Stream viewers see no change. Snapshot readers outside a timelapse print get frames up to a second old.
