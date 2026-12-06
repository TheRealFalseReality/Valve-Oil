# installer-lifecycle Specification

## Purpose

The installer admits supported QIDI printers and firmware, changes only validated installer-owned state, and keeps install, update, restore, and uninstall recoverable.

## Requirements

### Requirement: Firmware-gated ownership
The installer SHALL identify the printer from its detected supported firmware, select one complete baseline for that firmware, and change only recognized stock state or state proven to be installer-owned. Each supported firmware key SHALL belong to exactly one printer in `installer/package.yaml`. A firmware key SHALL be the SOC version, prefixed with the printer's firmware key prefix when the printer declares one, and every firmware a printer with a prefix lists SHALL carry it.

#### Scenario: Supported firmware selects one baseline
- **WHEN** installation starts on firmware declared for a printer in `installer/package.yaml`
- **THEN** exactly one complete firmware-scoped variant is selected for every required target
- **AND** configuration, managed-source expectations, and stock snapshots come from that printer's baseline
- **AND** the managed macro tree is the common Valve Oil macros plus that printer's macro folder, which provides the same macro names on every printer and no file that the common macros also provide

#### Scenario: Firmware naming another printer is refused
- **WHEN** the firmware manifest's SOC file name does not carry the model prefix of a printer that lists the detected firmware under its key
- **THEN** the firmware is treated as unsupported

#### Scenario: Printers sharing a SOC version are told apart by the SOC file name
- **WHEN** two printers ship the same SOC version and the firmware manifest's SOC file name carries one printer's model prefix
- **THEN** the installer uses that printer's firmware key, baseline, and macro folder
- **AND** installed state, backups, and source-patch records carry that key

#### Scenario: A shared SOC version without a SOC file name is refused
- **WHEN** the firmware manifest has no SOC file name and its version is declared for more than one printer
- **THEN** the firmware is treated as unsupported

#### Scenario: Invalid admission fails before unsafe work
- **WHEN** firmware is unreadable or unsupported
- **THEN** the operation fails before reading installed state, creating a backup, or writing live files
- **AND** incomplete or ambiguous baseline data or an unclassifiable managed target fails before backup or mutation
- **AND** unowned live content is preserved

#### Scenario: Legacy installation is migrated conservatively
- **WHEN** legacy Valve Oil markers exist without valid installer state
- **THEN** migration requires an idle printer and a validated stock snapshot for the detected firmware
- **AND** vendor-managed, user-specific, and sensitive configuration remains preserved

### Requirement: Community-supported printers are named at install
Each printer in `installer/package.yaml` SHALL be officially supported or community-supported, declared with `support: community`, whose releases may ship without being tested on it. A community-supported printer SHALL install, update, and uninstall with the same admission, backup, rollback, and firmware safeguards as an officially supported one. Every supported printer, of either kind, SHALL run QIDI's Python 3.9.

#### Scenario: A terminal install on a community-supported printer says so first
- **WHEN** an install or update started over SSH detects a community-supported printer
- **THEN** it says the printer is community-supported and releases may ship without being tested on it, before its first question
- **AND** its summary says the same

#### Scenario: A touchscreen install on a community-supported printer says so first
- **WHEN** the USB installer's first screen or update screen shows a community-supported printer
- **THEN** the printer's row is marked community-supported
- **AND** a new install shows a screen saying releases may ship without being tested on the printer before its first question, and Back returns to the first screen

#### Scenario: Officially supported printers show no notice
- **WHEN** an install or update detects an officially supported printer
- **THEN** neither front end shows the community notice

#### Scenario: A printer without Python 3.9 stops at once
- **WHEN** the release's `install.sh` runs on a printer whose `python3` is older than 3.9
- **THEN** it names the Python it found and that Valve Oil needs 3.9, and exits before the runtime starts

### Requirement: Runs as root match runs as the printer's user
Every installer launcher, including the release download, automatic updates, restore, and the THR and Box firmware tools, SHALL leave the same file owners and modes whether it is started as root or as the user who owns `printer_data`, and SHALL return installer-created files that an earlier run left owned by another user to that user.

#### Scenario: A root start runs as the printer's user
- **WHEN** a launcher starts as root
- **THEN** the runtime switches to the user and groups that own `printer_data` before it imports or writes anything from the bundle, and uses sudo for privileged steps as an unprivileged run does
- **AND** a bundle outside that user's home, such as one under `/root`, is first copied into the user's home, owned by the user, and run from there
- **AND** the release download unpacks into that user's home, owned by the user
- **AND** a root start refuses to run when `printer_data` is missing or owned by root

#### Scenario: Files an earlier root run left are given back
- **WHEN** any launcher run other than a dry run or Box firmware status starts, before it takes the installer lock or reads installer state
- **THEN** every path named `vo_`, `vo-`, `.vo_`, or `.vo-`, or `tltg` or `.tltg` as releases before 26.11.22.3 named them, in `printer_data`, its `config` folder, the home folder, and Klipper's `klippy/extras`, and everything below those paths, that is not owned by the `printer_data` owner is changed to that user and the user's primary group, without following symbolic links
- **AND** QIDI's files, including root-owned ones, are not changed
- **AND** nothing runs through sudo when every such path already belongs to the user
- **AND** the run stops before taking the lock when sudo can't make the change

### Requirement: Recoverable configuration lifecycle
Install, reinstall, restore, and uninstall SHALL execute as serialized, idle-printer transactions with validated inputs, recoverable preimages, atomic committed state, and drift-safe reversal.

