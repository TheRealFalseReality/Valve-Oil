## 1. Workspace, build, and checks

- [ ] 1.1 Add the `rust/` Cargo workspace with `rust-toolchain.toml`, a committed `Cargo.lock`, and a `vo-services` binary that prints its version and package marker. Verify `cargo test` passes on the host.
- [ ] 1.2 Add `scripts/build_vo_services.py`, which builds `aarch64-unknown-linux-musl` in a Rust image pinned by digest with `--locked`, LTO, `panic=abort`, stripping, and remapped paths. Commit the build under `installer/system/vo_services/`. Verify two clean builds give the same SHA-256 and that the program runs `--version` on a Max 4.
- [ ] 1.3 Add a `rust` check to `scripts/check_changed.py` (fmt, clippy with `-D warnings`, tests, and the reproducible-build comparison), and set up Rust for it in `.github/workflows/check-changed.yml`. Verify a source change without a rebuilt program fails the check.
- [ ] 1.4 Generate the crates' license notices into `THIRD_PARTY_NOTICES.md` and `LICENSES/` from `Cargo.lock`. Verify the `docs` and `bundle` checks pass.
- [ ] 1.5 Install the program at `/usr/local/lib/valve-oil/vo-services` as a guarded host patch. It is root-owned, replaced by rename, recognized by its marker, and journaled by SHA-256, with uninstall removal and rollback. Add a row to `docs/under-the-hood.md`. Verify with host tests for absent, earlier-build, foreign-file, rollback, and uninstall cases.
- [ ] 1.6 Add the shared library crates: the Moonraker Unix-socket and HTTP client, the `systemd-run` root helper, job and `.rc` files, and the `X-Valve-Oil` header check. Verify with unit tests against a fake Moonraker socket.
- [ ] 1.7 Add an interface-test harness in `installer/tests/` that runs a service as a process under a fake `PATH` (`systemd-run`, `ip`, `systemctl`, `busctl`), a fake Moonraker, and a temporary `printer_data`, and that can run against either the Python file or the program. Verify it runs the existing Python services green.
- [ ] 1.8 Add `scripts/measure_vo_services.sh`, which samples CPU, RSS, and PSS of the Valve Oil services and the Python ones over 60 s from `/proc` over SSH. Verify it reproduces the 2026-12-06 survey's numbers on one printer.

## 2. vo-qidi-block

- [ ] 2.1 Write interface tests for `/etc/hosts` blocks, prohibit routes, `frpc`, the database rows, `READY=1`, and `clear`, and run them green against `vo_qidi_block.py`.
- [ ] 2.2 Implement `vo-services qidi-block` and run the 2.1 tests green against it.
- [ ] 2.3 Switch the unit's `ExecStart`, remove the Python file through the installer, and verify the host tests for the move, a changed Python file, and a service that doesn't start (rollback).
- [ ] 2.4 Install on a Max 4, a Plus 5, and a Smart 5. Verify QIDI's names don't resolve, routes are in place, `frpc` stays stopped, and uninstall clears everything. Record the budget measurement.

## 3. vo-remote-screen

- [ ] 3.1 Write interface tests for the WebSocket handshake, Origin check, viewer limit, `hello`/`error`, frames on change, pings, and touch events written to a fake evdev node, and run them green against `vo_remote_screen.py`.
- [ ] 3.2 Implement `vo-services remote-screen` with `jpeg-encoder`, and run the 3.1 tests green against it.
- [ ] 3.3 Switch the unit off Moonraker's virtualenv, keeping its sandbox, groups, and quota, and remove the Python file. Verify with host tests as in 2.3.
- [ ] 3.4 On each printer, watch the screen from VO UI and Fluidd with view and control. Measure watched CPU against the Python service on the same screen, and switch to `turbojpeg` if it uses more. Record the budget measurement.

## 4. vo-qidi-agent

- [ ] 4.1 Write interface tests for agent identification, power-loss print state, error resume timings, `box_count`, the error list and file methods with their `api.` aliases, and LAN discovery packets, and run them green against the Python agent.
- [ ] 4.2 Implement `vo-services qidi-agent` with its errors, files, and LAN parts, and run the 4.1 tests green against it.
- [ ] 4.3 Switch the unit, remove the four Python files, and verify with host tests as in 2.3.
- [ ] 4.4 On each printer, verify QIDI Studio finds the printer, QIDI's app lists files and errors, and the power-loss record is written. Use only reads, restarts, and installs, with no motion. Record the budget measurement.

## 5. vo-addons

- [ ] 5.1 Write interface tests for every `/vo-addons/` route and header, the one-job lock, Spoolman configure and probe, the Tailscale and ZeroTier calls, and the OctoEverywhere calls against a local HTTPS stand-in, and run them green against `vo_addons.py`.
- [ ] 5.2 Implement `vo-services addons` and run the 5.1 tests green against it, including `ui/src/qidi/__tests__/vo-addons.test.ts` fixtures.
- [ ] 5.3 Switch the unit, remove the Python file, and verify with host tests as in 2.3.
- [ ] 5.4 On each printer, list, install, and remove an add-on from VO UI and configure Spoolman. Record the budget measurement.

## 6. vo-status

- [ ] 6.1 Write interface tests for every `/vo-status/` route, header, cache interval, job and `.rc` file, root helper call, the Klipper socket fallback, and `klipper_switch.py`'s POST, and run them green against `vo_status.py`.
- [ ] 6.2 Implement `vo-services status` and run the 6.1 tests green against it, including `ui/src/qidi/__tests__/vo-status.test.ts` fixtures.
- [ ] 6.3 Switch the unit, remove the Python file, and verify with host tests as in 2.3.
- [ ] 6.4 On each printer, from VO UI, run Check now, Diagnostics, the support bundle, a Wi-Fi scan, the Klipper switch, and Update now to the same release, with no motion. Record the budget measurement.

## 7. All five together

- [ ] 7.1 With all five moved, run `scripts/measure_vo_services.sh` on a Max 4, a Plus 5, and a Smart 5 and verify the budget: at most 15 MB summed PSS, and less idle CPU than the Python services measured on the same printer. Record the numbers in this change.
- [ ] 7.2 Auto-update from the last all-Python release to the all-Rust release and roll it back on one printer. Verify every service answers after each step.
