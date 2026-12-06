# The VO screen

[← Back to the README](../README.md)

Valve Oil can run its own app on the printer's touchscreen in place of QIDI's. Three names mean three different things here:

- **VO screen**: Valve Oil's touchscreen app, on the printer's own screen.
- **VO UI**: [Valve Oil UI](valve-oil-ui.md), the web interface at `http://<your printer's ip>/valve-oil/`.
- **VO remote screen**: the live picture of the touchscreen in Valve Oil UI and Fluidd's [Printer screen](fluidd.md#printer-screen) card. It shows whichever app is on the touchscreen.

QIDI's touchscreen app stays on the printer, so you can go back to it at any time.

## Which app is on the touchscreen

A new install puts the VO screen on the touchscreen. To keep QIDI's app instead, answer **Keep QIDI's app** when the installer asks **Use the VO screen?**, or install with `--keep-stock-screen`. The installer asks again when you change settings with the USB installer's **Change settings**, and `--use-vo-screen` or `--keep-stock-screen` answers without asking. Updates, automatic updates, and QIDI firmware updates keep the app you chose.

Only the app you chose runs. Starting the other one does nothing, including **Start** or **Restart** on `qidi-client` in Fluidd's or Valve Oil UI's services list while the VO screen is chosen.

While an install, a [QIDI firmware update](install.md#qidi-firmware-updates), or a board flash has the touchscreen, it shows Valve Oil's install screen, and the app you chose comes back when it ends.

## Switching

Switch in Valve Oil UI's **Settings → Touchscreen**, or in the VO screen's **Settings → Screen**. Fluidd and QIDI's app don't have the switch, so to come back from QIDI's app, use Valve Oil UI. The touchscreen goes dark for a few seconds while one app stops and the other starts, and the app you chose stays through restarts and updates.

Switching isn't possible while a print is running, paused, or starting, while Valve Oil is installing, updating, or checking for updates, or while a QIDI firmware update hasn't finished. **Settings → Touchscreen** says which one is stopping it.

## Settings on the VO screen

The VO screen's **Settings → Updates** has **Check now**, **Update now**, and **Uninstall**, which refuse for the same reasons as on Valve Oil UI's [Updates](valve-oil-ui.md#updates) screen. Automatic updates, the update window, and the support bundle are only in Valve Oil UI. **Settings → Network** lists the Wi-Fi networks the printer can see, but it can't join one yet, so switch to QIDI's app to join a network. Settings stays open while Klipper is stopped.

## Sleep

After the minutes chosen in **Settings → Screen** without a touch (5 by default), the touchscreen dims and shows only the clock, with the print's progress during a print. The clock moves a little each minute so it doesn't mark the screen. A touch wakes it and does nothing else, so the touch that wakes it can't press a button. A paused print and a stopped Klipper keep the screen awake.

## When Klipper stops

When Klipper stops, the VO screen shows Klipper's reason and offers **Restart Klipper** and **Firmware restart**, as Valve Oil UI does. While Valve Oil is updating, it shows the update's progress instead, because the update restarts Klipper itself.

## If the VO screen keeps stopping

When the VO screen stops again and again, or doesn't support the printer's touchscreen, QIDI's app takes the touchscreen until the printer restarts. **Settings → Touchscreen** in Valve Oil UI says so, with the VO screen's last message. **Try the Valve Oil screen again** starts it once more, and restarting the printer does too. The VO screen stays your choice.

If it keeps happening, [report it](troubleshooting.md#reporting-a-problem) with the support bundle and the message Valve Oil UI shows. A [community-supported printer](community-printers.md) whose touchscreen the VO screen doesn't know gets QIDI's app this way.

## Installing from a USB drive

The [USB installer](install.md#install-from-a-usb-drive) starts from QIDI's **Firmware → Offline Update**, which only QIDI's app has. With the VO screen on the touchscreen, switch to QIDI's app in **Settings → Touchscreen** first, or [uninstall](install.md#uninstall). When the USB install ends, the touchscreen shows the app you chose.

## Uninstalling

[Uninstall](install.md#uninstall) removes the VO screen and gives the touchscreen back to QIDI's app once it has undone everything else.
