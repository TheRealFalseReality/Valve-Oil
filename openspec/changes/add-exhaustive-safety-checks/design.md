## Context

See proposal.md for why. What exists today:

- **`openspec/contracts/gcode-paths/`** checks the text of each macro branch: the commands in order and the commands that must never appear. It doesn't run anything.
- **`installer/tests/gcode_flow/`** installs Valve Oil into each printer's stock `printer_data` and runs the slicer packs through Klipper's own G-code, macro, and config code. QIDI's Box code and the hardware are stand-ins. It checks where the printer moved, purged, and cut. Its reactor (`hardware.py`) runs timers in a single fixed order. A timer that waits moves the clock without letting another timer in, and a timer that would wait on the G-code lock raises `HarnessGap`.
- **`installer/tests/lifecycle/test_power_cut_recovery.py`** forks and exits at five chosen points of an install and three of an uninstall. Firmware, THR, Box flash, and host-tuning tests cut power at their own steps. Nothing cuts power during an auto-update, Update now, the bundle swap, the boot logo write, or the name migration.
- **Installer writes** happen in a few hundred places across `installer/runtime/`: 113 `atomic_write*` calls, 79 `unlink`, 26 `rmtree`, 19 `os.replace`, 22 `run([...])`, and other direct writes. The config rollback journal lives in memory only, so recovery after a power cut relies on markers and the next run.
- **Klipper actors** each check their own snapshot of the printer's state (`print_stats`, `pause_resume`, QIDI's task fields, their own flags), and the snapshots differ. For example, `box_slot_jog` allows a paused print and `cold_cut` doesn't, and only three modules count `extracting` as a print. Nothing owns the motors as a whole.
- **The ruleset** on `dev` and `main` requires a pull request and code-owner review, but no status check. A PR can merge with failing tests.

## Goals / Non-Goals

**Goals:**
- Check the real installer and the real Klipper modules and macros, not a model of them.
- Make covering something new the default. A new write, command, or actor fails the checks until it is covered or reviewed.
- Make failures easy to act on, for a person or an agent.
- Steer agents before they write code. Gate merges and releases after.

**Non-Goals:**
- **Hardware.** Mechanical slips, cables, plates, and board bootloader timing are out of scope.
- **QIDI's closed code** beyond the stand-ins (`qidi.py`, the host stand-ins). Where a property rests on a stand-in, it holds only as far as the stand-in matches QIDI. `openspec/observations/`, `scripts/box_trace/`, and hardware passes keep the stand-ins honest.
- **The UI**, except the commands it sends, which the ordering check injects.
- **A mathematical proof** over unbounded runs (see the first decision).

## Decisions

### Exhaustive checks of the real code, not a proof of a model

C2 proves properties with Lean, and TLA+ with its checker TLC is the usual tool for state machines. Both work on a model written beside the code. Our bugs live in details a model would leave out:

- a rename whose directory wasn't flushed;
- the list of stepper names a guard matches;
- the order of two writes in one function;
- which predicate a module uses for "printing".

A model can be correct while the code drifts away from it. So this change enumerates every crash point and every ordering, up to a bound, on the code itself. Within those bounds it is exhaustive. It is still not a proof. The docs call it "every crash point" and "every ordering up to N injected events", never "proven".

TLC needs Java, which isn't on the development machines, and nobody here reads TLA+. If the findings lead to a single owner for the motors, a small TLA+ model of that ownership protocol could follow later.

**Alternatives:**
- **Lean or TLA+ first.** Drift risk, a new toolchain, and it covers less of what has broken.
- **Random fuzzing.** It finds less per CPU minute here, and its failures don't reproduce well.

### Crash points come from Python's audit hooks

Moving every write behind one helper would mean hundreds of edits, and new code could still bypass it. Instead, each scenario runs in its own process with a `sys.addaudithook` hook that records each change the installer makes, with its call site:

