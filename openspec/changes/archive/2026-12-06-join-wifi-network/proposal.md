## Why

Settings → Network in Valve Oil UI lists the Wi-Fi networks a printer can reach, but joining one still needs the Wi-Fi page on QIDI's touchscreen. An operator should be able to move a printer to another network from Valve Oil UI, and later the VO screen, without the printer ending up off every network when the join fails.

## What Changes

- Valve Oil UI joins a listed network, asking for its password when it needs one.
- The printer keeps its current network until the new one connects and gets an address. A join that fails or runs out of time puts the old network back.
- Joining is refused during a print, as scanning is.
- The status service does the join, so the VO screen can offer it through the same endpoint later.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `printer-network`: joining a listed Wi-Fi network from Valve Oil UI.

## Impact

- `installer/runtime/wifi_scan.py` or a sibling script run as root, and `installer/system/vo_status.py`: a join endpoint.
- `ui/`: the join flow in Settings → Network, with en, es, and ru strings.
- `docs/valve-oil-ui.md` and `CHANGELOG.md`.
