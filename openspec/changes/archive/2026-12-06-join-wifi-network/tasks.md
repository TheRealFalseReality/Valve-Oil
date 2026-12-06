## 1. On a printer first

- [x] 1.1 On a Max 4, a Plus 5, and a Smart 5, with QIDI's app running: add a network beside the current one through the control socket, select it, fail it, and restore the old one, recording what `qidiclient` does on each event, whether `wpa_supplicant.conf` has `update_config=1`, and whether `dhcpcd` takes a new lease; record it in `openspec/observations/qidi-platform.md` and settle the risks in `design.md`.

## 2. Join

- [x] 2.1 The join in the root script and a status-service endpoint, refused during a print, with the outcome recorded; verify with tests against a fake `wpa_supplicant` for a join, a wrong password, a timeout, and a crash part way, and that no password reaches any answer or log.
- [x] 2.2 The join in Settings → Network (en, es, ru) and the fake service's scenarios; verify with `ui` tests.
- [x] 2.3 Document joining in `docs/valve-oil-ui.md` and add the `CHANGELOG.md` line; verify with the docs and changelog checks.

## 3. Hardware

- [x] 3.1 On each printer: join another network, try a wrong password, and reboot after a join; confirm QIDI's Wi-Fi page agrees each time; run `python3 scripts/check_changed.py`.
