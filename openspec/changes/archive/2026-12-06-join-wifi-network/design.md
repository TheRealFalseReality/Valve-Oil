## Context

`add-update-check-now-and-wifi-list` lists networks through the `wpa_supplicant` QIDI's firmware runs on `wlan0`, over its control socket at `/var/run/wpa_supplicant/wlan0`, run as root from the installed bundle through `systemd-run`. `makerbase-wlan0.service` runs that `wpa_supplicant`, and DHCP is `dhcpcd`. NetworkManager isn't used.

QIDI's app (`qidiclient`) joins with `REMOVE_NETWORK all`, `ADD_NETWORK`, `SET_NETWORK 0 ssid`/`psk`, `ENABLE_NETWORK 0`, and `SAVE_CONFIG`, and its Wi-Fi switch works on network 0. What it and `dhcpcd` do during a join is in `openspec/observations/qidi-platform.md` "Wi-Fi", from the three test printers.

## Goals / Non-Goals

**Goals:** join a listed network from Valve Oil UI; never leave the printer off every network because a join failed.

**Non-Goals:** hidden networks, enterprise and WEP networks, networks that take only WPA3, Wi-Fi on or off, and Ethernet settings. QIDI's own join can't join those either.

## Decisions

### Keep the old network until the new one works

`installer/runtime/wifi_join.py`, run as root, adds the new network beside the saved ones and selects it, then waits for `CTRL-EVENT-CONNECTED` for it and an address on wlan0 from `dhcpcd`, read from the interface, since `STATUS` keeps the last address while disconnected. A wrong password ends the wait at its first `SSID-TEMP-DISABLED … WRONG_KEY`, a network that isn't there at its third `NETWORK-NOT-FOUND`, and anything else after 45 seconds, or 30 more for an address.

If the join fails, the new network is removed and the networks that were on are turned on again, with `REASSOCIATE` when the printer was on one. If the printer isn't back on its network within 60 seconds, `wpa_supplicant` reads the saved configuration again (`RECONFIGURE`), in the same process, so QIDI's app keeps its connection to it, and the service is never restarted.

### End on network 0, as QIDI's app does

Once the new network works, the saved networks are replaced the way QIDI's app joins: `REMOVE_NETWORK all`, the new network added again as network 0, selected, and waited for once more, and only then `SAVE_CONFIG`. QIDI's Wi-Fi switch and Wi-Fi page then find the network where they expect it. The printer drops off the network for a few seconds a second time, on credentials it has just used. If that second connection fails, nothing has been saved, and `wpa_supplicant` reads the saved configuration again.

Nothing is saved before then, so a join stopped part way, by a crash, a power cut, or `systemd-run` being killed, leaves the saved configuration as it was, and a reboot returns the printer to its old network.

### Turn QIDI's Wi-Fi switch on after a join

QIDI's app keeps its Wi-Fi switch in QIDI Moonraker's `config` table (`general.wlan`) and turns network 0 off, at once and at every start, while it isn't `"1"`; the takeover leaves this to the app. On a printer whose switch is off, a join would otherwise last until the next restart. A join that works reads `general.wlan` through `POST /server/database/config/select` and, when it isn't `"1"`, writes `"1"` through `POST /server/database/config/update`, as the switch on the touchscreen does, and the app turns network 0, now the joined network, on. It's left alone when it's on already, or has no row, which the app takes as on, as the app reconnects Wi-Fi on every write. It's written only after the join, since before it network 0 is the old network.

### The status service runs it and keeps the outcome

`POST api/wifi-join` takes `{"ssid", "password"}` for a network in the last scan, and refuses it during a print, while a scan or another join runs, for a network the scan saw as enterprise or WEP, and without a password for one that needs it. The status service starts the root script with `systemd-run --pipe` and writes the request to its input, so the password reaches no command line, unit property, or log, and `wpa_supplicant` doesn't log it without `-K`, which QIDI's service doesn't pass. `GET api/wifi` reports the join, its outcome, and the new address until the service restarts.

The page that started the join may lose the printer when its address changes. It says where the printer went, and once it reaches the printer again it shows the outcome.

## Risks / Trade-offs

- [A join turns Wi-Fi on] → on a printer kept on Ethernet with QIDI's switch off, a join from Valve Oil UI leaves Wi-Fi on afterwards, which is what the operator asked for.
- [The second connection] → ending on network 0 costs a second drop of a few seconds. The alternative, removing only the old networks, leaves the joined network at id 1 until `wpa_supplicant` restarts, and QIDI's `ENABLE_NETWORK 0` fails meanwhile.
