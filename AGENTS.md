# AGENTS.md

The checks hold the project's rules, and a failing check says what to fix. Branch from the latest `origin/dev`.

## Where changes go

- `config/` is QIDI's stock config, mapped to `installer/stock/` by `openspec/contracts/stock-config.json`. Don't put Valve Oil's changes there. Change stock values with a guarded `installer/package.yaml` `patches.*`, or with a guarded host-file patch in `installer/runtime/` when QIDI generates the file with varying sections (`config/box.cfg`).
- Klipper macros and modules: `installer/klipper/` (read its `README.md`). Installer and runtime: `installer/`. Tests: `installer/tests/` (`README.md`).
- Slicer G-code: `orcaslicer_gcode/<printer>/` and `qidistudio_gcode/<printer>/`.
- Valve Oil UI at `/valve-oil/`: `ui/` (read `ui/README.md` for translations and the `ui/src/qidi/` port of the Fluidd fork).
- Fluidd: the fork `https://github.com/thelegendtubaguy/fluidd`, branch `qidi`, rebased onto `fluidd-core/fluidd` and pinned by `installer/package.yaml` `system_optimizations.fluidd_build`. `installer/runtime/fluidd_box_filaments.py` patches QIDI's own Fluidd only when the fork can't be served, and takes fixes only. Fluidd's own UI is documented in the fork.
- Agent skills: `.agents/skills/`, which `.claude/skills` links to. If that link is a plain file (a Windows checkout without symlinks), read the matching `.agents/skills/*/SKILL.md` before OpenSpec work or a new QIDI firmware release.
- Docs: `README.md` and `docs/`, for operators. Read `DEVELOPMENT.md` "Writing docs" first. Internals, timings, and edge cases nobody acts on stay out.

## Before changing behavior, read

- QIDI's stock config for the printer and firmware: `installer/stock/qidi-<printer>-defaults/`.
- The area's spec: `openspec/specs/<area>/spec.md` (rules in `openspec/config.yaml`).
- For a G-code path (start print, end print, filament change, runout, homing, Z offset, fans): its contract and generated view in `openspec/contracts/gcode-paths/`, and `openspec/contracts/README.md` for changing them.
- Vendor behavior: `openspec/observations/` (`README.md`) and the stand-ins in `installer/tests/gcode_flow/qidi.py`. `scripts/box_trace/` traces QIDI's Box code on a live printer.

## Checks

Before a PR, run `python3 scripts/check_changed.py`. It runs the checks for what you changed since `origin/dev`, as CI does, and fails on a changed path no check covers. A change to the THR flashing tool or protocol also needs `scripts/check_thr_recovery.py` with a recoverable build's `--bootloader-backup` (`firmware/FLASHING.md`), which CI can't run.

## Test printers

Install a checkout with `scripts/build_copy_dry_run.sh --host <printer-ip> --install`. It fails unless it installed. Don't run `install.sh` over SSH through your own wrapper for the password or waiting.

## Versions

`python3 scripts/bump_installer_version.py <version>` sets the version, and `CHANGELOG.md` gets a section for it listing what changes for operators. An unreleased version can be renumbered or folded, since the installer admits state from any version of this package. Edit `installer/supported_upgrade_sources.yaml` by hand when adding a guarded patch target or source-patch provenance.