#### Scenario: Print admission and updating cannot race
- **WHEN** an installed Valve Oil printer receives a print or Box drying start (`SDCARD_PRINT_FILE`, `M24` outside a paused print, QIDI's power-loss resume, `BOX_START_DRYING`, `ENABLE_BOX_DRY`)
- **THEN** Klipper takes the installer lock shared without waiting and holds it until the start command returns
- **AND** a start while an installer run holds the lock exclusively stops with an error before any print side effect
- **AND** an installer run that starts during the command fails to take the lock, and one that starts after it sees printing, paused, extracting, or active virtual SD work and changes nothing
- **AND** a missing or malformed virtual SD state stops an installer run rather than reading as idle
- **AND** a pending QIDI firmware update record stops a start across service restarts and reboots until the update finishes or is recovered
- **AND** commands inside a print that has started, including resumes, are not held up
- **AND** an update check fetches the latest release before it takes the lock, so the network wait does not stop a start, and on a printer not enrolled in automatic updates it holds the lock only shared

#### Scenario: Nothing Valve Oil runs ends a print
- **WHEN** the installer, an update check, a board firmware operation, or a Valve Oil service is about to stop or restart Klipper, Moonraker, or QIDI's touchscreen app, send a firmware restart, or reboot the host
- **THEN** it asks Klipper right then, whatever it checked earlier in the run, and leaves the action undone while a print is running, paused, or starting, or while a Klipper that took the request doesn't answer
- **AND** a Klipper that isn't running or isn't ready counts as no print
- **AND** a run reports what it left undone; a Klipper restart it leaves undone stays pending for a later run, and a reboot waits for a later check
- **AND** `scripts/check_print_disruption.py` fails on any such command in the installer or Valve Oil's services built without that check before it

#### Scenario: A competing update cannot replace active progress
- **WHEN** Update now races another installer or automatic update for the installer lock
- **THEN** only the lock owner creates or finishes its update run and clears its pending release
- **AND** the losing request reports the lock conflict without replacing the active run
- **AND** the status API blocks mutations while an exclusive kernel lock is held, even before a run record exists, without claiming a shared print-admission lock or an unenrolled hourly check is an update

#### Scenario: Mutation begins only after complete preflight
- **WHEN** a mutating operation starts
- **THEN** it validates printer state, prior state, targets, paths, bundle contents, and required storage before backup or writes
- **AND** printing, paused, unknown, malformed, concurrent, or recovery-blocked state fails closed
- **AND** while Klipper is ready, any nonzero heater target, including the chamber and Box heaters, fails closed even with no print running, because restarting Klipper or rebooting the host while a heater is on leaves that heater's MCU shut down until a firmware restart

#### Scenario: Any build of this package can be updated
- **WHEN** installed state was written by any build of this package, including an unreleased development build or a newer build
- **THEN** install and uninstall admit it whatever package version it records
- **AND** admission depends only on its ownership ledger, source-patch provenance, and recorded host backups validating
- **AND** installed state written by a different package fails before backup or writes

#### Scenario: Installation commits atomically
- **WHEN** installation changes validated targets
- **THEN** a configuration backup and recoverable preimages are created automatically before the first write without requesting installation confirmation
- **AND** the managed tree and guarded patches converge to the selected release
- **AND** installed state is committed only after postflight verifies the resulting files and ownership ledger
- **AND** failure restores preimages or records a recovery blocker when compensation cannot complete

#### Scenario: Guarded values above a declared maximum are lowered
- **WHEN** a guarded option patch declares a maximum and its live value is a number above it, including a value the operator set
- **THEN** install and update set it to the patch's desired value and record the live value as the value uninstall restores
- **AND** a value at or below the maximum that matches neither the stock nor a prior-managed value is preserved as user-modified

#### Scenario: A value an earlier release set is replaced
- **WHEN** a guarded option holds the desired value an earlier release recorded in the ownership ledger, such as the print error macro `OPTIMIZED_CANCEL_PRINT_ON_ERROR` that became `VO_CANCEL_PRINT_ON_ERROR` in 26.11.18.2
- **THEN** install and update set the current desired value, and uninstall restores the stock value

#### Scenario: Guarded section patches keep Klipper's SAVE_CONFIG data
- **WHEN** install deletes, or uninstall restores, a guarded section in a file with Klipper's `SAVE_CONFIG` block
- **THEN** the section never includes the block, and uninstall puts the section back above it
- **AND** the block is left unchanged, so Klipper still loads it

#### Scenario: Uninstall respects ownership
- **WHEN** uninstall processes a valid ownership ledger
- **THEN** only unchanged installer-owned state is reverted
- **AND** user-modified state is preserved and reported
- **AND** installed state is removed only after successful postflight

#### Scenario: Uninstall keeps QIDI's current values
- **WHEN** uninstall processes an option patch whose desired value is QIDI's value in the bundled stock snapshot for the detected firmware
- **THEN** uninstall leaves the option at that value instead of the value recorded before install
- **AND** an option the operator changed from that value is preserved and reported as user-modified

#### Scenario: Restore reconstructs the archived runtime
- **WHEN** restore receives explicit confirmation for a validated installer archive
- **THEN** it validates printer idleness after confirmation and before replacing live runtime state, including for config-only archives
- **AND** printing, paused, unknown, or unavailable printer state prevents live replacement
- **AND** archived configuration and eligible external members are staged before replacing live runtime state
- **AND** a running Klipper service is stopped before live runtime state is replaced and started again afterwards, also when the restore fails, so Klipper loads the restored saved variables instead of rewriting them from memory
- **AND** a Klipper service that cannot be stopped prevents live replacement
- **AND** partial failure restores the pre-restore state
- **AND** every restored root is verified before success and recovery remains blocked until incomplete compensation is resolved

#### Scenario: Non-mutating and interrupted runs remain safe
- **WHEN** dry-run, help, demo, alternate reporting, or interruption is selected
- **THEN** safety decisions remain equivalent to the normal flow
- **AND** no unapproved backup, pruning, or live mutation occurs
- **AND** interruption prevents later actions and exits without a traceback
- **AND** interruption after an uncommitted configuration write restores recoverable preimages or records a recovery blocker if compensation cannot complete
- **AND** interruption after configuration commit preserves the verified result and any outstanding activation or host-recovery obligation without reporting unfinished work as complete
- **AND** compensation does not restore a whole vendor saved-variable file over live Klipper state

#### Scenario: Preview and execution agree on file changes
- **WHEN** install or uninstall evaluates the same validated files, release, and operator policy
- **THEN** dry-run reports the same proposed file changes and preserved drift as execution
- **AND** execution rejects changed preimages before overwriting them rather than silently applying a stale decision
- **AND** live runtime interactions retain their own readiness, idleness, and authorization checks

### Requirement: Managed Klipper source activation
The installer SHALL deploy firmware-scoped Klipper source only from validated provenance and consider a source change active only after a replacement Klipper process is verified ready.

#### Scenario: Managed source deployment is provenance-bound
- **WHEN** a managed source target matches selected stock content or valid prior-managed state
- **THEN** its original bytes and metadata are retained before atomic deployment
- **AND** the payload is verified against the selected release before installed state commits
- **AND** unknown, escaped, symlinked, tampered, or cross-firmware provenance fails before mutation

#### Scenario: Unrecorded managed source is taken over
- **WHEN** a managed source target holds this release's payload or an earlier release's recorded payload for the detected firmware, and installed state has no entry for it, as after a power cut stopped the install that wrote it
- **THEN** the install proceeds as over recorded prior-managed source, retaining as its original QIDI's file for that firmware from the release's hash-checked copy
- **AND** uninstall restores that original

#### Scenario: Source restoration preserves drift
- **WHEN** rollback, restore, or uninstall processes managed source
- **THEN** unchanged installer-owned content may return to its retained preimage
- **AND** content already at the preimage is unchanged
- **AND** any other live content is preserved and reported as drift

#### Scenario: Activation requires a replacement process
- **WHEN** managed source changes or pending source activation exists
- **THEN** activation remains pending until Klipper becomes ready under a different valid process identity
- **AND** source-changing install and uninstall operations automatically restart Klipper after a fresh idle-state check without requesting separate confirmation
- **AND** restart verification allows at least 60 seconds for Klipper to become ready under the replacement process identity
- **AND** active, unknown, failed, or drifted activation remains pending and blocks unsafe continuation
- **AND** every installer entrypoint resolves pending activation before further release work
- **AND** a post-activation saved-variable mismatch retains its exact authorized expectations and blocks later install or automatic-update work until an exact live Moonraker verification succeeds; dry-run verification preserves the marker, and terminal uninstall removes it only after successful postflight while rollback preserves it
- **AND** while Klipper is halted on an error, install retains the expectations and verifies them after it restarts Klipper

### Requirement: Runs end with Klipper running what they committed
After install, update, or uninstall commits without a managed source change, the installer SHALL leave Klipper running the committed configuration when someone is there to agree or the run is unattended and the printer is idle.

#### Scenario: Attended run
- **WHEN** an interactive install or uninstall commits and no source activation is pending
- **THEN** it asks whether to restart Klipper and, on yes, requests the restart through Moonraker

#### Scenario: Unattended run
- **WHEN** a `--yes` install or uninstall, or the install an automatic update runs, commits and no source activation is pending
- **THEN** after a fresh idle-state check it restarts the Klipper service without asking and waits for Klipper to be ready under a different process
- **AND** when a print is active or paused, a heater is on, the printer state cannot be verified, or Klipper does not become ready, the run still succeeds and says Klipper must be restarted to apply the changes

### Requirement: A new install needs a ready Klipper
A new install SHALL change nothing unless Moonraker reports Klipper ready, since a printer without Valve Oil has nothing of Valve Oil's that could have halted it.

#### Scenario: Klipper isn't ready on a new install
- **WHEN** an SSH or USB install starts on a printer with no Valve Oil installation, as the board admission rule counts it, and Klipper reports error or shutdown, or still isn't ready after about a minute
- **THEN** the install stops before it reads a board, backs up, or writes anything, and an SSH install before it takes the touchscreen
- **AND** it tells the operator Klipper's state and the first line of Klipper's own message, and to fix the printer on QIDI's firmware first

### Requirement: Install repairs a halted Klipper
An install or update over an existing Valve Oil installation SHALL be able to repair a Klipper halted on an error, such as a configuration error, by installing Valve Oil's Klipper files and restarting Klipper before anything else changes.

#### Scenario: Klipper files first, then restart, then everything else
- **WHEN** an install or update over an existing installation starts while Moonraker reports Klipper halted on an error
- **THEN** the printer counts as idle for the install, because a halted Klipper cannot be printing
- **AND** no saved variable is read or written before the files, extra modules, and patches are written
- **AND** the install then restarts the Klipper service without asking and, once Klipper is ready under a new process, verifies pending saved-variable expectations and initializes, enables, and maps saved variables as a normal install would
- **AND** only then does it commit its state and go on to the system changes, the boot logo, the automatic-update settings, and the board firmware

#### Scenario: Klipper still does not start
- **WHEN** Klipper is not ready under a new process after that restart
- **THEN** the install puts back every file and its state as they were before the run, requests one more Klipper restart so Klipper runs the files on disk, and fails
- **AND** it makes no system change, writes no boot logo, flashes no board, changes no automatic-update setting, writes no saved variable, keeps pending saved-variable expectations, and schedules no reboot
- **AND** the operator is told to fix the reported error and run the installer again

### Requirement: Non-owning QIDI Box reconciliation
The installer SHALL keep an available QIDI Box usable without claiming ownership of vendor saved variables or silently replacing existing non-empty tool mappings. Box availability SHALL be recognized for every supported firmware's Box transport, including the legacy USB Box configuration and the RS-485 Box stack.

#### Scenario: Optional Box state is reconciled conservatively
- **WHEN** the Box stack is available
- **THEN** a new install turns Box support on without asking, and a later install or update leaves Box support as the operator set it
- **AND** missing active mappings are created as identity mappings
- **AND** existing non-empty mappings are left as they are, and no run asks about them

#### Scenario: Box availability is transport-independent
- **WHEN** a QIDI Box is attached through either the legacy USB configuration or the RS-485 Box stack
- **THEN** Box enablement and tool-mapping reconciliation treat the Box as available
- **AND** a printer with no attached Box is not treated as Box-capable solely because firmware always loads Box controller objects

#### Scenario: Automatic reconciliation preserves vendor state
- **WHEN** noninteractive install or update observes Box topology while the printer is idle
- **THEN** missing active mappings are created and existing non-empty mappings are preserved
- **AND** busy, unavailable, or not-ready Klipper state causes no reconciliation writes
- **AND** every write uses Klipper's live `SAVE_VARIABLE` command through Moonraker, verifies its live value and, when a source-patch restart occurs, verifies it again after the replacement process; it never restores a whole saved-variable file during rollback
- **AND** a write Moonraker accepted but Klipper has not answered within 10 seconds, as while QIDI's start-up Box check holds the G-code queue, is not sent again: the operator is told the installer is waiting, and the install fails only when the live value has not appeared after 10 minutes
- **AND** saved-variable changes are excluded from installer ownership and uninstall

### Requirement: Default Valve Oil preferences preserve operator values
The installer SHALL initialize absent Valve Oil saved-variable preferences to release defaults without replacing operator-controlled values.

#### Scenario: Absent retention preference receives the installed default
- **WHEN** install or update finds no `vo_keep_loaded_between_prints` entry in Klipper saved variables
- **THEN** it saves `1` through Moonraker only after Klipper is ready, verifies the live value and, when a source-patch restart occurs, verifies it again after the replacement process; existing `0` is preserved as an operator choice
- **AND** install and upgrade repair missing defaults while idle; already-current automatic-update checks perform this repair only on enrolled printers
- **AND** the preference remains outside the installed-state ownership ledger

#### Scenario: Existing retention preference is preserved
- **WHEN** install or update finds an existing `vo_keep_loaded_between_prints` value, including `0`
- **THEN** it leaves that value unchanged
- **AND** uninstall does not remove or reset it

#### Scenario: A preference saved under its earlier name is preserved
- **WHEN** install or update finds a retention or Box motion setting saved only under its name from before 26.11.18.2, such as `tltg_keep_loaded_between_prints`, which Klipper copies to its `vo_` name when it next starts
- **THEN** it treats the setting as present and writes no `vo_` default over it

### Requirement: Recoverable host optimization
Every install and update SHALL apply the host OS optimizations without asking the operator about them, persist that policy, preserve recoverable preimages, and keep host-operation failures separate from a verified printer-configuration result. System optimizations SHALL remain available through the same packaged install, update, and uninstall flow without requiring a separate package or operator command.

#### Scenario: Every install and update applies the OS optimizations
- **WHEN** an install, `--yes` install, automatic update, or already-current automatic-update check runs while the printer is idle
- **THEN** it applies the OS optimizations even when an earlier install recorded declining them, and records them as enabled

#### Scenario: The unauthenticated ADB root shell is off the network
- **WHEN** install, update, or automatic-update reconciliation applies the OS optimizations
- **THEN** QIDI's ADB daemon no longer listens on any network after the operation or after reboot, and a running `usbdevice.service` keeps serving ADB on the board's USB port
- **AND** a `usbdevice.service` an earlier package version stopped and disabled is put back to its recorded state once the network port is closed, and leaves the restoration record
- **AND** uninstall reopens the network port only when the operator accepts restoring the OS optimizations

#### Scenario: Enabled policy reconciles only recognized host state
- **WHEN** system optimizations are enabled
- **THEN** each declared operation validates its live preconditions before mutation
- **AND** installer-owned drift is reconciled without replacing first restore preimages
- **AND** unowned, unknown, or user-modified state is preserved and reported
- **AND** operation failure rolls back journaled host work without deleting a verified configuration install
- **AND** incomplete host compensation retains a recovery blocker and does not report the overall operation as complete
- **AND** host backups are flushed to storage before a journal or installed state names them
- **AND** a host backup that is missing or no longer matches its recorded hash is never restored and never blocks recovery, install, or uninstall; the file it backed up keeps what it has
- **AND** when compensation fails, the reported error names the failure that started it as well as the compensation's own failure, and the retained recovery record keeps that original failure, so the later run that finishes or retries the compensation reports it too

#### Scenario: A stopped run never blocks the next
- **WHEN** an install or uninstall stops at any point without its rollback, from a power cut, a restart, or the SSH session closing
- **THEN** running it again finishes it and leaves the printer as a run that never stopped would
- **AND** a hangup of the terminal does not stop a run; its terminal output is dropped and it goes on to its end and its log
- **AND** a new install records that it started before its first change and clears the record once its state is written; Valve Oil's files with that record and no state are finished as its own, never reset as a hand-copied install, and count as an existing installation; uninstall then says to finish the install first
- **AND** a section delete found already applied with no record of its original records QIDI's section text from the bundled stock config, and uninstall puts that text back for a record that holds only the section's hash, or leaves the section deleted when the bundle has no copy
- **AND** uninstall goes on when the managed tree is already removed
- **AND** a pending Klipper restart whose record can't be read or no longer matches the files restarts Klipper and clears the record
- **AND** an earlier run's saved-variable check that no longer matches Klipper is reported and cleared, while the run that saved the values still fails on a mismatch
- **AND** a host journal that can't be read or acted on is set aside unchanged, and one whose rollback fails is retried by the next runs and set aside after the third attempt, leaving the host as it is
- **AND** an invalid legacy ledger migration journal is dropped without removing anything it names
- **AND** while migrating names from before 26.11.22.3, an active earlier automatic-update or firmware-update service that started the installer is left in place until it exits; inactive earlier service files are retired, including the automatic-update timer and service that releases before 26.11.15.1 wrote without a marker, when their text is exactly what such a release wrote

#### Scenario: Uninstall follows the operator's host-state decision
- **WHEN** uninstall finds host restore preimages
- **THEN** it reverts only unchanged installer-owned targets: always for host changes that normal install makes independently of optional OS optimization policy, and for optional OS optimizations only when the operator accepts restoration
- **AND** the operator is asked only when optional OS optimizations have restore preimages
- **AND** targets already at their retained preimages are left unchanged
- **AND** user-modified files, symlinks, assets, or service states are preserved and reported
- **AND** declined restoration or explicit keep policy leaves optional OS optimizations unchanged
- **AND** before its idle check and pending Klipper restart, uninstall, like install, waits a bounded time for Moonraker to report printer state again, since restoring Moonraker source restarts it

#### Scenario: Host restore records outlive a QIDI update outside Valve Oil
- **WHEN** a QIDI update from a USB drive, the touchscreen, or a firmware zip deletes the installed state with the config folder and leaves host changes in place, and the install command runs again
- **THEN** the install recovers, for each host change it has no restore preimage for, the newest earlier record of it, from the copy kept in printer_data outside the config folder or from the configuration backups newer than the newest uninstall's, read before the install prunes them, while the host is still as that earlier install left it, as the install after a Valve Oil firmware update does
- **AND** a file under one of Valve Oil's own names that no earlier record accounts for is recorded as created by Valve Oil
- **AND** a recovery that fails leaves the record as it was and never stops the install or uninstall
- **AND** uninstall recovers the same way before it restores host state, so an installation recorded before this rule existed is also returned to its preimages, and uninstall removes the kept copy

#### Scenario: Changed services restart once
- **WHEN** an install, update, uninstall, or host recovery changes files that a running service loads
- **THEN** every change in the operation is in place before any service restarts, and each changed service restarts once
- **AND** adding or removing package services reloads systemd once, before those restarts, rather than once per service
- **AND** a failed restart that a change requires fails the operation like any other host-operation failure
- **AND** after restarting Moonraker, the installer waits a bounded time for Moonraker to answer and then restarts QIDI's touchscreen app, so the app does not keep showing a Moonraker outage
- **AND** a Klipper restart already pending for source activation stands in for the host change's own Klipper restart
- **AND** a step that rollback cannot undo, such as retiring QIDI bundle patches once the package Fluidd is served, runs only after the restarts before it succeed

#### Scenario: Host changes report their progress
- **WHEN** an install, update, or uninstall applies or restores host changes
- **THEN** they say the step can take a few minutes, install and update name each change as they apply it, and every operation names each service as it restarts it

#### Scenario: Synchronous root writes are repaired first
- **WHEN** enabled OS optimizations repair QIDI's Rockchip service that remounts the root filesystem with `sync`
- **THEN** the repair runs before the other host changes in the operation, so their file writes are not synchronous
- **AND** its recovery record survives the later host changes until the installed state records the repair, so an interruption before then still rolls it back

#### Scenario: Reconciliation retains bounded recovery state
- **WHEN** repeated checks find host optimizations already current
- **THEN** installer recovery-state size and restoration-backup count do not grow with the number of checks
- **AND** first restoration preimages and unresolved transaction or reboot evidence remain available
- **AND** previously installed host ledgers remain recoverable when their historical action records are compacted

#### Scenario: Host reboot is deferred until safe
- **WHEN** an applied operation requires a host reboot
- **THEN** the requirement is persisted without embedding executable commands
- **AND** reboot is scheduled only after successful transaction completion and a fresh idle-printer check, and for uninstall only with explicit authorization
- **AND** later execution clears the requirement only after post-boot verification succeeds
- **AND** dry-run, active, or unknown printer state performs no reboot

### Requirement: Recoverable Moonraker metadata optimization
Normal install and update SHALL apply recognized Moonraker metadata optimizations independently of optional OS optimization policy, retain original source preimages, and preserve unrecognized or operator-modified source.

#### Scenario: Multi-plate 3MF metadata follows the selected plate
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive
- **THEN** G-code, metadata, and thumbnail selection use its valid selected plate index
- **AND** missing or invalid plate metadata falls back to plate 1

#### Scenario: File metadata names the filaments a print uses
- **WHEN** Valve Oil's metadata extractor reads a `.gcode.3mf` archive whose selected plate lists its filaments in the slice information
- **THEN** `used_extruders` holds those filaments as zero-based tools, whatever the plate's `plate_N.json` lists
- **AND** a plate without filaments in the slice information keeps the `plate_N.json` list
- **AND** a G-code file without a `; used_extruders` line names every filament its `; filament used [mm]` footer gives a nonzero length

#### Scenario: 3MF prints start on the sliced plate
- **WHEN** a print of a `.gcode.3mf` archive is started without a plate number, such as from Fluidd, a history reprint, or the job queue
- **THEN** the plate selected in the archive's slice information is printed, the same plate its metadata describes
- **AND** an explicit plate number from the request is used unchanged, and non-3MF files and archives without valid plate information use plate 1

#### Scenario: Unchanged archives reuse persistent metadata
- **WHEN** startup observation or upload handling encounters a 3MF with cached metadata matching its size, modification time, extractor stamp, and object-processing policy
- **THEN** extraction is skipped without changing cached thumbnails or last-printed fields
- **AND** new, changed, unstamped, or invalidated archives remain eligible for extraction
- **AND** an unavailable extractor never validates a cached archive

#### Scenario: Mixed metadata requests complete without a stuck queue
- **WHEN** G-code and 3MF requests share a pending metadata queue
- **THEN** both entrypoints use the same cache-aware worker
- **AND** a request that becomes valid while queued is removed and its waiter released
- **AND** exhausting extraction retries is not treated as a successful metadata refresh and does not prevent later requests from completing

#### Scenario: Manual 3MF rescans use archive-aware extraction
- **WHEN** an operator requests a metadata rescan for a 3MF within the G-code root
- **THEN** the archive is explicitly re-extracted through the shared metadata queue, or the request joins extraction already pending for that archive
- **AND** existing QIDI thumbnail files are not deleted
- **AND** extraction failure returns an error and preserves prior metadata
- **AND** escaped, reserved, and missing archive paths are rejected before extraction
- **AND** ordinary G-code rescan behavior remains unchanged

#### Scenario: File-manager deployment remains reversible
- **WHEN** recognized file-manager source requires the cache patch
- **THEN** the installer validates the reviewed metadata class and metascan handler before backup, preserves unrelated source and line endings, and replaces the file atomically
- **AND** source changes require a successful Moonraker restart; restart failure compensates the file change or retains a recovery blocker
- **AND** repeated reconciliation retains the first restore preimage without accumulating backups
- **AND** uninstall restoration reverts only the unchanged installed file; concurrent changes and operator drift are preserved
- **AND** the print-start plate selection is deployed the same way to Moonraker's Klippy API source, which is left unchanged when unrecognized
- **AND** the used-filament extraction is deployed the same way to Moonraker's metadata extractor after its plate selection, and is left unchanged when the extractor is unrecognized

### Requirement: Moonraker fixes module
The installer SHALL install the package's Moonraker fixes module into QIDI's Moonraker virtualenv, with a path file that imports it when Moonraker's Python starts, without changing any file QIDI installed, and SHALL keep the change reversible.

#### Scenario: Module is added to QIDI's virtualenv
- **WHEN** QIDI's Python 3.9 Moonraker virtualenv exists
- **THEN** the installer writes the module, and only once the module is in place writes the path file that imports it
- **AND** Moonraker restarts once, and again when a later package version changes the module

#### Scenario: Missing or foreign state is left alone
- **WHEN** the virtualenv is missing, or a file exists at either path without the package's marker line
- **THEN** the installer leaves it unchanged and never writes a path file that imports a module that is not in place

#### Scenario: Module deployment remains reversible
- **WHEN** uninstall finds the package's path file and module
- **THEN** it removes the path file, then the module, and restarts Moonraker, leaving QIDI's virtualenv as it was
- **AND** a file changed after install is preserved and reported

### Requirement: Moonraker speedup packages
The installer SHALL make the `msgspec` and `uvloop` packages that QIDI's Moonraker already uses when importable available to it, and the same packages to QIDI's Klipper for Valve Oil's status encoding, from pinned, checksum-verified wheels in the release bundle, without replacing anything in QIDI's Moonraker or Klipper virtualenv, and SHALL keep the change reversible.

#### Scenario: Packages are added beside QIDI's virtualenv
- **WHEN** the bundle carries the pinned wheels and QIDI's Python 3.9 Moonraker virtualenv exists
- **THEN** the installer extracts the verified wheels into a package-owned directory marked with their checksums, and only then adds a path file to the virtualenv that points at it
- **AND** Moonraker restarts once; a Moonraker that does not answer after the restart rolls back the path file and the directory
- **AND** when QIDI's Python 3.9 Klipper virtualenv exists, a second path file adds the same directory to it and Klipper restarts once
- **AND** an update with different wheels replaces the directory whole, and a later failure in the same operation brings back the replaced one

#### Scenario: Missing or foreign state is left alone
- **WHEN** the bundle has no wheels, a virtualenv is missing, the directory exists without the package's marker, or an existing path file is not the package's
- **THEN** the installer leaves them unchanged, never points Moonraker or Klipper at packages that are not in place, and installs nothing else for this change

#### Scenario: Speedup deployment remains reversible
- **WHEN** uninstall finds the package's path files and directory
- **THEN** it removes the unchanged path files, then the package-owned directory, and restarts Moonraker and Klipper, leaving QIDI's virtualenvs as they were
- **AND** a directory that lost the package's marker or a path file changed after install is preserved and reported

### Requirement: Recoverable Fluidd QIDI Box filament display
Fluidd SHALL display and edit QIDI Box slots the way QIDI firmware `01.01.07.01` stores and resolves them, independently of optional OS optimization policy. While QIDI's bundled Fluidd is served, normal install and update SHALL provide this by patching the recognized bundle, retaining the original bundle and preserving unrecognized or operator-modified bundles.

#### Scenario: Box slots show the firmware's resolved filament
- **WHEN** Fluidd is connected to firmware that exposes `box485` and `multi_color_controller` slot information
- **THEN** each Box slot shows the filament name, vendor, and color the firmware resolved for that slot, including for saved IDs such as `QFA90`, RGB colors such as `["228332"]`, and stale numeric IDs
- **AND** an unknown filament ID displays as its ID

#### Scenario: Box pickers save firmware filament IDs and RGB colors
- **WHEN** an operator edits a slot in Fluidd on that firmware
- **THEN** the vendor picker lists the firmware filament database vendors and the filament picker lists the selected vendor's filaments
- **AND** choosing a filament saves its `QF` ID as a string, choosing a vendor saves that vendor's filament of the current type or its first filament, and choosing a color saves a one-element RGB list
- **AND** `vendor_slotN` is not written

#### Scenario: Box buttons use the firmware's Box commands
- **WHEN** Fluidd is connected to firmware that exposes `multi_color_controller`
- **THEN** the Eject, Load, Unload, and RFID controls send `EJECT_FILAMENT_CONTROL`, `LOAD_FILAMENT_CONTROL`, `UNLOAD_FILAMENT_CONTROL`, and `READ_RFID` with the selected slot number
- **AND** Load and Unload availability follows the Box path sensor from `box_extras` or, when `box_extras` omits it, from `multi_color_controller`

#### Scenario: Earlier firmware keeps stock pickers
- **WHEN** Fluidd is connected to firmware without `box485`
- **THEN** slots display through `officiall_filas_list.cfg` and the pickers save numeric IDs as QIDI's Fluidd did
- **AND** without `multi_color_controller`, the Box controls send the stock commands

#### Scenario: Browsers load the patched bundle
- **WHEN** a browser that previously cached Fluidd through its service worker opens Fluidd after the served Fluidd changes
- **THEN** the service worker updates and fetches the current Fluidd instead of serving the cached one
- **AND** the updated service worker takes over without waiting for Fluidd's update prompt and reloads open Fluidd tabs, so they run the current Fluidd without a hard refresh or closing every tab
- **AND** while QIDI's bundle is served, the recognized service worker's bundle precache revision is set from the bundle patch, with the same recognition, preservation, and restoration as the bundle

#### Scenario: Unrecognized Fluidd bundles are preserved
- **WHEN** QIDI's bundle is served and the configured bundle is missing or does not match the reviewed stock source or an earlier package patch of it
- **THEN** the bundle is left unchanged and the outcome is recorded without failing other host patches

#### Scenario: Fluidd deployment remains reversible
- **WHEN** QIDI's bundle is served and the recognized bundle requires the patch
- **THEN** the installer backs up the original bytes and replaces the file atomically without restarting services
- **AND** a bundle carrying an earlier package patch is updated in place while the first restore preimage is retained
- **AND** uninstall restoration reverts only the unchanged installed bundle; concurrent changes and operator drift are preserved

### Requirement: QIDI Box heater targets from Fluidd
Normal install and update SHALL patch recognized QIDI Klipper `box_config.py`, and Fluidd SHALL let its temperature panel set QIDI Box heater targets within the Box heater and loaded-filament limits, independently of optional OS optimization policy. While QIDI's bundled Fluidd is served, the recognized bundle is patched to provide the panel behavior. Original files are retained and unrecognized or operator-modified files are preserved.

#### Scenario: Box heater limits reach Fluidd
- **WHEN** Klipper loads the patched `box_config.py`
- **THEN** `configfile.settings` includes each generated `heater_generic heater_boxN` section with its configured temperature limits
- **AND** its `target_max_temp` is the lower of the `box.cfg` value and 65 °C, the Box's advertised maximum
- **AND** other generated Box objects are unchanged

#### Scenario: Loaded filaments limit Box heating
- **WHEN** filament is loaded in any slot of a Box
- **THEN** Fluidd accepts targets up to the lowest Box limit declared by that Box's loaded filaments, including a limit of `0`
- **AND** loaded filaments without a declared limit do not restrict the target, and a Box without restricting filaments accepts targets up to its heater's `target_max_temp`

#### Scenario: Filaments that disallow heating lock the target
- **WHEN** a Box's effective limit is `0`
- **THEN** its target input is disabled
- **AND** a Box with an active nonzero target remains editable so it can be set to `0`

#### Scenario: Box heater deployment remains reversible
- **WHEN** a recognized `box_config.py` requires the patch
- **THEN** the installer backs up the original bytes, preserves line endings, replaces the file atomically, and restarts the Klipper service
- **AND** uninstall restoration reverts only the unchanged installed file and restarts the Klipper service; concurrent changes and operator drift are preserved
- **AND** a missing or unrecognized `box_config.py` is left unchanged and the outcome is recorded without failing other host patches

### Requirement: Klipper shutdown reasons remain visible
Normal install and update SHALL patch recognized QIDI Klipper `print_stats_manager.py` so a Klipper shutdown keeps its original reason instead of ending in a host crash, independently of optional OS optimization policy, retaining the original file and preserving unrecognized or operator-modified files.

#### Scenario: Shutdown during a print keeps its reason
- **WHEN** Klipper shuts down while the QIDI main status is `printing` and later commands are refused
- **THEN** the command-error status reset is skipped, no G-code is issued from it, and Klipper remains running in the shutdown state with the original reason

#### Scenario: Status reset does not re-enter itself
- **WHEN** Klipper is not shut down and a command run by the command-error status reset is itself refused
- **THEN** the nested reset is skipped and the refusal is reported once
- **AND** a later command error while ready resets the status to `ready` and restores the Z drivers' stealthChop threshold as QIDI's module does

#### Scenario: Shutdown-reason deployment remains reversible
- **WHEN** a recognized `print_stats_manager.py` requires the patch
- **THEN** the installer backs up the original bytes, preserves line endings, replaces the file atomically, and restarts the Klipper service
- **AND** uninstall restoration reverts only the unchanged installed file and restarts the Klipper service; concurrent changes and operator drift are preserved
- **AND** a missing or unrecognized `print_stats_manager.py` is left unchanged and the outcome is recorded without failing other host patches

### Requirement: Fluidd Box print slots can be shared
Fluidd's Box print dialog SHALL let several file filaments use the same Box slot, independently of optional OS optimization policy. While QIDI's bundled Fluidd is served, normal install and update SHALL provide this by patching the recognized bundle, with the same recognition, preservation, and restoration as the QIDI Box filament display patch.

#### Scenario: A slot is chosen for a second filament
- **WHEN** an operator starts a Box print from Fluidd and chooses a slot already chosen for another filament of the file
- **THEN** both filaments keep that slot, the other filament's choice is unchanged, and the print can start once every filament has a slot
- **AND** each filament's tool is mapped to its chosen slot when the print starts

### Requirement: Fluidd full display by default
Fluidd SHALL show the bed mesh card on the Tune page and temperature sensors without a target unless the operator turned them off in QIDI's Fluidd, independently of optional OS optimization policy. While QIDI's bundled Fluidd is served, normal install and update SHALL patch the recognized bundle so QIDI's "Enable Full Display" setting defaults on, with the same recognition, preservation, and restoration as the QIDI Box filament display patch.

#### Scenario: The package build shows everything
- **WHEN** Fluidd is served from the package build
- **THEN** the bed mesh card is on the Tune page and sensors without a target are in the temperature panel and chart, with no setting to hide them

#### Scenario: Full display is on unless the operator turned it off
- **WHEN** QIDI's bundled Fluidd loads settings that do not include a saved "Enable Full Display" value
- **THEN** full display is enabled, showing the bed mesh card on the Tune page and target-less temperature sensors in the temperature panel and chart
- **AND** a value saved from Fluidd's settings, including off, still applies

### Requirement: QIDI filament database in Fluidd
Normal install and update SHALL expose QIDI's touchscreen filament database directory as `config/qidi_filament_config` in Fluidd's configuration files, independently of optional OS optimization policy, without copying or backing up the database files. Their contents SHALL change only by Valve Oil's configuration adding missing catalog filaments and moving out filaments the nozzle cannot reach, which uninstall SHALL put back.

#### Scenario: Link is created where the database exists
- **WHEN** the QIDI filament database directory exists and `config/qidi_filament_config` is absent
- **THEN** the installer creates a symlink to the directory and records ownership for restoration
- **AND** reconciliation recreates an owned link that is absent and leaves a current link unchanged

#### Scenario: Missing databases and existing entries are preserved
- **WHEN** the database directory is missing or `config/qidi_filament_config` already exists as anything other than the installer's link
- **THEN** no link is created, the existing entry is left unchanged, and the outcome is recorded without failing other host operations

#### Scenario: Config backups tolerate the link
- **WHEN** an install, update, uninstall, or restore backs up or restores `config/`
- **THEN** the link is neither followed nor archived, and a restore keeps an existing link

#### Scenario: Restoration removes only the installer's link
- **WHEN** uninstall or transaction recovery runs
- **THEN** the link is removed only while it still points at the database directory; an operator-replaced entry is preserved

### Requirement: Safe unattended updates
The update check SHALL be scheduled on every installation. Installing a release, starting a firmware update, or flashing a board unattended SHALL require durable operator enrollment; without it the check only publishes what is waiting. Unattended work SHALL use the same admission, ownership, recovery, activation, and persisted host-policy rules as direct installation, and advance release state only after successful activation.

#### Scenario: Enrolled release installation is idle and integrity checked
- **WHEN** an enrolled updater observes a new release checksum, a published release newer than the installed one, or missing or drifted Valve Oil installation state
- **THEN** update proceeds only while the printer is idle, with Klipper ready, no print running or paused, and every heater target 0, and after archive integrity and path safety are verified
- **AND** missing or drifted state runs the current release installer even when its checksum is unchanged
- **AND** the release is downloaded and unpacked under the installer's cache in the printer user's home, never `/tmp`, and nothing of the download is left once the bundle is in place or the attempt fails
- **AND** the bundled noninteractive installer performs the change
- **AND** release state advances only after install and required Klipper activation succeed
- **AND** any host reboot is considered only after that state is durable and printer idleness is revalidated

#### Scenario: No-op and failure paths preserve release state
- **WHEN** release discovery fails, durable enrollment is absent, activation remains pending, or child installation fails
- **THEN** no release is falsely recorded as installed and no reboot is scheduled
- **AND** absent enrollment records the fetched checksum without installing whether checksum state is missing or changed
- **AND** a matching enrolled release reports current only after critical Valve Oil installation state passes verification
- **AND** an already-current release reconciles the OS optimizations while idle

#### Scenario: Update plumbing is ownership-bound
- **WHEN** Valve Oil is installed, repaired, or uninstalled
- **THEN** only installer-owned scheduling, durable enrollment, and checksum state is created, repaired, or removed
- **AND** enrollment is recorded outside firmware-cleaned configuration
- **AND** an earlier release's automatic-update units, which it wrote only when automatic updates were turned on, keep the printer enrolled when an install replaces them
- **AND** uninstall removes enrollment before privileged timer cleanup so a surviving service cannot install or reconcile
- **AND** plumbing failure is reported separately from successful configuration or uninstall work

#### Scenario: Nothing is updated onto a Klipper that isn't ready
- **WHEN** an enrolled update check, Update now, or a QIDI firmware update finds Klipper halted on an error or shut down
- **THEN** it installs no release, starts no firmware update, reconciles nothing, flashes no board, and completes no pending Klipper activation
- **AND** what is waiting is published with the `klipper_not_ready` reason, which the printer warnings, Fluidd, and Valve Oil UI show

#### Scenario: A check without enrollment changes nothing
- **WHEN** the update check runs on a printer that is not enrolled
- **THEN** it publishes what is waiting and records the fetched checksum
- **AND** it installs no release, starts no firmware update, reconciles nothing, reads or flashes no board, starts, stops, or restarts no service, uses no sudo, and schedules no reboot

#### Scenario: An install ends the wait for the releases it reaches
- **WHEN** a release is installed while the last update check listed it, or an older release, as waiting
- **THEN** the printer warnings, Fluidd, and Valve Oil UI stop listing every waiting release no newer than the installed one, without waiting for the next check
- **AND** a newer waiting release stays listed

#### Scenario: Experimental updates follow the dev prerelease
- **WHEN** the operator turns on experimental updates in Valve Oil UI
- **THEN** the update check and Update now fetch the dev prerelease instead of the latest release, and the check finds a new prerelease by its archive checksum even when its package version is unchanged
- **AND** the setting is recorded outside firmware-cleaned configuration, kept by updates and reinstalls, and removed by uninstall
- **AND** a manual install, which records no archive checksum, is not taken for a new release by the next check when the latest release is its version

#### Scenario: Leaving experimental updates installs nothing older
- **WHEN** the operator turns experimental updates off on a printer running a dev build
- **THEN** no stable release older than the installed version is listed as waiting or installed
- **AND** the first stable release at least as new is listed as waiting, although its version can be the installed one, until a build from the stable feed is installed

#### Scenario: An older release is refused before it replaces the installed bundle
- **WHEN** an update check or Update now downloads a release whose version is older than the installed one
- **THEN** it is refused before it replaces the installed bundle, and nothing is installed
- **AND** the same archive is not downloaded again until the feed publishes another or the installed release changes
- **AND** a child installer that fails before it changes the installed state gets the previous bundle back, and one that fails after leaves its own bundle in place

#### Scenario: Automatic updates are switched on or off
- **WHEN** the operator switches automatic updates in Fluidd, in Valve Oil UI, or with `auto-update.sh`
- **THEN** only the enrollment changes, without a password, and it takes effect at the next check
- **AND** the check stays scheduled either way

#### Scenario: An update window limits when enrolled work starts
- **WHEN** the operator has set an update window of whole hours, which may wrap past midnight, and an enrolled check runs outside it in the window's saved timezone, or in UTC without one
- **THEN** the check publishes what is waiting, with every waiting item blocked by `outside_window` naming the window and timezone, and returns without installing, reconciling, finishing a pending Klipper activation, starting a firmware update, reading or flashing a board, or advancing release state
- **AND** inside the window, or without one, the check proceeds as before
- **AND** Update now, direct installs, and a firmware update continuing after a power loss ignore the window
- **AND** the status service reports the window, its timezone and where that came from, and whether now is inside it, and judges `outside_window` from the saved window and the clock rather than from the last check

#### Scenario: The window's timezone is saved once
- **WHEN** an install finds no timezone saved for the update window
- **THEN** it asks a geolocation service for the timezone of the printer's public address, trying a second when the first fails, and saves an answer the printer's zone database knows, recorded as looked up
- **AND** a failed or unknown answer leaves the timezone unset without failing the install
- **AND** a saved timezone is never looked up again; a browser's saved with a window in Fluidd or Valve Oil UI, or one given to `auto-update.sh --timezone`, replaces it
- **AND** the window and timezone are kept outside firmware-cleaned configuration and removed by uninstall

#### Scenario: An automatic update keeps a chamber light that was off, off
- **WHEN** an enrolled check is about to install, finish a pending Klipper activation, start a firmware update, or flash boards, and Klipper reports `output_pin caselight` at 0
- **THEN** it records a hold that ends 3 hours later, and while it lasts every Klipper start turns the chamber light off again
- **AND** an ended hold is removed at the next Klipper start, a light that is on or can't be read gets no hold, and a check that holds the light and then changes nothing removes the hold it wrote

### Requirement: THR transfer is admitted and byte-verified
The THR transfer SHALL require supported firmware, idle ready state, zero heater targets, exclusive service ownership, and exact known THR application/bootloader identities with validated recovery timing. It MUST preserve stock recovery files before erase, run in recovery mode with a journal, and verify the complete resulting application and unchanged bootloader before success. It MUST NOT change `printer.cfg`.

#### Scenario: Known stock or patched application is detected
- **WHEN** safe preconditions hold and readback matches an admitted image
- **THEN** stock firmware receives only the THR image pinned for the target firmware with retained recovery files
- **AND** an already-patched board is verified without another erase or transfer
- **AND** a board with an earlier build listed in the manifest receives the pinned patch of QIDI's stock THR image from the THR firmware backups or the printer's update folder, with that stock image as the transfer's recovery backup, and without one no erase or transfer occurs
- **AND** only previously active services are restored and printer readiness is checked

#### Scenario: Klipper is still restarting
- **WHEN** the operation starts while Klipper is restarting or Moonraker cannot yet report its state
- **THEN** the installer waits for Klipper to become ready before admission, allowing at least 60 seconds
- **AND** an active or paused print or a nonzero heater target fails admission without waiting
- **AND** if Klipper does not become ready in time, no service is stopped and no THR serial session or programming occurs

#### Scenario: Installed bootloader is unrecognized
- **WHEN** an update of an existing installation reads a THR bootloader that matches no admitted identity
- **THEN** the installer reports that this project's THR firmware is unavailable for this bootloader and THR firmware was not changed
- **AND** it asks the operator to attach the capture's shareable summary to a GitHub issue
- **AND** the read-only capture stays with the recovery files, only previously active services are restored, and no firmware blocker remains
- **AND** the configuration installation result is unaffected

#### Scenario: Interrupted transfer falls back to stock firmware
- **WHEN** a recovery-mode transfer reports that the stock fallback image was programmed
- **THEN** the installer verifies complete readback against the stock application, restores previous service states without a firmware blocker, keeps input shaper calibration, and reports that this project's THR firmware was not applied

#### Scenario: Admission fails or firmware work is interrupted
- **WHEN** firmware admission fails or firmware work does not reach verified readback
- **THEN** no unknown image is programmed and verified configuration installation is preserved
- **AND** potentially changed or unverified firmware retains recovery evidence, stopped serial-owning services, and a durable record against later installer operations until a rescue verifies the THR
- **AND** configuration restore never claims to revert MCU firmware

#### Scenario: A transfer that doesn't reach verified readback is rescued
- **WHEN** the transfer fails or its readback doesn't verify
- **THEN** the installer runs the THR tool's rescue of the record before anything else
- **AND** a rescue that verifies the pinned image counts as flashed, and one that verifies another admitted image counts as not applied; either restores previous service states and removes the record

#### Scenario: A flash the installer didn't finish is finished later
- **WHEN** the record remains because the installer was stopped, the printer restarted or lost power, or a rescue couldn't finish
- **THEN** a unit the installer enabled before the first erase runs the rescue at boot, before Klipper and the touchscreen start, and settles the record when the rescue verifies the THR
- **AND** the next install, update, or enrolled automatic update runs the rescue first, after any running rescue unit ends, and otherwise stops at the record
- **AND** a record without the rescue's inputs, from an earlier release, is left for manual recovery

#### Scenario: Bootloader without validated recovery timing
- **WHEN** an admitted bootloader has no validated recovery timing
- **THEN** no erase or transfer occurs and previous service states are restored

#### Scenario: Dry run
- **WHEN** the installer runs with `--dry-run`
- **THEN** it reports the proposed THR work without service changes, serial access, or firmware backup creation

### Requirement: Package-owned Klipper extra modules
Install and update SHALL place each bundled package-owned Klipper extra module, together with Valve Oil's configuration section that loads it, and uninstall SHALL remove the module only when it still matches the bundled payload.

#### Scenario: Install places and verifies the module
- **WHEN** install or update runs, including an automatic update and an install that skips optional OS optimizations
- **THEN** each bundled extra module, including the probe diagnostic helper, is written atomically to its `klippy/extras/vo_*.py` destination and verified against the bundled payload before the configuration that loads it is written
- **AND** an identical installed module is left unchanged

#### Scenario: Changed module code needs a replacement process
- **WHEN** install or update, including a `--yes` install and an automatic update, adds an extra module or changes an installed module's code
- **THEN** the change is a managed source change under Managed Klipper source activation, because Klipper keeps an imported module until its process ends
- **AND** the install restarts the Klipper service after a fresh idle-state check without asking, and the change is active once Klipper is ready under a different process

#### Scenario: Earlier host ownership of the probe helper is retired
- **WHEN** installed state from an earlier build records the probe diagnostic helper as an OS optimization
- **THEN** loading that state drops the record, so system restoration never acts on the helper
- **AND** the helper is managed as an extra module from then on

#### Scenario: Uninstall respects modified modules
- **WHEN** uninstall runs
- **THEN** an installed extra module that matches the bundled payload is removed along with Valve Oil's configuration that loads it
- **AND** a modified module is left in place

### Requirement: QIDI Box motion settings in Fluidd
Fluidd's Box settings SHALL include a load and unload motion section that shows the feed-motion status and edits settings only through `VO_BOX_MOTION`. While QIDI's bundled Fluidd is served, normal install and update SHALL provide it by extending the recognized bundle's Box Config view, with the same recognition, preservation, service-worker revision, and restoration as the other Fluidd Box patches.

#### Scenario: Motion settings are shown per slot
- **WHEN** the feed-motion printer object is active
- **THEN** the Box settings show the global settings with vendor values for unset fields, and each slot's effective load and unload profile, its overrides, and the reason when a profile falls back to vendor motion

#### Scenario: Motion settings are edited through the command
- **WHEN** an operator applies global or slot settings, or resets them from the section
- **THEN** Fluidd sends the matching `VO_BOX_MOTION` command
- **AND** a refused command's reason is shown in the section

#### Scenario: Editing is unavailable while busy or inactive
- **WHEN** a print is running or paused, or the feed-motion object is absent or inactive
- **THEN** the section offers no editing controls, and an absent or inactive object shows its status instead of a profile

### Requirement: QidiBox card in Fluidd
Fluidd SHALL provide a dashboard card that shows every QIDI Box slot at once: the package build's QIDI Box card or, while QIDI's bundled Fluidd is served, a QidiBox card that normal install and update add beside the stock Box card in the recognized bundle, with the same recognition, preservation, service-worker revision, and restoration as the other Fluidd Box patches.

#### Scenario: Every slot is shown at once
- **WHEN** Fluidd is connected to a printer with a configured Box
- **THEN** the card shows every Box's slots and the external spool together, each with the filament and color Fluidd resolves for it, whether filament is at the slot inlet, the tools mapped to it, and which slot feeds the extruder
- **AND** each Box shows its humidity, temperature, and active heater target, and the card shows the tool-to-slot mapping

#### Scenario: The filament path follows the sensors
- **WHEN** the operator selects a slot
- **THEN** the card draws that slot's filament to the slot inlet, past the hub, or into the toolhead as the slot inlet, hub, and toolhead sensors report it
- **AND** the shared hub and toolhead sensors are shown as detecting filament only for the slot whose filament they detect: the hub for the loaded slot, or the last-loaded slot when none is loaded, and the toolhead for the loaded slot

#### Scenario: Slot controls match the Box card
- **WHEN** the operator selects a slot and uses Load, Unload, Eject, Read RFID, or edits its filament
- **THEN** the card sends the Box commands and saves the slot values required by the QIDI Box filament display requirement
- **AND** the controls are unavailable while printing, while the Box runs an operation, or while Klipper is not ready
- **AND** Box settings opens QIDI's Box detection and automatic-reload settings and the load and unload motion settings

#### Scenario: Auto-reload groups are shown
- **WHEN** automatic reload is on
- **THEN** loaded Box slots with the same color, filament, and vendor, the slots QIDI's firmware can reload from each other, carry the same group marker
- **AND** the selected slot lists the other slots it can reload from, or that it has none
- **AND** when automatic reload is off, no group markers are shown and the selected slot says automatic reload is off

#### Scenario: Tool mappings are edited while idle
- **WHEN** the printer is idle and the operator edits the tool mapping from the card
- **THEN** the card saves each changed tool's slot to `value_tN` in the format Fluidd's print dialog uses and leaves unchanged tools alone
- **AND** Default proposes the identity mapping for every active Box slot
- **AND** editing is unavailable while a print is running or paused, while the Box runs an operation, or while Klipper is not ready

#### Scenario: Printers without a Box hide the card
- **WHEN** no Box is configured
- **THEN** the card is hidden

### Requirement: QIDI Box motion release defaults
The installer SHALL save the detected printer's release Box motion profile only when no Box motion setting exists in Klipper saved variables, and SHALL move a setting group that is still at an earlier release's defaults to the current release defaults.

#### Scenario: Printers without motion settings receive the release profile
- **WHEN** install, update, or idle automatic-update repair finds none of the Box motion settings
- **THEN** it saves the detected printer's release profile through Moonraker after Klipper is ready and verifies the live values
- **AND** a Max 4 gets a 950 mm fast push, QIDI's fast and unload speeds, a 25 mm/s approach, and a 55 mm extruder pull-back, and a Plus 5 gets an 850 mm fast push with QIDI's values for the rest

#### Scenario: Operator motion settings are preserved
- **WHEN** any Box motion setting exists, including one saved as `None` to use the vendor value
- **THEN** no motion setting is written, except an earlier default moved as below
- **AND** uninstall does not remove or reset the settings

#### Scenario: Earlier faster speed defaults are lowered
- **WHEN** install, update, or idle automatic-update repair on a Max 4 finds both fast load speeds at 120 and 100 mm/s, or both unload speeds at 115 and 120 mm/s
- **THEN** it saves that pair as the release defaults, 85 and 65 mm/s or 65 and 85 mm/s, and verifies the live values
- **AND** a pair with either speed changed is left unchanged

#### Scenario: Earlier Max 4 pull-back and approach defaults are raised
- **WHEN** install, update, or idle automatic-update repair on a Max 4 finds the extruder pull-back at 50 mm or the approach speed at 15 mm/s
- **THEN** it saves that setting as the release default, 55 mm or 25 mm/s, and verifies the live value
- **AND** every other motion setting is left unchanged

### Requirement: Printer screen in Fluidd
Normal install and update SHALL provide a Fluidd dashboard card that shows and operates the live touchscreen, served by a package-owned screen service and a Fluidd nginx route, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches. The package build provides the card; while QIDI's bundled Fluidd is served, the recognized bundle is patched to add it.

#### Scenario: The card is idle until expanded
- **WHEN** Fluidd opens a dashboard that has not shown the card before
- **THEN** a collapsed Printer screen card is present, and the screen is neither captured nor transferred until the card is expanded in a visible tab

#### Scenario: The screen is shown view-only by default
- **WHEN** the operator expands the card
- **THEN** it shows the touchscreen, updating when the screen changes, and clicks or taps on it do not reach the printer
- **AND** collapsing the card, leaving the dashboard, or hiding the tab disconnects it

#### Scenario: Control requires confirmation
- **WHEN** the operator enables control and confirms
- **THEN** clicks, taps, and drags on the image press the touchscreen at the matching position until control is turned off or the card disconnects
- **AND** a press in progress is released when the connection ends

#### Scenario: Access follows Moonraker authorization
- **WHEN** a client requests the screen
- **THEN** it is served only if Moonraker authorizes that client, by trusted address or by a one-shot token from the client's Fluidd session
- **AND** the service listens only on the printer's loopback address and refuses connections from other web origins

#### Scenario: Unavailable screens are reported
- **WHEN** the screen service, its route, the framebuffer, the touchscreen device, or the image encoder is unavailable
- **THEN** the expanded card says the screen is unavailable and why, and Fluidd otherwise works normally

#### Scenario: Screen deployment remains reversible
- **WHEN** install or update applies the service, its unit, or the nginx route
- **THEN** absent package files are created and enabled, files from earlier package versions are replaced, and a recognized nginx site is backed up and patched once, together with the switch to the package build
- **AND** unrecognized or operator-modified files are preserved and recorded without failing other host patches
- **AND** uninstall restoration stops and disables the service, removes unchanged package files, and restores the unchanged nginx site

#### Scenario: Cards that use the route's earlier name
- **WHEN** a Fluidd build, a card added to QIDI's Fluidd, or a Valve Oil UI page from a release before 26.12.03.2 requests the screen at `/vo-screen/`, or one from before 26.11.22.3 at `/tltg-screen/`
- **THEN** the site serves it from the screen's route, `/vo-remote-screen/`, with the same authorization
- **AND** dashboards saved with the card keep its place, since its layout ID is unchanged

### Requirement: Package-built Fluidd
Normal install and update SHALL serve the package's pinned build of the project's Fluidd fork from a package-owned directory in place of QIDI's bundled Fluidd, independently of optional OS optimization policy, leaving QIDI's bundled Fluidd in place as the rollback. Fluidd requirements in this specification apply to whichever Fluidd nginx serves; their bundle patches apply only while QIDI's bundled Fluidd is served.

#### Scenario: The build is served instead of QIDI's bundle
- **WHEN** install or update runs with the build in the package and a recognized Fluidd nginx site
- **THEN** the build is extracted beside QIDI's bundle, readable by nginx, verified against the pinned checksum, and marked as package-owned
- **AND** only then is the nginx site switched to serve it, in the same guarded change that adds the printer-screen route
- **AND** the site sends the build's gzip copies of its text assets to browsers that accept gzip instead of compressing those assets on each request, and a site an earlier package version switched without that is updated in place
- **AND** QIDI's bundled Fluidd files are not modified
- **AND** a browser tab showing QIDI's Fluidd shows the build after one normal reload, including when QIDI's service worker had cached it

#### Scenario: Serving the build retires the bundle patches
- **WHEN** nginx serves the verified build
- **THEN** QIDI's bundle and service worker are not patched
- **AND** a bundle file patched by an earlier package version is restored from its retained preimage when it still matches that patch, and its ownership is released either way

#### Scenario: Updates replace the build as a unit
- **WHEN** the installed package build differs from the pinned build
- **THEN** the new build is staged completely before a single rename replaces the installed one, so nginx never serves a partial build
- **AND** a failure later in the same host transaction, or recovery of an interrupted one, puts the replaced build back; a completed transaction discards it

#### Scenario: Open tabs switch to an updated build
- **WHEN** update replaces the served build while a tab running the earlier package build stays open
- **THEN** the tab reloads into the installed build within minutes, or when it is next shown, without a hard refresh, whether or not the browser runs Fluidd's service worker

#### Scenario: QIDI's Fluidd stays in use when the build cannot be served
- **WHEN** the package has no build, the build directory exists without the package marker, or the nginx site is unrecognized or operator-modified
- **THEN** the existing directory and nginx site are left unchanged and the outcome is recorded without failing other host operations
- **AND** QIDI's bundle keeps receiving the Fluidd bundle patches

#### Scenario: Restoration returns to QIDI's Fluidd
- **WHEN** uninstall runs
- **THEN** the unchanged nginx site is restored before the build is removed
- **AND** the build is removed only while it carries the package marker and nginx no longer serves it; otherwise it is preserved and reported

### Requirement: Package-built Valve Oil UI
Normal install and update SHALL serve the package's Valve Oil UI build at `/valve-oil/` on the Fluidd nginx site, alongside the Fluidd that site serves at its root, independently of optional OS optimization policy. The release bundle builder SHALL build it from the repository's `ui/` source for the package version and pin the archive's checksum in the bundled manifest; the installer verifies, extracts, marks, replaces, and removes it under the same rules as the package-built Fluidd.

#### Scenario: The release bundle carries a pinned build
- **WHEN** the release bundle is built
- **THEN** the builder builds Valve Oil UI from source with the package version, archives it with sorted entries and fixed timestamps and permissions, and records the archive's checksum in the bundled manifest
- **AND** the bundle build fails when Node.js or npm is unavailable or the UI build fails

#### Scenario: The build is served at /valve-oil/
- **WHEN** install or update runs with the build in the package, the build directory free or package-owned, and a recognized Fluidd nginx site that serves the package Fluidd
- **THEN** the build is extracted, verified against the pinned checksum, and marked as package-owned before the nginx site gains the `/valve-oil/` route, in the same guarded change as the Fluidd root and printer-screen route
- **AND** the route serves the build's files with no fallback page, `/valve-oil` redirects to `/valve-oil/`, and the build's page and `version.json` are served with caching disabled
- **AND** the Fluidd that nginx serves at its root is unchanged

#### Scenario: Nginx never serves a directory the package does not own
- **WHEN** the package has no Valve Oil UI build, or the build directory is not the current package build
- **THEN** the nginx site has no `/valve-oil/` route, and a route added by an earlier run is removed in place
- **AND** an existing directory without the package marker is left unchanged and the outcome is recorded without failing other host operations

#### Scenario: Restoration removes Valve Oil UI
- **WHEN** uninstall runs
- **THEN** the unchanged nginx site is restored before the build is removed
- **AND** the build is removed only while it carries the package marker and nginx no longer serves it; otherwise it is preserved and reported

### Requirement: Touchscreen app control in Fluidd
Normal install and update SHALL let Fluidd's service controls restart, stop, and start QIDI's touchscreen app by allowing it in Moonraker's allowed-services list, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: The touchscreen app is listed with Fluidd's services
- **WHEN** install or update finds a recognized allowed-services list without the touchscreen app
- **THEN** it backs up the list, adds the touchscreen app once, keeps the list's existing entries and line endings, and restarts Moonraker
- **AND** a list that already allows the touchscreen app is left unchanged

#### Scenario: Unrecognized or modified lists are preserved
- **WHEN** the allowed-services list is missing, is not a plain list of service names, or was modified after installation
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged list to its original content and restarts Moonraker

### Requirement: Touchscreen firmware notice accepts package board firmware
Normal install and update SHALL patch reviewed builds of QIDI's touchscreen executable so its firmware-version notices treat a board version that starts with QIDI's manifest version as current, independently of optional OS optimization policy, with the same preservation and restoration as the other guarded host patches.

#### Scenario: A reviewed touchscreen executable is patched
- **WHEN** install or update finds a touchscreen executable whose SHA-256 is a reviewed QIDI build
- **THEN** it backs up the original, replaces the executable atomically with the reviewed patched build, keeps its mode and owner, and restarts the touchscreen app once
- **AND** an executable that is already the reviewed patched build is left unchanged
- **AND** the executable is hashed and copied in pieces, never held in memory whole

#### Scenario: Other touchscreen executables are preserved
- **WHEN** the touchscreen executable is missing, is not a reviewed build, or was modified after installation
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched executable to QIDI's original and restarts the touchscreen app

### Requirement: Touchscreen P2P remote access stays out of Peergine's relay mesh
The reviewed patched builds of QIDI's touchscreen executable SHALL keep its P2P remote access (Peergine's pgLibConnect) from forwarding other peers' sessions, routing its own through other peers, and answering NAT test requests, and SHALL ignore pushed options except the server list, while QIDI's phone app still reaches the camera and files directly and through QIDI's relay server. The patch travels with the firmware notice patch.

