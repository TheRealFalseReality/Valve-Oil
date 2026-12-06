---
name: qidi-firmware-release-update
description: Investigate and add Valve Oil support for a new QIDI firmware release on any supported printer (Max 4, Plus 5, Smart 5, or a printer added later). Use when a QIDI defaults mirror (Qidi-<Printer>-Defaults) publishes a new firmware tag or commit, or when a new firmware needs review, OpenSpec planning, installer admission, a stock snapshot, validation, or a test-printer install.
license: MIT
compatibility: valve-oil repo with the printer's sibling Qidi-<Printer>-Defaults checkout and the OpenSpec CLI.
---

# QIDI Firmware Release Update

Use this skill when QIDI publishes new firmware for a printer Valve Oil supports. Adding a printer Valve Oil doesn't support yet is a different job. Follow [Adding a printer](../../../docs/community-printers.md#adding-a-printer) for that.

`AGENTS.md` and the checks hold the project's rules. Read `AGENTS.md` first. This skill only adds the firmware-release steps.

## Find the printer's sources

`installer/package.yaml` `printers:` lists each printer. Its entry gives everything this skill needs.

| Field | Use |
|---|---|
| `id` | Printer id used in paths, tests, and firmware keys |
| `soc_file_prefix` | Names QIDI's SOC package in the firmware archive |
| `firmware_key_prefix` | Present when QIDI's version numbers repeat another printer's (Smart 5 keys are `smart5-<version>`). Every firmware key for that printer carries it |
| `stock_snapshots` | Stock config snapshots, one folder per firmware key |
| `macros` | Printer-specific Valve Oil macros |
| `firmware` | Admitted firmware keys |
| `target_firmware` | The firmware Valve Oil updates printers to, with its mirror release, archive, board versions, and `update_from` |
| `restore_sets` | QIDI's manifest and board images for each firmware, pinned by hash |

The defaults mirror is `target_firmware.mirror` (for example `thelegendtubaguy/Qidi-Plus5-Defaults`). Its checkout is expected one level up, named after the repo (`../Qidi-Plus5-Defaults`). Its hourly workflow downloads each new QIDI release, commits `config/`, `klipper/klippy/`, and `firmware-package.json`, and publishes a release tagged `qidi-<id>-firmware-<version>-<archive sha256>`. `firmware-package.json` holds the archive name and SHA-256, the firmware manifest SHA-256, and the SOC payload name and SHA-256.

Set these once for the commands below.

```bash
PRINTER=plus5                      # printer id from package.yaml
DEFAULTS=../Qidi-Plus5-Defaults    # its mirror checkout
```

## Rules

- Keep `config/` stock-mapped. It is QIDI's stock Max 4 config, checked against the snapshot `openspec/contracts/stock-config.json` names. Valve Oil's changes to stock go in guarded `installer/package.yaml` patches.
- Never modify `config/fluidd.cfg`.
- Never copy `MCU_ID.cfg`, `box.cfg`, `fluidd.cfg`, or `saved_variables.cfg` into a stock snapshot, and never add unredacted hardware identifiers.
- Keep Valve Oil's behavior unless the firmware needs a compatibility change or the user approves a behavior change. Keep Valve Oil's homing and speed values unless the user decides otherwise.
- Patches are scoped by firmware key through their `variants`. Don't add per-printer preflight or patch sets.
- Valve Oil supports only its own slicer G-code packs. Don't design for or test QIDI's stock slicer G-code.
- Don't contact, install on, or move a printer unless the user asks.

## Investigate

1. Confirm the working tree is clean and on the expected branch.

   ```bash
   git status --short
   git branch --show-current
   ```

2. Update the mirror and find the release.

   ```bash
   git -C $DEFAULTS pull --ff-only
   git -C $DEFAULTS log --oneline -5
   git -C $DEFAULTS tag --sort=-creatordate | head -3
   cat $DEFAULTS/firmware-package.json
   ```

3. Diff the new release against the printer's current target firmware.

   ```bash
   git -C $DEFAULTS diff --stat <previous-tag>..<new-tag>
   git -C $DEFAULTS diff --find-renames --minimal --unified=80 <previous-tag>..<new-tag> -- config
   git -C $DEFAULTS diff --stat <previous-tag>..<new-tag> -- klipper/klippy
   ```

   QIDI often ships the same Box modules to several printers in one release. Check whether the other printers' mirrors have a release from the same days.

4. Summarize before changing anything, unless the user already asked to implement. Cover:
   - the firmware version, archive, tag, and which board images changed (MCU, THR, Box, BOX485, buffer, closed loop)
   - stock behavior changes by area (motion and closed loop, homing, pause/resume/cancel, idle, QIDI Box and runout, thermals, filament metadata, start and end print, touchscreen app)
   - compiled modules (`.so`) that changed, since Valve Oil pins several by hash
   - risks to current Valve Oil behavior and which guarded patches no longer match

## Branch and OpenSpec change

When implementation is requested, branch from the latest `origin/dev`.

```bash
git fetch origin dev
git switch -c $PRINTER-firmware-<version> origin/dev
```

Create an OpenSpec change before broad implementation, named `support-qidi-$PRINTER-firmware-<version with dashes>`. Use the `openspec` skills to create, continue, verify, and archive it. Read `openspec/config.yaml` for the artifact rules.

## Admit the firmware

Most of the work is in `installer/package.yaml`. The previous admission for the same printer is the best template.

