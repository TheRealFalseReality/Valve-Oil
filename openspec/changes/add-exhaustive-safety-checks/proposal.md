## Why

Valve Oil's worst bugs came from a bad moment or an unlucky order, not from a wrong value. Examples:

- An auto-update was killed partway through the name migration.
- A power cut left an emptied backup that blocked the next run.
- QIDI's drying turned the Box motors while the printer probed and shut Klipper down.
- A runout from an unload was handled after the cancel that stopped it.

Today's tests cut power at a handful of chosen moments (`installer/tests/lifecycle/test_power_cut_recovery.py`). The G-code flow harness runs Klipper's timers in one fixed order. So neither finds a bug at a moment nobody thought to test.

The same family of bugs is what AWS's Project C2 targets. C2 has an AI prove that every ordering of events is safe. This change takes the same idea and applies it to our own risks, ranked in the owner's order:

1. never leave a printer that can't start or can't be recovered;
2. never fail a print;
3. everything else, such as the UI.

Two kinds of check come out of it:

- **Crash points.** Cut power before every single change the installer makes, then boot and run again.
- **Orderings.** Try every background action, operator command, sensor event and failure at every point of a print or Box flow.

Both run on the real code, so a passing run says something about the code operators run, not about a separate model of it. Agents learn the rules before they write code, and the checks stop a change that breaks one anyway.

## What Changes

- **Safety properties.** A short list of what must always hold, in plain words with the owner's ranking, kept as a machine-checked contract under `openspec/contracts/safety/`. Weakening one needs the owner's review.
- **Crash-point check.** For each install, update from each supported source, auto-update, Update now, restore, uninstall, tltg-to-vo name migration, and QIDI firmware update on each printer, it cuts power before every change the installer makes. It then boots the fake printer, runs whatever runs next, and checks that the printer can start and be recovered. A deeper run cuts power a second time during that recovery.
- **Ordering check.** It runs the G-code flow harness's print, Box, and calibration flows. At every point where Klipper switches between tasks, it injects each background action, operator or UI command, sensor event, and failure, and checks that nothing moves, heats, or extrudes where or when it mustn't.
- **Coverage gates.** The checks fail when a change adds something they can't see: an installer call site that changes the printer but that no scenario reaches, a command with no stand-in, or a Klipper module or macro that can move, heat, extrude, or act on a print without being listed in the actor registry.
- **Proof that the checks work.** Bugs that shipped before are put back one at a time, and each must make the checks fail.
- **Steering agents first.** `AGENTS.md`, `openspec/config.yaml` rules for proposals, designs, tasks, and specs, `DEVELOPMENT.md`, the contracts README, and the tests README tell an agent the ranking, the rules, and what to do with a failure before it writes code.
- **Gates second.** CODEOWNERS covers the properties and the registries. The core-tests job becomes a required check on `dev` and `main`, and the release workflow runs the deeper pass before it publishes.
- **Findings.** Each counterexample the checks find is fixed in its own PR with a changelog line. Candidates seen while writing this change:
  - the boot logo record is written after the partition;
  - bed soak checks for a print but not for Box drying;
  - the host journal and the ledger are settled separately;
  - the bundle-swap fallback has a window where `~/valve-oil` is missing.

## Capabilities

### New Capabilities

- `safety-checks`: the safety properties, the crash-point and ordering checks that hold the code to them, what they must cover, what a failure shows, how they gate merges and releases, and how agents are told about them before writing code.

### Modified Capabilities

None. Operator-facing recovery and print behavior is already required in `installer-lifecycle` and `printer-behavior`. This change checks those requirements and doesn't restate them.

## Impact

- New `openspec/contracts/safety/` (properties, actor registry, the reviewed list of unreached call sites), `scripts/check_safety.py`, and `installer/tests/safety/` (crash enumerator, fake host stand-ins, ordering explorer, regression patches).
- `installer/tests/gcode_flow/hardware.py`'s reactor gains real task switching and a scheduler the checker controls. `qidi.py` gains a stand-in for QIDI's timed drying turns.
- `scripts/run_installer_core_tests.py` runs the PR-depth checks. `publish-release-installer.yml` runs the deep pass.
- Steering docs as listed above, plus `.github/CODEOWNERS`. The repository ruleset change (required status check) is the owner's to make in GitHub.
- No change to what operators get, except fixes for counterexamples, each in its own PR.
- `openspec/contracts/gcode-paths/` stays. Where a safety property and a contract entry state the same rule, the property owns it and the entry goes.