#### Scenario: The printer is offered as a relay
- **WHEN** QIDI's P2P server or another peer asks the printer to forward a session, or QIDI's init string or a pushed option sets a forwarding rate, use of forwarders, or session limit
- **THEN** the printer's forwarding rate, use of forwarders, and session limit stay zero, it reports no forwarding capacity, and every incoming forwarding message is dropped

#### Scenario: The phone can't reach the printer directly
- **WHEN** QIDI's phone app opens the camera or files without a direct path to the printer
- **THEN** the printer neither creates a forwarding key nor sends one to QIDI's server, and the session uses QIDI's relay server instead of another peer

#### Scenario: A NAT test request arrives
- **WHEN** the printer's P2P port receives a NAT test request (`0x8b`) naming any address, from QIDI's server or anyone else
- **THEN** the printer sends nothing in reply and never names its public address to the address in the request

#### Scenario: The server pushes options
- **WHEN** QIDI's P2P server pushes forwarding or remote log pull options
- **THEN** they are ignored, and a pushed server list is still applied

### Requirement: Touchscreen filament match compares filament types
The reviewed patched builds of QIDI's touchscreen executable SHALL label each Box slot and the external spool with the `filament_type` Klipper publishes for it, so a print's filament match offers every loaded slot whose type is the file's filament type, while the slot's filament name stays as QIDI reads it. The patch travels with the firmware notice patch.

