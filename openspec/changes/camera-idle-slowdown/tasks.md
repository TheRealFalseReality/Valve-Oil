## 1. Guarded option QIDI's config doesn't have

- [x] 1.1 Accept `expected: null` in `patches.set_options`, add the option on install and remove it on uninstall across collect, build, preflight, and postflight; verified by the lifecycle matrix test that installs on every admitted firmware, reinstalls unchanged, and uninstalls to QIDI's bytes
- [x] 1.2 Add `crowsnest_slowdown` to `installer/package.yaml` and its target to `installer/supported_upgrade_sources.yaml`; verified by `test_installer_compatibility` and operator `custom_flags` preserved in the matrix test

## 2. Camera entry and crowsnest

- [x] 2.1 `installer/runtime/camera.py` switches QIDI's camera entry with a record and restores it on uninstall, and restarts crowsnest when its running streamer differs from `crowsnest.conf`; verified by `installer/tests/host/test_camera.py`
- [x] 2.2 Call it after install and uninstall; verified by the installer core tests and `scripts/check_print_disruption.py`

## 3. Timelapse keeper

- [x] 3.1 `installer/system/vo_camera_keeper.py`, run by vo-qidi-agent, holds a `zero_data` stream while a timelapse print is printing; verified by `test_camera.py`'s keeper tests

## 4. Release and hardware

- [x] 4.1 CHANGELOG entry under the unreleased version; verified by `scripts/check_changed.py`
- [x] 4.2 Install on the Max 4, Plus 5, and Smart 5 twice each; verify the flag in `crowsnest.conf`, `--slowdown` on ustreamer, about 1 fps idle and full rate with a stream client open, the camera entry on `mjpegstreamer`, and the kernel worker plus ustreamer CPU over 30 s
- [x] 4.3 Check that QIDI's touchscreen app leaves the switched camera entry alone after it restarts, on a printer running it (Smart 5)
