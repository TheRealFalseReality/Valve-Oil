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

## Workflow follow-up

- Keep the change open for review with the draft PR; archive after acceptance.