```bash
git log --oneline --grep 'firmware' -- installer/stock/qidi-$PRINTER-defaults | head
```

1. **Stock snapshot.** Copy the mirror's `config/` to `installer/<stock_snapshots>/<firmware key>/config/`, leaving out the four printer-written files above. Redact e-mail addresses in copied comments. Keep QIDI's line endings. Add the version, defaults commit, archive, and hashes to the printer's stock `README.md`. Keep earlier snapshots.
2. **Firmware list and target.** Add the firmware key to `firmware`. If Valve Oil should update printers to it, point `target_firmware` at the new mirror release with the archive's size and SHA-256 and its board versions, and move the old target into `update_from` with its board versions.
3. **Restore set.** Add a `restore_sets` entry with the manifest and each board image's size and SHA-256. If QIDI republished a version, key both sets by date (`<version>_<yyyymmdd>`).
4. **Guarded patches.** For each `patches.*` and `install.source_patches` entry, add the new key to the variant whose `expected` value or hash still matches, or add a variant when QIDI changed the stock value. A firmware-only stock option gets a variant for the firmwares that ship it and nothing else. Edit `installer/supported_upgrade_sources.yaml` by hand when adding a guarded patch target or source-patch provenance.
5. **QIDI's Klipper modules.** Add the firmware's module set to `system_optimizations.klipper_tree.qidi_modules`, from the mirror's `klipper/klippy/`.
6. **Pinned QIDI builds.** Find what pins the previous firmware and update each one that changed.

   ```bash
   git grep -n '<previous version>' -- installer scripts firmware ':!installer/stock'
   ```

   It usually turns up the Box module hashes in `installer/klipper/extras/` (`box_feed_motion.py`, `box_flow_recovery.py`, `box485_monitor.py`, `box_rfid.py`), the touchscreen app builds in `installer/runtime/qidiclient_firmware_popup.py`, `installer/runtime/boot_path.py`, `scripts/generate_box_firmware_manifest.py`, `scripts/generate_filament_catalog.py`, and the board firmware targets in `firmware/*.json`. A changed `.so` or touchscreen app needs its patch or guard checked against the new build, not just a new hash.
7. **Max 4 only.** When the new firmware becomes the Max 4's target, update `config/` to its stock files and point `openspec/contracts/stock-config.json` `stock` at the new snapshot.

## Follow behavior changes

- Start print, end print, filament change, runout, homing, Z offset, or fans changed: read the path's contract in `openspec/contracts/gcode-paths/` and `openspec/contracts/README.md` before editing. Update the QIDI stand-ins in `installer/tests/gcode_flow/qidi.py` to the new firmware.
- Cancel ordering changed: compare QIDI's `CANCEL_PRINT` with `VO_CANCEL_PRINT_ON_ERROR`, and keep Valve Oil's cancel behavior unless the user approves a change.
- Filament names or IDs changed: update `openspec/observations/qidi-box/material-metadata.md`, the catalog generator, and the tests that assert QIDI's material metadata.
- Vendor behavior learned from the release goes in `openspec/observations/` with the qualifiers its `README.md` lists. Behavior Valve Oil owns goes in the area's `openspec/specs/<area>/spec.md`.
- Slicer G-code changed: keep the OrcaSlicer and QIDI Studio packs in step.

## Tests

Update the tests that list admitted firmware (`installer/tests/lifecycle/test_installer_compatibility.py`, `installer/tests/gcode_flow/printer.py`, `installer/tests/firmware/`), and add focused tests for:

- install accepts the new firmware, and older admitted firmware still installs without the new firmware's options
- the guarded patches classify and apply on the new snapshot
- legacy reset restores the right snapshot for each firmware
- the update path from each `update_from` firmware, if the target changed
- any Valve Oil behavior the release forced to change

## Version and changelog

```bash
python3 scripts/bump_installer_version.py <version>
```

Add what changes for operators to that version's `CHANGELOG.md` section. Never edit a released version's section. Update the operator docs that list supported firmware (`README.md`, `docs/`), following `DEVELOPMENT.md` "Writing docs".

## Checks

```bash
python3 scripts/check_changed.py
```

It runs what the change touched, as CI does. The firmware check needs `firmware/check-requirements.txt`. Install it into `.venv-thr` (see `firmware/README.md`) and run the checks with `.venv-thr/bin/python`.

Before committing, look for identifiers in what changed.

```bash
rg -n "([A-Fa-f0-9]{2}:){5}[A-Fa-f0-9]{2}|/dev/serial/by-id|usb-Klipper|[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|/Users/|/home/[a-z]+/" <changed paths>
```

Commit with a direct message such as `Support QIDI <Printer> firmware <version>`. Don't push unless asked.

## Test printer install

Only when the user asks, and only on a printer they name.

1. Check the printer isn't printing before anything else, and stop if it is printing, paused, or the state is unknown.

   ```bash
   curl -fsS 'http://<printer-ip>/printer/objects/query?print_stats'
   ```

2. Install with the repo's script. It fails unless the install finished. Don't run `install.sh` over SSH by hand.

   ```bash
   scripts/build_copy_dry_run.sh --host <printer-ip> --install
   ```

3. Check the installed state's package version and detected firmware, and that Klipper and Moonraker are active.

Before any test that heats, purges, or moves the printer, ask the user what is loaded and whether motion is allowed.