#### Scenario: A slot's filament name doesn't start with its type
- **WHEN** a loaded Box slot or the external spool holds a filament of the file's type whose name doesn't start with that type as a separate word, such as Generic PLA+, Polymaker PLA-HT, or Elegoo Rapid PLA+ for a PLA file
- **THEN** the filament match offers the slot and labels it with the type

#### Scenario: A slot of another type
- **WHEN** a loaded slot's filament type differs from the file's, such as PLA-CF or ABS for a PLA file
- **THEN** the filament match greys the slot out, as QIDI's app does

#### Scenario: The slot's filament changes
- **WHEN** a slot's filament changes while the touchscreen app runs, from the touchscreen, Fluidd, a spool tag, or `SAVE_VARIABLE`
- **THEN** the slot's label follows the new filament's type, and the slot's edit screen preselects the slot's filament by vendor and full name

### Requirement: Touchscreen never raises its MQTT connection error
The reviewed patched builds of QIDI's touchscreen executable SHALL never raise the MQTT connection error `QDC_400_004_010_001`, while the app's other errors, its MQTT handling, and LAN only mode stay as QIDI wrote them. The patch travels with the firmware notice patch, with and without QIDI's package updates blocked.

#### Scenario: Moonraker reports MQTT not connected
- **WHEN** the touchscreen app starts, or Moonraker's MQTT status, the app's QIDI account, or LAN only mode changes, and QIDI's condition for the error holds
- **THEN** the error is not raised, and the app's later check to clear it finds nothing to clear

