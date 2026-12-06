## Context

The prototype touchscreen on `feat/valve-oil-touchscreen` (`installer/system/vo_touchscreen.py`) was inventoried feature by feature against Valve Oil UI on `dev`. Valve Oil UI already had nearly all of it: presets with the auxiliary fan, print again, the print dialog's slot matching and **Use QIDI Box**, Box load, unload, drying, slot editing and tag writing, moves, heaters, fans, bed mesh profiles and the print-start mesh setting, input shaper, probe accuracy, screws tilt, timelapse, cameras, every `vo_` setting, automatic and experimental updates, Update now, Uninstall, and the update window's timezone. What it lacked and the owner chose to build here is Check now and Wi-Fi. The heated bed mesh, continuing from another slot after a runout, and a per-print mesh choice are left for their own changes.

The status service runs as `qidi`. Its update and uninstall jobs run bundle entry points that use sudo with the printer's default password, as the installer does (`installer/runtime/sudo.py`).

## Goals / Non-Goals

**Goals:** a check the operator can start that never installs, and is reported until it ends; a Wi-Fi list that agrees with QIDI's own Wi-Fi page and changes nothing.

**Non-Goals:** joining a network; Wi-Fi on or off; changing the hourly check's behavior.

## Decisions

### Check now runs the installed check with `--check-only`

`auto-update --run --check-only` takes the same path an unenrolled check takes: the release is fetched before the lock, the lock is held shared, and nothing is installed, reconciled, flashed, restarted, or done with sudo. On an enrolled printer the check publishes as enrolled, so each waiting item carries why it hasn't run (printing, outside the update window, a recovery), and skips the pending Klipper activation an enrolled run would finish.

An enrolled check records the latest checksum state that the next automatic run decides from (`_release_changed`: for a dev build without a recorded installed checksum, "the feed changed since the last check"). A check that only looks must not consume that change, or the automatic run that follows would find nothing new and not install the build the operator just saw. So with `--check-only` an enrolled printer's checksum state is left as it was. The Updates screen's available build and "no check has read the dev feed yet" then update at the next automatic run. An unenrolled printer records it as before.

Alternatives: starting `vo-auto-update.service` (the prototype) needs privilege, installs on an enrolled printer, and can't be told apart from the timer's run; adding a mode to Update now would hold the exclusive lock and stop print starts.

### The service follows the check, not a timeout

The check runs in its own session at the lowest priority, as the Diagnostics check does, and its pid, boot, and start time are kept in `~/.cache/valve-oil/status/check.json`, so a restart of the service follows it again rather than calling it failed. It is done once the status file's check is newer than the one there when it started (timestamps are to the second, so it must also differ from that one), and failed otherwise, with the check's own last line as the reason, such as another installer run holding the lock. A check that outlives 5 minutes is stopped with everything it started. `check.running` also covers the timer's check, read from systemd's unit state without privilege.

### Wi-Fi goes through QIDI's `wpa_supplicant`

`qidiclient` (Max 4 `01.01.07.01`, read from its strings) talks to `wpa_supplicant` on `wlan0` through `/var/run/wpa_supplicant/wlan0`: `SCAN`, `SCAN_RESULTS`, `STATUS`, `SIGNAL_POLL`, and, to join, `REMOVE_NETWORK all`, `ADD_NETWORK`, `SET_NETWORK 0 ssid`/`psk`, `ENABLE_NETWORK 0`, `SAVE_CONFIG`. `makerbase-wlan0.service` runs that `wpa_supplicant`; DHCP is `dhcpcd`. NetworkManager isn't used. Listing through the same socket keeps Valve Oil UI and QIDI's page in agreement.

`installer/runtime/wifi_scan.py` is a stdlib-only script run from the installed bundle as `sudo -k -S python3 -I -S …` (the control socket is root's). `-k` makes sudo read the password line every time, so the script never receives it. The script sends only `STATUS`, `ATTACH`, `SCAN`, `SCAN_RESULTS`, and `DETACH`, waits for the scan's event, and prints JSON. `SCAN_RESULTS` puts the SSID last and printf-encodes it, so splitting on tabs and decoding keeps names with colons, quotes, tabs, or UTF-8 intact. Access points' hardware addresses are left out of what it prints. The service keeps the last scan in memory, allows one at a time, and refuses during a print (or when the print state can't be read) and without a Wi-Fi adapter. Link state and addresses come from `/sys/class/net` and `SIOCGIFADDR`, without privilege.

### Joining is its own change

Joining a network is planned in `join-wifi-network`, with what blocks building it without a printer to test on.

### Risks

- Scanning needs sudo with QIDI's default password; a printer with another password gets a clear failure, as updates do.
- The control socket path is read from the Max 4's `qidiclient` and confirmed on a Smart 5; the Plus 5 runs the same Makerbase image family but hasn't been checked. A missing socket is reported as Wi-Fi being off.
