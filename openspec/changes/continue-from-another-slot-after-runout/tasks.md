## 1. Klipper

- [ ] 1.1 Add the continue command (runout pause and loaded slot required, `value_tN` saved, QIDI's Box load, then `RESUME`, progress in status, second request refused); verify with Klipper module and G-code flow harness tests, including a refused request and a failed load.

## 2. VO UI

- [ ] 2.1 Show the runout slot, the suggested slot, and the other loaded slots on the paused print card (en, es, ru), calling the command; verify with `ui` tests against the fake Moonraker.
- [ ] 2.2 Document it in `docs/` and add the `CHANGELOG.md` line; verify with the docs and changelog checks.

## 3. Hardware

- [ ] 3.1 On each printer with a Box, run a print to a runout and continue from another slot and from a refilled slot; run `python3 scripts/check_changed.py`.