### Requirement: Klipper C helper library carries upstream fixes
Normal install and update SHALL replace a reviewed build of QIDI's Klipper C helper library, `klippy/chelper/c_helper.so`, with the package's build of the same Klipper sources with upstream's later fixes for expired pressure advance entries, trsync timeout extension, step queue appends far in the future, and serial queue pipe descriptors, independently of optional OS optimization policy, with the same preservation and restoration as the other guarded host patches.

#### Scenario: A reviewed library is replaced
- **WHEN** install or update finds a C helper library whose SHA-256 is a reviewed QIDI build
- **THEN** it backs up QIDI's library, renames the package's build into place, keeps its mode and owner, and restarts the Klipper service once
- **AND** QIDI's C sources are left unchanged and the library is never older than them, so Klipper loads it without rebuilding it
- **AND** a library that is already the package's build is left unchanged

#### Scenario: Pressure advance changes are freed
- **WHEN** `SET_PRESSURE_ADVANCE` changes the value repeatedly while step generation advances
- **THEN** each pressure advance entry step generation no longer needs is freed, so Klipper's memory does not grow with the number of changes

#### Scenario: Other libraries are preserved
- **WHEN** the library is missing, is not a reviewed build, or was modified after installation
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged package library to QIDI's library and restarts the Klipper service

#### Scenario: The libraries are reproducible
- **WHEN** `scripts/build_klipper_chelper.py` builds upstream Klipper at QIDI's snapshot, unpatched and with the patches in `chelper/`
- **THEN** the unpatched build is QIDI's library byte for byte and the patched build is the package's

### Requirement: Valve Oil's Klipper beside QIDI's
Normal install and update SHALL install the package's Klipper tree (`klipper/`, upstream Klipper v0.14 with QIDI's changes) as its own directory beside QIDI's untouched `~/klipper`, for printer firmware whose QIDI compiled modules are listed in the manifest, and SHALL start it in place of QIDI's Klipper only when it is chosen and every launch check passes. Install and update SHALL choose it where they install it and no choice was made, independently of optional OS optimization policy.

#### Scenario: The tree is installed for supported firmware
- **WHEN** install or update runs on firmware listed under `system_optimizations.klipper_tree.qidi_modules` and QIDI's live compiled modules match that list
- **THEN** it stages the tree with the printer's overlay, every package extra module, copies of QIDI's compiled modules, and the prebuilt C helper library as the newest file in its directory, writes the tree's marker last, and moves it into place, keeping the replaced tree until the host transaction ends
- **AND** it installs the launcher and the `klipper.service` drop-in that starts Klipper through it
- **AND** QIDI's `~/klipper` is left unchanged

#### Scenario: Valve Oil's Klipper is chosen by default
- **WHEN** install or update finds the tree installed and current for the printer's firmware, and `~/printer_data/.vo_klipper.json` doesn't exist
- **THEN** it writes the choice `{"use": "valve_oil", "source": "default"}` and says so in its output, and Valve Oil's Klipper runs from the next Klipper start
- **AND** an existing choice file, QIDI's choice or one that can't be read included, is left unchanged
- **AND** where the tree isn't installed, no choice is written and QIDI's Klipper runs with no warning

#### Scenario: Compiled copies of the tree's own modules are passed over
- **WHEN** QIDI's `~/klipper/klippy` also holds an unlisted compiled module whose import name the tree has its own Python module for, such as `extras/heater_feng.cpython-39-aarch64-linux-gnu.so` beside the tree's `extras/heater_feng.py`
- **THEN** install, update, and every Klipper start treat QIDI's modules as matching, whatever that file holds, and it isn't copied into the tree or named as not listed in the report
- **AND** an unlisted compiled module the tree has no module of its own for still counts as a difference

#### Scenario: Other firmware or unrecognized units leave QIDI's Klipper in use
- **WHEN** the firmware has no module list, QIDI's live modules differ from it, the tree directory exists without the package marker, or `klipper.service` doesn't start Klipper as `~/klippy-env/bin/python $KLIPPER_ARGS`
- **THEN** the outcome is recorded without failing the install, no drop-in overrides the unit, and QIDI's Klipper runs

#### Scenario: QIDI's modules that differ are reported for an issue
- **WHEN** install or update finds QIDI's live compiled modules differ from the list for a firmware that has one
- **THEN** it writes a report to Klipper's log folder naming the pinned modules missing or changed, the compiled modules not listed, and every compiled module found, each with its size and SHA-256
- **AND** the output names that report and gives a link to the printer-support issue form with the printer, firmware, printer details, and the differences filled in, asking the operator to attach the report
- **AND** a later install or update whose modules match, or on firmware without a list, removes the report

#### Scenario: Each Klipper start picks a tree
- **WHEN** Klipper starts through the launcher
- **THEN** it runs the package tree only when the choice is Valve Oil's Klipper, no QIDI firmware update is pending, and the firmware, QIDI's compiled modules, and the tree's files still match the tree's marker, and fewer than three starts in a row on it went without a ready acknowledgement
- **AND** otherwise, or on any error in the launcher, it runs QIDI's original command unchanged and records why in a status file the operator sees

#### Scenario: The operator switches both ways
- **WHEN** the operator chooses QIDI's or Valve Oil's Klipper in Valve Oil UI or with `VO_KLIPPER USE=`
- **THEN** the status service writes the choice and restarts Klipper through Moonraker
- **AND** it refuses while a print is running or paused, or while an installer run is in progress, and refuses Valve Oil's Klipper while it isn't available or a QIDI firmware update is pending
- **AND** a print that starts between the switch and its restart leaves Klipper running, with the choice saved, and the status says to restart Klipper once no print is running

#### Scenario: Uninstall returns to QIDI's Klipper
- **WHEN** uninstall runs
- **THEN** it removes the drop-in first, then the launcher, then the tree and the choice, status, and acknowledgement files, so QIDI's Klipper starts

#### Scenario: The tree's C helper library is reproducible
- **WHEN** `scripts/build_klipper_chelper.py` builds `klipper/klippy/chelper` with the printers' toolchain
- **THEN** the library and the digest of its sources match the package's pinned build

### Requirement: Klipper and Moonraker come back after exiting outside systemd
Normal install and update SHALL make systemd start Klipper and Moonraker again when their processes exit without systemd stopping them, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A process that exits outside systemd comes back
- **WHEN** Klipper's or Moonraker's process exits, including cleanly, without systemd stopping it
- **THEN** systemd starts it again after the unit's restart delay instead of reporting the unit active with no process
- **AND** applying or removing this behavior does not restart either service
- **AND** stopping the service through systemd still leaves it stopped

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at the package's drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: QIDI's camera setup waits for the camera
Normal install and update SHALL make QIDI's boot-time camera setup for crowsnest (`makerbase-webcam.service`) run only once the camera's `-video-index0` device link exists, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: Camera link appears after the by-id directory
- **WHEN** at boot `/dev/v4l/by-id/` gains another link of the camera before its `-video-index0` link
- **THEN** QIDI's script runs after the `-video-index0` link exists, so it writes that link, not an empty path, into the crowsnest `device:` setting

#### Scenario: No camera link appears
- **WHEN** no `-video-index0` link exists within 30 seconds of the unit starting
- **THEN** QIDI's script does not run and `crowsnest.conf` is unchanged

#### Scenario: Applying the change
- **WHEN** install or update adds or changes the drop-in
- **THEN** it takes effect at the next boot without running QIDI's script or restarting crowsnest

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at the package's drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: The camera captures fully only while it is watched
Normal install and update SHALL have the camera capture about one frame a second while no stream viewer is connected and no print with Moonraker's timelapse enabled is running, and capture at its configured rate otherwise, independently of optional OS optimization policy. Uninstall SHALL put back only what Valve Oil changed that is still as Valve Oil left it.

#### Scenario: Nobody watches
- **WHEN** no stream client is connected to the camera and no print with the timelapse enabled is running
- **THEN** the camera captures about one frame a second, and a snapshot returns the latest frame captured

#### Scenario: A viewer streams
- **WHEN** Fluidd, Valve Oil UI, or another client opens the camera stream
- **THEN** the camera captures at its configured rate while the stream stays open

#### Scenario: Timelapse frames are current
- **WHEN** a print is printing and Moonraker's timelapse is enabled
- **THEN** the camera captures at its configured rate, so each timelapse frame shows the printer as it is when the frame is taken
- **AND** after the print stops printing, or when the timelapse is off, the camera goes back to about one frame a second while nobody watches

#### Scenario: QIDI's camera entry streams
- **WHEN** Moonraker's camera entry is still QIDI's `qidi` entry for the printer's camera, with QIDI's snapshot-polling viewer
- **THEN** install switches its viewer to the MJPEG stream, so every client that follows the entry gets full frame rate
- **AND** a camera entry the operator renamed, pointed elsewhere, or gave another viewer is left as it is
- **AND** uninstall puts QIDI's viewer back only while the entry still has the viewer install set

