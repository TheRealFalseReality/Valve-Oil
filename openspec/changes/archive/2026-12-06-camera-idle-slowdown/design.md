## Context

ustreamer 5.47 runs under crowsnest, which builds its command line from `crowsnest.conf` and appends `custom_flags`. QIDI's `/root/auto-webcam-id.sh` rewrites only lines matching `device:` at boot, so another option in the camera section survives reboots. With `--slowdown`, ustreamer captures one frame a second while it has no stream client. Its snapshot handler serves the last captured frame and doesn't count as a client (checked in the 5.47 source and on the Max 4 and Smart 5, where snapshots 0.45 s apart returned the same frame). Measured with no viewer, the USB camera driver's kernel worker fell from 10.5% to 1.3% of a core on the Max 4 and from 16.9% to 1.9% on the Smart 5, so capture, not encoding, is the cost.

All three printers ship the same Moonraker camera entry: `qidi`, viewer `mjpegstreamer-adaptive`, `/webcam/?action=stream` and `/webcam/?action=snapshot`, stored in Moonraker's database. Moonraker's timelapse (`layermacro`, no parking by default) is enabled and takes a snapshot right after `TIMELAPSE_TAKE_FRAME`, without holding the toolhead.

## Goals / Non-Goals

**Goals:**
- Cut the camera's cost while nobody watches, without lower frame rates for anyone who does or stale timelapse frames.

**Non-Goals:**
- Changing resolution, frame rate, or encoder settings.
- Keeping full capture for snapshot readers outside a timelapse print (Obico, thumbnails), which get frames up to a second old.

## Decisions

- **`--slowdown` through a guarded option patch.** It is the one setting needed and crowsnest already supports it. The patch engine gains an `expected: null` variant meaning QIDI's config has no such option. Install adds it after the section's last option, and uninstall deletes it while it holds the desired value. Any other value is the operator's and is preserved. The existing ownership ledger, preflight, postflight, and dry run cover it unchanged. Alternatives: a wrapper around the ustreamer binary (outside crowsnest's config, invisible to operators) or a crowsnest drop-in (crowsnest has no flag hook in its environment).
- **The camera entry changes through Moonraker's webcam API, with its own record.** The entry lives in Moonraker's database, not in a host file, so the system ledger's file preimages don't fit. Install posts `service: mjpegstreamer` for the entry's UID when the entry is QIDI's (name, both URLs, source) with QIDI's viewer, and writes `~/printer_data/.vo_camera_entry.json` first. Uninstall restores the viewer only while the entry still has the one install set, then removes the record. This mirrors the filament database record, which uninstall restores the same way. Moonraker not answering leaves the entry and record as they are and says so. The next install switches it, and uninstall keeps the record until Moonraker answers.
- **The timelapse keeper lives in vo-qidi-agent.** It needs `print_stats.state` and the timelapse setting, and the agent already holds a Moonraker connection and subscription and always runs, so the keeper costs one coroutine rather than a new process. It is not one of QIDI's app duties, and the agent's docstring says so. It will move into the planned Rust services binary with the agent. It opens `/stream?zero_data=1`, which ustreamer counts as a stream client but answers with multipart headers only, reads and discards, reconnects after 5 s if crowsnest restarts, and closes when the print stops printing or the timelapse is off. The timelapse setting is read when a print starts printing and on each timelapse event.
- **crowsnest restarts only when it disagrees with its config.** After install and uninstall, the installer compares `--slowdown` in the running ustreamer's command line with `crowsnest.conf`, and restarts crowsnest through Moonraker only when they differ and no print runs. A failed or skipped restart is reported and doesn't fail the run. The next install retries it, since the comparison doesn't depend on what this run changed.

## Risks / Trade-offs

- [Snapshot readers outside timelapse prints see frames up to a second old] → They poll slowly (Obico, the settings thumbnails), and the switched camera entry moves interactive viewers to the stream.
- [QIDI's touchscreen app can post webcam entries (it has the `server.webcams.post_item` method)] → If it writes QIDI's viewer back, the next install switches it again. Hardware testing checks the entry after the app restarts.
- [A missing `crowsnest.conf` stops install preflight, like any guarded patch target] → QIDI ships it on every admitted firmware, and its boot script recreates it when missing.
