# Running the dev branch

Every push to `dev` publishes a fresh installer to the [`prerelease`](https://github.com/thelegendtubaguy/valve-oil/releases/tag/prerelease) release. It hasn't had a release's testing, so something may be half-finished or broken. If you only want a printer that works, use the [README](README.md) install instead.

> [!CAUTION]
> I refuse to be responsible for your printer. PLEASE watch prints start ensuring the printer doesn't do something horrible like gouge your bed and be ready to cut power at a moment's notice. That goes double on dev.

## Install

1. SSH into your printer: `ssh qidi@<your printer's ip>`
2. Run this. It's one command on two lines, so copy both. Add `-- --dry-run` to the end to preview without changing anything.

   ```bash
   VO_INSTALLER_ARCHIVE_URL=https://github.com/thelegendtubaguy/valve-oil/releases/download/prerelease/valve-oil-dev.tar.gz \
   /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/thelegendtubaguy/valve-oil/dev/installer/release/install-latest.sh)"
   ```

3. **Answer No to automatic updates.** They follow stable releases and would replace your dev install. If they're already on, run `~/valve-oil/auto-update.sh --disable`.
4. Copy the slicer G-code from your printer's folder (`max4`, `plus5`, or `smart5`) on the `dev` branch: [`orcaslicer_gcode/`](https://github.com/thelegendtubaguy/valve-oil/tree/dev/orcaslicer_gcode) or [`qidistudio_gcode/`](https://github.com/thelegendtubaguy/valve-oil/tree/dev/qidistudio_gcode).

Run both again to pick up newer dev changes.

**Going back to stable:** run the [README](README.md) install command, then turn automatic updates back on if you want them. To remove everything, see [Uninstall](docs/install.md#uninstall). Backups and restore work as on a release; see [If something goes wrong](docs/troubleshooting.md).

## Tell me how it went

I'd love to hear from you even when everything went perfectly. It tells me things work for people other than me.

Slice and print as you normally would, but note the printer, filament, and slicer settings you used, then watch the print start. Open a [dev branch feedback issue](https://github.com/thelegendtubaguy/valve-oil/issues/new?template=dev-branch-feedback.yml) with how it went.

## Working on the code

- **Try a local build on your printer:** `scripts/build_copy_dry_run.sh --host <printer-ip>` builds a dev bundle from your checkout, copies it over, and runs a dry run. Add `--install` to install it after the dry run; the script returns when the installer ends and fails unless it installed. Options: `--user <name>` (default `qidi`), `--password '<password>'` (needs `sshpass`), `--sudo-password '<password>'` (the `qidi` user's, when it isn't QIDI's default; `--password` is used when this isn't given), `--install-timeout <seconds>` (default 3600), `--debug`.
- **Before opening a PR,** run `python3 scripts/check_changed.py`. It works out from your changes since `origin/dev` which checks apply and runs them, as CI does on every pull request. `--plan` lists them without running them, `--all` runs every one, and `--only` or `--skip` with a check's name narrows the run (CI runs `core-tests` on a runner of its own). Checks run in parallel and print their output when each ends; `--jobs 1` runs them one at a time with live output. The firmware check uses `.venv-thr` when it exists ([`firmware/README.md`](firmware/README.md)). Downloads are kept in `~/.cache/valve-oil/` (`VO_CACHE_DIR` moves it), so clearing `build/` doesn't cost them. A changed path no check covers fails the run; add it to a check in that script.
- **Names:** Valve Oil's macros and commands are `VO_` (`_VO_` when only macros call them), saved variables `vo_`, and systemd units `vo-`. `scripts/check_identifiers.py` checks this.
- **Docs:** see [Writing docs](#writing-docs).
- **Agent skills:** they live in `.agents/skills/`, and `.claude/skills` is a symlink to it so Claude Code finds them. On Windows, turn on Developer Mode, then run `git config --global core.symlinks true` before cloning. In an existing clone, run `git config core.symlinks true` and `git checkout -- .claude/skills`. WSL needs neither.
- **Run slicer G-code without a printer:** `installer/tests/gcode_flow/` installs Valve Oil into each printer's stock config and runs the slicer packs' G-code through Klipper's own G-code and macro code, with stand-ins for the hardware and QIDI's Box code, then checks where the printer moved, purged, and cut. `python3 scripts/run_installer_core_tests.py` runs it with the other tests.
- **Trace QIDI's Box code:** `scripts/box_trace/box_trace.sh install qidi@<printer-ip>` adds a log-only tracer that records each QIDI Box call, the settings it reads, its G-code, and the Box motor positions during loads and unloads. `fetch` copies the log back and `remove` takes the tracer off. See [`scripts/box_trace/README.md`](scripts/box_trace/README.md).
- **THR firmware:** building and checking the FIFO fix is in [`firmware/README.md`](firmware/README.md). It never flashes a printer.
- **Fake printer:** `VO_PRINTER_DATA_ROOT`, `VO_FIRMWARE_MANIFEST`, and `VO_MOONRAKER_URL` point the installer at a fixture directory instead of a live printer, as `installer/tests/helpers.py` and `scripts/smoke_test_installer_bundle.py` do.

## Writing docs

The [README](README.md) is the operator's landing page. It has the install steps, then a line per feature linking to [`docs/`](docs/README.md), where the detail goes. Adding a printer is covered in [community-supported printers](docs/community-printers.md).

`docs/` is for people running the printer. A page says what they'll see, what to do about it, and which setting or command changes it. Write for every supported printer, and name the printer a position, firmware version, piece of hardware, or measurement applies to.

Leave these out of `docs/`:

- **How it works inside.** Mechanisms, timings, protocol details, and the names of modules or threads an operator never types belong in the spec (`openspec/specs/`) and the code. [`docs/under-the-hood.md`](docs/under-the-hood.md) is the exception. It lists every file and service the installer touches.
- **Release history.** "Before 26.x" and "26.x and later" belong in the [changelog](CHANGELOG.md). Describe the release being documented.
- **Every edge case.** Describe what happens in the cases someone will meet. A rare branch earns a line only when the operator has to do something about it.
- **Console messages that need nothing from the operator.** Quote an error someone will search for, not every message along the way.
- **Walking through a screen.** Valve Oil UI and Fluidd label their own buttons. Document only what a screen can't explain itself.
- **Log lines.** Say which `vo_…` lines to include in a report when it helps. The [support bundle](docs/troubleshooting.md#reporting-a-problem) collects the logs.

Each topic lives on one page, and other pages link to it. A new setting or command also goes in [`docs/settings.md`](docs/settings.md), and a new file or service the installer touches gets a row in [`docs/under-the-hood.md`](docs/under-the-hood.md) saying what it is.

`scripts/check_docs.py` checks the parts a script can. It checks that links and their headings resolve, from code too, and that no release history is left in `docs/`. It also checks that each setting, command, service, and state file is documented, and that each setting is in Valve Oil UI. Keep a heading's text when something links to it.