#### Scenario: The flag goes in and comes out
- **WHEN** QIDI's `crowsnest.conf` camera section has no `custom_flags`
- **THEN** install adds `custom_flags: --slowdown`, and uninstall removes it while it still holds that value
- **AND** `custom_flags` the operator set, before install or after it, are preserved and reported as user-modified
- **AND** crowsnest restarts after install or uninstall only when its running streamer differs from `crowsnest.conf`, never during a print, and a restart that fails or is left for later doesn't fail the run

### Requirement: QIDI's Wi-Fi starts whenever wlan0 exists
Normal install and update SHALL make QIDI's Wi-Fi service (`makerbase-wlan0.service`, `wpa_supplicant` on `wlan0`) wait for `wlan0` without giving up, and start whenever `wlan0` appears, on every supported printer, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: The Wi-Fi driver is slow at boot
- **WHEN** `wlan0` appears later in boot than QIDI's service first starts
- **THEN** `wpa_supplicant` starts once `wlan0` exists, without hitting the service's start limit

#### Scenario: wlan0 goes away and comes back
- **WHEN** `wlan0` disappears while the printer runs, as when the Wi-Fi driver is reloaded, and then appears again
- **THEN** `wpa_supplicant` starts again without the operator starting it

#### Scenario: Applying the change
- **WHEN** install or update adds or changes the drop-in or the udev rule
- **THEN** they take effect at the next boot or the next time `wlan0` appears, without restarting Wi-Fi during the install

#### Scenario: Operator files are preserved
- **WHEN** a file already exists at the package's drop-in or rule path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only unchanged package files

### Requirement: Print-critical services get the CPU first
Normal install and update SHALL run Klipper at a higher CPU priority than Moonraker, and Moonraker at a higher CPU priority than QIDI's touchscreen app, SHALL keep Klipper on CPUs apart from the web server, camera, and AI detection, and SHALL replace QIDI's repeating CPU tuning script with settings systemd applies once, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: Priorities and CPUs apply when each service starts
- **WHEN** install or update adds or changes a service's priority drop-in
- **THEN** systemd runs Klipper at nice -10 on CPUs 1–2, Moonraker at nice -5 on CPUs 0 and 3, the touchscreen app at nice 5, nginx at nice 1 and crowsnest at nice 2 on CPU 0, and `algo_app` at nice 19 on CPU 3, once each service restarts
- **AND** the installer restarts each changed service once, after every other host change in the transaction
- **AND** it never restarts `algo_app` to apply its drop-in, and a crowsnest restart that fails does not fail the transaction

#### Scenario: QIDI's tuning script is replaced
- **WHEN** install or update applies the CPU tuning drop-ins
- **THEN** `qidi-tuning.service` runs once per boot, pinning the toolhead serial interrupt to CPU 2 and the USB host controllers' interrupts to CPU 3, instead of rerunning QIDI's script every 35 s
- **AND** it pins each interrupt once the kernel lists it, including the toolhead serial interrupt that appears only after Klipper first opens the port, without holding up boot
- **AND** `irqbalance` starts with those interrupts banned, so they keep their CPUs across Klipper restarts
- **AND** uninstall removes unchanged drop-ins and restarts both services, which brings back QIDI's script

#### Scenario: Operator unit changes are preserved
- **WHEN** a file already exists at a priority or CPU tuning drop-in path without the package marker
- **THEN** install and update leave it unchanged and report it
- **AND** uninstall removes only an unchanged package drop-in

### Requirement: Compressed swap in RAM
As an optional OS optimization, the installer SHALL give QIDI's kernel compressed swap in RAM (zram) from kernel modules built for that exact kernel build, carried checksum-verified in the release bundle and reproducible from the repository, and SHALL keep the change reversible.

#### Scenario: Swap starts on the kernel the modules were built for
- **WHEN** OS optimizations are enabled and the running kernel's release and version string match the build recorded in the package manifest
- **THEN** the installer writes the verified modules and a boot script into a root-owned, package-marked directory, then installs, enables, and starts a unit that loads the modules and turns on lz4-compressed zram swap with the manifest's size, swappiness, and page cluster
- **AND** the unit starts before the other services the transaction restarts; a unit that fails to start rolls back the unit and the directory
- **AND** an update with different modules or settings replaces the directory whole, and a later failure in the same operation brings back the replaced one

#### Scenario: Other kernels run without swap
- **WHEN** the running kernel is not the recorded build, the bundle has no modules, or the directory exists without the package's marker
- **THEN** the installer leaves the host unchanged, never installs the unit, and records why
- **AND** at boot the script loads no modules when the kernel no longer matches, such as after a QIDI update

#### Scenario: Swap deployment remains reversible
- **WHEN** uninstall restores optional OS optimizations
- **THEN** it stops and removes an unchanged unit, which turns swap off, restores the kernel's default swappiness and page cluster, and unloads the modules, then removes the package-owned directory
- **AND** a directory that lost the package's marker or a unit changed after install is preserved and reported
- **AND** declining restoration leaves swap running

### Requirement: Full-speed CPU governor
As an optional OS optimization, the installer SHALL have QIDI's CPU frequency service run the `performance` governor instead of `ondemand`, and SHALL keep the change reversible.

#### Scenario: The CPU runs at full speed
- **WHEN** OS optimizations are enabled and the CPU frequency service's settings file is absent or the package's
- **THEN** the installer writes the package's settings selecting `performance` and restarts the service, which applies them now and at every boot
- **AND** an existing settings file without the package marker is left unchanged and reported

#### Scenario: Governor change remains reversible
- **WHEN** uninstall restores optional OS optimizations and the package's settings file is unchanged
- **THEN** it removes the file and restarts the service, which returns the CPU to `ondemand`
- **AND** declining restoration leaves the CPU at full speed

### Requirement: Reboot after host tuning
After an install or automatic update that applies zram swap, the CPU governor, a service priority, the CPU tuning replacement, or the Rockchip repair, the installer SHALL reboot the printer without asking, never during a print or while a heater is on, and for automatic updates only once Klipper has been idle for 10 minutes.

#### Scenario: An install reboots without asking
- **WHEN** an install, interactive or `--yes`, applied any of those changes in this boot, or leaves a Rockchip reboot pending
- **THEN** it schedules a reboot about 10 seconds later, which runs only if no print is running or paused and every heater target is 0, both when it is scheduled and when it runs
- **AND** when the scheduled reboot runs, a printer state that can't be read, as while Klipper starts, is read again for up to 5 minutes before the reboot is left pending
- **AND** an install during a print, or one that cannot read the printer state, reboots nothing and tells the operator to reboot

#### Scenario: No reboot after an unfinished run
- **WHEN** an install ends while Klipper still has to restart onto the installed files, or any reboot is about to be scheduled or run while Klipper isn't ready
- **THEN** the reboot is held and stays pending, and the operator is told why and to run the installer again once it is fixed
- **AND** this holds for the reboot an install schedules, the automatic-update reboot, and the reboot at the end of a QIDI firmware update, where a Klipper still starting is read again for up to 5 minutes first
- **AND** only a reboot the operator approved during an uninstall runs without a ready Klipper

#### Scenario: A QIDI firmware update reboots when it ends
- **WHEN** the install a QIDI firmware update runs applied any of those changes or leaves a Rockchip reboot pending, and the update succeeds
- **THEN** the update schedules the reboot about 30 seconds after it ends, whether or not a session follows it, with the same checks when it runs, and its result says the printer restarts
- **AND** a session following the update schedules no reboot of its own

#### Scenario: Automatic updates reboot once Klipper is idle
- **WHEN** an automatic-update check finds such a reboot pending from this boot
- **THEN** it schedules the reboot only while Klipper is ready, no print is running or paused, Klipper is running no command, every heater target, including the Box heaters, is 0, and the toolhead has not moved for 10 minutes
- **AND** the scheduled reboot checks all of these again before it runs
- **AND** otherwise the reboot stays pending for a later hourly check

#### Scenario: The reboot lasts until the next boot
- **WHEN** the printer has rebooted since those changes, or a later install changed none of them
- **THEN** the installer does not reboot for them

### Requirement: The printer can start again
Every install and update SHALL check, before it changes anything else, that the printer could start again: on QIDI's merged `/usr`, `/sbin`, `/bin`, and `/lib` link to `usr/sbin`, `usr/bin`, and `usr/lib`, and `/sbin/init` leads to a program. It SHALL put back a link a directory replaced, refuse when it can't, keep QIDI's touchscreen app from replacing `/sbin` again, and no reboot Valve Oil starts SHALL run while the check fails.

#### Scenario: A directory replaced a link
- **WHEN** an install or update finds `/sbin`, `/bin`, or `/lib` is a real directory that lacks its own `init`, `sh`, or `systemd/systemd` while the matching directory under `/usr` has it, as QIDI's Format External Storage leaves `/sbin` after unpacking dosfstools with `dpkg-deb -x` over `/`
- **THEN** it copies the directory's files and links into the `/usr` directory without replacing any there, moves the directory aside to a dated name, and puts the relative link back through a rename, all before its backup or any other change
- **AND** it says it repaired the link, checks again, and stops before any other change if the printer still couldn't start
- **AND** a dry run says what it would repair and changes nothing
- **AND** an unmerged system's real directories that hold their own files are left alone

#### Scenario: Files the installer can't repair
- **WHEN** a link points somewhere else, a directory under `/usr` lacks what the printer starts, or `/sbin/init` leads to no program
- **THEN** the install or update changes nothing, and tells the operator not to restart the printer and where the recovery guide is

#### Scenario: The touchscreen app finds its formatting tool
- **WHEN** neither `mkfs.fat` nor `mkfs.vfat` is in `/usr/sbin`, `/sbin`, `/usr/bin`, or `/bin`, or dpkg doesn't list `dosfstools` as installed, as after a repair copied the tools into `/usr/sbin`, and the touchscreen app carries QIDI's `dosfstools` arm64 package
- **THEN** the install or update installs that package with `dpkg -i`, after reading its name and architecture, so the app's Format External Storage never unpacks it over `/`
- **AND** a printer that has the tool installed through dpkg, or whose app carries no such package, gets nothing installed, and a failed install of the package tells the operator not to use Format External Storage and doesn't stop the install
- **AND** uninstall leaves the package and the repaired links as they are

#### Scenario: No reboot onto a printer that won't start
- **WHEN** any reboot Valve Oil starts is about to be scheduled or run, after an install, an automatic update, a QIDI firmware update, the USB installer, or an uninstall the operator approved, while the check fails
- **THEN** the printer is not rebooted, and the operator is told what was found, that the installer repairs it, and where the recovery guide is

### Requirement: Moonraker Spoolman accounting for QIDI Box changes
Normal install and update SHALL patch QIDI's Moonraker Spoolman component, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the other guarded host patches.

#### Scenario: A newly active spool is charged from the current extruder position
- **WHEN** the active spool changes, including after Klipper restarts and before the toolhead reports a move
- **THEN** the new spool is charged for extrusion past the extruder position at the change, not past the furthest position the previous spool reached

#### Scenario: The Spoolman connection is not pinged on older Tornado
- **WHEN** Moonraker runs with Tornado older than 6.5
- **THEN** its Spoolman websocket is opened without keepalive pings

#### Scenario: A spool picked in Fluidd is the loaded slot's spool
- **WHEN** a client sets the active spool through Moonraker's Spoolman endpoint and Klipper reports a loaded slot through `vo_spoolman`
- **THEN** Moonraker passes the spool to `VO_SPOOLMAN_SLOT` for that slot without delaying the response
- **AND** nothing is sent to Klipper when it has no `vo_spoolman` object or no loaded slot

#### Scenario: Unrecognized Spoolman sources are preserved
- **WHEN** Moonraker's Spoolman component is missing or does not contain the reviewed source
- **THEN** it is left unchanged and recorded without failing other host patches
- **AND** uninstall restores an unchanged patched file and restarts Moonraker

### Requirement: Box firmware operations are confirmed and restore services
`install` and `restore` SHALL default to every configured USB Box and accept `--box N` to limit them. They SHALL require an idle ready printer with every heater target at zero, show the plan, program only after the operator types `FLASH`, and restore previously active services afterwards.

#### Scenario: Operator flashes Boxes
- **WHEN** the operator runs `box-firmware.sh install`, confirms with `FLASH`, and the printer is idle with zero heater targets
- **THEN** each Box with stock firmware is backed up, flashed with the fix, and verified by readback, Boxes already fixed or not recognized are left unchanged, and previously active services are restored

#### Scenario: Unsafe state or no confirmation
- **WHEN** the printer is printing, a heater target is nonzero, or the operator types anything other than `FLASH`
- **THEN** no service is stopped and no Box is touched

#### Scenario: A Box flash fails
- **WHEN** a Box transfer or readback fails after programming may have started
- **THEN** Klipper and the touchscreen stay stopped, a pending Box firmware record blocks other installer operations, and the output names the `rescue` command
- **AND** `box-firmware.sh rescue --box N` flashes and verifies QIDI's stock Box firmware, restores the recorded services, and clears the record

### Requirement: Box firmware script actions
The installer bundle SHALL provide `box-firmware.sh` with `status`, `install`, `restore`, and `rescue` actions, and `status` SHALL be read-only.

#### Scenario: Status
- **WHEN** the operator runs `box-firmware.sh status`
- **THEN** each configured USB Box's firmware is reported and no Box serial session, service change, or programming occurs

### Requirement: Installs bring USB Boxes to the bundled Box firmware
After the rest of an install or update, including one run with `--yes` and the install an automatic update runs for a new release, the installer SHALL run the `box-firmware.sh install` flow for every configured USB Box without the `FLASH` prompt. An enrolled printer's update check SHALL run the same flow when a configured USB Box is not on the bundled firmware. Dry runs, uninstall, restore, and update checks on a printer that is not enrolled MUST NOT flash Box firmware.

#### Scenario: Install flashes Boxes that need it
- **WHEN** an install finishes on an idle printer with zero heater targets and a USB Box on QIDI's stock firmware or an earlier build of this project
- **THEN** that Box is backed up, flashed with the bundled firmware, and verified by readback without a question, Boxes already current are not flashed again, and previously active services are restored

#### Scenario: Automatic update installs a release
- **WHEN** an automatic update installs a new release on an idle printer with a USB Box that needs the bundled firmware
- **THEN** that Box is flashed and verified as for an install, and the automatic-update timer is running again afterward

#### Scenario: Update check finds a Box connected since the last release
- **WHEN** an enrolled printer's update check finds the release already installed and a configured USB Box on QIDI's stock firmware that `box-firmware.sh restore` did not put there
- **THEN** that Box is flashed and verified as for an install
- **AND** when that attempt stops before any write, later checks don't stop services for that Box again until it reports another version or another release is installed, and the waiting work says the next install tries again

#### Scenario: Automatic update finds a Box captured as unsupported
- **WHEN** an automatic update installs a release and the newest capture of a USB Box found a bootloader or application that release still does not admit
- **THEN** that Box is skipped without stopping services or capturing it again, and the output names the earlier capture's summary and where to open a support issue
- **AND** once a release admits what the capture found, the next automatic update that installs it flashes that Box

#### Scenario: Automatic updates and dry runs
- **WHEN** an update check finds the release already installed and every configured USB Box current or restored by the operator, or the printer is not enrolled, or the installer runs with `--dry-run`
- **THEN** no Box serial session, reset, or programming occurs

### Requirement: An install's Box flash never hides a failure
When the install's Box flow stops before any Box write, the install SHALL still succeed and SHALL report why the Boxes were not updated. When a Box write cannot be verified, the install SHALL fail with the rescue instructions.

#### Scenario: Install can't flash safely
- **WHEN** an install finishes while a heater target is nonzero, Klipper is not ready, or an earlier build needs QIDI's stock image and none is found
- **THEN** no Box is touched, the install succeeds, and the output says the Box firmware was not updated and why

