## ADDED Requirements

### Requirement: Ranked safety properties
The repository SHALL keep its safety properties in one machine-checked contract, `openspec/contracts/safety/`. Each property SHALL be one plain sentence with an id, its rank, and the reason for any exception it allows. The ranks SHALL be:

1. the printer can start and can be recovered;
2. Valve Oil doesn't cause a print to fail.

Every other kind of fault is outside these checks. A change to a property, an exception, a bound, or a scenario list SHALL need the code owner's review.

#### Scenario: A change weakens a property
- **WHEN** a pull request removes a property, adds an exception, lowers a bound, or drops a scenario
- **THEN** it can't merge without the code owner's approval

#### Scenario: Two properties conflict
- **WHEN** the safe choice for one property breaks another
- **THEN** the higher-ranked property wins, and the contract records the exception and why

### Requirement: Every crash point of every lifecycle operation is checked
For install, update from each supported source, auto-update, Update now (with the bundle swap), restore, uninstall, the tltg-to-vo name migration, and a QIDI firmware update, on each supported printer and firmware, the crash-point check SHALL cut power before each change the operation makes to the printer's files, services, boot partition, or boards, and after the last. After each cut it SHALL boot, run the next run an operator would, and check the rank-1 properties.

#### Scenario: A cut leaves the printer startable
- **WHEN** power is cut at any point of any covered operation, and the printer boots and the next run finishes
- **THEN** the printer starts, Klipper and Moonraker start with the configuration on disk, and the operator's saved settings and calibration are kept
- **AND** uninstall from that state returns the printer to the stock files Valve Oil's uninstall promises

#### Scenario: A run refuses after the cut
- **WHEN** after a cut, the next run refuses to continue
- **THEN** the check passes only if the refusal names a documented recovery, and that recovery, run as documented, leaves the rank-1 properties holding

### Requirement: A cut loses what wasn't on disk
Each cut SHALL lose whatever the operation hadn't yet made durable. The deep run SHALL also cut power at every point of the recovery that follows a cut.

#### Scenario: Data not yet on disk
- **WHEN** power is cut after a write that wasn't flushed, or after a rename whose directory wasn't flushed
- **THEN** the check runs recovery with that write or rename lost

### Requirement: Every ordering of actions within a print or Box flow is checked
The ordering check SHALL run each print, Box, and calibration flow of the G-code flow harness on each printer it covers. At every point where Klipper can switch tasks, it SHALL inject each registered background action, operator or UI command, sensor event, and listed failure, up to the contract's bound, and check the rank-2 properties.

#### Scenario: A background action during probing
- **WHEN** a registered background action comes due while the printer homes or probes
- **THEN** the check fails unless nothing it does reaches the toolhead or a motor the probing uses, and Klipper doesn't shut down

#### Scenario: The same rule on the stock printer
- **WHEN** a counterexample also happens with QIDI's stock configuration
- **THEN** the failure says so, and the rule still applies to installs of this package

### Requirement: Nothing reaches the printer outside the checks
The checks SHALL fail on an installer call site that can change the printer and that no scenario reaches, unless the reviewed list of unreached call sites names it with a reason. They SHALL also fail on a command with no stand-in, and on a Klipper module or macro that can move, heat, extrude, or act on a print without an actor registry entry.

#### Scenario: A new write in the installer
- **WHEN** a change adds a file write that no install, update, or uninstall scenario reaches
- **THEN** the checks fail and name the call site and the two ways forward: a scenario that reaches it, or a reviewed entry

#### Scenario: A new timer that moves a motor
- **WHEN** a change adds a Klipper module with a timer that sends motion
- **THEN** the checks fail until the actor registry lists it, after which the ordering check injects it

### Requirement: Failures show a replayable counterexample
A failing check SHALL show:

- which property broke, in its plain sentence;
- the shortest sequence of steps it found that breaks it, as operations, cut points, and injected actions with their source lines;
- a command that replays that sequence alone.

It SHALL tell the reader to fix the code, not the property.

#### Scenario: A crash-point failure
- **WHEN** a cut between two writes leaves Klipper unable to start
- **THEN** the output names both writes, the cut, what the next boot and run did, Klipper's error, and the replay command

### Requirement: The checks catch bugs that shipped
The repository SHALL keep a set of regressions, each putting back a bug that shipped before. Each regression SHALL make the checks fail on the property the bug broke. A check that stops catching one fails.

#### Scenario: A check loses its teeth
- **WHEN** a change to the checks, the stand-ins, or a property lets a regression pass
- **THEN** the checks fail and name the regression

### Requirement: Merges and releases are gated
A pull request into `dev` or `main` SHALL not merge while the PR-depth checks fail. A release SHALL not publish unless the deep run passes on the commit it builds from.

#### Scenario: A failing pull request
- **WHEN** a pull request's PR-depth checks fail
- **THEN** it can't merge

#### Scenario: A failing deep run at release
- **WHEN** the deep run fails on the release commit
- **THEN** the release workflow stops before publishing

### Requirement: Agents learn the rules before writing code
The agent instructions, OpenSpec configuration, and contributor docs SHALL give the ranking, the rules for adding a call site or an actor, and what to do when a check fails, which is to fix the code or bring the counterexample to the owner and never weaken a property. OpenSpec proposals, designs, and tasks for a change that touches the lifecycle, or anything that moves, heats, or extrudes, SHALL name the properties it touches and how it keeps them.

#### Scenario: An agent plans a change to the installer
- **WHEN** an agent reads the project's agent instructions and OpenSpec configuration before planning a change under `installer/runtime/`
- **THEN** it knows the ranking and the rules for new call sites, and that the change needs the crash-point check, before writing code

#### Scenario: An agent's change breaks a property
- **WHEN** an agent's change fails a safety check
- **THEN** the instructions it already read tell it to fix the code or report the counterexample, and not to change the property
