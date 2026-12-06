## Context

The five services are standalone Python files in `installer/system/`. The installer copies each to `/usr/local/lib/vo_<name>.py` and writes its unit through the guarded host patches in `installer/runtime/system_optimizations.py`. Each file is recognized by a marker on its first line. None of them imports another, and none shares code with another. Their duplicated pieces are the `systemd-run` root helper, the `X-Valve-Oil` header check, and the job and `.rc` files under `~/.cache/valve-oil/`.

| Service | Runs as | Listens on | Talks to |
|---|---|---|---|
| `vo-qidi-block` | root, `Type=notify`, before Moonraker and QIDI's app | nothing | `/etc/hosts`, `ip route`, `systemctl` for `frpc`, Moonraker's SQLite database read-only |
| `vo-remote-screen` | qidi with `video` and `input`, sandboxed, `CPUQuota=60%` | `127.0.0.1:7130`, one WebSocket route | `/dev/fb0`, the touch device's evdev node |
| `vo-qidi-agent` | qidi, `MemoryMax=96M` | UDP 1900 out, 8989 in | Moonraker's Unix socket as an agent, QIDI's error definitions, the gcodes folder, `/proc/mounts` |
| `vo-addons` | qidi | `127.0.0.1:7131`, HTTP | `addons.sh` through `systemd-run`, Tailscale and ZeroTier CLIs, OctoEverywhere locally and over HTTPS, Moonraker HTTP, `moonraker.conf` |
| `vo-status` | qidi | `127.0.0.1:7133`, HTTP | the installer through `systemd-run`, Moonraker HTTP with a Klipper socket fallback, `busctl`, many state files |

Only the remote screen uses a third-party Python package (Pillow, for JPEG). That is why it runs from Moonraker's virtualenv.

`add-vo-screen` plans the VO screen as a static Rust program for `aarch64-unknown-linux-musl` with `serde_json`, plain threads, and no async runtime. It leaves open where the source lives and how it is built. The repository's other native files (`c_helper.so`, `tun.ko`) are committed to the repository, and a script rebuilds each in a pinned Docker image and checks it byte for byte.

## Goals / Non-Goals

**Goals:**
- Give the memory back without changing anything an operator, VO UI, the Fluidd fork, or QIDI's software sees.
- One toolchain, workspace, and build for these services and the VO screen.
- Move one service per release, so a regression is narrow and easy to roll back.

**Non-Goals:**
- Moonraker, Klipper, or Klipper's modules in Rust.
- New features or changed behavior in any service while it moves.
- Keeping a Python copy of a moved service as a fallback.
- The installer itself, which stays Python.

## Decisions

### One multi-call program, one process per service

The program is `vo-services`, and `vo-services <service>` runs one service. Each unit keeps everything it has today except `ExecStart`.

One process for all five was considered and rejected. `vo-qidi-block` must run as root, and the remote screen is sandboxed with device groups. Merging them would mean either running everything as root or rebuilding the privilege split inside the program. Separate processes also keep a crash, a memory ceiling, or a restart to one service. A Rust process costs a few hundred kilobytes of its own, and the five processes share the program's code pages, so the memory merging would save is small.

The VO screen becomes `vo-services screen` in the same workspace and program. This change doesn't specify it.

### Where the program lives

The program lives at `/usr/local/lib/valve-oil/vo-services`, owned by root with mode 0755 in a root-owned directory, so a qidi service can't replace what a root service runs. The installer writes a new build next to it and renames it into place. A process already running keeps the old file until it restarts.

The installer recognizes its own build by a marker string compiled into the program, the same way the Python files carry a marker line. The ledger records each build's SHA-256 as the preimage for rollback.

### Interfaces are tested, not ported line by line

Each service is rewritten against its interface, not translated line by line from Python. Before a service moves, its interface is captured as tests that run against both implementations:
- the HTTP routes with their status codes and JSON
- the WebSocket messages
- the Moonraker agent methods, against a fake Moonraker socket
- the files written and the commands run, through a fake `systemd-run`, `ip`, and `systemctl` on `PATH`

The tests are written from the existing specs and the current tests in `installer/tests/host/`. They run against Python first, which proves they describe today's behavior, and then against the program.

### Libraries

