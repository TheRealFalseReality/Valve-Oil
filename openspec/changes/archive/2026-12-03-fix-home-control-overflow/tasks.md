# Tasks

## 1. Print action containment

- [x] 1.1 Replace equal-width print actions with intrinsic, wrapping widths; verify full text stays within each button in printing, paused, and resuming states at 320, 375, 780, 1100, and 1440 px viewport widths against fake Moonraker.
- [x] 1.2 Preserve action handlers; verify pause/resume and opening/closing the tuning dialog on the fake, and confirm the cancellation handlers are unchanged in the diff.

## 2. Stable fan controls

- [x] 2.1 Keep fan shutdown mounted but disabled when no controllable fan runs, place it with the title, and separate the tabs; verify unchanged control geometry across fan start/stop and contained labels at the same five viewport widths.
- [x] 2.2 Verify switching to Light control hides fan shutdown and returning restores it; confirm the existing phone-fold guards and fan shutdown commands remain unchanged in the diff.

## 3. Integration checks

- [x] 3.1 Run the UI type check, tests, and production build; verify 962 tests pass and inspect the built UI in the browser rather than only the development server.
- [x] 3.2 Run `python3 scripts/check_identifiers.py` and `git diff --check`.
- [x] 3.3 Validate the OpenSpec change and the repository with `openspec validate --all --strict`.
- [x] 3.4 Advance the package version with the repository's bump script, add the matching changelog section, and verify `python3 scripts/check_installer_known_versions.py` against the published release tags.

## 4. Calibration presentation

- [x] 4.1 Remove the false readiness text, preserve the unhomed hint and busy-state disabling; verify homed printing, paused, idle-homed and unhomed states on fake Moonraker.
- [x] 4.2 Clarify the Russian bed-soak completion and wireframe labels; verify both render completely and remain bound to their existing controls.
- [x] 4.3 Give the pending-save notice a full-width heading and retain its description/button below; verify containment at 320, 375, 780 and 1440 px, printing/paused disabling, and idle confirmation without saving.
- [x] 4.4 Reconcile proposal, design, both capability specs, changelog and PR description with the accepted UI fixes; rerun strict OpenSpec validation and relevant repository checks before publication.

## 5. Accurate pending configuration status

- [x] 5.1 Add regression tests for unchanged and reverted values, new/deleted sections, durable background/native saves, failures, and edits during saving on both supported configfile layouts.
- [x] 5.2 Reconcile native pending state in Valve Oil’s owned save module; preserve background I/O, command guards and newer edits.
- [x] 5.3 Run focused regressions and the installer core suite, update the changelog, and strictly validate OpenSpec against the final implementation.

## 6. Review fixes

- [x] 6.1 Compare multi-line values as configparser reads them back, and count saved options a save would drop; add tests for a saved mesh's `points` and a re-added section.
- [x] 6.2 Read back after QIDI's native `SAVE_CONFIG_QD` in the save thread, and leave certainty unchanged when a native save fails before printer.cfg changes; add tests for both.
- [x] 6.3 Pass keyword arguments through the wrapped setters.
- [x] 6.4 Keep fan shutdown mounted, hidden, on Light control; move the tabs below the power pills; reword the pending notice for unsaved and unconfirmed saves in en, es and ru.
- [x] 6.5 Move the release to 26.12.03.2 after merging dev.

## Review

Keep the change open with PR #487 until accepted; archive only after acceptance. Browser checks use fake Moonraker, not a physical printer.