#### Scenario: Install finds a Box it doesn't support yet
- **WHEN** an update of an existing installation leaves a USB Box unchanged because its bootloader or firmware is not admitted, or an automatic update skips it for an earlier such capture
- **THEN** the capture's shareable summary is copied to Klipper's log folder as `vo_box_firmware_box<N>.json`, and from Klipper's next start `vo_printer_warnings.warnings` lists a `warning` entry for that Box that names the file and where to open a support issue
- **AND** the copy, and with it the warning, is removed once an install finds that Box on the bundled firmware or the Box is no longer in `box.cfg`

#### Scenario: Install's Box flash fails
- **WHEN** a Box transfer or readback fails during an install or an automatic update's install after programming may have started
- **THEN** the install fails, Klipper, the touchscreen, and the automatic-update timer stay stopped, and the output names the `rescue` command

### Requirement: Optional add-ons
The package SHALL let the operator install, update, and remove the add-ons pinned in `installer/package.yaml` (`addons:`) from Fluidd or `addons.sh`, changing nothing on the host but each add-on's directories under `~/vo-addons/`, its systemd unit, and, for an add-on that needs a kernel module QIDI's kernel lacks, its root-owned directory under `/usr/local/lib/vo-addons/`. Add-ons MUST NOT install system packages, change `printer_data/config`, or add Moonraker update-manager sections.

#### Scenario: An add-on installs offline into its own directories
- **WHEN** the operator installs an add-on while no print is running or paused and Klipper is not running G-code such as a calibration, whether or not a heater is on
- **THEN** its source, pinned wheels, and pinned source-only packages are verified against the manifest before anything is written, and it gets its own Python environment without pip under its directory
- **AND** pinned source-only packages are pure Python and are built offline after the wheels, with the setuptools pinned among the wheels
- **AND** its settings and identity are kept in a separate data directory that updates keep
- **AND** its unit is installed, enabled, and started, and the install succeeds only when the service stays running
- **AND** a new install that does not stay running is removed again except for its data

#### Scenario: A downloaded add-on installs only the pinned file
- **WHEN** the operator installs an add-on the manifest pins as a download
- **THEN** its file is not in the bundle, and the printer fetches it from the pinned https address
- **AND** nothing is installed unless the fetched file matches the pinned sha256
- **AND** an add-on without wheels gets no Python environment
- **AND** a release whose download fails leaves the installed build running and is reported without failing the install
- **AND** from a Debian package, only the files the add-on uses are extracted, and an install fails when the package lacks one

#### Scenario: An add-on's kernel modules load only on their kernel builds
- **WHEN** the operator installs an add-on whose manifest entry pins kernel modules
- **THEN** the install is refused before anything is written unless the running kernel is one of the builds `system_optimizations.zram_swap` lists
- **AND** the modules, verified against their pinned sha256, and the script that loads them are installed owned by root, outside the `qidi` user's directories
- **AND** the add-on's service runs that script as root before the add-on starts, and the script loads nothing on any other kernel build and waits for udev to set the new devices' permissions
- **AND** a missing or changed module or script is put back without rebuilding the add-on, and removal unloads modules nothing uses and deletes them

#### Scenario: Releases bring installed add-ons to their pinned builds
- **WHEN** install or update runs with an add-on installed whose build differs from the release's
- **THEN** the new build is staged completely before it replaces the installed one, and the previous build is put back if the new one does not stay running
- **AND** an add-on that fails to update is reported without failing the install
- **AND** an installed add-on already at the release's build is not rebuilt

#### Scenario: Add-ons from the earlier add-ons folder move
- **WHEN** install, update, or an `addons.sh` action runs with a package-owned add-on or its data still under `~/tltg-addons/`, where releases up to 26.11.18.1 installed them
- **THEN** each moves into `~/vo-addons/` with its service stopped, keeping its data, and its unit is rewritten for the new folder and started, without rebuilding the add-on
- **AND** a move that was interrupted is finished by the next one
- **AND** when the same add-on was installed again under `~/vo-addons/`, that install keeps running, the earlier program directory is deleted, and the earlier data is kept until the add-on is removed
- **AND** `~/tltg-addons/` is removed once nothing is left in it

#### Scenario: Installs made outside the package are left alone
- **WHEN** an add-on's unit exists without the package marker, or the add-on's own installer left its directories
- **THEN** the add-on is listed as installed outside Valve Oil, and install and remove refuse without changing anything

#### Scenario: Uninstall removes add-ons
- **WHEN** uninstall succeeds
- **THEN** every package-owned add-on is stopped and disabled, and its unit, directories, and data are removed

#### Scenario: Only one remote-access add-on is installed
- **WHEN** the operator installs OctoEverywhere while Obico is installed, by the package or otherwise, or Obico while OctoEverywhere is
- **THEN** the install is refused before anything is written, and the list names the add-on to remove first
- **AND** an add-on already installed still updates
- **AND** Tailscale and ZeroTier install alongside either

#### Scenario: Obico leaves the printer configuration alone
- **WHEN** Obico is installed and running
- **THEN** it does not add includes to `printer.cfg` or files to `printer_data/config`, and it streams video with the Raspberry Pi Debian 11 Janus build in its source
- **AND** without an H.264 encoder it sends camera frames to Janus only while Obico's server reports someone viewing the printer, and until that has been off for a minute
- **AND** a plugin release without the entry points the package's launcher replaces fails to start, so its install or update is rolled back

#### Scenario: Obico keeps its server and link across updates
- **WHEN** an update rebuilds Obico
- **THEN** its server address and account link are kept, while its Moonraker address, log path, and remote-access target are the package's
- **AND** `addons.sh relink obico [--server URL]` forgets the account link, sets the server when one is given, and restarts Obico so it can be linked again, and refuses any server that is not an http or https address before changing anything

#### Scenario: Tailscale runs without kernel or system changes
- **WHEN** Tailscale is installed and running
- **THEN** `tailscaled` runs as the `qidi` user with userspace networking, keeping its state and control socket in its data directory
- **AND** it needs no TUN device and changes no routes, firewall rules, or DNS settings
- **AND** an update keeps the printer's tailnet identity
- **AND** removing it logs the printer out of the tailnet before its identity is deleted

#### Scenario: ZeroTier runs as the qidi user on the package's tun module
- **WHEN** ZeroTier is installed and running
- **THEN** the package's `tun` module, built from the zram modules' kernel tree and configuration, provides `/dev/net/tun`
- **AND** `zerotier-one` runs as the `qidi` user with only `CAP_NET_ADMIN` and `CAP_NET_RAW`, keeping its identity, networks, and local API token in its data directory
- **AND** an update keeps the printer's ZeroTier identity and networks

### Requirement: Add-ons in Fluidd
Normal install and update SHALL provide a package-owned add-ons service and a Fluidd nginx route that Fluidd's **Add-ons** settings use to list add-ons and run one install, update, remove, or relink at a time, independently of optional OS optimization policy, with the same recognition, preservation, and restoration as the Printer screen service.

#### Scenario: Only authorized same-origin requests change add-ons
- **WHEN** a client calls the add-ons route
- **THEN** it is served only if Moonraker authorizes that client, by trusted address or by Fluidd's login, and the service listens only on the printer's loopback address
- **AND** a request that changes add-ons is refused unless it is a JSON request from the same origin carrying `X-Valve-Oil: addons`
- **AND** installs, updates, and relinks are refused while a print is running or paused or Klipper is running G-code such as a calibration, and not because a heater is on

#### Scenario: Changes finish and report on their own
- **WHEN** an add-on change starts
- **THEN** it runs `addons.sh` in its own session, so it finishes even if the page closes or the service restarts
- **AND** Fluidd shows its progress, log, and result, with the error as the last log line when it fails, and the add-on's state is current by the time the result is shown

#### Scenario: OctoEverywhere is linked from Fluidd
- **WHEN** OctoEverywhere is installed
- **THEN** its panel shows whether its service runs, whether it is connected to OctoEverywhere, and whether an account is linked
- **AND** an unlinked printer can be linked through its account-linking URL or a short link code fetched on request
- **AND** a printer linked while OctoEverywhere is running shows as linked without restarting OctoEverywhere

#### Scenario: Obico is linked from Fluidd
- **WHEN** Obico is installed
- **THEN** its panel shows whether its service runs, which server it uses, and whether an account is linked
- **AND** while Obico waits to be linked, the panel shows its current link code and how to enter it in Obico's manual linking
- **AND** the operator can unlink the printer, or move it to Obico's cloud or another Obico server, which unlinks it
- **AND** a blocked install names the add-on to remove first

#### Scenario: Tailscale is logged in from Fluidd
- **WHEN** Tailscale is installed
- **THEN** its panel shows whether its service runs and whether the printer is on a tailnet
- **AND** a printer that is not logged in gets a new sign-in address on request, which the panel shows until the printer is signed in
- **AND** a connected printer shows its tailnet, its name and addresses there, and when its sign-in expires, and can be logged out

#### Scenario: ZeroTier networks are joined from Fluidd
- **WHEN** ZeroTier is installed
- **THEN** its panel shows whether its service runs, whether ZeroTier is online, and the printer's node ID
- **AND** the operator can join a network by its ID, and the service refuses an ID that is not 16 hexadecimal digits before running anything
- **AND** each network shows its name, whether it waits for authorization naming the node ID to authorize, and the printer's addresses on it once connected, and can be left

### Requirement: QIDI Plus 5 support
The installer SHALL admit QIDI Plus 5 firmware `01.01.02.01` as the Plus 5, with its own stock snapshot, guarded-patch variants, source-patch expectations, and macro folder. It SHALL apply Max 4 firmware and host fixes to a Plus 5 only where that Plus 5's hardware, bootloader, or kernel is recognized for them.

#### Scenario: Plus 5 firmware selects the Plus 5 baseline
- **WHEN** installation starts on firmware `01.01.02.01` whose firmware manifest SOC file starts with `QD_PLUS5_SOC_`
- **THEN** the Plus 5 stock snapshot, the Plus 5 variant of every guarded patch, and `installer/klipper/printers/plus5/` are used
- **AND** a guarded patch with no Plus 5 variant leaves the Plus 5's value unchanged

#### Scenario: Earlier Plus 5 firmware is refused
- **WHEN** installation starts on Plus 5 firmware `01.01.01.06` or `01.01.01.07`
- **THEN** the firmware is treated as unsupported and the operator is told to update to a supported release first

#### Scenario: Max 4 hardware fixes are not applied to the Plus 5
- **WHEN** install, update, or a firmware tool runs on a Plus 5
- **THEN** the mainboard closed-loop fix is not offered
- **AND** the THR and Box firmware fixes are offered only for bootloader builds already admitted for them
- **AND** zram modules load only on a kernel build declared for them

#### Scenario: The rotated Plus 5 screen is shown upright
- **WHEN** the Printer screen card shows a Plus 5, whose landscape UI is drawn into a 480×800 framebuffer
- **THEN** the card shows the UI upright
- **AND** a tap on the card presses the touchscreen at the control shown under it

### Requirement: The touchscreen shows the install
From a non-dry-run install or update's first board read until it ends, the installer SHALL hold QIDI's touchscreen app stopped and show a Valve Oil install screen on the panel, and SHALL start the app again when the install ends unless a board or installer operation needs recovery or a QIDI firmware update it started has taken the app over.

#### Scenario: An install on an idle printer
- **WHEN** an install or update, automatic ones included, begins with the touchscreen app running and no print running or paused and no heater on
- **THEN** a watcher that starts the app if the installer ends without doing so is armed before the app is stopped, and the panel shows the install screen before the boards are read
- **AND** restarts of the app that install steps ask for wait, and the app starts once when the install ends, whether it succeeded or failed

#### Scenario: The install starts a QIDI firmware update
- **WHEN** the firmware update the install starts stops the app and shows its own screen
- **THEN** neither the install nor its watcher starts the app, which the update starts when it ends
- **AND** when the update ends without changing anything and the install carries on for the current firmware, the install holds the app and shows its screen again

#### Scenario: A board needs recovery
- **WHEN** the install ends, or its process ends, with a board or installer recovery record present
- **THEN** the app stays stopped, as an unverified board write requires, and the panel says the install didn't finish

#### Scenario: The touchscreen isn't taken
- **WHEN** the run is a dry run, a print is running or paused, a heater is on, the app isn't running, or sudo or the watcher can't be started
- **THEN** the app is left as it was and no screen is drawn
- **AND** the install a QIDI firmware update runs leaves the app stopped under the update's own screen, holding its restarts for the update to start the app

### Requirement: DNS is left to QIDI's dhcpcd hook
Where QIDI's firmware installs its dhcpcd exit hook that writes `/etc/resolv.conf` with fallback servers, the OS optimizations SHALL NOT change the printer's DNS settings, and SHALL hand back a DNS change an earlier install made.

#### Scenario: QIDI's hook is present
- **WHEN** an install, update, or automatic-update reconciliation applies the OS optimizations on a printer with QIDI's hook
- **THEN** it doesn't link `/etc/resolv.conf` or write resolvconf's head and tail

#### Scenario: An earlier install changed DNS
- **WHEN** it applies them with QIDI's hook present and a recorded DNS change
- **THEN** `/etc/resolv.conf`, while still the installer's link, becomes a regular file holding the servers in use, resolvconf's head and tail return to their preimages while they still hold the installer's content, and the change is no longer recorded for uninstall

#### Scenario: QIDI's hook is absent
- **WHEN** it applies them on firmware without the hook
- **THEN** it adds the fallback DNS servers as before, and uninstall can restore their preimages

### Requirement: Earlier tltg names move to vo names
Every installer run SHALL first move what releases before 26.11.22.3 named `tltg` in `printer_data` to its `vo` name, rewriting the paths that installed state and recovery records hold, and SHALL point `printer.cfg` at `vo-macros/`. Install and uninstall SHALL remove the earlier services, units, host files, Klipper modules, and package folders, each only when it carries the package's marker, once their replacements are in place.

#### Scenario: An update from an earlier release
- **WHEN** an install runs on a printer an earlier release left under its `tltg` names
- **THEN** its state, records, backups, and settings move to their `vo` names, and the update proceeds from them as from this release's own
- **AND** `printer.cfg` includes `vo-macros/*.cfg` instead of `tltg-optimized-macros/*.cfg`, and the earlier Klipper modules are removed once the macros that load the new ones are in place, within the install's rollback
- **AND** the earlier units stop before their replacements start, except the update check's service, which may be the run that started the install, and zram swap, whose replacement keeps swap that is on
- **AND** the earlier Fluidd, Valve Oil UI, and speedups folders are removed once nothing serves or imports them
- **AND** what the package wrote into QIDI's and Moonraker's files under the earlier names is recognized as the package's and rewritten
- **AND** an update whose host changes fail, or whose rollback a later run replays, puts those files back as the earlier release wrote them
- **AND** pages loaded before the update reach `/tltg-status/`, `/tltg-addons/`, and `/tltg-screen/` at their `vo` routes

#### Scenario: An earlier release's update check runs the install
- **WHEN** an earlier release's update check or Update now starts the install, holding only the earlier installer lock and passing the earlier environment names
- **THEN** the install takes this release's lock and reads the earlier environment names
- **AND** it keeps the earlier run's status and update-check state under their earlier names for that run, records the run's result under the current names itself, and the next run takes what that run wrote

#### Scenario: A firmware update an earlier release started
- **WHEN** a QIDI firmware update an earlier release started hasn't finished
- **THEN** nothing is moved, and the run says to restart the printer so that release finishes it

### Requirement: The installer lives in ~/valve-oil
The installed bundle SHALL be the `valve-oil` folder in the printer user's home. An install SHALL replace the `tltg-optimized-macros` folder releases up to 26.11.12.2 installed with a link to it, and the next run SHALL remove that link.

