## Why

A contributor's prototype touchscreen added screens Valve Oil UI doesn't have. The owner wants every user-facing feature to exist in Valve Oil UI first, backed by Valve Oil's services or Klipper, so the touchscreen can later call the same backend instead of carrying its own logic. Two of those features are owned by the status service: checking for updates on request, and Wi-Fi. The prototype did both inside the touchscreen process. It started the timer's update service itself, skipped the check when automatic updates were on, and called a check that was still running failed after 35 s. It listed Wi-Fi networks by parsing `nmcli`, which QIDI's firmware doesn't use, misread names with a colon in them, and had no guard against overlapping scans.

## What Changes

- **Check now.** The status service gains `POST api/check-now`, which runs the installed bundle's update check with a new `--check-only` flag. The check only publishes what is waiting, whether or not automatic updates are on. On an enrolled printer it publishes why the waiting work hasn't run, as the automatic run would, and leaves the checksum state that run decides from. The status reports `check.running` and `check_now` (allowed, every reason not, and how the last asked-for check ended). Check now is refused while another check, an update, an uninstall, or another installer run is in progress, and Update now and Uninstall are refused while a check runs. Valve Oil UI's Updates screen gets a **Check now** button.
- **Wi-Fi list.** The status service gains `GET api/wifi` and `POST api/wifi-scan`. A scan runs a new bundle script as root through sudo, as the installer's privileged steps do, that asks the `wpa_supplicant` QIDI's firmware runs on `wlan0`, through its control socket, for the network it is on and the networks it sees. It sends only status and scan commands. Scans are one at a time and refused during a print and on a printer without a Wi-Fi adapter. Valve Oil UI gets **Settings → Network**: Wi-Fi and Ethernet status with addresses, and the networks the printer sees.
- **Not in this change:** joining a Wi-Fi network. See design.md for what blocks doing it safely without a printer to test on.

## Capabilities

### New Capabilities

- `printer-network`: the printer's network status and the Wi-Fi networks it sees, in Valve Oil UI, through the status service.

### Modified Capabilities

- `installer-lifecycle`: the update check also runs when the operator asks, only checking and publishing.

## Impact

- `installer/system/vo_status.py`: the Check now and Wi-Fi endpoints and status fields.
- `installer/runtime/cli.py`, `installer/runtime/auto_update.py`, `installer/runtime/messages.py`: `auto-update --run --check-only`.
- `installer/runtime/wifi_scan.py`: new, run from the installed bundle as root by the status service. No host file is added or changed.
- Valve Oil UI: the Updates screen, a new Settings section, en/es/ru messages, and the fake Moonraker's status service.
- `docs/install.md`, `docs/valve-oil-ui.md`, `docs/troubleshooting.md`, `CHANGELOG.md`.
