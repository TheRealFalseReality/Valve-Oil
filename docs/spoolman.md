# Spoolman

[← Back to the README](../README.md)

[Spoolman](https://github.com/Donkie/Spoolman) keeps an inventory of your spools and how much filament is left on each. QIDI's Moonraker can already report filament use to it, but only for one spool at a time. With this project, each QIDI Box slot, and the external spool, can have its own spool, and the spool being charged follows the slot that's loaded.

## Setting it up

1. Run Spoolman on a computer the printer can reach. For live browser updates, allow the addresses you open Valve Oil or Fluidd at in Spoolman's `SPOOLMAN_CORS_ORIGIN`, separated by commas. Filament use is recorded even without this browser setting.
2. In Valve Oil, open **Settings → Add-ons → Spoolman**. With the printer idle, enter the Spoolman address (for example `http://spoolman.local:7912`) and choose **Save and connect**. The printer checks the address before saving and restarts Moonraker. Once it connects, use the Spoolman card on Home to assign your spools. If Moonraker doesn't restart, the address you had is put back. If Moonraker restarts but takes longer than 30 seconds to come back, the new address stays saved and applies once it's back.

For `https://`, use the hostname on a certificate the printer trusts. If Spoolman is behind a reverse proxy, include its path prefix if it has one (for example `https://print.example.com/spoolman`). The proxy must also allow WebSocket upgrades to `/api/v1/spool` under that prefix. Otherwise the address can be saved but Spoolman will stay disconnected.

If you change to a different Spoolman inventory, check the slot assignments before printing. Existing spool IDs are kept.

**Fluidd-only setup:** open **Configuration**, edit `moonraker.conf`, and add:
```ini
[spoolman]
server: http://<spoolman computer's address>:7912
```
Then restart Moonraker from Fluidd's power menu. The **Spoolman** card appears on the dashboard.

## Giving each slot its spool

- **In Fluidd:** with a slot loaded, choose **Change spool** on the Spoolman card. The spool becomes that slot's spool, and the console shows, for example, `Spoolman: 1B is spool 12.` With no Box slot loaded, it becomes the external spool's spool.
- **In Valve Oil UI:** the same, with **Change spool** on the Spoolman card on Home. The card also lists each slot's spool, and tapping a slot chooses that slot's spool, loaded or not.
- **In the console:** `VO_SPOOLMAN_SLOT SLOT=<n> SPOOL=<id>` sets any slot's spool without loading it. Slots are numbered from 0, the same as `VO_BOX_MOTION SLOT=`, so 1A is slot 0 and 2A is slot 4. The external spool is slot 16. Spool IDs are shown in Spoolman.

A spool is in one slot at a time. Giving it to a slot takes it off the slot it was in.

| Command | What it does |
|---|---|
| `VO_SPOOLMAN_SLOT` | Lists each slot's spool and the loaded slot. |
| `VO_SPOOLMAN_SLOT SLOT=5 SPOOL=12` | Makes spool 12 slot 2B's spool. |
| `VO_SPOOLMAN_SLOT SLOT=5 SPOOL=0` | Clears slot 2B's spool. |
| `VO_SPOOLMAN_SLOT SPOOL=12` | Makes spool 12 the loaded slot's spool. |
| `VO_SPOOLMAN_SLOT RESET=1` | Clears every slot's spool, and which spool each tag belongs to. |

The spools are saved, so they survive restarts and updates.

## Spools with tags

With a USB Box on the [Valve Oil Box firmware](firmware.md#qidi-box-firmware), which the installer puts on every USB Box, a spool's tag brings its Spoolman spool with it. The tag can be QIDI's or any other the Box [reads](qidi-box.md#spool-tags). Each tag has its own serial number, so two spools of the same filament are told apart.

- **The first time**, give the slot its spool after the Box has read the tag, in any of the ways above. From then on that tag is that spool's.
- **A tag that has its spool** brings it to whichever slot you insert the spool in, and the console says, for example, `Spoolman: 2A is spool 63, from its tag.` The spool leaves the slot it was in before.
- **A tag with no spool yet** clears the slot's spool, so the spool that was in the slot isn't charged for the new one. The console says so, and Valve Oil UI's Spoolman card lists the slot as **New spool**. Tap it to choose its spool. Until you do, the slot has no spool and its filament isn't charged.
- **A spool without a tag**, or one whose tag the Box doesn't read, keeps the spool you gave the slot. Give the slot its new spool yourself when you change it.

Tags change nothing while no slot has a spool, so Spoolman works as it does without this project. The Box reads a tag when you insert filament, or with **Read RFID** on the touchscreen. After updating to a release with this, each tagged spool is new to Valve Oil until you give it its spool once, so the first read of a spool you already gave a slot clears that slot's spool. Boxes on QIDI's firmware and RS-485 Boxes don't pass on which tag they read, so their slots keep the spool you give them.

## How filament use is charged

When the printer records a slot as loaded, that slot's spool becomes Spoolman's active spool. QIDI records the slot as soon as its filament reaches the Box hub, before the extruder draws it in, so the load's purge and everything printed until the next filament change are charged to that spool. Each print's history lists every spool it used.

- **A slot without a spool** makes no spool active, so its filament isn't charged to another slot's spool. Give it a spool to start recording it.
- **With no slot spools set,** the active spool is never changed, and Spoolman works as it does without this project.
- **A load that fails** before the filament reaches the extruder is still charged for the extruder's draw, about 30 mm, because Spoolman charges whatever the extruder moves.
- **Fluidd's spool prompt at print start** asks for one spool and gives it to whichever slot is loaded at that moment, which may not be the first one the print uses. If you give each slot its spool, turn off **Show spool selection dialog on print start** in Fluidd's Spoolman settings.

Install and update also fix two problems in QIDI's Moonraker that came from the Moonraker version it's based on, 0.9.3. After a filament change, the new spool wasn't charged until the extruder had pushed past where the previous spool's filament had reached, so the length a Box unload pulls back went uncharged on every change. And Moonraker's connection to Spoolman could drop and reconnect, because QIDI's copy of Tornado, the web library Moonraker uses, can close a connection early when it's kept alive with pings.
