## Why

Valve Oil can assign Spoolman spools to QIDI Box slots, but connecting the printer to an existing Spoolman server requires editing Moonraker's configuration by hand. Operators need a way to set and verify the address without leaving Valve Oil.

## What Changes

- Configure an existing HTTP or HTTPS Spoolman server in **Settings → Add-ons**.
- Check the server from the printer before saving and show connected only when Moonraker confirms its connection.
- Refuse changes while printing, paused, or unable to verify printer state; preserve slot assignments and unrelated configuration.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: support configuration of an external Spoolman server through the Add-ons settings without installing it on the printer.

## Impact

Valve Oil UI and its add-ons service, the Moonraker `[spoolman]` server option and restart/status APIs, and operator documentation. No new runtime dependency or Klipper behavior change.