- `open` for writing;
- `os.rename` and `os.replace`;
- `os.remove`, `os.rmdir`, and `os.mkdir`;
- `os.symlink`, `os.chmod`, `os.chown`, and `os.truncate`;
- `shutil.rmtree`, `shutil.move`, and `shutil.copyfile`;
- `subprocess.Popen`.

The checker also wraps `os.fsync` to track what has reached the disk.

1. A clean run lists the N changes.
2. The checker replays the scenario and forks before change k, for every k from 1 to N, plus once after change N.
3. In each fork, it applies the power-loss model and runs the next boot and run.

**Power-loss model.** It is conservative.

- File data not followed by a file `fsync` may be lost, down to an empty file. The emptied GIF backup of 26.11.18.2 happened this way.
- A rename or delete whose directory wasn't flushed may be undone.
- A partition write that was cut leaves a mix of old and new blocks.

The first task confirms the root file system's type and mount options on each printer and narrows the model to match.

**Commands.** A subprocess runs against a stand-in for the command: `systemctl`, `dpkg`, `sudo`, flashing tools, `dd`, and so on. The stand-in records what the command changes, and the checker treats that as one change. The host tests' existing stand-ins (`installer/tests/host/`) are the starting point. A command with no stand-in fails the scenario, the same way `qidi.py`'s `_unmodelled` does.

**Boot and the next run.** Boot runs what Valve Oil leaves enabled:

- the firmware-update resume;
- the THR rescue unit and boot catch;
- the host-reboot follow-up;
- the Klipper launcher (`installer/system/vo_klipper_launch.py`, run for real);
- the auto-update timer if it is due.

Then it loads Klipper's configuration under whichever Klipper the launcher chose, using the gcode_flow config loader. Moonraker's configuration and the screen app's files are checked as well. The next run is whatever the scenario lists after the cut: an auto-update tick, the same command again, uninstall, or restore.

**Unreached call sites.** An AST scan of `installer/runtime/` and `installer/system/` lists every call that can change the printer. Each must be reached by some scenario, or appear in `openspec/contracts/safety/unreached.yaml` with a reason and the owner's review. The scan fails a new call no scenario reaches. That is the gate against an untested write.

**Shell launchers.** The launchers in `installer/release/` are shell, which the audit hook can't see. Scenarios start where they hand over to `installer/runtime/bootstrap.py`. Each launcher is listed in `unreached.yaml` with what it does before that hand-over, and CODEOWNERS covers them.

**Cost.** Forking means each crash point pays only for its recovery run. The first task measures N and the cost per point. The PR-depth run must finish in the core-tests job within 15 minutes. If it doesn't, the job is split across parallel CI jobs. Coverage is never cut to save time.

### The ordering check uses the gcode_flow harness with real task switching

Klipper runs on one thread. Its timers, G-code commands, webhooks, and greenlets switch only where the reactor yields:

- a timer callback;
- `reactor.pause`;
- a wait on the G-code lock;
- a command arriving between two others.

That makes the set of orderings finite and listable. The harness reactor gets greenlets, the same as Klipper's, in place of the single fixed order, plus a scheduler the checker controls. At each yield, the checker branches. It either continues as the clock says or injects one event:

- a registered background actor comes due;
- an operator, Fluidd, or UI command arrives, from `ui/src` call sites and the documented commands;
- a sensor fires: runout, a Box connecting or disconnecting, the Box inlet or toolhead sensor;
- a failure happens: a Klipper error at that command, or a power cut followed by QIDI's power-loss resume.

Injection is bounded by the number of injected events per run: one at PR depth, two at deep. States reached more than once are pruned by a hash of the printer's state. `qidi.py` gets a stand-in for QIDI's timed drying turns (`RUN_STEPPER` every 5 minutes), which it lacks today.

**Flows.** The gcode_flow tests' flows on each printer:

