## 1. Check now

- [x] 1.1 `auto-update --run --check-only`: only check and publish whatever the enrollment, publish as enrolled on an enrolled printer, skip the pending Klipper activation, and leave an enrolled printer's checksum state.
- [x] 1.2 Status service: `POST api/check-now`, `check.running` (Check now's check or the timer's), `check_now`, and `check_running` for Update now and Uninstall; the check followed across a service restart and stopped after 5 minutes.
- [x] 1.3 Tests: the check-only run on an enrolled printer changes nothing but the status file; one check at a time; done when published, failed with the check's last line or the time limit otherwise.
- [x] 1.4 Valve Oil UI: **Check now** on the Updates screen, while-checking and why-it-didn't-finish states, en/es/ru, and the fake service's `check-finds` and `check-fails` scenarios.

## 2. Wi-Fi list

- [x] 2.1 `installer/runtime/wifi_scan.py`: `STATUS`, `SCAN`, and `SCAN_RESULTS` through `wpa_supplicant`'s control socket, SSIDs decoded, no access point addresses printed.
- [x] 2.2 Status service: `GET api/wifi`, `POST api/wifi-scan` through sudo, one scan at a time, refused during a print and without an adapter.
- [x] 2.3 Tests: the scan against a fake `wpa_supplicant` (names with colons, quotes, tabs, UTF-8, hidden networks; only listing commands sent); the service's sudo command line, no password in any answer, refusals.
- [x] 2.4 Valve Oil UI: **Settings → Network**, en/es/ru, and the fake service's Wi-Fi scenarios.

## 3. Docs and release

- [x] 3.1 `docs/install.md`, `docs/valve-oil-ui.md`, `docs/troubleshooting.md`, and the changelog.
- [x] 3.2 `python3 scripts/check_changed.py`.

## 4. On a printer

- [ ] 4.1 Max 4, Plus 5, and Smart 5: **Settings → Network** lists the networks QIDI's Wi-Fi page lists, and **Check now** with automatic updates on and off.
- [ ] 4.2 Joining: settle the open questions in design.md on a printer before building it.
