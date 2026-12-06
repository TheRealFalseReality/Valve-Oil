## Why

The Max 4, Plus 5, and Smart 5 have 486 MB of memory with 230 to 300 MB available once QIDI's stack, Klipper, and Moonraker are running. Valve Oil's five background services are each a Python interpreter, and together they hold 50 to 96 MB on every printer (2026-12-06, idle, `/proc` sampling on all three). That is the largest block of memory Valve Oil adds, and most of it is interpreter overhead rather than work. The VO screen is already planned as a Rust program (`add-vo-screen`), so the toolchain, cross-build, and checks it needs can serve these services too.

Measured at idle on 2026-12-06 (resident memory, with swap where it was large):

| Service | Max 4 | Plus 5 | Smart 5 |
|---|---|---|---|
| `vo-status` | 25 MB | 14 MB + 11 MB swap | 16 MB + 10 MB swap |
| `vo-qidi-agent` | 20 MB | 9 MB + 10 MB swap | 20 MB |
| `vo-addons` | 20 MB | 7 MB | 12 MB + 8 MB swap |
| `vo-remote-screen` | 19 MB | 10 MB + 11 MB swap | 16 MB + 8 MB swap |
| `vo-qidi-block` | 12 MB | 9 MB + 3 MB swap | 9 MB + 3 MB swap |

Together they used about 1% of one core.

## What Changes

- One statically linked Rust program, `vo-services`, replaces `vo_status.py`, `vo_addons.py`, `vo_qidi_agent.py` (with `vo_qidi_errors.py`, `vo_qidi_files.py`, and `vo_qidi_lan.py`), `vo_remote_screen.py`, and `vo_qidi_block.py`. Each service is a subcommand.
- Each service keeps its own systemd unit name, user, groups, sandboxing, priority, CPU pinning, memory ceiling, and restart policy. Only the unit's `ExecStart` changes.
- Every interface stays as it is: ports, HTTP routes and headers, the nginx routes, the remote screen's WebSocket messages, the Moonraker agent identity and methods, the files each service reads and writes, the job and `.rc` layout, and the timings in the existing specs. VO UI, the Fluidd fork, `klipper_switch.py`, and QIDI's Moonraker extension keep working unchanged.
- The services move one at a time, smallest first: `vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, then `vo-status`. Each release that moves a service removes that service's Python files from the printer. Python is not kept as a fallback.
- Install, update, rollback, and uninstall manage the program like the other package-owned files, so an update that fails puts the earlier release's services back.
- A memory and CPU budget for the five services together, checked on each printer before a service moves.
- The Rust source lives in a top-level `rust/` Cargo workspace that the VO screen shares, built in a pinned container and checked by `scripts/check_changed.py`. This answers `add-vo-screen`'s open question on where the source lives and how it's built.
- The camera keeper from `camera-idle-slowdown` ships in Python first, and moves into this program after it, as another subcommand.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `installer-lifecycle`: adds requirements for running Valve Oil's services from one native program, its budget, and its install, update, rollback, and uninstall.

## Impact

- `installer/system/vo_status.py`, `vo_addons.py`, `vo_qidi_agent.py`, `vo_qidi_errors.py`, `vo_qidi_files.py`, `vo_qidi_lan.py`, `vo_remote_screen.py`, and `vo_qidi_block.py` are removed as their services move.
- `installer/runtime/status_service.py`, `addons_service.py`, `qidi_agent.py`, `remote_screen.py`, and `system_optimizations.py` install the program and the changed units, and take the Python files away.
- New `rust/` workspace, a build script under `scripts/`, the bundle builder, `scripts/check_changed.py`, and the CI workflows.
- The host tests that run the Python services move to tests of the program's interfaces. The Rust workspace has its own unit tests.
- `docs/under-the-hood.md` lists the program and its path. `THIRD_PARTY_NOTICES.md` and `LICENSES/` gain the Rust crates' licenses.
- The remote screen no longer needs Moonraker's virtualenv for Pillow.