#### Scenario: A release is downloaded
- **WHEN** `install-latest.sh` or an update check of this release installs a release
- **THEN** the archive has `valve-oil/` at its root and unpacks to `~/valve-oil`, and the ownership repair covers that folder as it covers the package's other paths
- **AND** a release also publishes `tltg-optimized-macros.tar.gz` with `tltg-optimized-macros/` at its root, which the update check of releases up to 26.11.12.2 downloads and accepts

#### Scenario: An install runs where an earlier release installed
- **WHEN** an install or update, automatic ones and the install a QIDI firmware update runs included, ends successfully on a printer with a `~/tltg-optimized-macros` folder
- **THEN** `~/valve-oil` holds the running bundle, and `~/tltg-optimized-macros` becomes a link to it once it does, so a process still running from the earlier folder reads the same files
- **AND** the next run removes the link, since nothing runs from the earlier folder by then
- **AND** an update check running from the earlier folder, left by an install that stopped first, still installs the release

### Requirement: Valve Oil's boot screen
An install SHALL replace QIDI's boot logo with Valve Oil's in a boot partition of the reviewed layout, and SHALL play Valve Oil's boot animation from early in the boot until QIDI's touchscreen app runs. Uninstall SHALL put QIDI's boot logo back.

#### Scenario: A boot partition of the reviewed layout
- **WHEN** an install finds an Android boot image whose id matches its parts and whose resource image holds `logo.bmp` and `logo_kernel.bmp` as full-screen 24-bit BMPs
- **THEN** the partition is saved and its copy verified, both logos are replaced with Valve Oil's in their stored geometry, the id is recomputed, only those blocks are written, logos before the header, and the partition is read back
- **AND** the kernel, the device tree, and every other byte are unchanged
- **AND** a readback that doesn't match writes QIDI's bytes back and the install goes on

#### Scenario: Any other boot partition
- **WHEN** the boot partition doesn't hold such an image
- **THEN** nothing is written, and the install says it kept QIDI's boot logo and why

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled and the partition holds what Valve Oil wrote
- **THEN** QIDI's bytes are written back from the saved partition and verified, and the record and the saved partition are removed
- **AND** a partition changed since Valve Oil wrote it is left as it is

#### Scenario: The boot animation
- **WHEN** the printer boots with the animation installed
- **THEN** it plays from shortly after local file systems are mounted until a touchscreen app process exists, at most 2 minutes, and ends on its first frame, which is the boot logo
- **AND** it draws nothing while a QIDI firmware update or an install shows its own screen, or when the touchscreen app already runs

### Requirement: QIDI Smart 5 support
The installer SHALL admit QIDI Smart 5 firmware `01.01.02.01` as the Smart 5, under firmware key `smart5-01.01.02.01`, with its own stock snapshot, guarded-patch variants, source-patch expectations, and macro folder. It SHALL apply firmware and host fixes built for other printers to a Smart 5 only where that Smart 5's hardware, firmware image, bootloader, or kernel is recognized for them.

#### Scenario: Smart 5 firmware selects the Smart 5 baseline
- **WHEN** installation starts on firmware `01.01.02.01` whose firmware manifest SOC file starts with `S5_SOC_`
- **THEN** the Smart 5 stock snapshot, the Smart 5 variant of every guarded patch, and `installer/klipper/printers/smart5/` are used
- **AND** a guarded patch with no Smart 5 variant leaves the Smart 5's value unchanged

#### Scenario: Other printers' hardware fixes are not applied to the Smart 5
- **WHEN** install, update, or a firmware tool runs on a Smart 5
- **THEN** its THR gets the FIFO fix built from its own `02.02.01.09` image, never the `02.02.01.08` build
- **AND** the mainboard closed-loop fix is not offered, and the mainboard is not read or flashed
- **AND** the Box firmware fix is offered only for bootloader builds already admitted for it
- **AND** zram modules load only on a kernel build declared for them

#### Scenario: Smart 5 Box motion keeps QIDI's values
- **WHEN** install, update, or idle automatic-update repair runs on a Smart 5
- **THEN** no Box motion release default is saved

### Requirement: Install from a USB drive on the touchscreen
Each release SHALL publish one USB drive image that an operator extracts to a USB drive and starts from the touchscreen of any supported printer, without SSH or a network. It SHALL run the package's install on the touchscreen with the same firmware gate, printer-state checks, backup, rollback, and firmware safeguards as an install started over SSH, and SHALL return the touchscreen to QIDI's app when the operator quits.

#### Scenario: First install from USB
- **WHEN** an operator starts the USB installer on a supported printer without Valve Oil and confirms the summary
- **THEN** the printer ends with the same installed state as an SSH install with the same answers, and the finish screen says what to do next

#### Scenario: Valve Oil takes the touchscreen when QIDI's app restarts
- **WHEN** QIDI's app has installed the drive's package and restarted
- **THEN** the touchscreen shows Valve Oil's starting screen within seconds, before the bundle is unpacked or Klipper is ready, and keeps showing Valve Oil's screens until the operator quits or the run ends
- **AND** QIDI's app starts again when the starting screen can't be drawn, or when the installer ends or never starts without having taken the app over

#### Scenario: One drive for every printer
- **WHEN** the same drive is plugged into a Max 4, a Plus 5, or a Smart 5
- **THEN** that printer's offline update page lists only the Valve Oil package for that printer

#### Scenario: Printer already has Valve Oil
- **WHEN** an operator starts the USB installer on a printer with Valve Oil installed
- **THEN** the first screen shows the installed version and the drive's version, and offers updating with the install's current settings

#### Scenario: Unsupported firmware or busy printer
- **WHEN** the printer's firmware is unsupported, a print is running or paused, or a heater has a target
- **THEN** the installer changes nothing in the package's managed state, says why on the touchscreen, and returns the touchscreen to QIDI's app when the operator quits

#### Scenario: Install finishes
- **WHEN** a USB install finishes
- **THEN** the log is on the drive before the finish screen shows, and the printer restarts when the drive is taken out or the operator chooses to restart with it in
- **AND** when the printer wouldn't start again, the touchscreen says it wasn't restarted and what was found, checks again when the operator taps Try again, and returns the touchscreen to QIDI's app without restarting when the operator quits

#### Scenario: Install stops
- **WHEN** a USB install stops with an error
- **THEN** the touchscreen names the step and the error, and says what the install left: nothing changed when it stopped before writing anything, everything put back when its rollback restored the files it wrote, or Valve Oil installed with the step left to run again when it stopped after its state was written

#### Scenario: Older supported firmware with no network
- **WHEN** a USB install runs on a printer whose QIDI firmware the release updates from and the printer has no network
- **THEN** the QIDI firmware update uses the package on the drive once it matches the pinned size and SHA-256, and the install continues as it would after a downloaded update

#### Scenario: A board is not admitted
- **WHEN** a new install from USB finds a board the release does not admit
- **THEN** nothing is installed, and the touchscreen names the board and shows the printer-support issue link, filled in as an SSH install's is, as a code a phone can scan

### Requirement: USB installs keep QIDI's update folder
A run started from a USB drive on a supported firmware SHALL leave QIDI's update folder holding QIDI's firmware manifest and board images for that firmware, whether the operator installs, quits, or the run fails.

#### Scenario: Operator quits a USB run
- **WHEN** an operator starts the USB installer on a supported firmware and quits without installing
- **THEN** QIDI's update folder holds QIDI's manifest and board images for the printer's firmware

#### Scenario: The installer doesn't start
- **WHEN** QIDI's app has installed the drive's package but the installer fails to start
- **THEN** QIDI's update folder was already restored before the start was attempted

#### Scenario: Firmware with no restore set
- **WHEN** the drive's package runs on a printer whose QIDI firmware the drive carries no files for
- **THEN** the touchscreen says QIDI's update folder was emptied and how to get QIDI's files back, and nothing else changes

### Requirement: Installs ask first and then run unattended
An install started from the touchscreen or over SSH SHALL show the detected printer, QIDI firmware, and installed package version, ask every question that applies, and show one summary of the answers. It MUST NOT change the package's managed state before the operator confirms the summary, and MUST NOT need input from then until the finish screen.

#### Scenario: Operator quits before confirming
- **WHEN** an operator answers some or all questions and quits before confirming the summary
- **THEN** the package's managed state, configuration, and system changes are as they were before the installer started

#### Scenario: Step fails after confirmation
- **WHEN** a step fails after the operator confirmed the summary
- **THEN** the installer applies the same rollback as an SSH install, and the touchscreen names the failed step, says what state the printer is in, and says where the log is

### Requirement: The touchscreen shows install progress
While an install or update holds the touchscreen, whether started from a USB drive, over SSH, or as an automatic update, the screen SHALL show the current step by name, its place among the run's steps, the elapsed time, and how the run was started, with system changes and each board firmware flash as steps of their own.

#### Scenario: Box firmware is flashed
- **WHEN** a touchscreen install flashes a USB Box
- **THEN** the screen names that Box's firmware as the current step for as long as the flash runs

#### Scenario: Automatic update
- **WHEN** an automatic update holds the touchscreen
- **THEN** the screen says the printer is updating itself, from which version to which, and shows the current step

### Requirement: The browser shows install progress
Every install, whether started from a USB drive, over SSH, or as an automatic update, SHALL publish its steps, its current step, how it was started, the versions it goes from and to, its log's name, and its result through the status service, so Valve Oil UI can follow it without having started it.

#### Scenario: Install runs
- **WHEN** an install is on a step
- **THEN** the status service reports that step as current among the run's steps, with what the step is doing when the run says

#### Scenario: Installer process ends partway
- **WHEN** the installer's process ends, or the printer reboots, before the install finishes
- **THEN** the status service reports the install as interrupted at the step it was on

#### Scenario: Uninstall
- **WHEN** the package is uninstalled
- **THEN** the published progress is removed with the status file

### Requirement: Uninstall puts QIDI's board firmware back
Uninstall, from SSH or Valve Oil UI, SHALL put QIDI's stock firmware back on each board this release manages that reports firmware Valve Oil built, before it changes anything else, through that board's `restore` without the `FLASH` prompt. It SHALL leave the QIDI firmware version, and any board firmware Valve Oil didn't build, as they are.

#### Scenario: Boards on Valve Oil's firmware
- **WHEN** the operator uninstalls and the THR, the mainboard, or a USB Box reports Valve Oil's firmware
- **THEN** each of them holds QIDI's stock image, verified by readback, before the uninstall removes anything

#### Scenario: A board can't be restored
- **WHEN** Klipper isn't ready or doesn't report a board, no copy of QIDI's image is found, or the board isn't recognized
- **THEN** that board keeps its firmware, and the uninstall carries on and names the board and the command that restores it

#### Scenario: A write isn't verified
- **WHEN** a board's restore leaves its unverified-write record
- **THEN** the uninstall stops with nothing else changed, until that board's rescue has run

### Requirement: Uninstall from the browser
The status service SHALL start the installed bundle's uninstall when the operator asks from Valve Oil UI, with every question answered by the request, and SHALL refuse while the uninstall would refuse or stop at once. The uninstall SHALL run detached from the service, so it goes on when it stops and removes the service.

#### Scenario: Operator uninstalls from Valve Oil UI
- **WHEN** a marked, same-origin request asks to uninstall, keeping or undoing the OS optimizations
- **THEN** the service runs `~/valve-oil`'s uninstall without questions, undoing the OS optimizations unless kept, and authorizes the host reboot only when it undoes them
- **AND** it reports the run as the service's one job, so Update now and another uninstall are refused while it runs

#### Scenario: The printer can't be uninstalled now
- **WHEN** a print is running or paused, a heater has a target, Moonraker can't say, another installer run holds its lock, a QIDI firmware update hasn't finished, a recovery is recorded, or the installer is missing
- **THEN** the service reports uninstall as unavailable with every reason and refuses the request with them
- **AND** a Klipper halted on an error doesn't stop it, as the uninstall's own idle check lets one through

#### Scenario: The uninstall removes Valve Oil UI
- **WHEN** the status service has stopped answering and Valve Oil UI's version file is no longer served
- **THEN** Valve Oil UI says Valve Oil is uninstalled and leads to Fluidd
- **AND** while the service still answers, Valve Oil UI shows the uninstall's output, and its reason when it stopped

### Requirement: Installer runs keep a log
Every install, update, and uninstall run SHALL write a log of what it detected, decided, and did to the printer's log folder, where it can be downloaded without SSH. A run started from a USB drive SHALL also save that log to the drive when it finishes or fails.

#### Scenario: Run fails
- **WHEN** an install started over SSH or from a USB drive fails
- **THEN** the failure message names the log, and the log holds the failed step and its error

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator configure an existing Spoolman server in Settings → Add-ons without installing Spoolman. It SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** existing spool assignments and unrelated settings are preserved

#### Scenario: A save cannot safely proceed
- **WHEN** the address is invalid or unreachable, the saved address no longer matches the operator's copy, or the printer is printing, paused, or its state cannot be verified
- **THEN** Valve Oil reports the problem without writing the configuration or restarting Moonraker

#### Scenario: HTTPS identity cannot be verified
- **WHEN** the HTTPS server presents an untrusted certificate or one that does not match the hostname
- **THEN** Valve Oil rejects the address without writing the configuration or downgrading to HTTP

#### Scenario: The HTTP API is reachable but the connection is not ready
- **WHEN** the Spoolman HTTP API responds but Moonraker has not connected to its WebSocket
- **THEN** Valve Oil does not show Spoolman as connected until Moonraker reports it connected

#### Scenario: Moonraker does not restart
- **WHEN** Moonraker refuses the restart, or keeps answering with the previous address for the whole bounded wait
- **THEN** Valve Oil reports that the change was not applied and restores the previous file if no other process has changed it in the meantime

#### Scenario: Moonraker restarts slowly
- **WHEN** Moonraker stops answering after the restart request and has not reported the new address by the end of the bounded wait
- **THEN** Valve Oil keeps the new file, since Moonraker may already have read it, and reports that the address is saved but not yet confirmed

#### Scenario: A saved address was written by hand
- **WHEN** Moonraker's `[spoolman]` server is an address Valve Oil would not accept as new input, such as one with credentials
- **THEN** Valve Oil shows it as written and lets the operator replace it

#### Scenario: The save takes longer than the page waits
- **WHEN** the printer checks Spoolman and waits for Moonraker
- **THEN** a name lookup is limited on its own, the check runs before Valve Oil takes the locks that keep prints from starting, and the service answers before Valve Oil UI stops waiting

### Requirement: The update check runs when the operator asks
When the operator asks from Valve Oil UI, the status service SHALL run the installed release's update check at once, whether or not the printer is enrolled in automatic updates. That check SHALL only publish what is waiting, as a check without enrollment does. On an enrolled printer it SHALL also publish why the waiting work hasn't run, without finishing a pending Klipper activation or changing the checksum state the next automatic run decides from.

#### Scenario: Checking with automatic updates on
- **WHEN** the operator presses Check now on a printer enrolled in automatic updates while a newer release is published
- **THEN** the release is shown as waiting with why it hasn't been installed yet, and nothing is installed, reconciled, read, flashed, restarted, or done with sudo
- **AND** the next automatic run installs it as it would have without the check

### Requirement: An asked-for check is reported and runs alone
The status service SHALL report while an update check runs, the timer's included, and how the check it started ended. It SHALL refuse to start one while another check, an update, an uninstall, or another installer run is in progress, and SHALL refuse Update now and Uninstall while an update check runs.

#### Scenario: A check that doesn't finish
- **WHEN** the check ends without publishing, as when another installer run holds the lock, or runs for more than 5 minutes and is stopped with everything it started
- **THEN** Valve Oil UI says the check didn't finish and why, until a later check publishes

#### Scenario: Something else is running
- **WHEN** the operator presses Check now while an update check, an update, an uninstall, or another installer run is in progress
- **THEN** the check is refused with every reason
