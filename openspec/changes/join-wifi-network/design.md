## Context

`add-update-check-now-and-wifi-list` lists networks through the `wpa_supplicant` QIDI's firmware runs on `wlan0`, over its control socket at `/var/run/wpa_supplicant/wlan0`, run as root from the installed bundle. `makerbase-wlan0.service` runs that `wpa_supplicant`, and DHCP is `dhcpcd`. NetworkManager isn't used.

QIDI's app (`qidiclient`, Max 4 `01.01.07.01`, read from its strings) joins with `REMOVE_NETWORK all`, `ADD_NETWORK`, `SET_NETWORK 0 ssid`/`psk`, `ENABLE_NETWORK 0`, and `SAVE_CONFIG`.

## Goals / Non-Goals

**Goals:** join a listed network from Valve Oil UI; never leave the printer off every network because a join failed.

**Non-Goals:** hidden networks, enterprise networks, Wi-Fi on or off, and Ethernet settings.

## Decisions

### Keep the old network until the new one works

Add the new network beside the old one, select it, and wait a bounded time for association and an address. Only then remove the old network and `SAVE_CONFIG`. Otherwise remove the new network and re-enable the old one. A crash part way leaves the saved configuration untouched, so a reboot returns to the old network.

The page that started the join may lose the printer when its address changes. The status service records the outcome, so the page can say where the printer went once it's reachable again.

## Risks / Trade-offs

- [`qidiclient` reacts to the join] → it holds its own control connection and handles `CTRL-EVENT-DISCONNECTED`, `CTRL-EVENT-SSID-TEMP-DISABLED`, and `CTRL-EVENT-ASSOC-REJECT` (`wifi_auth_failed_password`, `wifi_connection_failed`). If it runs `REMOVE_NETWORK all` or `SAVE_CONFIG` during a join, the old network can't be put back. Task 1.1 settles this on a printer before anything is built.
- [QIDI's page assumes network id 0] → its Wi-Fi switch runs `ENABLE_NETWORK 0`, and a network added beside the old one gets another id until `wpa_supplicant` restarts. The join must end with the joined network as id 0 or QIDI's switch must keep working another way.
- [Printer images differ] → whether `wpa_supplicant.conf` has `update_config=1` (`SAVE_CONFIG` fails without it) and whether `dhcpcd` takes a new lease on a network change are known only for the Max 4.
