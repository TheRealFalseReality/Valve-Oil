## 1. Steering and the property contract

- [ ] 1.1 Write `openspec/contracts/safety/README.md` and `properties.yaml` with the ranking and the first properties from design.md, as the owner words them. Add empty `actors.yaml`, `unreached.yaml`, and `known.yaml` with their schema described in the README. Verify with `openspec validate --all --strict`.
- [ ] 1.2 Add the "What must never happen" section and the `check_safety.py` Checks line to `AGENTS.md`, and the `context` sentence and `proposal`, `design`, `tasks`, and `specs` rules to `openspec/config.yaml`, as in design.md. Verify that `openspec instructions proposal --change add-exhaustive-safety-checks` prints the new rules.
- [ ] 1.3 Add the Safety section to `openspec/contracts/README.md` and the `DEVELOPMENT.md` bullet. Add `openspec/contracts/safety/**`, `installer/tests/safety/**`, `scripts/check_safety.py`, and `installer/release/*.sh` to `.github/CODEOWNERS`. Verify with `python3 scripts/check_identifiers.py`.

## 2. Crash-point check, Max 4 install

- [ ] 2.1 Confirm the root and boot file systems' types and mount options on a Max 4, a Plus 5, and a Smart 5 over SSH. Record them in `openspec/observations/`, and set the power-loss model from them. Verify that the observation file has each printer's `mount` lines.
- [ ] 2.2 Add `installer/tests/safety/` with the audit-hook recorder, the `os.fsync` wrapper, and the power-loss model. Unit tests show each recorded change, its call site, and what a cut loses.
- [ ] 2.3 Add the fork-per-change enumerator and the boot step:
  - Klipper launcher run for real;
  - firmware-update resume, THR rescue, and host-reboot follow-up through stand-ins;
  - Klipper's configuration loaded through the gcode_flow loader;
  - Moonraker and screen checks.

  Run it over a fresh Max 4 install. Verify that the run lists every change and checks S1.1 to S1.8 after each cut.
- [ ] 2.4 Grow the host stand-ins from `installer/tests/host/` until the Max 4 install runs with no unmodelled command. Verify that the scenario passes or reports counterexamples, with no stand-in errors.
- [ ] 2.5 Add `scripts/check_safety.py` (PR depth, `--deep`, `--replay <id>`) with the failure output in design.md, and run it from `scripts/run_installer_core_tests.py`. Measure N and the time per crash point. Verify that `--replay` on a seeded counterexample reruns only that one.
- [ ] 2.6 Add the rank-1 regressions:
  - the name-migration service removal;
  - the three 26.11.18.2 strandings;
  - #445;
  - `/sbin` replaced.

  Verify that the checker fails each on its property and passes without it.
- [ ] 2.7 Record each counterexample found in `known.yaml` with an issue. Each issue says whether the boot logo record order, the host journal and ledger order, or the bundle-swap fallback is among them. Verify that `check_safety.py` passes with warnings, and fails when a listed entry is edited so it no longer happens.

## 3. Crash-point check, every lifecycle operation and printer

- [ ] 3.1 Add scenarios for every supported printer and firmware:
  - updates from each source in `installer/supported_upgrade_sources.yaml`;
  - auto-update and Update now with the bundle swap, with and without `renameat2`;
  - restore;
  - uninstall;
  - the tltg-to-vo migration from a tltg-era state;
  - the QIDI firmware update.

  Verify that every operation and printer is in the scenario list and runs.
- [ ] 3.2 Add the AST scan for unreached call sites in `installer/runtime/` and `installer/system/`. Fill `unreached.yaml` only with calls that can't be reached, each with a reason. List each shell launcher's pre-hand-over steps. Verify that a scratch write added to `runner.py` fails the scan with its line.
- [ ] 3.3 Add the deep run (a second cut at every point of recovery) and measure it. Split the PR-depth run across CI jobs if it passes 15 minutes. Verify the timings in the PR description.
- [ ] 3.4 Write `installer/tests/README.md`'s section on adding a scenario, a stand-in, or a regression. Verify by following it to add one stand-in.

## 4. Ordering check

- [ ] 4.1 Give the gcode_flow reactor greenlets as in Klipper, and a scheduler the checker controls. Keep the existing flow tests passing on the default schedule. Verify with `python3 scripts/run_installer_core_tests.py`.
- [ ] 4.2 Add QIDI's timed drying turns to `qidi.py`, from `openspec/observations/qidi-box/` and a `box_trace` capture if the observations lack the timing. Verify with a flow test that drying turns the slots every 5 minutes.
- [ ] 4.3 Fill `actors.yaml` for Valve Oil's, QIDI's, and stock actors, and add the static scan of `installer/klipper/extras/` and `installer/klipper/macros/`. Verify that a scratch timer sending `G1` in a new module fails the scan.
- [ ] 4.4 Add the injection explorer:
  - flows from design.md;
  - events from the registry, UI call sites, sensors, and failures;
  - bound 1 at PR depth and 2 deep;
  - state-hash pruning.

  Add the S2 predicates, moving rules from `checks.py` and `test_macro_contract.py` that a property now owns. Verify that every flow runs on every printer.
- [ ] 4.5 Add the rank-2 regressions:
  - drying during probing;
  - runout after cancel;
  - the `FLOW_STOP` deadlock;
  - #366;
  - the cutter strike read as a slip.

  Verify that each fails on its property. Record new counterexamples in `known.yaml` with issues, including whether bed soak with drying is one.
- [ ] 4.6 Remove the gcode-paths contract entries that a property now owns. Regenerate with `python3 scripts/check_gcode_paths.py --write`, then check with `python3 scripts/check_gcode_paths.py`.

## 5. Gates

- [ ] 5.1 Run `scripts/check_safety.py --deep` in `publish-release-installer.yml` before the build, and add `workflow_dispatch` for a manual deep run on `dev`. Verify with a dispatch run on the branch.
- [ ] 5.2 Ask the owner to make the `check-changed` and `core-tests` jobs required status checks in the `protect main` ruleset. Verify with `gh api repos/thelegendtubaguy/valve-oil/rulesets/15430010`.
- [ ] 5.3 Integration check. Have a fresh agent session, given only the repo, plan a change that adds an installer write and a Klipper timer. Confirm that it registers both and runs the checks without being told. Confirm that the checks block the same change when the registration is left out.
