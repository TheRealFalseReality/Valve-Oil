## Why

While Valve Oil is installed, QIDI's touchscreen app on the printer is Valve Oil's patched build. Valve Oil's agent, USB mounter, and Box monitor still read the app file before each run and do nothing when it isn't a reviewed patched build, leaving the duties to an app that may not run at all, as when the VO screen owns the touchscreen. The duties should be Valve Oil's whenever Valve Oil is installed.

## What Changes

- Valve Oil's agent, USB mounter, and Box monitor always do the app's duties while Valve Oil is installed, without reading the app on disk.
- The agent takes the name it registers with Moonraker from QIDI's firmware manifest instead of from the app build.
- The installed services carry no list of reviewed app builds.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `qidi-app-duties`: the duties don't depend on which app build is on disk.
- `qidi-box-config`: the Box monitor doesn't depend on which app build is on disk.

## Impact

- `installer/system/vo_qidi_agent.py`, `vo_usb_mount.py`, `vo_box_monitor.py`, and `installer/runtime/qidi_agent.py` and `box_config.py`.
- Their host tests, `docs/install.md`, and `docs/under-the-hood.md`. The takeover's unreleased changelog entry already says Valve Oil does these duties.