- start print;
- tool changes with and without a Box;
- runout and resume;
- pause, cancel, and end print;
- power-loss resume;
- Box load, unload, cut, and eject;
- bed soak;
- probe test;
- resonance sweep.

### The actor registry

`openspec/contracts/safety/actors.yaml` lists each actor that can move, heat, extrude, or start, pause, resume, or end a print. Each entry gives:

- its source (module or macro);
- its triggers (timer, event, webhook, command, delayed G-code);
- what it can do;
- the flows to inject it into;
- the property exceptions it relies on.

A static scan of `installer/klipper/extras/*.py` and `installer/klipper/macros/*.cfg` finds `register_timer`, `register_event_handler`, `register_endpoint`, `register_command`, `run_script*`, and toolhead or stepper motion, plus `[delayed_gcode]` sections and macros that send motion, heater, or print commands. Anything it finds that isn't in the registry fails. QIDI's and stock actors are registered too (drying, QIDI's flow runner, timelapse, `INIT_GLOBALS`), marked as vendor.

### First properties

The first list goes in `openspec/contracts/safety/properties.yaml` and its README. The owner's review of this change sets the final wording.

**Rank 1: the printer can start and can be recovered**

- **S1.1 Boots.** The boot-path links and `/sbin/init` are as `boot_path` requires. Every unit Valve Oil enabled names files that exist and parse. The boot partition holds QIDI's bytes or Valve Oil's verified bytes, never a mix.
- **S1.2 Klipper starts.** `printer.cfg` and its includes load, and every section loads, under whichever Klipper the launcher picks.
- **S1.3 Moonraker and the screen start.** Moonraker's configuration parses with its components present. The touchscreen app that owns the screen is enabled and its files are whole.
- **S1.4 Operator data is kept.** Saved variables, the `SAVE_CONFIG` block, and Box slot data equal what they were before the operation, or its documented migration.
- **S1.5 Recoverable.** The next install, uninstall, or restore finishes. If it refuses, the refusal names a documented recovery, and that recovery finishes. No reachable state makes every way back refuse.
- **S1.6 Back to stock.** Uninstall from any reached state leaves what uninstall promises.
- **S1.7 Boards.** From a board's first erase until its verify, a flash record and an enabled rescue path exist, and only admitted images are flashed. This assumes the bootloader behaves as the stand-ins and observations say.
- **S1.8 Reachable.** Network configuration and SSH are as before the operation.

**Rank 2: Valve Oil doesn't fail a print**

- **S2.1 One mover.** No actor moves the toolhead, the extruder, or a Box motor while another actor's flow is using it. No background actor moves anything while a print is printing, paused, or extracting, or while the printer homes or probes, except listed exceptions.
- **S2.2 In bounds.** Every move stays within the printer's travel and rear windows (`installer/tests/printer_geometry.py`), and X/Y moves only when homed.
- **S2.3 Filament leaves only in the print or at the chute.**
- **S2.4 Heat ends.** After a cancel, an error, or a stop, the nozzle heater ends off or at the cancel cooldown's hold. No heater stays on without an owner past the idle timeout.
- **S2.5 No shutdown.** No ordering makes Klipper shut down or raise an internal error.
- **S2.6 Hands off a print.** Background actors don't start, pause, resume, or end a print, except the listed safety stops.
- **S2.7 Print order.** A print's moves run in file order with none dropped or repeated, except in cancelled objects. This holds across pause, filament change, and power-loss resume.

**Exceptions to list, each with its reason:**
- `box_spool_roll` turns empty slots during a print on its own motion queue.
- The step-loss monitor's pause, cancel, and recover.
- The pause timeout's cancel.
- Box flow safety stops.
- `cancel_probing` ending a probe.

### Shipped bugs as regressions

Each regression is a patch under `installer/tests/safety/regressions/` that puts a shipped bug back, with the property it must break. The checker applies each to a temporary copy and expects that property to fail. The first set:

- **Rank 1:**
  - the name migration removing the running auto-update service;
  - the three 26.11.18.2 power-cut strandings (unfinished install read as hand-copied, uninstall refusing to rerun, emptied GIF backup);
  - the unmarked legacy update timer (#445);
  - `/sbin` replaced by a directory.
- **Rank 2:**
  - drying turns during probing;
  - a runout from an unload handled after the cancel;
  - the `FLOW_STOP` deadlock leaving the nozzle hot;
  - power-loss resume with cancelled parts (#366);
  - the cutter strike read as an X/Y slip.

A bug whose stand-in can't express it (for example the Moonraker D-Bus hang) is listed in the contract README as not covered, with the reason.

### Known counterexamples while their fixes land

The first runs will find real counterexamples, and CI can't stay red while each gets its own PR. `openspec/contracts/safety/known.yaml` lists each one with its replay id and issue. The checker reports a listed counterexample as a warning. It fails when a listed counterexample stops happening, so the entry gets removed with the fix. Adding to this file needs the owner's review like any other weakening.

### The contracts stay

`gcode-paths` contracts keep what they're good at, which is the command order inside a branch and commands a branch must never send. They are cheap and point straight at a line. Safety properties own rules across actors and across crash points. Where a contract entry and a property state the same rule (purging only at the chute, rear windows), the property owns it, the contract entry is removed, and `test_macro_contract.py` keeps only what neither covers.

### Steering agents before they write code

Most changes here are written by agents. AGENTS.md, `openspec/config.yaml`, and the docs are what every agent reads first, whether Claude, Codex, or another tool. Claude Code hooks are left out on purpose, because they reach only one tool and the owner has declined them before. The wording below goes in as part of this change. The owner's review may change it.

**`AGENTS.md`**, a new section placed before "Where changes go":

```markdown
## What must never happen

In this order:

1. A printer that can't start or can't be recovered. Install, update, rollback, uninstall, and board flashing must
   survive a power cut at any moment.
2. A print that fails because of Valve Oil. Nothing Valve Oil adds may move, heat, extrude, or start, pause, or end a
   print where or when it mustn't, whatever else is running.

Everything else, the UI included, ranks below both. When a choice trades one for another, take the higher.

`openspec/contracts/safety/` holds the rules (read its README before changing `installer/` or `installer/klipper/`),
and `scripts/check_safety.py` checks them at every power-cut point and in every ordering:

- A new file write, rename, delete, service change, or command in the installer needs a scenario that reaches it, and
  a new command needs a stand-in in `installer/tests/safety/`.
- A new Klipper timer, event handler, webhook, command, or macro that can move, heat, extrude, or act on a print goes
  in `openspec/contracts/safety/actors.yaml`.
- When a safety check fails, fix the code. Never remove a property, add an exception or a known counterexample, lower
  a bound, or drop a scenario to make it pass. Bring the counterexample to the owner instead.
```

Under **Checks**, a new first line:

```markdown
- Installer, Klipper modules or macros, slicer packs: `python3 scripts/check_safety.py` (the core tests run it too;
  `--replay <id>` reruns one counterexample)
```

**`openspec/config.yaml`.** One sentence is added to `context`:

```yaml
  openspec/contracts/safety/ ranks what must never happen (a printer that can't start or be recovered, then a print
  Valve Oil fails), and scripts/check_safety.py checks it at every power-cut point and in every ordering.
```

and these `rules`:

```yaml
rules:
  proposal:
    - In Impact, say whether the change adds or changes anything that writes to the printer, runs a command, flashes a
      board, or moves, heats, extrudes, or acts on a print, and name the safety properties it touches.
  design:
    - For each new step in an install, update, rollback, or uninstall, say what a power cut just before and just after
      it leaves, and what the next boot and run do.
    - For each new actor that moves, heats, extrudes, or acts on a print, say what it checks before acting, and what
      happens when a print, homing, probing, a Box flow, or a cancel starts at each point where it waits.
    - Never plan to weaken a safety property. A conflict goes to the owner as an open question.
  tasks:
    - The group that adds an installer call site or a Klipper actor also registers it and runs scripts/check_safety.py.
  specs:
    # (existing rules stay)
    - Don't restate safety properties. Refer to openspec/contracts/safety/.
```

**The other docs:**
- **`openspec/contracts/README.md`:** a Safety section on what the properties, registry, unreached list, and known list are, and how to change each.
- **`DEVELOPMENT.md`:** a bullet under "Working on the code" on what the two checks do and how to replay a failure.
- **`installer/tests/README.md`:** how to add a scenario, a stand-in, or a regression.
- **Module docstrings:** short docstrings at the top of `installer/runtime/fs_atomic.py` and of the gcode_flow reactor that point at the safety README.

**Failure output.** The message is written for whoever, or whatever, reads it next. An example:

```
SAFETY S1.2 broken: Klipper starts with the configuration on disk.
  install, max4 01.01.07.01, power cut before change 214 of 731
    os.replace .vo_state.yaml.tmp -> vo_state.yaml   installer/runtime/runner.py:727
  lost in the cut: config/vo-macros/cancel.cfg (written, not flushed)
  next boot: Klipper launcher chose QIDI's Klipper; Klipper: "Unable to open config file ..."
  replay: python3 scripts/check_safety.py --replay crash:install:max4:01.01.07.01:214
Fix the code. Don't change the property; if it looks wrong, stop and ask the owner.
```

### Gates after steering

- **CODEOWNERS** gets `openspec/contracts/safety/**`, `installer/tests/safety/**`, `scripts/check_safety.py`, and `installer/release/*.sh`. The ruleset already requires code-owner review.
- **`scripts/run_installer_core_tests.py`** runs the PR-depth checks, so the `core-tests` job of the check-changed workflow covers them whenever the installer changes.
- **The owner** marks the `check-changed` and `core-tests` jobs as required status checks in the `protect main` ruleset, which covers `dev` and `main`.
- **`publish-release-installer.yml`** runs `scripts/check_safety.py --deep` before it builds and stops on failure. `workflow_dispatch` lets the deep run be started by hand on `dev`.

## Risks / Trade-offs

- **[A stand-in is wrong, so a property passes that would fail on the printer]** → Each property names the stand-ins it rests on. Observations, `box_trace`, and hardware passes keep checking them. The docs never say a pass means "safe on hardware".
- **[CI time grows with every scenario]** → Forking per crash point, pruning by state hash, and parallel CI jobs. Coverage is not cut. The deep run happens only at release.
- **[The first runs are red for a while]** → `known.yaml` lets fixes land one PR at a time while the checks still fail anything new.
- **[An agent games the checks]** → The steering text forbids it. CODEOWNERS makes every weakening visible to the owner. The regressions fail when a check loses its teeth.
- **[Audit hooks miss changes made in C code or by child processes]** → The installer's changes are in Python. Child processes go through stand-ins that declare their changes. A command with no stand-in fails.
- **[Calling this "proof" overclaims]** → The docs and changelog say "every power-cut point" and "every ordering up to N injected events". They don't say "proven".

## Migration Plan

It lands in stages, each its own PR to `dev`:

1. Steering text and the property contract.
2. The crash-point check for a Max 4 install, with its regressions.
3. All lifecycle operations and printers.
4. The ordering check.
5. The gates.

Fixes for counterexamples go in their own PRs. Nothing reaches operators except those fixes, and no package version or changelog entry is needed until one of them lands. To roll back, revert the PR. The checks change no shipped file.

## Open Questions

- The deep run's bound may need to be three injected events for Box flows if two finds nothing new. That is decided from results.
- Whether a weekly scheduled deep run on `dev` is worth its CI minutes, in addition to the release run.
- Whether a TLA+ model of motor ownership is worth adding once any single-owner change lands.