- No async runtime, as in `add-vo-screen`. Each service is a handful of threads with blocking I/O, which is how the Python services already work.
- **HTTP server:** `tiny_http`, synchronous and small, standing in for `ThreadingHTTPServer`.
- **WebSocket:** `tungstenite` without its async layer.
- **JSON:** `serde_json`.
- **HTTP client:** `ureq`. For HTTPS (the OctoEverywhere cloud API) it uses `rustls` with the printer's CA store from `/etc/ssl/certs`, as Python's `urllib` does. That avoids linking OpenSSL into a musl program.
- **SQLite:** `rusqlite` with its bundled SQLite, opened read-only, for `vo-qidi-block`'s two rows.
- **JPEG for the remote screen:** the pure-Rust `jpeg-encoder` crate. It needs no C toolchain in the musl build, is small, and is fast enough for an 800×480 frame sent only when the screen changes, at most about 8 a second. Pillow uses libjpeg-turbo with NEON, so the remote screen's watched-CPU scenario is measured against it. If the pure-Rust encoder misses it, the fallback is `turbojpeg` with a statically linked libjpeg-turbo, built in the same container.
- **Allocator:** musl's allocator is slow under contention, but these services allocate little. It is measured, not replaced up front.

### Source, build, and checks

- **Source:** a top-level `rust/` Cargo workspace with one binary crate (`vo-services`) and library crates for shared pieces. The shared pieces are the Moonraker client, the root helper, job files, and the header check. `Cargo.lock` is committed, and the toolchain is pinned in `rust-toolchain.toml`.
- **Build:** `scripts/build_vo_services.py` builds the program for `aarch64-unknown-linux-musl` in a pinned Rust image by digest, the way `build_klipper_chelper.py` pins Debian's. It uses `--locked`, release profile, LTO, `panic=abort`, and stripped symbols, with `SOURCE_DATE_EPOCH` and remapped paths so the same source gives the same bytes.
- **Committed build:** the build is committed under `installer/system/vo_services/` like `c_helper.so`. The bundle, the USB image, and `build_copy_dry_run.sh` then need no Rust toolchain. A check rebuilds it and fails when the committed file differs from the source's build, so a source change without a rebuild can't ship.
- **Checks:** `scripts/check_changed.py` gains a `rust` check on `rust/` and the committed program. It runs `cargo fmt --check`, `cargo clippy -D warnings`, and `cargo test` on the host, then the reproducible build. CI sets up Rust for it as it sets up Node for the UI.
- **Licenses:** `THIRD_PARTY_NOTICES.md` and `LICENSES/` gain the crates' licenses, generated from `Cargo.lock`.

### Order of moves

The services move smallest and least connected first:

1. `vo-qidi-block`. It has no listener and a narrow interface, and it proves root, `Type=notify`, the build, and install.
2. `vo-remote-screen`. It proves the device access, the sandbox, JPEG, and WebSocket, and drops Moonraker's virtualenv.
3. `vo-qidi-agent` with its helpers. It proves the Moonraker agent client.
4. `vo-addons`.
5. `vo-status`, the largest, last.

Each move is its own release. A release can move more than one service if each has passed its tests and hardware check.

## Risks / Trade-offs

- [A second language in the project] → one workspace shared with the VO screen, pinned toolchain, a reproducible build, and a check that runs on every change to it.
- [A behavior difference that tests didn't capture] → interface tests run against Python first; one service per release; rollback through the host transaction; a hardware check on all three printers per service.
- [A committed binary grows the repository with each rebuild] → only a release that changes the program commits a new build. A stripped static build is expected to be a few MB. If it grows the repository too fast, the build moves to the release workflow and the bundle builder downloads it, without changing anything on the printer.
- [Static musl and `rustls` can't use QIDI's OpenSSL configuration] → only `vo-addons` makes HTTPS calls, and only to OctoEverywhere, with the system CA store.
- [A Rust panic takes the service down] → `panic=abort` and the unit's restart policy restart it, as an uncaught Python exception does now. The panic message goes to the journal, which the support bundle collects.

## Migration Plan

- Each release that moves a service installs the program if it isn't there yet, rewrites that service's unit `ExecStart`, restarts it once at the end of the host transaction, checks it answers, and removes its Python files.
- If the check fails, the transaction rolls back that service's unit and files and reports it. The earlier release's files come back on an automatic-update rollback as for every guarded patch.
- Uninstall removes the program with the units.
- The camera keeper from `camera-idle-slowdown` moves after `vo-qidi-agent`, as `vo-services camera-keeper` or as a thread of the agent, whichever its interface tests favor.

## Open Questions

- Whether `jpeg-encoder` meets the remote screen's CPU scenario on the Plus 5, or the `turbojpeg` fallback is needed. This is settled by measurement during the remote screen's move.
- The program's size once all five services are in it, and so whether the committed-build approach stays.
