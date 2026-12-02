# QIDI Q2 stock config snapshot

Preparation for community support, tracked in [Q2 Combo #377](https://github.com/thelegendtubaguy/Valve-Oil/issues/377). This snapshot does not add the Q2 to the installer: it remains unsupported until its printer profile, firmware admission and acceptance testing are complete. The Q2C is outside this snapshot's scope.

## Source

- Repository: https://github.com/thelegendtubaguy/Qidi-Q2-Defaults
- Commit: `3bc54e2c31fe43ead9a0c1f14b2e07d06875fbdb`
- QIDI SOC firmware: `01.01.03.04`, NA package dated November 23, 2026.
- Snapshot: `firmwares/01.01.03.04/config/`.
- [Source package metadata](https://github.com/thelegendtubaguy/Qidi-Q2-Defaults/blob/3bc54e2c31fe43ead9a0c1f14b2e07d06875fbdb/firmware-package.json).

| Artifact | SHA-256 |
|---|---|
| `QD_Q2_01.01.03.04_20261123_Release.zip` | `fef2290a30f7d19cb725f182829b05698a7c15c9e08ad0d762ccc69f610507bd` |
| `firmware_manifest.json` | `1157fccdf014bdf1e02a4007bb64defdd768b2822637b5e1fa4f2475238ba7f9` |
| `QD_Q2_SOC_01.01.03.04_20261123_Release_NA` | `a76610fbe07f1c2b04e5b12d018fc6ce8805e73e89ee46a46a90200741692a09` |

The files are copied byte for byte from the pinned public mirror, including QIDI's line endings, comments and package-default calibration block. They are not exported from an owner's working configuration. No translations or tuning changes are included.

Excluded runtime files follow the other stock snapshots: `MCU_ID.cfg`, `box.cfg`, `fluidd.cfg` and `saved_variables.cfg`. The camera device in `crowsnest.conf` is QIDI's published package default, not the test printer's generated camera path. Installing support must preserve machine-specific configuration and calibration.

## Snapshot file hashes

| File | SHA-256 |
|---|---|
| `config/crowsnest.conf` | `9a728ca5139317460ed2212e25abf9d4d679ff849b7421c06475ff4676f0fecf` |
| `config/drying.conf` | `f88cd48db79d23fd739961bc4fcb24c1c7fd716a75d3a3738147ef48b088b88f` |
| `config/klipper-macros-qd/KAMP_Settings.cfg` | `7e59f04b747188c7973dee361c7937ed50aafb444b9f14aae7b766b19e7adf88` |
| `config/klipper-macros-qd/gcode_macro.cfg` | `4f4e9cc1da2b7e0393bd68de31a55dcfe387fc041f607e8759ca1d35b61fd062` |
| `config/moonraker.conf` | `f4804b23f302eaa5cde5de54b4622f51ad5ae7639fda6241c3b1574479414f5e` |
| `config/officiall_filas_list.cfg` | `0cd9d86ca5c77db106a15d8188ca5d72e6122644498d4a525384d7cc0747778f` |
| `config/printer.cfg` | `60eec08dfe75e557ed80783f8f8f6d47a883761c23958e56c552f41eed7eddc9` |
| `config/timelapse.cfg` | `0b03d0eda33af280e32278e07c8a722e2b39c8a41be315ca390ed3492ac17b89` |

See [the Q2 stock macro integration map](PORTING.md) for source locations and installer integration gaps.

## Work remaining before installer admission

Follow [community-printers.md](../../../docs/community-printers.md). This is a preparation checklist, not an installation procedure.

| Requirement | Evidence or remaining work |
|---|---|
| Python 3.9 and QIDI platform | The test Q2 on stock .04 reports Python 3.9.2 for system Python, Klipper and Moonraker, with QIDI's `qidi` user, `printer_data` and model-named SOC manifest. |
| Published stock baseline | The pinned .04 snapshot is included here. No claim is made for other Q2 versions or Q2C firmware. |
| Q2 file layout | QIDI's Q2 macros are in `klipper-macros-qd/gcode_macro.cfg` and `KAMP_Settings.cfg`, unlike the split macro files of existing supported printers. Guarded patches and install/restore behavior must handle this layout. |
| Printer profile | Implement Q2 homing, cutter, wiper, waste-chute moves and calibration defaults using Q2 stock evidence. Do not copy another model's coordinates. |
| Slicer paths | Add Q2 OrcaSlicer and QIDI Studio packs, G-code path contracts and flow tests. |
| Board admission | Historical physical toolhead application/bootloader captures and a fresh physical stock USB Box application/bootloader capture exist privately. Audit or collect the mainboard application/bootloader evidence and qualify current upstream board guards. Version strings and package files alone do not satisfy physical readback requirements. Do not publish serial numbers or raw owner dumps. |
| Installer registration | Add the qualified Q2 firmware, stock path and printer macros with `support: community`, guarded source variants and matching README table, only with the complete implementation. Preserve unsupported-printer refusal in the meantime. |
| Offline checks | Run applicable `AGENTS.md` checks, installer tests, slicer/G-code contracts, firmware checks and release-bundle smoke test for the completed port. Passing checks on this snapshot alone are not port acceptance. |
| Owner acceptance | Record install, update, uninstall, restore, print start, homing and supported filament-change results on the Q2-aware build. Prior tests of a separate experimental port do not qualify this build. |

The owner has returned the test Q2 to stock .04 and verified the stock USB Box application by physical readback with an unchanged bootloader. Private backups and calibration are retained off-printer. Personal filament catalogs and prior custom RFID adapters are outside this contribution.
