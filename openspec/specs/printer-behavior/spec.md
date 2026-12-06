# printer-behavior Specification

## Purpose

Valve Oil's printer behavior shortens print transitions while preserving QIDI motion safety, slicer compatibility, hardware monitoring, and vendor-owned QIDI Box behavior.

## Requirements

### Requirement: Guarded motion and calibration optimization
Valve Oil's configuration SHALL reduce homing, probing, mesh, and filament-transition overhead only where the selected firmware baseline, valid installer state, or explicit saved-mesh preference proves the change safe.

#### Scenario: Recognized state receives Valve Oil behavior
- **WHEN** supported stock or proven prior-managed motion and timing inputs are installed
- **THEN** guarded values and firmware-scoped payloads from `installer/package.yaml` are applied
- **AND** unrecognized live values are preserved as user-modified
- **AND** production payloads remain syntax-valid and exclude diagnostic-only commands

#### Scenario: Closed-loop homing safety remains intact
- **WHEN** X or Y homes
- **THEN** QIDI controller ordering, two-strike validation, retry/error handling, synchronization behavior for the selected firmware, and final backoff remain active
- **AND** reduced waits and speeds do not add firmware behavior absent from that baseline

#### Scenario: Homing and print preparation avoid redundant motion
- **WHEN** full, per-axis, or lazy homing and print preparation run
- **THEN** normal homing performs the requested axes, lazy homing skips requested axes already known, and Z homes required unknown X/Y first
- **AND** temporary motion settings are restored
- **AND** Z tilt and the selected fresh adaptive or named saved-mesh preparation run without redundant homing or stale active mesh state
- **AND** after Z tilt adjust, Z homes again before the mesh is measured or loaded

#### Scenario: Unshaped axes use QIDI's default input shaper
- **WHEN** Klipper starts, or X/Y homing finishes, with `[input_shaper]` loaded and no live frequency on X or Y
- **THEN** each such axis gets QIDI's stock calibration, EI at 54.4 Hz on X and MZV at 36.2 Hz on Y, at runtime only, without writing `printer.cfg`
- **AND** after X/Y homing it is applied before the move to the Z homing point

#### Scenario: Homing limits acceleration until input shaper calibration is saved
- **WHEN** homing finishes and X or Y lacks a saved input shaper calibration, counting one waiting for `SAVE_CONFIG`, or has no live shaper frequency
- **THEN** acceleration is set to the lower of `[printer] max_accel` and QIDI's post-homing 10000 mm/s² instead of `max_accel`
- **AND** once both axes have a saved calibration and a live frequency, including after calibration without a restart, homing restores `max_accel`, even when a measured calibration equals QIDI's stock values

#### Scenario: Printer warnings are published as status
- **WHEN** X or Y lacks a saved input shaper calibration or a live shaper frequency
- **THEN** Klipper status `vo_printer_warnings.warnings` lists one `error` entry with an id, a title, and a message that names the acceleration limit, saying input shaping is off while an axis has no live frequency, and otherwise that QIDI's default shaper is in use
- **AND** the list is empty once both axes have a saved calibration and a live frequency
- **AND** the startup and homing console warnings print each listed entry, so the console and any status reader show the same text

#### Scenario: Runtime Z offset survives preparation
- **WHEN** start G-code captures the saved runtime Z offset
- **THEN** the offset is cleared before homing, tilt, and mesh preparation
- **AND** the captured value is reapplied after mesh preparation
- **AND** saved fallback is used only when the session has no capture

#### Scenario: Print ends before the offset is reapplied
- **WHEN** a print is cancelled or ends after start G-code clears the runtime Z offset but before the captured value is reapplied
- **THEN** end-of-print handling leaves the saved `z_offset` unchanged and reports that it was not saved
- **AND** a print that ends after reapplication saves the runtime offset, including touchscreen adjustments, as before

### Requirement: Motion-free nozzle load-cell signal check
Valve Oil's configuration SHALL provide an operator-invoked load-cell response check with console prompts and an automatic signal assessment, without homing, movement, heating, calibration changes, or homing-safety certification.

#### Scenario: Operator checks the cold sensor response
- **WHEN** the printer is idle, all heater targets are off, the nozzle and bed are below 40 °C, the raw readout command is available, and the operator confirms nozzle access and bed clearance
- **THEN** Fluidd exposes a `CONFIRM` input that must be set to `1`
- **AND** the test prompts the operator to leave the nozzle untouched, get ready to press lightly upward without forcing it, and stop touching it after the pressure interval
- **AND** each preparation instruction repeats three times, one second apart, followed by a five-second wait before measurement
- **AND** each six-second measurement interval repeats `Measuring...` or `PRESS` three times, with sampling throughout the `PRESS` interval
- **AND** the console shows only the English prompts and result, not QIDI's raw readout lines
- **AND** a sustained pressure change must exceed baseline noise and the signal must settle near baseline after release to report `RESPONSE_DETECTED` with a plain-language message that the readings look correct
- **AND** an insufficient pressure change reports `INCONCLUSIVE`, while saturated, unsustained, or non-recovering readings report `NO_RELIABLE_RESPONSE`, with plain-language advice to investigate further and the measured reason
- **AND** up to two isolated outlier readings per interval do not change the result

#### Scenario: Unsafe or unsupported test is refused
- **WHEN** a print is active or paused, motion activity is reported, a heater target is nonzero, the nozzle or bed is too hot, clearance is unconfirmed, or the raw readout command is unavailable
- **THEN** the test stops before sampling and explains the unmet condition
- **AND** it does not substitute `QUERY_PROBE` or a motion-based probe command

#### Scenario: Conditions change or a read fails during sampling
- **WHEN** an admission condition becomes unsafe during the test, or a raw read still fails, is missing, malformed, or ambiguous after brief retries
- **THEN** the test stops sampling and reports `INCONCLUSIVE` without a stale successful result
- **AND** a failed raw read, including an empty sensor reply, does not shut down Klipper
- **AND** it does not alter the changed printer state
- **AND** concurrent test requests cannot replace the active measurements

#### Scenario: Signal response is not a homing certification
- **WHEN** the signal check ends
- **THEN** it explains that the homing-trigger path remains unverified, including after a detected response
- **AND** an unsuccessful check instructs the operator not to apply more force or home/probe until the cause is understood
- **AND** normal homing and print-start behavior remain unchanged

### Requirement: Non-blocking saved Z-offset diagnostics
Valve Oil's configuration SHALL report requests to save a numeric zero to `z_offset` in the Klipper console and log without blocking or changing the save.

#### Scenario: Zero offset save is requested
- **WHEN** `SAVE_VARIABLE` requests a numeric zero for `z_offset`, including when the saved offset is already zero
- **THEN** a warning identifies the request and records the previous saved offset, current runtime offset, print state and filename, available QIDI main/sub-status, captured offset and validity, and original command parameters
- **AND** unavailable optional status fields do not prevent the save

#### Scenario: Screen and Fluidd saves retain their behavior
- **WHEN** the touchscreen, Fluidd, or a macro saves a variable
- **THEN** the original save command receives the original parameters and quoting unchanged
- **AND** nonzero Z offsets and unrelated variables produce no zero-offset warning
- **AND** the original command retains responsibility for validation and save errors

### Requirement: Controlled slicer start paths
OrcaSlicer and QIDI Studio packs SHALL implement the same functional print-start branches while printer-side Klipper state selects mesh preparation and parser-specific syntax and ordered invariants remain controlled by `openspec/contracts/gcode-paths/start-print.path.json`.

#### Scenario: Slicer entrypoints satisfy the path contract
- **WHEN** either slicer pack is validated
- **THEN** its required and forbidden commands, ordering, temperature inputs, selected tool, and parser-specific placeholders satisfy the controlled path contract
- **AND** no slicer start call supplies or configures a bed-mesh profile preference
- **AND** first-layer temperature and the selected tool are established before front-bed priming

#### Scenario: Existing printer state retains adaptive meshing
- **WHEN** `vo_start_bed_mesh_profile` is absent from Klipper saved variables or contains an empty string
- **THEN** Valve Oil print start reports fresh adaptive `kamp` calibration to the Klipper console
- **AND** it performs fresh adaptive `kamp` calibration
- **AND** the behavior applies to existing sliced files and both repository slicer packs
- **AND** the behavior applies to retained Box filament, fresh Box filament, and external-spool starts

#### Scenario: Named saved profile is selected persistently
- **WHEN** `vo_start_bed_mesh_profile` contains a non-empty profile name
- **AND** the named saved profile exists
- **THEN** Valve Oil print start reports the named saved profile to the Klipper console
- **AND** it clears stale active mesh state and asks Klipper to load that exact profile name
- **AND** it skips print-start bed-mesh calibration
- **AND** the behavior applies to existing sliced files and both repository slicer packs
- **AND** the behavior applies to retained Box filament, fresh Box filament, and external-spool starts

#### Scenario: Named profile is unavailable
- **WHEN** `vo_start_bed_mesh_profile` contains a non-empty profile name
- **AND** Klipper cannot load that saved profile name
- **THEN** print preparation stops with Klipper's profile-load error
- **AND** it does not silently continue without mesh compensation or create a new mesh

#### Scenario: Saved-profile preference is operator-controlled
- **WHEN** the operator saves a non-empty string to `vo_start_bed_mesh_profile`
- **THEN** subsequent Valve Oil starts use that named profile until the saved value changes
- **AND** saving an empty string restores fresh adaptive calibration
- **AND** installation does not create or overwrite the optional preference

#### Scenario: Proven retained Box filament avoids reload
- **WHEN** Box availability, filament detection, logical mapping, synchronized physical slot, material, and vendor identity all prove retained-filament reuse
- **THEN** vendor loading and rear purge/cleanup actions are skipped
- **AND** common temperature waits, tilt, selected mesh preparation, offset, and sensor preparation still run

#### Scenario: Retained material identity compares saved filament IDs as text
- **WHEN** retained-filament reuse compares the slot's saved filament ID with the retained one
- **THEN** both compare as trimmed text, so string IDs such as `QFA94` and `QFA00` stay distinct and numeric IDs keep matching themselves
- **AND** end-print retention saves the filament ID as a string
- **AND** a retained filament ID that is not a string, such as one saved by an earlier release, does not prove reuse

#### Scenario: Fresh Box filament retains vendor ownership
- **WHEN** the Box is enabled and retained reuse is not proven
- **THEN** start delegates feeder, cutter, retry, runout, RFID, and vendor cleaning ownership to the Box stack
- **AND** Valve Oil purge cleanup runs before a full-width cable-chain orientation traverse and rear scraping across the stock Y395–Y397 footprint

#### Scenario: External spool avoids Box-only actions
- **WHEN** the Box is unavailable or disabled
- **THEN** retained Box state is invalidated and Box load or purge actions are not called
- **AND** non-extruding rear cleaning uses the same cable-chain orientation and stock Y395–Y397 scrape footprint before common print preparation

#### Scenario: Exhaust fan is off when printing begins
- **WHEN** print start has turned the exhaust fan on at full speed after the purge or nozzle cleaning because there is no chamber target
- **THEN** OrcaSlicer start G-code ends by turning the exhaust fan off
- **AND** OrcaSlicer's own exhaust command, written after the start G-code when a used filament has air filtration on during the print, still sets the print's exhaust speed

#### Scenario: Prime line remains first-layer aware
- **WHEN** common preparation completes
- **THEN** the prime line uses available room ahead of first-layer bounds or a fixed safe fallback
- **AND** nozzle-temperature Z compensation is applied from a known absolute reference after mesh and offset application

#### Scenario: Prime line retract is put back at the first part
- **WHEN** compatible slicer start G-code finishes the prime line's tapered end
- **THEN** it calls `_VO_PRIME_RETRACT`, which retracts 0.8 mm before the nozzle lifts off and travels to the first part
- **AND** the next G0, G1, G2 or G3 that extrudes, after that travel, first extrudes the same 0.8 mm back, once, without changing the G-code E position
- **AND** a print that ends before anything extrudes puts nothing back, and G0 through G3 go straight to Klipper again either way

### Requirement: Optional minimum chamber startup temperature
Valve Oil's print start SHALL accept a chamber startup minimum independently of the chamber heating target, with compatible slicer G-code for OrcaSlicer 2.4.2 and later.

#### Scenario: Positive minimum releases startup while heating continues
- **WHEN** OrcaSlicer start G-code supplies a positive minimum from the initial tool's filament profile
- **THEN** retained Box filament, fresh Box filament, and external-spool starts wait for that exact minimum before leveling
- **AND** the minimum is capped at the requested chamber target
- **AND** chamber heating retains the requested target throughout subsequent leveling and printing without another full-target wait
- **AND** a zero chamber target or unavailable chamber heater causes no chamber wait

#### Scenario: Independent slicer and macro updates preserve startup
- **WHEN** the minimum is omitted or zero
- **THEN** updated macros preserve the existing chamber startup wait threshold of target minus 3 degrees, bounded at zero
- **AND** existing sliced files and QIDI Studio starts retain their established behavior

#### Scenario: Updated slicer G-code remains usable with older macros
- **WHEN** updated OrcaSlicer start G-code runs against older Valve Oil macros
- **THEN** the optional minimum parameter is ignored and the established chamber wait remains active

#### Scenario: Minimum applies to staggered heating
- **WHEN** staggered heating is enabled and target-bearing start G-code supplies a positive chamber minimum
- **THEN** the chamber stage waits for the minimum before its configured dwell and nozzle activation
- **AND** subsequent filament preparation uses the same minimum rather than waiting for the full target
- **AND** prior no-argument starts preserve their active-target heating behavior

### Requirement: Exhaust fan leaves the chamber heater on
`M106 P3` SHALL set the exhaust fan without changing the chamber heater target, replacing QIDI's `M106`, which set the chamber target to zero whenever P3 was set above zero. The other fan indexes SHALL keep QIDI's behavior.

#### Scenario: Exhaust turned on while the chamber heats
- **WHEN** `M106 P3` turns the exhaust fan on from off while the chamber heater has a positive target
- **THEN** the chamber heater keeps its target
- **AND** the console warns that the exhaust fan is on while the chamber heats, naming the fan speed and chamber target, and that the filament profile's exhaust fan can be turned off

#### Scenario: Exhaust turned off before the chamber heater check fails
- **WHEN** the exhaust fan is on while the chamber heater has a positive target
- **AND** the chamber either accrues half the heater check's maximum error, stays below the line 1 °C above the lower edge of the check's hysteresis band for 10 readings in a row after holding at or above it for 10 readings in a row, or goes half the check's gain time without the required gain while approaching its target
- **THEN** the exhaust fan is turned off before the check can stop the printer, and the console warns with the chamber temperature and target
- **AND** the chamber heater target and the heater check are unchanged

#### Scenario: Print file can't turn the exhaust back on
- **WHEN** the exhaust fan was turned off this way during a print
- **AND** `M106 P3` above zero comes from the print file, or a macro it ran, while the chamber heater has a positive target
- **THEN** the fan stays off and the console says the console, Fluidd, Valve Oil UI, or the touchscreen can still turn it on, until no print is running or paused
- **AND** `M106 P3` from anywhere else sets the fan, and the exhaust fan is turned off again if the chamber falls behind

#### Scenario: Chamber keeping up leaves the exhaust on
- **WHEN** the exhaust fan is on and the chamber stays within the band or keeps gaining at the heater check's required rate
- **AND** single readings wander across the band's edge or the line above it
- **THEN** the exhaust fan is left at its requested speed

#### Scenario: Exhaust speed changes without a repeated warning
- **WHEN** `M106 P3` sets the exhaust fan while it is already on, sets it off, or sets it while the chamber heater has no target
- **THEN** the fan speed changes and no warning is printed

### Requirement: Filament and QIDI Box state lifecycle
Valve Oil's macros SHALL keep external-spool runout policy independent from vendor Box recovery, retain filament only when the saved preference equals `1` and physical Box state is provable, and normalize tool mappings only at safe lifecycle boundaries. Box-dependent behavior SHALL use one transport-independent Box-availability definition.

#### Scenario: Box availability is transport-independent
- **WHEN** a QIDI Box is attached through either the legacy USB configuration or the RS-485 Box stack
- **THEN** Valve Oil start, retention, unload, cleanup, runout, and resume paths take their Box branches
- **AND** with no attached Box they take their non-Box branches even though firmware always loads Box controller objects

#### Scenario: External runout pause is independently switchable
- **WHEN** automatic external-spool pause is disabled
- **THEN** sensor events and exhausted status remain visible while automatic external pause is suppressed
- **AND** QIDI Box runout, reload, status, and resume remain vendor-controlled
- **AND** the setting returns enabled after Klipper restart

#### Scenario: A toolhead runout acts only while still true
- **WHEN** the toolhead sensor's runout handling runs, which Klipper delays until the command running when the sensor emptied finishes
- **AND** the sensor detects filament again, or no print is running unpaused
- **THEN** it reports the trip as ignored and sends no pause, reload, runout message, or exhausted status
- **AND** otherwise it handles the runout as for a Box or external-spool print

#### Scenario: Resume follows vendor recovery unless the operator overrides the sensor
- **WHEN** a paused print is resumed
- **THEN** an active Box print resumes through the vendor Box resume command
- **AND** before that command, the hotend is reheated in the waste chute to the temperature saved at pause, so the vendor's pre-heat cut cannot fail with `Extrude below minimum temp`
- **AND** an external-spool print with automatic external pause disabled resumes without a filament-present gate
- **AND** an external-spool print with automatic external pause enabled resumes only through a path that refuses to continue while the toolhead sensor reports no filament

#### Scenario: Absent runtime preference disables retention
- **WHEN** `vo_keep_loaded_between_prints` is absent from Klipper saved variables or does not equal `1`
- **THEN** normal Valve Oil print completion clears retained-filament state and delegates cutting and unloading to the existing QIDI Box sequence
- **AND** runout sensors are disabled before the intentional end-of-print unload so it cannot pause the remaining shutdown routine
- **AND** Valve Oil print start does not reuse retained filament

#### Scenario: Retention follows the synchronized physical slot
- **WHEN** `vo_keep_loaded_between_prints` equals `1`
- **AND** normal end-print retention runs with Box filament loaded
- **THEN** retained tool, slot, material, and vendor identity derive from the synchronized physical slot and current mapping
- **AND** unload clears retained state before vendor unload while preserving caller motion and extrusion modes

#### Scenario: Retention preference is operator-controlled
- **WHEN** the operator saves `1` or `0` to `vo_keep_loaded_between_prints`
- **THEN** subsequent Valve Oil starts and normal completions respectively enable or disable retention until the saved value changes
- **AND** installation initializes an absent preference to `1` and does not overwrite an existing value

#### Scenario: Start repairs only missing active mappings
- **WHEN** print start requires active Box mappings
- **THEN** missing or empty active mappings become identity mappings before filament preparation
- **AND** every existing non-empty mapping is preserved
- **AND** non-Box start remains available

#### Scenario: Normal completion restores predictable mappings
- **WHEN** slicer end G-code completes retention or unloading
- **THEN** cooldown begins before existing mappings are normalized to identity
- **AND** missing mappings are created only for active Box slots
- **AND** normalization completes before print-end cleanup

#### Scenario: Interrupted prints preserve operator recovery state
- **WHEN** cancellation, error, power loss, or another interruption bypasses normal slicer end G-code
- **THEN** current tool mappings are not normalized
- **AND** manual mapping reset is permitted only while the printer is idle

#### Scenario: A start tool on no connected USB Box prints from the external spool
- **WHEN** a print starts with the USB Box stack loaded and the Box enabled
- **AND** the start tool's slot is on no connected USB Box, such as T4 with one Box or a tool mapped to the external spool
- **THEN** print start turns the Box off, records that print start turned it off, and prepares the external spool without `BOX_PRINT_START`
- **AND** the start tool change and the rest of the print take their external-spool paths
- **AND** a tool mapped to a connected Box slot, or any tool on a printer without the USB Box stack, keeps the Box start

#### Scenario: Use QIDI Box on with no Box attached prints from the external spool
- **WHEN** a print starts with the Box enabled and no Box attached, by the Box-availability definition
- **THEN** print start turns the Box off, says that no Box is attached, and prepares the external spool without `BOX_PRINT_START`
- **AND** the Box stays off after the print, and any record that print start turned it off for a tool is cleared, so neither the print end nor a later print start turns it back on
- **AND** the start tool change and the rest of the print take their external-spool paths

#### Scenario: The Box returns after an external-spool tool print
- **WHEN** print start turned the Box off for a tool on no connected Box
- **THEN** normal slicer end G-code turns the Box back on
- **AND** a later print start whose tool is on a connected Box slot turns it back on when an interruption skipped the end
- **AND** any client that sets whether to use the Box in the meantime keeps its choice

### Requirement: Safe print transitions and helpers
Valve Oil's cut, purge, cooldown, cleaning, calibration, and cancel helpers MUST preserve caller state, guard optional hardware, and avoid delayed or error-path actions that can affect a later print. Print-start cleaning SHALL keep staged cooldown wiping with mixed-speed pre-scrape motion and fast finishing after the cooled rear-bed scrape, as ordered by `openspec/contracts/gcode-paths/start-print.path.json`. Chute wipes SHALL release waste with package-owned motion, not vendor cleanup commands.

#### Scenario: Cut and cleanup preserve caller state
- **WHEN** Valve Oil cut, purge, chute, chamber, or Box-heater helpers run
- **THEN** motion modes, extrusion modes, and temporary acceleration are restored
- **AND** optional Box objects are called only when available and valid
- **AND** fixed waits are reduced without replacing required motion completion waits

#### Scenario: Slicer filament change avoids a double cut on every firmware
- **WHEN** a Valve Oil slicer filament change runs
- **THEN** exactly one cut occurs: Valve Oil's cut when the vendor tool-change flow is absent, or the vendor flow's cut when it is present
- **AND** when the vendor flow is present, the toolhead goes from the print to the cutter without first visiting the chute; the vendor flow moves to the chute after cutting
- **AND** when the vendor flow returns without moving the toolhead, as it does with no USB Box, with **Use QIDI Box** off, or when the new tool keeps the loaded slot, nothing is cut and the toolhead moves to the chute before the change's heat-up and purge, as stock G-code does
- **AND** Valve Oil's macros recognize a slicer filament change from print state, so slicer G-code passes no tool-change parameter
- **AND** the same slicer G-code remains correct with older supported firmware

#### Scenario: Slicer filament change that keeps the loaded Box slot skips the reheat
- **WHEN** a Valve Oil slicer filament change runs during a print under the vendor tool-change flow
- **AND** the Box slot loaded before the change is still loaded, with filament at the toolhead, when the slicer's filament-change heat wait runs
- **THEN** the nozzle returns to its pre-change target instead of waiting at the filament-change temperature
- **AND** the chute visit, purge, wipe, and the slicer's later temperature commands run unchanged
- **AND** a change that loads another slot, a direct-feed spool change, a stale record from an earlier change, and older firmware keep the slicer's heat wait

#### Scenario: Valve Oil's cut keeps the vendor reliability sequence
- **WHEN** Valve Oil's filament cut or the stock-named cutter macro used by vendor flows runs
- **THEN** the extruder stepper is released and allowed to settle before the cutter strike
- **AND** the cutter approach, strike, and post-cut retraction match the newest supported stock cut sequence
- **AND** only the stock idle dwell after the toolhead leaves the cutter is omitted
- **AND** the stock-named cutter macro leaves the same modal state as stock for vendor callers

#### Scenario: Pre-scrape wiping retains the cooldown stages
- **WHEN** a fresh Box or external-spool start reaches an existing guarded pre-scrape chute wipe
- **THEN** each wipe uses two broad alternating-speed cycles followed by three finishing cycles at commanded 100 mm/s
- **AND** existing repeated cooldown wipe stages, temperature thresholds, conditional execution, purge quantities, and waste-release positioning are preserved rather than collapsed into one wipe
- **AND** the existing cooled rectangular rear-bed scrape is followed by three small circles with its cable-chain orientation and temperature safety gate intact

#### Scenario: Cooled scraping finishes with fast chute wiping
- **WHEN** a fresh Box or external-spool start completes its rear-bed scrape and guarded chute cleanup is available
- **THEN** the nozzle lifts clear and returns safely to the chute before performing four back-and-forth finishing cycles at commanded 200 mm/s
- **AND** waste-release positioning completes before leveling
- **AND** unavailable vendor cleanup objects are not called

#### Scenario: Valve Oil's cleanup uses fast non-extruding silicone wipes
- **WHEN** retained-filament startup, non-start purge cleanup, unload cleanup, or staged end cleanup reaches an existing silicone-wiper pass
- **THEN** it retains four back-and-forth finishing cycles at commanded 200 mm/s and its existing exit motion
- **AND** no mixed-speed pre-scrape pattern is substituted into these unrelated cleanup paths

#### Scenario: Wipe motion preserves state and unrelated cleanup
- **WHEN** either Valve Oil wipe pattern executes with the nozzle already positioned at the rear wiper
- **THEN** it preserves caller motion and extrusion modes, feed settings, and acceleration
- **AND** the wipe itself performs no extrusion, Y/Z repositioning, heater changes, fixed dwell, or bed scraping
- **AND** retained-filament startup, non-start purge cleanup, manual loading, unload cleanup, staged end cleanup, vendor cleanup commands, and slicer filament-change sequences retain their existing behavior
- **AND** retained-filament startup does not gain a rear-bed scrape or post-scrape sequence

#### Scenario: Chute waste release does not depend on vendor cleanup commands
- **WHEN** a Valve Oil chute wipe finishes
- **THEN** the toolhead leaves the chute and re-enters it at the trash position so the waste drops
- **AND** vendor `CLEAR_FLUSH` and `CLEAR_OOZE` are not called, so the release still happens on firmware that removes them
- **AND** caller motion modes and acceleration are restored

#### Scenario: End-print performs staged cooldown safely
- **WHEN** normal slicer end G-code runs
- **THEN** the toolhead reaches the chute, filament preparation and heater shutdown occur, and staged cooling and wiping complete before print end
- **AND** bed lowering follows the shared slicer rule
- **AND** delayed fan shutdown cannot turn off a fan used by a new or paused print
- **AND** OrcaSlicer applies the configured completion exhaust only when the last filament has both air filtration and its on-completion option on, while QIDI Studio passes zero and omits unsupported indexed completion-air placeholders

#### Scenario: Operator cancellation cools the nozzle before parking
- **WHEN** the operator stops a print with `CANCEL_PRINT`, from Fluidd, the touchscreen, or the console
- **THEN** the nozzle heater turns off and, with the nozzle at or above 170°C, the part fan runs at full before any park move
- **AND** the toolhead parks at the waste chute as the next scenario describes
- **AND** the part fan stays at full through the vendor print end until the nozzle is below 170°C, without holding the G-code queue
- **AND** a print started since, or an operator fan command, keeps the fan where it set it

#### Scenario: Operator cancellation drops the bed and parks at the chute without homing
- **WHEN** `CANCEL_PRINT` parks the toolhead, on every supported printer
- **THEN** with Z homed in Klipper's toolhead, the bed first drops 20 mm, or less where Z's travel ends sooner
- **AND** with X and Y homed in Klipper's toolhead, the toolhead then moves to the waste chute by the printer's chute approach, within its rear limits, at the height the drop left it
- **AND** the park follows Klipper's homed axes, not the vendor's own homed flag, so a print resumed after a power loss, whose Z the vendor resume sets without homing, still drops and parks
- **AND** an axis that isn't homed isn't moved, so without Z homed the toolhead goes to the chute at its height, and without X and Y homed it stays where it is
- **AND** the park never homes, cuts, wipes, purges, or extrudes

#### Scenario: Operator cancellation ends probing in progress
- **WHEN** the operator cancels a print through Klipper's `pause_resume/cancel` endpoint, as Fluidd and Valve Oil UI do, while print start probes the bed, on QIDI's Klipper or Valve Oil's
- **THEN** the probing ends before its next probe touch, with an error, and `CANCEL_PRINT` runs
- **AND** the print stays recorded as cancelled, and the error that ended the probing does not run the error cancellation
- **AND** scripts started after the cancel, `CANCEL_PRINT` and the next print's mesh included, probe as before

#### Scenario: Error cancellation is motion-free
- **WHEN** Valve Oil error cancellation executes
- **THEN** heaters, fans, optional Box heat, pause state, and print state are cleaned up before base cancellation
- **AND** no parking, wiping, or other toolhead motion occurs

#### Scenario: Operator helpers remain guarded and available
- **WHEN** Valve Oil macros load
- **THEN** supported bed-screw, probe-accuracy, mapping-reset, and startup reporting helpers are available
- **AND** each helper validates required printer state and hardware bounds before acting

### Requirement: Any part-fan command ends the cancel cooldown
After a cancel starts its nozzle cooldown, any command that sets the part fan's speed, `M106`, `M107`, or `SET_FAN_SPEED FAN=cooling_fan` from the console, Fluidd, or Valve Oil UI, SHALL end the cooldown, so the cooldown no longer changes the fan. `M107` during the cancel's own print end SHALL still leave the fan at full.

#### Scenario: Fan slider during the cooldown
- **WHEN** an operator sets the part fan with a fan slider while the cancel cooldown holds it at full
- **THEN** the fan stays at the operator's speed after the nozzle cools below 170 °C

#### Scenario: Commands with no cooldown running
- **WHEN** a print sends part-fan commands and no cancel cooldown is active
- **THEN** the cooldown's state is not written

### Requirement: Paused prints cancel after the pause timeout
A paused print's idle timeout SHALL be the hours in the `vo_pause_timeout_hours` saved variable, or QIDI's 72 when it is absent or not a positive number. When that idle timeout runs out with the print still paused, the print SHALL be cancelled as Fluidd's cancel does.

#### Scenario: Pause sets the timeout
- **WHEN** `PAUSE` pauses a print, including a `PAUSE` that fails after pausing
- **THEN** Klipper's idle timeout becomes `vo_pause_timeout_hours` hours, or 72 hours
- **AND** a `PAUSE` while already paused leaves the timeout unchanged

#### Scenario: Timeout on a paused print
- **WHEN** the idle timeout runs out while the print is paused
- **THEN** after QIDI's idle G-code, the file print ends, `CANCEL_PRINT` runs, and the console says why
- **AND** if `CANCEL_PRINT` fails, the motion-free error cancellation ends the print instead

#### Scenario: Timeout without a paused print
- **WHEN** the idle timeout runs out with no paused print
- **THEN** only QIDI's idle G-code runs

#### Scenario: The idle G-code's message
- **WHEN** QIDI's idle G-code runs, paused or not
- **THEN** its `Pause Timeout: Turn off heaters` line instead says how many hours nothing ran and that the heaters and part fan are off, and `klippy.log` records it
- **AND** an idle G-code without QIDI's line is left as it is

### Requirement: Nozzle off after CLEAR_NOZZLE outside a print
QIDI's `CLEAR_NOZZLE` SHALL run unchanged. When it ends or fails while no print is running or paused and QIDI's main status is ready, the nozzle heater SHALL be turned off and the console SHALL say so.

#### Scenario: Run on its own
- **WHEN** `CLEAR_NOZZLE` is run from the console or a macro button with no print or calibration running
- **THEN** after QIDI's purge and wipe the nozzle heater is off instead of at 140 °C, also when `CLEAR_NOZZLE` stops with an error

#### Scenario: Print start, calibration, and prints
- **WHEN** `CLEAR_NOZZLE` runs in a print, a paused print, QIDI's print start, or QIDI's bed calibration
- **THEN** the nozzle stays at QIDI's 140 °C for what follows

### Requirement: A print resuming is shown
Klipper's status SHALL report a `RESUME` as resuming for as long as it runs, however it was sent, and no longer once it ends, also when it ends with an error. While a paused print resumes, Valve Oil UI SHALL show it resuming, with the nozzle heating to its target until it reaches it and the purge and wipe after, and SHALL NOT offer **Resume** again.

#### Scenario: Resume heats, purges, and prints
- **WHEN** `RESUME` runs on a paused print, from Valve Oil UI, Fluidd, or the touchscreen
- **THEN** Valve Oil UI's top bar says **Resuming** and the print card names the nozzle heating, then the purge and wipe, without the card changing size
- **AND** once Klipper reports the print printing, the print card shows it printing

#### Scenario: Resume that stops with an error
- **WHEN** `RESUME` stops with an error and the print stays paused
- **THEN** Valve Oil UI shows the print paused, with **Resume**

### Requirement: Continue from another slot after a Box runout
While a print is paused because a QIDI Box slot ran out, VO UI SHALL show which slot ran out, suggest a loaded slot holding the same filament, and let the operator continue the print from any loaded slot or after loading a new spool into the empty slot. Continuing SHALL be refused unless the print is paused for a Box slot runout and the chosen slot has filament.

#### Scenario: Continue from another slot
- **WHEN** an operator continues a print paused by a Box slot runout from another loaded slot
- **THEN** the slot loads, the print resumes feeding from it, VO UI shows it as the feeding slot, and later tool changes to that tool use it

#### Scenario: Refill the same slot
- **WHEN** the operator loads a new spool into the slot that ran out and continues from it
- **THEN** the print resumes feeding from that slot

#### Scenario: Load fails
- **WHEN** the chosen slot fails to load
- **THEN** the print stays paused and VO UI shows why

### Requirement: Firmware and vendor compatibility surfaces
Valve Oil's configuration SHALL preserve firmware-scoped peripheral ownership, stock integration names, and fan-failure safety while applying guarded hardware optimizations.

#### Scenario: Polar cooler ownership remains firmware-compatible
- **WHEN** firmware uses the direct polar-cooler output
- **THEN** Valve Oil pause and resume do not change its state or recreate removed smart-pin objects
- **AND** existing direct control remains available to approved start, cooling, end, and cancellation paths

#### Scenario: Hotend fan sampling preserves protection
- **WHEN** the supported hotend-fan baseline is installed
- **THEN** the guarded polling interval declared by the package retains sampling margin above measured fan speed
- **AND** fan output, RPM reporting, and zero-RPM shutdown behavior remain unchanged
- **AND** uninstall restores the owned firmware preimage while preserving user drift

#### Scenario: Electronics temperatures are exposed without modifying Fluidd
- **WHEN** Valve Oil configuration is installed
- **THEN** Moonraker and Fluidd receive temperature sensors named `AP_Board_SOC`, `Toolhead_MCU`, and `Mainboard_MCU`
- **AND** the AP-board sensor reads the Linux SoC thermal zone
- **AND** the toolhead sensor reads the THR MCU internal sensor
- **AND** the confirmed GD32F425 mainboard uses the datasheet's uncalibrated typical conversion instead of Klipper's incompatible STM32F407 calibration path
- **AND** the approximate mainboard sensor is observational and uses broad bounds so normal readings do not trigger a machine shutdown

#### Scenario: Stock integration surfaces remain intact
- **WHEN** Valve Oil configuration is installed
- **THEN** stock-named macros required by QIDI software remain available
- **AND** the active vendor Box stack and vendor command names are not redefined
- **AND** stock tool-selection macros and Box transport sections, including `T0`–`T15`, `[box485]`, and `[box2base]` where firmware provides them, are neither redefined nor retuned
- **AND** Valve Oil filament-change and unload paths invoke only commands the detected firmware registers
- **AND** `config/fluidd.cfg` and unproven externally consumed stock globals remain unmodified

### Requirement: Optional staggered print-start heating
Valve Oil's configuration SHALL provide a default-disabled print-start mode that orders requested heater warm-up as bed, chamber, then nozzle, applies a configurable non-negative dwell between active stages, and preserves the existing start entrypoint for previously installed slicer G-code.

#### Scenario: Default startup behavior remains compatible
- **WHEN** staggered heating is disabled or not configured
- **THEN** the established concurrent print-start heating behavior remains active
- **AND** target-bearing and prior no-argument start invocations both continue through homing and filament preparation without requiring a slicer profile migration

#### Scenario: Target-bearing start uses ordered heating
- **WHEN** staggered heating is enabled and the start entrypoint receives bed and chamber targets
- **THEN** the requested bed reaches its startup wait threshold and the configured dwell completes before requested chamber heating begins
- **AND** the requested chamber reaches its startup wait threshold and the configured dwell completes before nozzle heating begins
- **AND** the inter-stage dwell defaults to 10 seconds
- **AND** saved enablement and dwell overrides survive Valve Oil installer updates
- **AND** homing and subsequent print preparation retain their established probing-temperature and safety behavior

#### Scenario: Zero dwell retains ordered activation
- **WHEN** staggered heating is enabled and the inter-stage dwell is configured to zero
- **THEN** no fixed inter-stage delay is added
- **AND** each requested heater still reaches its startup wait threshold before the next heater is activated

#### Scenario: Prior slicer G-code uses active targets
- **WHEN** staggered heating is enabled and prior slicer G-code establishes bed and chamber targets before invoking the start entrypoint without temperature arguments
- **THEN** Valve Oil's start derives the requested stages from the active targets
- **AND** assumes ordered heater control without rejecting the prior invocation

#### Scenario: Unrequested heater stages are skipped
- **WHEN** staggered heating is enabled and the bed or chamber target is zero or its heater is unavailable
- **THEN** that stage is skipped without waiting
- **AND** the remaining requested stages retain bed-before-chamber-before-nozzle order

### Requirement: Operator-configurable QIDI Box feed motion
Valve Oil's configuration SHALL let operators set the QIDI Box hub push and park speeds, the load fast distance, fast and approach speeds, and acceleration, and the unload speeds and acceleration, in Klipper saved variables. Where QIDI's Box code loads and unloads in stages, as on the Max 4, the fast, approach, and unload settings SHALL also be settable per slot. It SHALL keep vendor motion when settings are absent, invalid, or unsupported. Hot phases and flow control SHALL remain vendor-owned.

#### Scenario: Absent settings keep vendor motion
- **WHEN** no feed-motion settings are saved
- **THEN** Box loads and unloads move exactly as the vendor firmware does

#### Scenario: A load pushes fast, then approaches the toolhead switch
- **WHEN** a valid feed-motion profile is saved
- **AND** a Box load runs, including a tool change during a print
- **THEN** the Box pushes the filament at the configured fast stage speeds for the effective fast distance, then at the configured approach speed until the toolhead filament switch trips
- **AND** the load can reach at least as far as the vendor load before giving up
- **AND** cutting, synced extruder motion, purge, wipe, retries, error reporting, RFID, feed assist, and status are unchanged

#### Scenario: An unload uses the configured speeds
- **WHEN** a valid feed-motion profile is saved
- **AND** a Box unload runs
- **THEN** the Box-only retract to the hub sensor uses the configured unload speeds and acceleration and the vendor distances

#### Scenario: The extruder retract before the Box unload is configurable
- **WHEN** an extruder retract length is saved
- **THEN** every slot's unload retracts the extruder by that length in its second extruder retract, at the vendor speed
- **AND** the first extruder retract is unchanged
- **AND** the length cannot be overridden per slot

#### Scenario: Slot overrides take precedence
- **WHEN** a setting is saved for one slot
- **THEN** that slot's loads or unloads use it in place of the global setting or vendor value
- **AND** other slots are unaffected
- **AND** clearing the override returns the slot to the global setting

#### Scenario: An invalid profile falls back as a whole
- **WHEN** a slot's saved settings and overrides, combined with vendor values for anything unset, include an out-of-range value or form a profile the vendor planner cannot run
- **THEN** that slot's whole load or unload profile uses vendor motion
- **AND** the operator is told which check failed

#### Scenario: The fast distance applies as set
- **WHEN** a fast distance within its bounds is saved
- **THEN** the next load's fast push covers that distance, including when it is longer than the vendor's

#### Scenario: Hub push and park speeds are configurable
- **WHEN** a hub push speed or park speed is saved
- **THEN** every slot's load pushes filament from the spool to the Box hub at that hub push speed, and every slot's unload moves it from the hub back to its parked position at that park speed
- **AND** neither can be overridden per slot

#### Scenario: Plus 5 single-move loads and unloads use the configured values
- **WHEN** QIDI's Plus 5 Box code (`01.01.02.01`) loads or unloads
- **THEN** its fast push to the toolhead sensor uses the configured fast distance, speed, and acceleration, its approach after that uses the configured approach speed, and its pull back to the hub uses the configured unload speed and acceleration, with QIDI's values for anything unset
- **AND** no setting can be overridden per slot, and a setting the Plus 5's Box code does not use is refused

#### Scenario: Unexpected vendor calls keep vendor motion
- **WHEN** QIDI's staged Box code lacks the load and unload methods, or a call's arguments don't match the traced shape or plausible values
- **THEN** feed-motion settings are not applied and vendor motion is unchanged

#### Scenario: Unrecognized Box code keeps vendor motion
- **WHEN** QIDI's `box_stepper.so` is not a build the integration lists
- **THEN** the integration wraps nothing, including the extruder retract length, and reports itself inactive with the build's hash

### Requirement: Published QIDI Box feed motion
The feed-motion integration SHALL publish its effective per-slot motion as Klipper printer-object status.

#### Scenario: Effective motion is published
- **WHEN** a client queries the feed-motion printer object
- **THEN** it reports whether the integration is active, the global settings, their bounds, and for each slot its overrides, the load and unload profile its next operation would use, and why a profile falls back to vendor motion

### Requirement: QIDI Box eject without an unneeded toolhead park
Valve Oil's configuration SHALL keep the toolhead still during a QIDI Box eject that the vendor runs as its eject step alone, and SHALL leave the rest of that eject and every other vendor Box flow unchanged.

#### Scenario: A Box-only eject leaves the toolhead alone
- **WHEN** the vendor runs an eject as its eject step alone, such as with the Box hub clear
- **THEN** the toolhead neither homes nor parks
- **AND** the slot retract, hotend-off, extruder-disable, and flow completion are unchanged

#### Scenario: An eject that unloads first keeps the vendor park
- **WHEN** the vendor heats or unloads before ejecting
- **THEN** the eject parks over the waste chute as the vendor eject does

#### Scenario: Other flows and unrecognized controllers are unchanged
- **WHEN** a Box load, unload, or other vendor flow runs, or QIDI's Box controller lacks the traced flow structure
- **THEN** its G-code runs unchanged

### Requirement: Unknown QIDI Box filament IDs do not shut Klipper down
Valve Oil's configuration SHALL let a QIDI Box load, unload, or swap proceed when a saved filament ID is missing from the vendor filament database, using QIDI PLA Basic (`QFA00`) temperatures for that ID as the vendor does for saved IDs that are not strings, and SHALL refuse an external-spool filament update whose filament and vendor the database does not know, as the vendor does for a Box slot.

#### Scenario: A saved filament ID the database doesn't know
- **WHEN** a Box operation compares the temperatures of a saved filament ID that is missing from the vendor filament database, such as `filament_slot16 = 'None'`
- **THEN** the operation proceeds with QIDI PLA Basic temperatures for that ID instead of shutting Klipper down
- **AND** the console names the ID and says to set the slot's filament

#### Scenario: Known filament IDs are unchanged
- **WHEN** both compared filament IDs are in the vendor filament database
- **THEN** the vendor temperature comparison runs unchanged

#### Scenario: An unknown external-spool filament is refused
- **WHEN** the external spool's filament is set to a filament and vendor missing from the vendor filament database
- **THEN** neither its filament nor its color is saved
- **AND** the console says the external spool filament was not changed and names the filament

#### Scenario: Known external-spool filaments and Box slots are unchanged
- **WHEN** the external spool's filament is set to a known filament, or a Box slot's filament is set
- **THEN** the vendor update runs unchanged

#### Scenario: Unrecognized controllers are unchanged
- **WHEN** QIDI's Box controller lacks the traced filament database or external spool adapter
- **THEN** the corresponding vendor behavior is unchanged

### Requirement: QIDI Box unload of hub filament with no recorded slot
Valve Oil's configuration SHALL record which QIDI Box slot's own motion brought filament to the Box hub sensor, so that record survives a Box disconnect or Klipper restart. When the vendor Box unload would refuse because filament is at the hub while `last_load_slot` is `slot16` or missing, it SHALL log the Box state to `klippy.log` and SHALL name the hub's slot only from that record or from the only slot holding filament, never by guessing among several.

#### Scenario: A slot motion brings filament to the hub
- **WHEN** a slot's own motion starts with the hub sensor clear and ends with filament at it, such as the automatic slot load on insertion or a load
- **THEN** that slot is saved as `vo_box_hub_slot`
- **AND** a slot motion that ends with the hub clear clears it

#### Scenario: The recorded slot still has filament
- **WHEN** the vendor Box unload would refuse with `无法识别到已进料耗材`, and the recorded slot's inlet sensor detects filament
- **THEN** that slot is saved as `last_load_slot` before the vendor unload runs, so the vendor unload retracts it and the flow continues
- **AND** the console names the slot

#### Scenario: Only one slot holds filament
- **WHEN** the vendor Box unload would refuse, nothing usable is recorded, and every slot inlet sensor reports, with exactly one detecting filament
- **THEN** that slot is saved as `last_load_slot` and the vendor unload retracts it

#### Scenario: The slot cannot be told
- **WHEN** the vendor Box unload would refuse and neither rule above names a slot
- **THEN** the vendor refusal and flow pause are unchanged
- **AND** the console explains how to save the slot as `last_load_slot` and continue with `FLOW_RETRY`, and lists the slots with filament
- **AND** when no print is running or paused, the hotend target is set to 0

#### Scenario: Other unloads and unrecognized controllers are unchanged
- **WHEN** the hub is clear, `last_load_slot` names a Box slot, the Box adapter is not the USB adapter, or QIDI's Box controller lacks the traced flow structure
- **THEN** the vendor unload runs unchanged

### Requirement: Manual QIDI Box slot jog
Valve Oil's configuration SHALL provide a console command that moves one USB QIDI Box slot's filament a requested distance toward the toolhead or back toward the spool regardless of the slot, hub, and toolhead sensors and of saved Box state, and SHALL refuse it while a print is printing or a vendor Box task is moving. It SHALL run while a print is paused and while a vendor Box task is paused at a failed step.

#### Scenario: An idle jog
- **WHEN** the printer is idle and the command names a configured slot, a distance, and optionally a speed
- **THEN** that slot's motor moves the distance, positive toward the toolhead, with the extruder still
- **AND** the motor is handed back to the vendor Box code afterwards, disabled again if it was disabled
- **AND** saved vendor Box state is unchanged and no runout pause runs

#### Scenario: A jog while the printer or Box is busy
- **WHEN** a print is printing, or a vendor Box task is running and not paused
- **THEN** the command refuses without moving the slot

#### Scenario: A jog while a print or a failed Box step is paused
- **WHEN** a print is paused, or a vendor Box task is paused at a failed step, such as an unload that stopped with filament caught
- **THEN** the slot moves as for an idle jog and the motor is handed back afterwards, so `RESUME` or `FLOW_RETRY` carries on from the sensors

#### Scenario: A jog of the slot auto-feed is set up on
- **WHEN** a slot move of this command, an RFID spool turn, or a stranded-filament pull-back moves the slot the vendor's auto-feed is set up on
- **THEN** auto-feed on that slot's Box is stopped and the slot's step clock reset before the move, so no feed steps the slot during it
- **AND** when the vendor had auto-feed armed on that slot, it is armed again afterwards with the vendor's last arguments for it, except after a stranded-filament pull-back, and saved vendor Box state is unchanged
- **AND** a move of another slot leaves auto-feed as it is

#### Scenario: A jog changes the hub sensor
- **WHEN** a jog starts with the hub sensor clear and ends with filament at it, or ends with it clear
- **THEN** the hub record updates as it does for the slot's own vendor motion

#### Scenario: The vendor takes the motor during a jog
- **WHEN** the vendor Box code takes the slot motor before the jog ends
- **THEN** the motor is left with the vendor code
- **AND** the console reports an error that says to run `FIRMWARE_RESTART` before using the Box

### Requirement: Filament cut with the nozzle cold
Valve Oil's configuration SHALL provide a console command that cuts the filament at the toolhead with Valve Oil's cutter sequence at any nozzle temperature, without changing the heater, and SHALL refuse it while a print is running or paused or a vendor Box task is running or paused. While the cut runs, Klipper's cold-extrusion check SHALL let extruder retracts through and SHALL still refuse extrusion below `min_extrude_temp`; outside the cut the check SHALL be unchanged.

#### Scenario: A cut with the nozzle cold
- **WHEN** the printer is idle and the nozzle is below `min_extrude_temp`
- **THEN** X and Y are homed first if either is not, then the cutter sequence runs, including its 4 mm extruder retract
- **AND** the acceleration and G-code state are restored afterwards, also when the cut ends with an error
- **AND** after the cut, extruder moves below `min_extrude_temp` are refused again

#### Scenario: Extrusion during a cold cut
- **WHEN** an extruder move that extrudes is queued during the cut with the nozzle below `min_extrude_temp`
- **THEN** it is refused as Klipper refuses cold extrusion

#### Scenario: A cut while the printer or Box is busy
- **WHEN** a print is running or paused, or a vendor Box task is running or paused at a failed step
- **THEN** the command refuses without moving, and the console says why

### Requirement: Cuts never stop at the cutter
Valve Oil's cut and the stock-named cutter macro SHALL let their post-cut retract through the cold-extrusion check as the cold-cut command does, wherever they run, and SHALL move the toolhead off the cutter when a cut ends with an error.

#### Scenario: Any cut with the nozzle cold
- **WHEN** Valve Oil's cut or the stock-named cutter macro runs, by hand, while a print is paused, in a filament change, or in a vendor Box flow, with the nozzle below `min_extrude_temp`
- **THEN** its post-cut retract passes the cold-extrusion check as during the cold-cut command, and extrusion below `min_extrude_temp` is still refused

#### Scenario: A cut that ends with an error
- **WHEN** a cut ends with an error after the toolhead reached the cutter, and Klipper is not shut down
- **THEN** the toolhead still moves off the cutter to the cut's normal exit position before the error is reported

### Requirement: QIDI Box unload and eject with the nozzle cold
Valve Oil's configuration SHALL run a Box slot's `UNLOAD_FILAMENT_CONTROL` and `EJECT_FILAMENT_CONTROL` without heating the hotend while no print is running or paused, with `COLD=1` or no `COLD`, when the vendor flow has only Box heat, cut, unload, and eject steps; `COLD=0` SHALL leave them unchanged. Cold extruder retracts SHALL pass as during a cold cut, and extrusion below `min_extrude_temp` SHALL still be refused.

#### Scenario: A cold unload or eject
- **WHEN** a Box slot's unload or eject runs with `COLD=1` or no `COLD`, no print is running or paused, and the nozzle is below `min_extrude_temp`
- **THEN** the vendor flow parks, cuts, retracts, and unloads or ejects without any `M109`, and finishes with the hotend off and without the vendor's post-heat dwell and wipe
- **AND** afterwards extruder moves below `min_extrude_temp` are refused again

#### Scenario: Retrying a cold flow
- **WHEN** a cold flow pauses at a failed step and `FLOW_RETRY` runs
- **THEN** the step reruns cold, without heating

#### Scenario: A flow with other steps
- **WHEN** the vendor chooses a flow with steps other than Box heat, cut, unload, and eject, such as an external-spool unload
- **THEN** the flow runs and heats as the vendor's does, and with `COLD=1` the console says why it heats

#### Scenario: A heated unload or eject
- **WHEN** a Box unload or eject runs with `COLD=0`, during a print, for the external spool, or without `vo_cold_cut`, and gives no `COLD=1`
- **THEN** the vendor flow runs and heats as the vendor's does

#### Scenario: Cold during a print
- **WHEN** `COLD=1` is given while a print is running or paused
- **THEN** the command refuses without moving, and the console says why

### Requirement: QIDI Box chute wipes cool the nozzle
Valve Oil's configuration SHALL run the part fan at full speed from the first of QIDI's Box chute wipes, `DROP_TRASH` and `WIPE_NOZZLE_DROP`, in a Box flow or tool change until that flow or tool change ends, and SHALL then put the part fan back to its speed from before the first wipe.

#### Scenario: Wipes after a load or unload
- **WHEN** QIDI's Box code wipes the nozzle at the chute after a load's purge or at the end of an unload that heated
- **THEN** the part fan runs at full speed from the first wipe through the dwells, chute moves, and later wipes until the flow ends
- **AND** afterwards it returns to the speed it had before the first wipe, off outside a print

#### Scenario: Cooling the nozzle after a flow between prints
- **WHEN** such a flow ends while no print is running or paused, with the nozzle heater off and the nozzle at 170 °C or hotter
- **THEN** the part fan stays at full speed until the nozzle is below 170 °C and then returns to its earlier speed, without holding up later commands, prints, or Box flows
- **AND** heating the nozzle or starting a print returns it at once, and a part fan speed set by anything else is kept

#### Scenario: Purge and wipe reported apart
- **WHEN** QIDI's Box wipe step runs
- **THEN** Valve Oil's status reports whether a chute wipe has started in the running flow, so Valve Oil UI and Fluidd show the purge before the wipe and the wipe after

#### Scenario: A wipe on its own
- **WHEN** a chute wipe runs outside a Box flow or tool change
- **THEN** the part fan runs at full speed during the wipe and returns to its earlier speed when it ends

### Requirement: QIDI Box flow stop
Valve Oil's configuration SHALL let a vendor Box flow stop, from `FLOW_STOP` or the vendor's flow-stop endpoint, end the flow and return without blocking later G-code, SHALL turn the hotend off after stopping a flow only when no print is running or paused, and SHALL leave `FLOW_RETRY` unchanged. A vendor Box flow step that raises an error instead of failing SHALL leave the flow paused on that step, as a failed step does, so `FLOW_RETRY` and `FLOW_STOP` apply.

#### Scenario: Stopping a paused flow while idle
- **WHEN** `FLOW_STOP` runs while a vendor Box flow is paused at a failed step and no print is running or paused
- **THEN** the flow ends, the command returns, and later commands run
- **AND** the hotend target is set to 0 and the console says the flow stopped and the heater is off

#### Scenario: Stopping a flow during a print
- **WHEN** a vendor Box flow is stopped while a print is running or paused
- **THEN** the flow ends and the command returns
- **AND** the hotend target is unchanged and the console says the nozzle stays hot for the print

#### Scenario: Stopping with no flow
- **WHEN** `FLOW_STOP` runs with no vendor Box flow running or paused
- **THEN** nothing changes and the console says there is nothing to stop

#### Scenario: Stopping from the vendor endpoint
- **WHEN** the vendor flow-stop endpoint stops a flow
- **THEN** its G-code waits for any running G-code command as the vendor stop does, and the heater rule above applies

#### Scenario: A step raises an error
- **WHEN** a vendor Box flow step raises an error, such as `Communication timeout during homing` from a Box motor move
- **THEN** the flow is paused on that step with the hotend target unchanged, the console says `Step <step> failed. Pausing flow.`, and the error still reaches the command that ran the flow
- **AND** `FLOW_RETRY` reruns the step and `FLOW_STOP` ends the flow as for any paused flow

### Requirement: QIDI Box filament stranded between the hub and the toolhead
When the USB Box hub sensor detects filament, the toolhead filament sensor does not, and no print is running or paused, Valve Oil configuration SHALL make `UNLOAD_FILAMENT_CONTROL` and `EJECT_FILAMENT_CONTROL` of the hub's slot pull that slot's filament back until the hub sensor clears, without heating the hotend and after stopping a paused vendor Box flow. Whenever neither the vendor command nor this recovery would move filament, the console SHALL say why.

#### Scenario: Naming the hub's slot
- **WHEN** an unload or eject runs in that state
- **THEN** the hub's slot is the recorded hub slot or `last_load_slot`, or else the only slot holding filament, each only while that slot's inlet detects filament, never a guess among several

#### Scenario: Unload of the stranded slot
- **WHEN** the operator unloads the hub's slot in that state
- **THEN** the slot retracts until the hub sensor clears, then far enough to park the filament in the Box, as the vendor's slot unload does
- **AND** `last_load_slot` becomes `slot16` if it named that slot, the slot's vendor state becomes loaded-in-Box, the hub record clears, and the console says the slot was unloaded

#### Scenario: Eject of the stranded slot
- **WHEN** the operator ejects the hub's slot in that state
- **THEN** the slot retracts until the hub sensor clears, then the vendor eject runs as its eject step alone

#### Scenario: The slot cannot be told, or another slot is requested
- **WHEN** the rules name no slot, name two different slots, or name a slot other than the requested one
- **THEN** nothing moves and the console gives the reason, the slots with filament or the slot to unload first, and how to proceed
- **AND** a paused vendor Box flow is stopped as `FLOW_STOP` would

#### Scenario: The hub filament is not the slot's
- **WHEN** the slot's inlet sensor clears before the hub sensor does, or the hub sensor still detects filament after 1500 mm
- **THEN** the retraction stops, saved slot state is unchanged, and the console reports an error that says to remove the filament by hand

#### Scenario: Unload with nothing past the hub
- **WHEN** a slot is unloaded with the hub and toolhead sensors both clear
- **THEN** nothing moves, instead of the vendor flow that runs no steps and parks the toolhead, and the console says the filament is already in the Box
- **AND** with no print running or paused, a paused vendor Box flow is stopped as `FLOW_STOP` would

#### Scenario: Prints, loaded toolheads, and unrecognized controllers are unchanged
- **WHEN** a print is running or paused, the toolhead sensor detects filament, a vendor Box flow is running, the Box adapter is not the USB adapter, or QIDI's Box controller lacks the traced flow structure
- **THEN** the vendor command runs unchanged, except that an unload with nothing past the hub does not run, as above, and an unload of stranded filament during a print does not run and the console says to resume or cancel the print first

### Requirement: External spool unload with a QIDI Box attached
With a USB Box attached, when the toolhead filament sensor detects filament, the Box hub sensor does not, no print is running or paused, and no vendor Box flow is running, Valve Oil's configuration SHALL make `UNLOAD_FILAMENT_CONTROL SLOT=16` unload the external spool through the vendor's external-spool unload, even when `last_load_slot` names a Box slot. Fluidd's and Valve Oil UI's Box cards SHALL offer the external spool's Unload in exactly that state.

#### Scenario: The vendor still records a Box slot as loaded
- **WHEN** the external spool is unloaded in that state and `last_load_slot` names a Box slot
- **THEN** `last_load_slot` becomes `slot16` before the vendor's unload decision, the console says the filament is the external spool's, and the vendor's external-spool unload heats, cuts, and pulls the filament back

#### Scenario: Other states are unchanged
- **WHEN** the hub sensor detects filament or reports nothing, the toolhead sensor detects nothing, a print is running or paused, a vendor flow is running, or the Box adapter is not the USB adapter
- **THEN** `last_load_slot` is unchanged and the vendor command runs as before
- **AND** the Box cards offer no external spool Unload while a Box is attached

### Requirement: QIDI Box tool change only during a print
Valve Oil's configuration SHALL run the vendor tool change, `T_MANAGER` as called by `T0`–`T15`, only while a print is running or paused. Otherwise it SHALL move nothing and the console SHALL say how to load a slot instead. During a print, a vendor tool-change step that raises an error instead of failing SHALL pause the tool-change flow on that step and pause the print, as a failed step does, unless Klipper has shut down.

#### Scenario: Tool change outside a print
- **WHEN** `T<n>` or `T_MANAGER T=<n>` runs with no print running or paused
- **THEN** no vendor Box flow starts, no heater target changes, and the console names the tool and says to use the QIDI Box card's Load or `LOAD_FILAMENT_CONTROL SLOT=<n>`

#### Scenario: Tool change during a print
- **WHEN** `T<n>` runs while a print is running or paused
- **THEN** the vendor tool change runs unchanged

#### Scenario: A tool-change step raises during a print
- **WHEN** a step of the vendor tool change raises an error during a print, such as `Communication timeout during homing` from a Box motor move, and Klipper has not shut down
- **THEN** the print pauses instead of ending, the tool-change flow is paused on that step, and the console names the tool, the step, and the error
- **AND** `RESUME` runs the vendor's resume, which finishes the tool change before printing continues

#### Scenario: The vendor tool change fails after a slot runs out
- **WHEN** the vendor tool change raises its `'loaded_stepper'` `AttributeError` after the loaded slot ran out, with `last_load_slot` naming a Box slot
- **THEN** the print pauses as above, and the console names the slot that ran out, says `RESUME` loads the new tool's slot, and says to put filament in the slot that ran out before the print needs it again

### Requirement: QIDI Box unload with filament caught at the toolhead
Valve Oil's configuration SHALL let the extruder pull at most 20 mm past a vendor unload's pull-back, its first two extruder pulls, while the toolhead sensor detects filament. When the vendor asks for another pull with the sensor still detecting filament, the unload SHALL stop before the Box pulls, with an error that names the slot, says how far the extruder pulled, and says why it stopped.

#### Scenario: The sensor clears within two pulls
- **WHEN** the toolhead sensor clears during the pull-back or within 20 mm past it
- **THEN** the vendor unload carries on unchanged, and the Box pulls the filament back

#### Scenario: Filament caught at the toolhead outside a tool change
- **WHEN** the sensor still detects filament 20 mm past the pull-back, in an unload that is not a print's tool change
- **THEN** no further extruder pull or Box pull runs, a vendor Box flow is paused on its unload step, and the console reports the error and says that `FLOW_RETRY` retries the unload and `FLOW_STOP` ends it
- **AND** before the error, the slot is untied from the extruder and its motor switched off in Klipper with the vendor's own methods, as the vendor's unload does after its pull-back and on its own failure
- **AND** when the extruder moved for the pulls, the error says something at the toolhead or in the Box holds the filament and to free it
- **AND** once the filament is free, `FLOW_RETRY` unloads it

#### Scenario: Filament caught at the toolhead in a tool change
- **WHEN** the same happens during a print's tool change
- **THEN** the print pauses as for a tool-change step that raises, and the console says `RESUME` tries the tool change again

#### Scenario: Klipper did not move the extruder
- **WHEN** the unload stops this way and the toolhead's extruder position moved less than half of the pulls asked for
- **THEN** the error says Klipper didn't move the extruder for the pull-back, and names the cancelled part when the print is inside one, instead of saying something holds the filament

#### Scenario: Every unload from the toolhead is logged
- **WHEN** a vendor unload from the toolhead ends, however it ends
- **THEN** `klippy.log` records the toolhead and hub sensors before and after it, how far the extruder was asked to pull and how far it moved, how far Klipper moved the slot's motor during the pulls, the feeds the Boxes started since the last unload from the toolhead and during this one, the buffer switch's last state, and where the toolhead sensor cleared

#### Scenario: Box code with other pulls
- **WHEN** the vendor Box code pulls past the pull-back in steps other than 10 mm, or at another speed
- **THEN** the unload stops once those pulls reach 20 mm with the sensor still detecting filament, the same as with 10 mm pulls

### Requirement: QIDI Box slot step clock before an unload's pull-back
Valve Oil's configuration SHALL reset a Box slot motor's step clock, as a homing move does, after the vendor unload from the toolhead has stopped auto-feed and before it ties the slot to the extruder for the pull-back, with all moves finished and auto-feed stopped on the Box that drives that slot, wherever the vendor Box code has auto-feed and that unload path.

#### Scenario: Auto-feed left the slot's step clock off
- **WHEN** print start re-armed auto-feed while a feed was running, so the Box kept a step clock for the slot that is off from Klipper's
- **THEN** the next unload from the toolhead moves the slot motor with the extruder from its first pull-back step, and the toolhead sensor clears as it does after a fresh load

#### Scenario: Every unload from the toolhead
- **WHEN** a vendor unload from the toolhead ties a slot to the extruder
- **THEN** the reset happens once, before the first pull-back, and `klippy.log` says so, and the vendor's tie to the extruder and pull-backs then run unchanged

#### Scenario: A feed running or just ended when the unload starts
- **WHEN** the slot's Box is feeding it, is in the moments after a feed with the buffer still asking for one, or has auto-feed set up on the other Box's slot by the vendor code last
- **THEN** that Box is told the buffer wants no feed and its auto-feed is aborted twice, waiting after each abort for a stopped feed's step clock to be put back, so no feed steps the slot when it is tied to the extruder and its step clock is Klipper's
- **AND** the vendor's record of the buffer switch is left as the switch set it, so the vendor's next arm of auto-feed sends that state

### Requirement: QIDI Box auto-feed arms stop a running feed first
Valve Oil's configuration SHALL stop auto-feed on the Box that drives a slot, as for an unload's step clock reset, before each vendor arm of auto-feed on that slot (`box_autofeed.auto_start`), and SHALL then run the vendor's arm unchanged, wherever the vendor Box code has auto-feed. It SHALL call whatever was installed on that method before it. Where Klipper cannot wait, such as outside Klipper's main thread, the vendor's arm SHALL run unchanged and `klippy.log` SHALL say so.

#### Scenario: Print start re-arms auto-feed during a feed
- **WHEN** the vendor arms auto-feed on a slot while its Box is feeding it, or in the moments after a feed
- **THEN** the feed is stopped and the slot's step clock put back first, the slot's step clock stays Klipper's, and auto-feed is armed on the slot with the buffer switch's state
- **AND** when Valve Oil's Box watcher had a feed running, `klippy.log` says the feed was stopped first

### Requirement: Filament changes and pauses move inside cancelled parts
Valve Oil's configuration SHALL let moves through Klipper's object exclusion during a print from `TOOL_CHANGE_START` to `TOOL_CHANGE_END`, while the vendor tool change `T_MANAGER` runs, and while the print is paused, on every printer and whatever slicer wrote the file. A cancelled part's own lines outside those times SHALL still be dropped.

#### Scenario: Filament change inside a cancelled part
- **WHEN** a print reaches `TOOL_CHANGE_START` while inside a cancelled part, after the slicer's lift was dropped
- **THEN** before any other move, the nozzle moves straight up to the G-code's height at its position, and the cut, the extruder's pull-back and load, and the purge and wipe all move the toolhead and extruder
- **AND** after `TOOL_CHANGE_END`, the cancelled part's lines are dropped and the next part prints where the G-code puts it

#### Scenario: Paused inside a cancelled part
- **WHEN** the print is paused while inside a cancelled part
- **THEN** the pause's moves, from the pause's start, and any moves or extrusion made while paused move the toolhead and extruder, so the pause parks at the chute as it does outside a cancelled part
- **AND** once the print runs again, the cancelled part's lines are dropped

#### Scenario: A filament change that never ends
- **WHEN** `TOOL_CHANGE_START` is not followed by `TOOL_CHANGE_END` before the next `EXCLUDE_OBJECT_START` or `EXCLUDE_OBJECT_END`, or before the print file is reset
- **THEN** the filament change ends there, and the cancelled part's lines after it are dropped

### Requirement: Power-loss resume keeps cancelled parts skipped
When parts were cancelled before a power loss, optimized configuration SHALL, after the vendor power-loss resume puts the toolhead back, start the part the print file restarts inside, from the last part label before that point, on every printer. A cancelled part's lines SHALL be dropped from the first, and a restart inside a filament change SHALL move as a filament change inside a cancelled part does. A vendor resume that differs from the version this was written for SHALL run unchanged.

#### Scenario: Power lost inside a cancelled part
- **WHEN** power is lost while the print is inside a cancelled part and the vendor resume restarts the file inside it
- **THEN** none of the cancelled part's lines move the toolhead or extruder, and the next part prints where the G-code puts it

#### Scenario: Power lost during a filament change inside a cancelled part
- **WHEN** the vendor resume restarts the file between `TOOL_CHANGE_START` and `TOOL_CHANGE_END` inside a cancelled part
- **THEN** the toolhead lifts and goes to the chute before the rest of the filament change, which moves the toolhead and extruder, and the cancelled part's lines after `TOOL_CHANGE_END` are dropped

### Requirement: Spoolman spools follow the loaded QIDI Box slot
Valve Oil's configuration SHALL keep an operator-assigned Spoolman spool for each QIDI Box slot and the external spool, SHALL keep each spool in at most one slot, and SHALL make the loaded slot's spool Moonraker's active spool whenever the slot recorded as loaded changes.

#### Scenario: A slot is loaded
- **WHEN** at least one slot or tag has a spool and the slot recorded as loaded changes
- **THEN** that slot's spool becomes the active spool, or no spool is active when that slot has none
- **AND** the external spool's spool applies when no Box slot is loaded or the Box is disabled

#### Scenario: No slot spools are assigned
- **WHEN** no slot and no tag has a spool
- **THEN** the active spool is never changed, and tag reads print nothing to the console

#### Scenario: Moonraker is unavailable
- **WHEN** Moonraker is not connected or has no Spoolman section
- **THEN** the change is applied once Moonraker accepts it, without console errors

#### Scenario: Assigning spools
- **WHEN** the operator runs `VO_SPOOLMAN_SLOT` with a slot number and spool ID, with only a spool ID, or with `RESET=1`
- **THEN** the named slot, the loaded slot, or every slot is assigned or cleared, the assignment is saved, and the active spool is updated immediately
- **AND** a spool assigned to a slot leaves any other slot, and `RESET=1` also forgets every tag's spool
- **AND** without parameters the command lists the assignments and the loaded slot, and names a missing Moonraker Spoolman connection

### Requirement: Spoolman spools follow spool tags
On USB Boxes running the Valve Oil Box firmware, a spool assigned to a slot SHALL become the spool of the tag last read in that slot, a tag read in a slot SHALL give the slot that tag's spool, and tags SHALL be told apart by their UIDs without the UIDs being recorded.

#### Scenario: A tagged spool is inserted
- **WHEN** QIDI's read of a slot accepts a tag that has a spool
- **THEN** that spool becomes the slot's spool and leaves any other slot

#### Scenario: A spool with a new tag replaces a slot's spool
- **WHEN** QIDI's read of a slot accepts a tag that has no spool, while any slot or tag has one
- **THEN** the slot's spool is cleared so the spool it held is not charged, the console says how to choose one, and Valve Oil UI lists the slot as needing a spool until one is given

#### Scenario: A read finds no tag
- **WHEN** QIDI's read of a slot ends without accepting a tag, or its two confirming reads came from different tags
- **THEN** no slot's spool changes

### Requirement: QIDI Box processor temperature
Valve Oil's configuration SHALL provide a temperature sensor named `BoxN_MCU` for the processor of each USB QIDI Box Klipper is configured with, numbered as that Box's MCU, and none when no Box is configured. These sensors SHALL set no temperature limits.

#### Scenario: One sensor per configured Box
- **WHEN** Klipper starts with zero to four USB Boxes configured
- **THEN** Fluidd's temperature card and graph show one `BoxN_MCU` sensor for each of them and no others

#### Scenario: A Box processor temperature never stops a print
- **WHEN** a Box processor temperature reads unusually high or low
- **THEN** the reading is reported and no shutdown or print error results from it

### Requirement: Optional QIDI Box link monitor evidence
The optional QIDI Box link monitor SHALL stay inert until its saved variable enables it. While enabled, it SHALL record each Box's reset reason labeled with the Box that reported it, link counters and print, heater, and Box processor temperature context for up to four Boxes, and, at the first link-failure line in `klippy.log`, each Box's recent sent and received messages with their times together with the kernel USB lines.

#### Scenario: Reset reasons name the reporting Box
- **WHEN** the monitor is enabled on a printer with two or more Boxes and Klipper connects
- **THEN** each Box's reset reason is recorded under that Box's name

#### Scenario: A link failure records what preceded it
- **WHEN** the monitor is enabled and `klippy.log` reports `Got EOF when reading from device`, `Timeout with MCU`, or `shutdown:`
- **THEN** the monitor log gains, once per Klipper connection, each Box's recent message history with host times, a clock reference for aligning them with kernel times, and the recent kernel USB lines

#### Scenario: Disabled monitor records nothing
- **WHEN** the monitor's saved variable is absent or false
- **THEN** no monitor log is written and printing is unaffected

### Requirement: X/Y top speed within each motor's limit
On the Max 4, the toolhead top speed SHALL keep every CoreXY motor at or below 800 mm/s of belt in any direction: `max_velocity`, Z tilt `speed`, and bed mesh `speed` SHALL be at most 565 mm/s, Valve Oil macros and guarded speed patches SHALL not move X/Y faster than that, and `SET_VELOCITY_LIMIT VELOCITY=` SHALL not raise the limit above the configured `max_velocity`.

#### Scenario: Top speed and probing travel are capped
- **WHEN** install or update finds `max_velocity` at QIDI's 800, Z tilt or bed mesh `speed` at QIDI's 150 or this project's earlier 600, or any of them above 565, including an operator's own value
- **THEN** each becomes 565
- **AND** uninstall restores the value each had before install

#### Scenario: Lower operator speeds are kept
- **WHEN** an operator's `max_velocity`, Z tilt `speed`, or bed mesh `speed` is at or below 565 and differs from QIDI's and this project's values
- **THEN** install and update leave it unchanged

#### Scenario: A higher velocity request is lowered
- **WHEN** a slicer, macro, or console command sets `SET_VELOCITY_LIMIT VELOCITY=` above the configured `max_velocity`, including through QIDI's `M203`
- **THEN** the limit becomes the configured `max_velocity` and the console says so
- **AND** a request at or below it, and requests that set only acceleration or corner velocity, are applied unchanged

### Requirement: X/Y step-loss monitor
The X/Y step-loss monitor SHALL be on unless its saved variable turns it off, and SHALL stay inert on printers without QIDI's closed-loop X/Y drivers. While on, it SHALL report an X or Y motor slip from the drivers' position error, measured against a baseline taken after each home, and SHALL send the drivers nothing but the position-error query. Correcting Klipper's position for a slip SHALL stay off until its own saved variable enables it.

#### Scenario: Only position-error queries, one at a time
- **WHEN** the monitor is on and X and Y are homed with their motors on, outside homing and driver firmware upgrades
- **THEN** it sends each driver only the position-error query, through QIDI's closed-loop interface queue, with at most one of its requests outstanding
- **AND** it takes each motor's baseline from a read at rest after every X/Y home, after `RESET_MOTOR_POSITION_ERROR`, and after every cutter strike

#### Scenario: Slip during a print
- **WHEN** the monitor is on during a print, after print start, with recovery off, and a motor's position error is at least three quarters of an electrical cycle (768 of 1024 counts) from its baseline on two consecutive reads
- **THEN** the print pauses
- **AND** the console and Fluidd's warning banner name the motor and the slip in whole electrical cycles and millimeters of belt
- **AND** the warning stays until X and Y have both been homed since the slip

#### Scenario: Slip during print start
- **WHEN** the same slip occurs while QIDI's print status is `print_start`
- **THEN** the print is cancelled at once, breaking any heater wait, as Fluidd's cancel does, instead of pausing after the rest of the start sequence

#### Scenario: Recovery corrects the position once per print
- **WHEN** recovery is enabled and the same slip occurs during a print after print start, for the first time in that print
- **THEN** the nozzle retracts and lifts, and once the toolhead has stopped and each motor has answered twice more, Klipper's X/Y position moves by the net slip, taking each motor's slip as whole electrical cycles behind in the direction a +X move turns it, with `stepper_x` driving X+Y and `stepper_y` X−Y
- **AND** the toolhead returns to where the print's next move starts, lowers, and the print continues, and the warning clears
- **AND** a later slip in the same print, a slip while correcting, or motors that don't answer within 5 seconds pause the print instead, with the position left uncorrected when it couldn't be corrected

#### Scenario: Slip outside a print
- **WHEN** the same slip occurs with no print running
- **THEN** the console and warning banner report it and nothing pauses

#### Scenario: Motion, single spikes, and homing offsets are not slips
- **WHEN** a motor's position error swings during motion and returns, exceeds the threshold on a single read, or takes a new whole-cycle offset from an X/Y home or `RESET_MOTOR_POSITION_ERROR`
- **THEN** no slip is reported and the print continues

#### Scenario: A cutter strike is not a slip
- **WHEN** `_VO_CUTTER_STRIKE` presses the cutter, by hand, in a filament change, or in a QIDI Box flow
- **THEN** the monitor sends no query from the strike's start until 0.25 s after the print time its last queued move ends, including the move off the cutter, also when the strike fails
- **AND** it drops each motor's baseline and takes a new one from a read at rest afterwards, so a whole-cycle offset the strike leaves is not reported as a slip

#### Scenario: Disabled or unsupported monitor sends nothing
- **WHEN** the saved variable is false, X or Y is not homed, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the monitor sends nothing to the drivers

### Requirement: X/Y homes keep the bed mesh
Valve Oil's homing SHALL clear the active bed mesh only for a home that includes Z, on every printer, so a paused print whose X and Y are homed resumes on the mesh it started with.

#### Scenario: X and Y homed without Z
- **WHEN** X, Y, or both are homed without Z
- **THEN** the active bed mesh stays loaded

#### Scenario: A home that includes Z
- **WHEN** a home includes Z
- **THEN** the active bed mesh is cleared before homing

### Requirement: X/Y homing guard
On printers with QIDI's closed-loop X/Y drivers, the X/Y homing guard SHALL stop an X or Y homing touch whose motor falls behind before its driver reports the end of the axis, and QIDI's closed-loop homing SHALL back off and touch again, homing X first when Y is stopped twice. The guard SHALL be on unless its saved variable turns it off, and during a homing move SHALL send only the position-error query, and only to the other X/Y motor's driver.

#### Scenario: Touches are no longer than the axis
- **WHEN** a closed-loop X or Y touch starts
- **THEN** it drives no further than the axis range (`position_max` minus `position_min`) and 6 mm, whether or not the guard is on
- **AND** a touch after a back-off may drive that far too, so a touch the driver ended away from the frame is followed by one that reaches it

#### Scenario: Blocked touch is stopped and retried
- **WHEN** the guard is on and, during an X or Y homing move, the other X/Y motor's position error is at least 8 electrical cycles (8192 counts) from its first read in that move
- **THEN** the guard triggers the move's endstop trsync from the host, so the mainboard stops the motors at once
- **AND** homing takes the toolhead to be at the end of that axis, backs off by `homing_retract_dist`, arms the driver again, and repeats the touch
- **AND** the console says the touch was stopped, how far the motor fell behind, and that the axis is homing again

#### Scenario: Second blocked Y touch homes X first
- **WHEN** the repeated Y touch is stopped the same way and X has not homed during this Y home
- **THEN** homing backs off Y by `homing_retract_dist`, homes X, and repeats the Y touch with X at its homed position
- **AND** the console says X homes before Y homes again

#### Scenario: Blocked touches that recovery did not clear fail homing
- **WHEN** the repeated X touch is stopped the same way, the Y touch after X homed is stopped, or a repeated Y touch is stopped after X homed during this Y home
- **THEN** homing fails with an error that names the axis, says it happened twice or again after homing X, and asks to check for obstructions and belt tension

#### Scenario: Failed touch leaves the drivers in working mode
- **WHEN** a closed-loop X or Y touch, or arming the drivers for it, raises an error, whether from the guard, a missing trigger, or anything else
- **THEN** homing runs QIDI's recover script (`SET_HOMING_STATE` 2 and `SET_HOMING_MODE` 2 on both X/Y drivers) before the error propagates
- **AND** an error from the recover script is logged and the touch's own error is the one reported
- **AND** a touch that succeeds runs the recover script once, as QIDI's homing does

#### Scenario: Drivers stop answering during a touch
- **WHEN** the guard is on and two position-error queries in a row go unanswered during an X or Y homing move
- **THEN** the guard triggers the move's endstop trsync from the host
- **AND** homing fails at once, without another touch, with an error saying the motor drivers stopped answering

#### Scenario: Touch ending normally
- **WHEN** the driver ends an X or Y homing move before the motor falls 8 cycles behind
- **THEN** the guard changes nothing about homing
- **AND** `klippy.log` gets one line for the move with the number of reads, unanswered requests, the time to the first reply, the first reading, and the largest deviation in counts and millimeters of belt

#### Scenario: Guard off or unsupported
- **WHEN** the saved variable `vo_homing_guard` is false, the move homes Z or probes, or the printer has no QIDI closed-loop X/Y drivers
- **THEN** the guard sends the drivers nothing and homing behaves as without it

#### Scenario: Motor firmware upgrade starts during a touch
- **WHEN** QIDI's `cl_interface` reports a closed-loop motor firmware upgrade in progress (`is_any_upgrading()`) as an X or Y homing move starts, or before any position-error query during the move
- **THEN** the guard sends the drivers nothing more during that move and doesn't stop it for unanswered queries
- **AND** `klippy.log` gets one line for the move saying the guard isn't watching it because a motor upgrade is running

### Requirement: X/Y homing arm check
On printers with QIDI's closed-loop X/Y drivers, while the X/Y homing guard is on, an X or Y homing touch SHALL start only once the drivers have confirmed QIDI's arm frames, asking the homing driver only while the toolhead is at rest.

#### Scenario: Touch starts once the drivers are armed
- **WHEN** the guard is on and QIDI's homing arms the drivers for an X or Y touch (`SET_HOMING_STATE` 1 on both X/Y drivers, `SET_HOMING_MODE` 1 on the homing driver)
- **THEN** the touch starts only after both drivers have acknowledged the homing state and the homing driver has acknowledged the homing mode
- **AND** on driver firmware `03.01.10.15`, only after the homing driver reports its end-of-axis detector armed and started since the arm, with no detection since
- **AND** a homing driver still armed from an earlier touch is disarmed (`SET_HOMING_MODE` 2) before the arm
- **AND** `klippy.log` gets one line saying the axis was armed and how long the drivers took to reply

#### Scenario: Drivers don't confirm the arm
- **WHEN** that confirmation doesn't come within the wait
- **THEN** homing arms once more and the console says the driver didn't confirm homing mode and is being armed again
- **AND** when the second arm isn't confirmed either, homing fails before the toolhead moves, with an error that names the axis and what was missing and asks to check the motor cables

#### Scenario: Motor firmware upgrade running at the arm
- **WHEN** QIDI's `cl_interface` reports a closed-loop motor firmware upgrade in progress as QIDI's homing arms the drivers for an X or Y touch
- **THEN** homing fails before the toolhead moves, with an error saying a motor firmware upgrade is running

### Requirement: QIDI RS-485 device evidence
Valve Oil's configuration SHALL detect QIDI RS-485 Boxes, buffers, and racks without changing how QIDI's code talks to them. Once detected, it SHALL record RS-485 frames in both directions, QIDI's RS-485 log lines, and status changes outside `klippy.log`, keep a shareable report current, and ask once per Klipper start for an issue. Chip ids and USB serial numbers SHALL be salted hashes. `VO_RS_BOX_REPORT` SHALL write the report on demand.

#### Scenario: Printer without RS-485 hardware
- **WHEN** no RS-485 adapter, device, or non-Klipper USB serial adapter is present
- **THEN** no RS-485 log, report, or salt file is written unless `VO_RS_BOX_REPORT` runs
- **AND** QIDI's code retries its missing adapter every 30 s instead of every 2 s, and detection runs every minute instead of every 10 s, until RS-485 hardware is seen

#### Scenario: RS-485 hardware is attached
- **WHEN** QIDI's RS-485 code opens its adapter, an RS-485 device registers or sends traffic, or a non-Klipper USB serial adapter appears
- **THEN** every frame in both directions is recorded with its time, address, command, and payload, identical repeats are counted rather than repeated, and the console asks once for an issue with the report and log

#### Scenario: Only saved RS-485 Box ids or leases
- **WHEN** saved variables hold RS-485 Box ids or address leases and nothing else points to RS-485 hardware
- **THEN** nothing is recorded and the console asks for nothing, and a report written by `VO_RS_BOX_REPORT` lists them with the ids as salted hashes

### Requirement: RS-485 report keeps Klipper's main loop free
Keeping the RS-485 report current SHALL hold Klipper's main loop only to read the printer's state. Hashing QIDI's modules, reading the kernel log, and writing the report SHALL happen outside it, and the hashes and kernel log SHALL be read again only when the modules or the USB serial devices change.

#### Scenario: Report rewritten while recording
- **WHEN** RS-485 hardware is being recorded and the report is due
- **THEN** Klipper's main loop reads the printer's state and moves on, and the report file is written without holding it
- **AND** `VO_RS_BOX_REPORT`, and the report at shutdown, read the kernel log again and are written before they return

### Requirement: QIDI RS-485 code stays off Klipper MCU ports
Valve Oil's configuration SHALL keep QIDI's RS-485 code from opening a serial port that belongs to a Klipper MCU, and SHALL say in the console how to fix `[box485] serial_port`.

#### Scenario: `[box485]` points at a Klipper MCU
- **WHEN** `[box485] serial_port` resolves to the port of a configured `[mcu]` or names a Klipper USB device
- **THEN** QIDI's RS-485 code never opens it, Klipper keeps that MCU's connection, and the console names the MCU and the stock `serial_port` value

### Requirement: Missing RS-485 adapter is logged hourly
QIDI's `Can not find 485 device` SHALL reach `klippy.log` at most once an hour, with the number of lines held back since the last one.

#### Scenario: No RS-485 adapter is attached
- **WHEN** QIDI's RS-485 code looks for its adapter every 2 seconds and doesn't find it
- **THEN** `klippy.log` gains one `Can not find 485 device` line an hour, the later ones with a repeat count

### Requirement: Print-start mesh save does not block Klipper
When Valve Oil print start calibrates a fresh adaptive mesh, it SHALL save the pending configuration to `printer.cfg` for power-loss recovery without blocking Klipper's main thread for the read, parse, and write. The saved file SHALL match what QIDI's `SAVE_CONFIG_QD` writes for the same pending values, `printer.cfg` SHALL exist at every moment of the save, and `SAVE_CONFIG` or `SAVE_CONFIG_QD` issued during the save SHALL wait for it to finish.

#### Scenario: Fresh mesh saved in the background
- **WHEN** Valve Oil print start calibrates a fresh `kamp` mesh
- **THEN** the mesh and `profile_name` are saved for power-loss recovery
- **AND** print start continues while the file is written, with no Klipper stall from the save

#### Scenario: Background save fails
- **WHEN** the background save cannot write `printer.cfg` or a pending value conflicts with an included file
- **THEN** `printer.cfg` is left unchanged and the console reports the failure
- **AND** the print continues

#### Scenario: Config save during a background save
- **WHEN** `SAVE_CONFIG` or `SAVE_CONFIG_QD` runs while a background save is writing
- **THEN** it starts only after the background save finishes

### Requirement: Bed mesh fade
Valve Oil's configuration SHALL fade the bed mesh from 1 mm to the height in the saved variable `vo_bed_mesh_fade_end`, default `10`, converging on the mesh's average, and SHALL leave fade off when it is `0`. A height above `0` and below `5` SHALL count as `5`. A change SHALL take effect when Klipper next restarts. A `fade_start`, `fade_end`, or `fade_target` in `printer.cfg`'s `[bed_mesh]` SHALL leave the fade as configured there. Valve Oil UI SHALL show the setting in Settings → Printer.

#### Scenario: Default fade
- **WHEN** a print starts with a bed mesh and `vo_bed_mesh_fade_end` unset
- **THEN** mesh correction fades out by 10 mm, and moves above 10 mm are not split by the mesh

#### Scenario: Fade turned off
- **WHEN** `vo_bed_mesh_fade_end` is `0` and Klipper has restarted
- **THEN** the mesh applies at every height, as in QIDI's configuration

#### Scenario: Small fade height
- **WHEN** `vo_bed_mesh_fade_end` is `2` and a print start loads a mesh with a point 1.5 mm below Z0
- **THEN** the mesh fades out by 5 mm and loads, where Klipper would refuse a mesh with a point further from Z0 than the fade distance

### Requirement: Bed mesh and polar cooler chosen for one print
VO UI's print dialog SHALL let the operator choose, for the print it starts, an adaptive bed mesh or any mesh saved in Klipper by name, and, on printers known to have a polar cooler attached, whether to run it. The dialog SHALL start from the printer's settings. The choice SHALL apply to that print only and SHALL NOT change the printer's settings. The dialog SHALL NOT offer a full-bed mesh.

#### Scenario: Saved mesh chosen for one print
- **WHEN** an operator picks a saved mesh in the print dialog and starts the file
- **THEN** that print loads the chosen mesh and calibrates no other, the printer's mesh setting is unchanged, and the next print started from a slicer uses the setting

#### Scenario: Polar cooler turned off for one print
- **WHEN** an operator turns the polar cooler off in the print dialog on a printer that has one and starts the file
- **THEN** that print runs without the polar cooler, and the next print uses the printer's polar cooler setting

#### Scenario: A choice that isn't used
- **WHEN** a choice is made but that file's print doesn't start, or another file starts first
- **THEN** no print uses the choice, and the print that starts uses the printer's settings

#### Scenario: No polar cooler known to be attached
- **WHEN** the print dialog opens on a printer with no polar cooler known to be attached, including a Max 4 or Plus 5 whose configuration defines the cooler's pin
- **THEN** the dialog offers no polar cooler choice

### Requirement: Config saves reach storage before Klipper restarts
With the root filesystem mounted without `sync`, `SAVE_CONFIG` and `SAVE_CONFIG_QD` SHALL flush the `printer.cfg` they wrote, and its folder, to storage before Klipper restarts or the command finishes, so a power cut after the command leaves either the old or the new file, never an empty one.

#### Scenario: Power cut after input shaper calibration
- **WHEN** input shaper calibration from the touchscreen ends with `SAVE_CONFIG` and the printer loses power a few seconds later
- **THEN** `printer.cfg` holds the new calibration after the next boot

### Requirement: Fast variable saves
Valve Oil's configuration SHALL make `SAVE_VARIABLE` and the vendor Box modules' own variable saves leave `saved_variables.cfg` and the saved values Klipper reports exactly as the vendor code would, without rewriting an unchanged file or re-reading it after a write. A completed write SHALL replace the file whole. Names and values whose round trip through the file is not exact SHALL use the vendor code unchanged.

#### Scenario: Unchanged value
- **WHEN** `SAVE_VARIABLE` stores the value a variable already has, such as print end resetting retained-filament state that is already reset
- **THEN** the file is not rewritten and the saved values are unchanged

#### Scenario: Changed value
- **WHEN** `SAVE_VARIABLE` stores a new value
- **THEN** the file contents and the saved values Klipper reports match what QIDI's handler produces

#### Scenario: Box print start and tool changes
- **WHEN** `box_extras` or `box2base` `save_variable`, or `box485` `_save_variable`, saves retry, runout, slot, and tool-change variables, most of them unchanged
- **THEN** only saves that change the file write it, and the file and saved values match what the vendor save produces, including a mixed-case name such as `BOX_DRYING_ROLL_ENABLE`

### Requirement: Earlier command names
Valve Oil's configuration SHALL answer to the `TLTG_` and `OPTIMIZED_` names its commands and print macros had before 26.11.18.2 by running the `VO_` command each became and saying the new name, unless another command already has the earlier name or the printer lacks the new command. The `OPTIMIZED_` macros the slicer packs call SHALL keep their names.

#### Scenario: Earlier command name
- **WHEN** an operator, macro button, or vendor-file patch runs `TLTG_BED_SOAK BED=60`
- **THEN** `VO_BED_SOAK BED=60` runs and the console says `TLTG_BED_SOAK is now VO_BED_SOAK.`

### Requirement: Earlier saved-variable names
When Klipper starts, Valve Oil configuration SHALL save each saved variable named `tltg_<name>` whose `vo_<name>` is not saved under `vo_<name>` with the same value, and SHALL keep the `tltg_` variable.

#### Scenario: Settings from an earlier release
- **WHEN** Klipper starts with `tltg_keep_loaded_between_prints = 0` saved and no `vo_keep_loaded_between_prints`
- **THEN** `vo_keep_loaded_between_prints = 0` is saved, the macros use it, and `tltg_keep_loaded_between_prints` stays for an earlier release

#### Scenario: Setting already saved under its new name
- **WHEN** both `tltg_<name>` and `vo_<name>` are saved
- **THEN** neither is changed

### Requirement: QIDI Box heater refresh
Valve Oil's configuration SHALL make each USB QIDI Box heater resend an unchanged output at most about one second after the last one it sent, so that a Klipper main-loop stall of up to about three seconds does not let the Box MCU's 5 s heater limit expire. Other heaters, heater limits, and heater verification SHALL be unchanged.

#### Scenario: Steady Box heater through a host stall
- **WHEN** a Box heater holds a steady output, including full power, and Klipper's main loop stalls for up to about three seconds
- **THEN** the Box heater output is refreshed before its MCU limit expires and the Box stays connected

#### Scenario: Other heaters keep Klipper's timing
- **WHEN** the extruder, bed, or chamber heater holds a steady output
- **THEN** it is resent on Klipper's normal schedule

### Requirement: QIDI Box heater switching speed
Valve Oil's configuration SHALL let the saved variable `vo_box_heater_pwm_cycle_time` set the PWM cycle time of every USB QIDI Box heater, from 0.01 s to 0.1 s and no longer than the heater sensor's report time, taking effect when Klipper next configures the Box MCUs. Without the variable, or with any other value, Box heaters SHALL keep QIDI's 0.1 s. Other heaters SHALL be unchanged.

#### Scenario: Faster Box heater switching
- **WHEN** `vo_box_heater_pwm_cycle_time` is `0.02` and Klipper restarts
- **THEN** each USB Box heater is configured with a 0.02 s cycle and the bed, chamber, and extruder heaters keep theirs

#### Scenario: Unusable setting
- **WHEN** `vo_box_heater_pwm_cycle_time` is missing, not a number, or outside 0.01 s to 0.1 s
- **THEN** Box heaters keep a 0.1 s cycle and `klippy.log` says why for a value that was set

### Requirement: No print start while a QIDI Box dries
While vendor drying runs on any USB QIDI Box, Valve Oil configuration SHALL refuse every command that starts a print, `SDCARD_PRINT_FILE`, the vendor power-loss resume, and `M24` when no print is paused, with an error naming the drying Boxes, and SHALL leave the print, the drying, and the heater as they were. Resuming a paused print SHALL NOT be refused.

#### Scenario: Print started while a Box dries
- **WHEN** a print is started while vendor drying runs on Box 2
- **THEN** the command fails with `Box 2 is drying. Stop drying before starting a print.` and no print starts

#### Scenario: No Box drying
- **WHEN** a print is started with no vendor drying running, including with a Box heater target set
- **THEN** the print starts as it would without Valve Oil

#### Scenario: Paused print resumed
- **WHEN** `M24` resumes a paused print while a Box dries
- **THEN** the print resumes

### Requirement: No QIDI Box drying started during a print
From a print's start until it ends, including while a 3MF print unpacks and while it is paused, Valve Oil configuration SHALL refuse the vendor commands that start drying (`BOX_START_DRYING`, and `ENABLE_BOX_DRY` where the firmware has it).

#### Scenario: Drying started during a print
- **WHEN** `BOX_START_DRYING` runs while a print runs or is paused
- **THEN** it fails with `Box drying can't start during a print. Set the Box heater target instead.` and the Box heater target is unchanged

#### Scenario: Drying started between prints
- **WHEN** `BOX_START_DRYING` runs with no print running, paused, or unpacking
- **THEN** drying starts as it would without Valve Oil

### Requirement: Turning empty QIDI Box slots' spools while the Box heats
While a USB QIDI Box heater has a nonzero target and the saved variable `vo_box_spool_roll` is `1`, Valve Oil configuration SHALL turn each empty slot of that Box back 25 mm at 20 mm/s every 300 s, one slot at a time, starting 300 s after the target is set. A slot is empty only when its saved vendor state is `0`, it is neither `slot_sync` nor `last_load_slot`, and its inlet sensor reads no filament. Turns SHALL NOT hold back or reorder toolhead motion.

#### Scenario: Box heat on during a print
- **WHEN** a print runs from a Box slot with that Box's heater target set, and other slots of the Box hold spools with no filament fed
- **THEN** each of those slots turns its spool every 300 s, scheduled on the slot motor's own motion queue after every step Klipper has already generated, and the print does not pause or slow
- **AND** slots with filament at the inlet, parked at the hub, or loaded do not move

#### Scenario: Turning switched off or not due
- **WHEN** `vo_box_spool_roll` is missing or `0`, the Box heater target is 0, the print is paused, a vendor Box task or tool change is running, or vendor drying runs on the Box
- **THEN** no slot of that Box starts a turn

#### Scenario: The motor after a turn
- **WHEN** a turn has run
- **THEN** the slot motor is handed back to the vendor Box code, disabled again if it was disabled
- **AND** a motor the vendor Box code took during the turn stays enabled and gets its vendor kinematics back once the vendor's moves have run

### Requirement: QIDI Box humidity warning
When a print's vendor Box print start (`BOX_PRINT_START EXTRUDER=`) or tool change (`T_MANAGER T=`) takes a QIDI Box slot whose filament type takes up moisture, while that Box's `aht20_f heater_box<N>` humidity is at or above `vo_box_humidity_threshold`, Valve Oil configuration SHALL warn in the console and as a printer warning, unless `vo_box_humidity_warning` is `0`. The vendor command SHALL run unchanged, and the check SHALL NOT wait, pause, stop, heat, or start drying.

#### Scenario: Moisture-sensitive filament in a humid Box
- **WHEN** a print's tool change takes slot 1C, whose filament type is PETG, while Box 1 reads 52 % humidity with the default warning level
- **THEN** the console and the printer warnings name Box 1, 1C, the filament, and 52 %
- **AND** the tool change and the print run as they would without the check

#### Scenario: No warning
- **WHEN** the slot's filament type is PLA, ABS, or ASA, the Box reads below the warning level, the tool prints from the external spool, the tool change comes outside a print, or `vo_box_humidity_warning` is `0`
- **THEN** nothing is said and no printer warning is raised

### Requirement: QIDI Box humidity warning slots and filament types
The humidity warning SHALL map a tool to its slot by `value_t<tool>`. A tool without a mapping SHALL map to `slot<tool>` where the vendor `multi_color_controller` is loaded, and to the external spool otherwise, which SHALL NOT be checked. A filament type takes up moisture when its family, the part of the vendor filament type before its first dash or space, is PA, PA6, PA11, PA12, PAHT, PPA, UltraPA, PET, PETG, TPU, TPE, TPEE, PEBA, PVA, BVOH, PC, or PPS.

#### Scenario: Unmapped tool without the multi-color controller
- **WHEN** a print's tool change takes a tool with no `value_t<tool>` on firmware without the vendor `multi_color_controller`
- **THEN** the tool is taken as the external spool and nothing is checked

#### Scenario: Filament kinds share their family
- **WHEN** the slot's filament type is PETG-CF, PA12-CF, or TPU-AERO 64D in a humid Box
- **THEN** it warns as PETG, PA12, or TPU would

### Requirement: QIDI Box humidity warning level, lifetime, and report
The warning level SHALL be the saved variable `vo_box_humidity_threshold` from 10 to 90 % RH, and 40 otherwise. A humidity warning SHALL last until the next print start, until that Box's humidity falls below the warning level, or until the check is turned off. `VO_BOX_HUMIDITY` SHALL report each Box's humidity, temperature, time at or above the warning level, and drying state, and both settings.

#### Scenario: Box dries after the print
- **WHEN** a print raised a humidity warning for Box 1 and Box 1 then reads below the warning level
- **THEN** the warning is gone

### Requirement: Klipper main-loop health
Valve Oil's configuration SHALL unregister the vendor Box load-cell timers (`_read_wei_timer`, `_init_probe_data_advance`) once they are stopped and the vendor object no longer holds them, and SHALL leave every other timer registered. It SHALL warn when Klipper's timers pile up or its main loop stays saturated, SHALL report Klipper's recent load when an endstop sync fails, and SHALL log MCU commands that Klipper sends too late to take effect on time.

#### Scenario: Timers pile up or the main loop stays busy
- **WHEN** Klipper's timer count grows 50 or more past its count a minute after starting, or its main thread stays at least 45% busy for five minutes
- **THEN** the console and `klippy.log` say so, at most once an hour for each

#### Scenario: Many Box loads in one Klipper session
- **WHEN** a print runs hundreds of QIDI Box loads
- **THEN** Klipper's timer count stays near its count after starting

#### Scenario: Load-cell check still in use
- **WHEN** a vendor load-cell timer is running or the vendor object still holds it
- **THEN** it stays registered

#### Scenario: Endstop sync timeout
- **WHEN** a homing move fails with `Communication timeout during homing`, or a load-cell probe move fails with `WEIGHT sensor error`, QIDI's report of a failed endstop sync
- **THEN** the console and `klippy.log` name the MCUs involved, the MCUs whose sync timed out, and for each MCU the largest gap between its status reports by its own clock and by Klipper's receive time, along with Klipper's main-thread load and largest timer delay over the previous 10 seconds and the timer count
- **AND** the console also gives, for each MCU, the least time it had left before its timeout when Klipper read the report that renews it and whose report that was, the longest time a report took from the MCU to Klipper, and any retransmits, invalid bytes, or serial-port errors during the sync
- **AND** `klippy.log` lists each MCU's last status reports with their receive and send spacing, and how often Klipper's threads were preempted and the per-CPU serial and USB interrupt and softirq counts during the sync
- **AND** the error is otherwise unchanged

#### Scenario: Passing endstop syncs
- **WHEN** homing or probing moves pass their endstop syncs
- **THEN** once none has run for 3 seconds, `klippy.log` gets one line for them with the sync count and, for each MCU, the least time it had left before its timeout, whose report renewed it, the longest report delay, and any link errors
- **AND** the console gets nothing

#### Scenario: Late MCU command
- **WHEN** Klipper sends an MCU a command whose format has a `clock` or `report_clock` parameter, through Klipper's Python command wrappers, and that clock is less than 5 ms ahead of the MCU's estimated time, or of the clock of an earlier command it is held behind, or 2^31 MCU ticks or more ahead, which the MCU's 32-bit clock reads as past
- **THEN** `klippy.log` gets a warning naming the MCU, the command, how many ms late or ahead it is, for one too far ahead how far the MCU's clock reaches, and the Python calls that sent it, at most once every 10 s for each MCU and command, with a count of the ones in between
- **AND** the command is sent unchanged, and commands without a clock parameter are not checked

### Requirement: MCU command stalls are reported
Valve Oil's configuration SHALL report an MCU that leaves Klipper's commands unacknowledged, which Klipper itself reports only when the MCU sends nothing at all.

#### Scenario: MCU stops taking commands
- **WHEN** an MCU leaves commands Klipper sent it unacknowledged for 3 seconds, by its serial counters read once a second
- **THEN** the console and `klippy.log` name the MCU, how long it has taken no commands, and whether it still sends data
- **AND** when it acknowledges commands again, or Klipper shuts down first, the console and `klippy.log` give how long it took none, from when, and how many bytes Klipper resent to it
- **AND** Diagnostics reports each such stall with its length

### Requirement: Macros read cheap printer facts
Valve Oil's macros SHALL NOT read `printer.configfile`, `printer.gcode`, `printer.multi_color_controller`, or `printer.box_extras`, whose whole status Klipper copies on its main loop. They SHALL read Box availability, whether `T_MANAGER` is registered, the loaded slot, and the configured `max_accel` from `vo_macro_status`, which SHALL report the values those objects gave.

#### Scenario: Filament change with a USB Box
- **WHEN** a print's filament change and its temperature wait run
- **THEN** the macros reach the same branches as before without copying the Box or configuration status

#### Scenario: RS-485 Box
- **WHEN** no `box_extras` exists and `T_MANAGER` is registered with a Box counted by `box485` or `multi_color_controller`
- **THEN** the Box is available and the loaded slot is `multi_color_controller`'s `box.loaded_slot`

#### Scenario: No Box
- **WHEN** no `box_extras` exists and neither `box485` nor `multi_color_controller` counts a Box, or `T_MANAGER` is not registered
- **THEN** no Box is available, and without `multi_color_controller` the loaded slot is empty

### Requirement: Light status copies
Valve Oil's configuration SHALL copy `multi_color_controller`'s status, and each printer object's status a macro reads, without `copy.deepcopy` when it holds only plain dicts, lists, tuples, and values, and SHALL leave anything else to `copy.deepcopy`.

#### Scenario: Box status for clients
- **WHEN** Moonraker or a macro reads `multi_color_controller`'s status
- **THEN** it receives the same values and types as with the vendor deep copy, unaffected by later vendor changes

#### Scenario: Macro reads a printer object
- **WHEN** a stock or Valve Oil macro reads an object such as `printer.configfile` or `printer.toolhead`
- **THEN** it receives the same values and types as with Klipper's deep copy, and changing them does not change the object

### Requirement: Moonraker keeps running while its cloud MQTT connection is made
The package's Moonraker fixes module SHALL run the TLS handshake of the vendor Moonraker's MQTT connection off Moonraker's event loop, bounded to 10 seconds, and hand the vendor reconnect code the socket after its handshake. The vendor's credentials, broker choice, retry loop, and error handling SHALL stay unchanged, and plain MQTT connections and vendor code the module does not recognize SHALL be left as they are.

#### Scenario: Broker does not answer the handshake
- **WHEN** the broker accepts the TCP connection and does not answer the TLS handshake
- **THEN** Moonraker keeps serving API requests, websockets, and Klipper while the handshake waits
- **AND** the vendor retry loop receives the handshake timeout as its connection error and retries as before

#### Scenario: Broker answers
- **WHEN** the broker completes the TLS handshake
- **THEN** the vendor reconnect code sends its MQTT connect over that connection and the client's TLS context is as the vendor set it

#### Scenario: Unrecognized vendor code
- **WHEN** the vendor MQTT component lacks the attributes the module was written for
- **THEN** the module changes nothing and Moonraker's log says the fix was not applied

### Requirement: Moonraker starts when its D-Bus startup checks go unanswered
The package's Moonraker fixes module SHALL bound each D-Bus call the vendor D-Bus component makes while it starts, such as its checks that the touchscreen app and Klipper answer, to 5 seconds, and SHALL give a call that times out the error result the vendor code returns for a failed call. Calls the vendor component makes after it has started SHALL keep the vendor's wait.

#### Scenario: Klipper does not answer
- **WHEN** Moonraker starts while Klipper holds its D-Bus name and does not answer the vendor startup check
- **THEN** Moonraker finishes starting within seconds, and its log names the service that did not answer

#### Scenario: Calls after startup
- **WHEN** the vendor D-Bus component calls another service after Moonraker has started
- **THEN** the call waits for its answer as the vendor code does

#### Scenario: Unrecognized vendor D-Bus code
- **WHEN** the vendor D-Bus component lacks the methods the module was written for
- **THEN** the module changes nothing and Moonraker's log says the fix was not applied

### Requirement: LAN-only mode stops the cloud MQTT retries
When a vendor config update turns LAN-only mode on (`general.lan_mode` `"1"`) while the vendor MQTT component is not connected, the package's Moonraker fixes module SHALL, after the vendor handler succeeds, send that component its own disconnect request and clear Moonraker's MQTT warning and failed `mqtt` component.

#### Scenario: Retries that never connected
- **WHEN** LAN-only mode is turned on while the vendor MQTT component is retrying a connection that the broker refuses
- **THEN** the retries stop, and Moonraker reports no MQTT warning or failed `mqtt` component

#### Scenario: Connected printer
- **WHEN** LAN-only mode is turned on while the vendor MQTT component is connected
- **THEN** only the vendor handler closes the connection

#### Scenario: LAN-only mode turned off
- **WHEN** a config update turns LAN-only mode off or changes another setting
- **THEN** the vendor MQTT component's connection and retries are as the vendor handler leaves them

#### Scenario: Unrecognized vendor database code
- **WHEN** the vendor database component has no config update handler the module was written for
- **THEN** the module leaves it unpatched and Moonraker's log says the fix was not applied

### Requirement: Upstream Klipper fixes
Valve Oil's configuration SHALL apply upstream Klipper's fixes for homing endstop sync timing, MCU restart shutdowns, command waits on lost MCUs, TMC enable order, heater main-loop and stale-temperature checks, and concurrent timer runs, each only when the function it replaces matches the vendor original it was written for, and SHALL log which were applied and which were skipped.

#### Scenario: Matching vendor Klipper
- **WHEN** Klipper starts with the vendor functions these fixes were written for
- **THEN** every fix is applied and `klippy.log` lists them

#### Scenario: Changed vendor Klipper
- **WHEN** a function a fix replaces differs from that original
- **THEN** that fix is skipped, the function is unchanged, and `klippy.log` says so

#### Scenario: Lost MCU
- **WHEN** Klipper declares communication with an MCU lost while a command waits for that MCU's acknowledgement
- **THEN** the waiting command and later ones fail with `No communication with MCU` as a G-code error

#### Scenario: Main loop stops
- **WHEN** Klipper's main loop stops for 5 s while a heater's readings keep arriving
- **THEN** that heater's output is set to 0

#### Scenario: Timer rescheduled while its run is paused
- **WHEN** a timer's callback pauses and another task calls `update_timer` for it
- **THEN** the callback is not started again until the paused run returns

### Requirement: Fan and pin requests stay within their MCU's reach
When the vendor fan and output pin functions match their originals, Valve Oil configuration SHALL queue `M106`, `M107`, `SET_FAN_SPEED`, and `SET_PIN` requests in upstream Klipper's G-code request queue and send each no earlier than 3 s before it takes effect, with the vendor fan and pin code still setting the pin. The fix is listed and skipped as the other upstream Klipper fixes are.

#### Scenario: Fan or pin request after a long move
- **WHEN** `M106`, `M107`, `SET_FAN_SPEED`, or `SET_PIN` follows a move that ends more than 3 s ahead of the MCU
- **THEN** its MCU command is sent 3 s before the move ends, for the move's end
- **AND** requests for the same time collapse to the last, and a request that changes nothing sends nothing

#### Scenario: Fan or pin request already due
- **WHEN** a queued fan or pin request's time has passed by the time it is sent
- **THEN** it is scheduled 0.1 s ahead of the MCU instead

#### Scenario: Shutdown with requests queued
- **WHEN** Klipper shuts down while fan or pin requests are queued
- **THEN** they are dropped unsent

### Requirement: Early stepper enables stay schedulable
When the vendor stepper enable function matches the original that enables `ENABLE_DELAY_TIME` before a stepper's first step, Valve Oil configuration SHALL schedule the enable at that time but no earlier than 20 ms after the later of the stepper MCU's estimated time and the enable pin's previous change, and no later than the first step. The enable callbacks, the pin, and the vendor `ENABLE delay` log line SHALL use that same time.

#### Scenario: Klipper that enables at the first step
- **WHEN** the vendor stepper enable has no `ENABLE_DELAY_TIME`, as on the Plus 5
- **THEN** it is left unchanged and not listed as skipped

#### Scenario: First X/Y homing move after a disable
- **WHEN** X and Y are disabled for homing and the first homing move starts less than `ENABLE_DELAY_TIME` plus 20 ms ahead of the MCU
- **THEN** each enable is scheduled 20 ms ahead of the MCU, before the move starts, instead of in the past

#### Scenario: Enough lead
- **WHEN** the time `ENABLE_DELAY_TIME` before the first step is at least 20 ms ahead of the MCU and of the pin's previous change
- **THEN** the enable is scheduled at that time, as in the vendor code

#### Scenario: Disable still pending on the pin
- **WHEN** the enable pin's disable is scheduled later than the vendor enable time
- **THEN** the enable is scheduled 20 ms after that disable, unless the first step comes sooner

#### Scenario: Shared or absent enable pin
- **WHEN** a stepper has no enable pin, or shares one another stepper already enabled
- **THEN** it is marked enabled and its callbacks receive the same scheduled time, and no pin change is sent

### Requirement: Cheaper status updates
Valve Oil's configuration SHALL replace the vendor once-a-second status update pass, only when it matches the vendor original, with one that sends each subscriber the same updates while skipping objects whose status is the same object as in the previous pass and comparing `multi_color_controller` values natively before the vendor nested comparison. When Klipper can import `msgspec` and the vendor client send matches its original, Klipper SHALL encode what it sends Moonraker with `msgspec`.

#### Scenario: Subscriber updates
- **WHEN** Moonraker is subscribed and printer objects change between passes
- **THEN** each update carries only the changed fields, and only the changed nested values of `multi_color_controller`, as with the vendor pass

#### Scenario: Data msgspec cannot encode
- **WHEN** an update holds data `msgspec` rejects, such as a dict key that is not a string
- **THEN** that update is encoded with `json` as the vendor send does, and Klipper keeps running

### Requirement: Box temperatures in status updates
Valve Oil's status update pass SHALL report each Box's `box_extras` `aht20_temp` as its last reported value until the reading moves 0.1 °C from it. Macros SHALL read the current value.

#### Scenario: Box temperature wobble
- **WHEN** a Box's temperature changes by less than 0.1 °C from the value last reported and nothing else in the Box status changes
- **THEN** no `box_extras` update is sent; once it moves 0.1 °C, or another Box field changes, the update carries the Box list with the temperatures last reported or newly moved

### Requirement: Print moves share the main loop
When the vendor toolhead move queuing and the vendor timer scan match their originals, a toolhead move queued in normal printing SHALL let Klipper's due timers run before the next move once the main loop has worked 20 ms since it last turned to its timers. Homing and probing (drip) moves and moves while the toolhead is priming SHALL keep the vendor timing.

#### Scenario: Long run of print moves
- **WHEN** queuing moves keeps the main loop busy past 20 ms
- **THEN** the next move pauses until the timers that are due have run, and the moves are queued unchanged

#### Scenario: Homing move
- **WHEN** a move is queued in drip mode for homing or probing
- **THEN** it does not pause for other timers

### Requirement: Long moves queued in pieces
When the same fix is in place, a toolhead move in normal printing that does not extrude and would take longer than 0.5 s, counting the Z velocity limit, SHALL be queued as equal pieces of at most 0.5 s along the same line at the requested speed, ending exactly at the requested position. Extruding moves and drip moves SHALL be queued whole.

#### Scenario: End-of-print bed drop
- **WHEN** the end G-code lowers the bed 178 mm at 10 mm/s
- **THEN** the move is queued as 36 pieces along Z ending at the requested Z, with due timers run between pieces

#### Scenario: Extruding move
- **WHEN** a move extrudes, however long it takes
- **THEN** it is queued as one move

### Requirement: Extended parameters parsed cheaply
Klipper SHALL parse an extended command's parameters without Python's `shlex` when its parameter text holds no quote, backslash, `#`, or `;`, giving the parameters `shlex` gives, and SHALL parse a command a wrapper passes on only once. On QIDI's Klipper this SHALL apply only when the vendor function matches its original, listed as applied or skipped as the upstream Klipper fixes are.

#### Scenario: Plain parameters
- **WHEN** a macro sends `SET_FAN_SPEED FAN=cooling_fan SPEED=0.5`
- **THEN** the command gets the same parameters as with `shlex`

#### Scenario: Quoted or commented parameters
- **WHEN** a command's parameter text holds a quote, backslash, `#`, or `;`
- **THEN** it is parsed with `shlex` as before, including its errors

### Requirement: Blank script lines skipped
Klipper SHALL skip blank lines from macros and scripts while the printer is ready, with the result its default handler gives them today. On QIDI's Klipper this SHALL apply only when the vendor function matches its original, listed as the upstream Klipper fixes are.

#### Scenario: Macro with blank lines
- **WHEN** a macro renders blank lines between its commands while the printer is ready
- **THEN** its commands run as before and the blank lines produce no reply or error

#### Scenario: Blank line while Klipper is not ready
- **WHEN** a blank line arrives while the printer is not ready, or from a source that needs an acknowledgement
- **THEN** it is handled as before

### Requirement: Speed-only moves
A `G1` or `G0` with `F` and no axis word SHALL set the G-code speed without queuing a move when the toolhead is where G-code last moved it. When something else has moved the toolhead since, when G-code's position has been read back from the move transforms since, or once a part of the print has been cancelled, it SHALL move as before. On QIDI's Klipper this SHALL apply only when the vendor `G1` handler matches its original.

#### Scenario: Speed change in a print
- **WHEN** a print sends `G1 F3000` between moves
- **THEN** the next move runs at that speed, and no move is queued for the `G1 F3000` itself

#### Scenario: Toolhead moved outside G-code
- **WHEN** a module moved the toolhead without updating G-code's position and the next line is `G1 F3000`
- **THEN** the toolhead moves back to G-code's position, as before

#### Scenario: Cancelled part
- **WHEN** a part of the print has been cancelled and `G1 F3000` follows `EXCLUDE_OBJECT_END`
- **THEN** the travels and retracts around the cancelled part are the same as before

### Requirement: Part-fan commands skip the macro
When Valve Oil's `M106` and `M107` macros are the ones installed, unchanged, Valve Oil's configuration SHALL run a part-fan `M106` (no `P` or `P0`, with a numeric `S`) and a plain `M107` without rendering the macros, with the same fan speed, cancel-cooldown state, and console output as the macros. Every other `M106` or `M107` SHALL run the macro.

#### Scenario: Slicer part-fan commands
- **WHEN** a print sends `M106 S<n>` and `M107` for the part fan
- **THEN** the part fan is set as the macro would set it, and no macro is rendered

#### Scenario: Other fans and unusual parameters
- **WHEN** `M106` names `P2`, `P3`, or `P4`, has no `S`, or has an `S` that is not a number
- **THEN** the `M106` macro runs, including the exhaust guard and its warnings

#### Scenario: Operator's own macro
- **WHEN** the installed `M106` or `M107` macro differs from Valve Oil's
- **THEN** every `M106` and `M107` runs that macro, and `klippy.log` says the fast path is off and why

### Requirement: Quiet per-layer commands
`SET_PRESSURE_ADVANCE` SHALL apply every call but write its `klippy.log` line and console reply only when it changes the pressure advance or smoothing time, or is sent with neither. A disabled timelapse SHALL NOT post a console message for each frame unless an operator turned its verbose setting on.

#### Scenario: Slicer repeats the same pressure advance each layer
- **WHEN** a print sends `SET_PRESSURE_ADVANCE ADVANCE=0.034` at every layer with an unchanged value
- **THEN** only the first changes the log and console

#### Scenario: Operator asks for the values
- **WHEN** an operator sends `SET_PRESSURE_ADVANCE` with no parameters
- **THEN** the console shows the current values

#### Scenario: Timelapse off
- **WHEN** a print runs `TIMELAPSE_TAKE_FRAME` at each layer with timelapse disabled and verbose not turned on by the operator
- **THEN** the console gets no timelapse message

### Requirement: Sweeping resonance test
Valve Oil's configuration SHALL run upstream Klipper's sweeping resonance test for `SHAPER_CALIBRATE` and `TEST_RESONANCES` unless the saved variable `vo_resonance_sweep` is false or the command passes `SWEEPING_PERIOD=0`, in which case the vendor test SHALL run unchanged.

#### Scenario: Changed vendor Klipper
- **WHEN** the vendor resonance tester, junction calculation, `M204`, or calibration-data normalization differs from the original this was written for
- **THEN** the vendor test stays in place and `klippy.log` says which code differs

#### Scenario: Default calibration
- **WHEN** `SHAPER_CALIBRATE` runs with no sweeping parameters and `vo_resonance_sweep` absent or true
- **THEN** the vendor vibration sweep runs with a slow 400 mm/s² back-and-forth of 1.2 s period added, along the tested axis only
- **AND** each move starts at the speed the previous one was planned to end at, with junctions planned as upstream does, for that run only
- **AND** that run's calibration data fades out below 10 Hz instead of being zeroed below 5 Hz
- **AND** the console names the test and its `ACCEL_PER_HZ`, `SWEEPING_PERIOD`, and `SWEEPING_ACCEL`

#### Scenario: Sweeping off
- **WHEN** `vo_resonance_sweep` is false, or the command passes `SWEEPING_PERIOD=0`
- **THEN** the vendor test runs with its own moves and calibration data, at the command's `ACCEL_PER_HZ` when given

#### Scenario: Default test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets none of `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, and `FREQ_END`
- **THEN** it runs at the largest whole `ACCEL_PER_HZ` that fits within `max_accel`
- **AND** the console says what it was lowered from and to

#### Scenario: Requested test beyond the acceleration limit
- **WHEN** a sweeping test needs more acceleration than `max_accel` and its command sets `ACCEL_PER_HZ`, `SWEEPING_ACCEL`, or `FREQ_END`
- **THEN** the command fails before any move and before the accelerometer starts measuring

#### Scenario: Failed run
- **WHEN** a move fails during a sweeping run
- **THEN** later moves are planned with the vendor junction calculation

### Requirement: Box heater sensors stop polling after a shutdown
Once Klipper has shut down, a failed read of a Box heater's AHT20 SHALL stop that sensor's polling instead of raising, so Klipper stays in its shutdown state with the original reason. While Klipper is not shut down, sensor read errors SHALL propagate unchanged.

#### Scenario: Box stays connected through a shutdown
- **WHEN** Klipper shuts down while a Box running the shutdown-fix firmware stays connected and refuses sensor reads
- **THEN** Klipper remains in its shutdown state showing the original reason and does not restart itself

### Requirement: QIDI Box reads vendor spool tags
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL answer QIDI's RFID reads by reading the tag according to its type, decoding Anycubic, Elegoo, Bambu Lab, Creality, TigerTag, and OpenTag3D tags to a filament database ID and colors, and handing QIDI's parser the result in QIDI's v1 layout. QIDI's confirmation, slot saving, and clients SHALL stay unchanged, and a Box on any other firmware SHALL keep QIDI's read.

#### Scenario: QIDI spool is recognized
- **WHEN** QIDI reads a Box slot holding a QIDI-tagged spool
- **THEN** the slot's filament and color are set exactly as QIDI's own read sets them

#### Scenario: Anycubic or Elegoo spool is recognized
- **WHEN** QIDI reads a Box slot holding an Anycubic or Elegoo spool whose tag passes the reader
- **THEN** the slot's filament is the database entry with that brand and material name, falling back to the brand's base material, then Generic's entry by name, then a Generic or QIDI entry of that material type, and its color is the tag's

#### Scenario: TigerTag or OpenTag3D spool is recognized
- **WHEN** QIDI reads a Box slot holding a spool with a TigerTag or OpenTag3D tag that passes the reader
- **THEN** the slot's filament is found from the tag's brand and material as for Anycubic and Elegoo spools, and its colors are the tag's up to four

#### Scenario: Bambu Lab spool is recognized
- **WHEN** QIDI reads a Box slot holding a Bambu Lab spool whose tag passes the reader
- **THEN** the tag is read with the MIFARE keys derived from its UID, or the default key on a copy written to a blank tag, and never written
- **AND** the slot's filament is the database entry named for the tag's Bambu filament ID, falling back to the tag's material name as for other brands, and its colors are the tag's one or two colors

#### Scenario: Creality spool is recognized
- **WHEN** QIDI reads a Box slot holding a Creality spool whose tag passes the reader
- **THEN** the tag is opened with the MIFARE key Creality derives from its UID, as key A or key B, or the default key on a copy, and its encrypted record is decrypted and never written
- **AND** the record's material code picks the Creality or Generic filament it names

#### Scenario: Bambu copy opens with QIDI's key
- **WHEN** QIDI's default-key login opens a tag whose block 4 holds text rather than a QIDI block
- **THEN** the tag is read as a Bambu Lab tag, and its text is never handed to QIDI's parser

#### Scenario: Unusable tag is not misread
- **WHEN** the tag opens with none of the known MIFARE keys, or its layout is not recognized
- **THEN** QIDI's parser receives empty data, never an earlier tag's, and the slot keeps its saved filament

#### Scenario: Tag leaves the reader mid-read
- **WHEN** a tag stops answering partway through its read
- **THEN** QIDI's parser receives no tag, so QIDI keeps polling

#### Scenario: Stock Box firmware
- **WHEN** a Box runs QIDI's firmware or the earlier shutdown-fix build
- **THEN** RFID reads behave exactly as stock

### Requirement: Startup tag read waits for the vendor Box controller
Valve Oil's configuration SHALL keep `INIT_RFID_READ` from raising an internal error when it runs before the vendor Box controller's ready callback, by running the vendor command once the controller has its saved variables and Box adapter. If the controller has neither within 60 seconds, or Klipper shuts down first, the startup read SHALL be left out and logged.

#### Scenario: Startup read runs before the controller is ready
- **WHEN** the vendor startup macro runs `INIT_RFID_READ` before the vendor Box controller's ready callback has run
- **THEN** Klipper does not shut down
- **AND** the vendor `INIT_RFID_READ` runs once after the controller is ready

#### Scenario: Controller is ready
- **WHEN** `INIT_RFID_READ` runs after the vendor Box controller's ready callback
- **THEN** the vendor command runs at once, unchanged

### Requirement: Vendor filaments in QIDI's database
At each Klipper start, Valve Oil configuration SHALL add to every QIDI `filament-*.json` the catalog's Anycubic, Elegoo, Bambu Lab, and Creality 1.75 mm filaments for that nozzle size that the file lacks. Except as the nozzle limit requirement below says, it MUST NOT change or remove existing entries, and MUST NOT add an entry whose name or filament ID is already present. Catalog IDs SHALL use `QFX`, `QFY`, `QFZ`, and `QFW` and SHALL never be reassigned.

#### Scenario: Database after a QIDI update
- **WHEN** a QIDI firmware update has replaced the filament files and Valve Oil's configuration is installed again
- **THEN** the next Klipper start adds the catalog filaments again, and QIDI's entries are unchanged

#### Scenario: QIDI already names the filament
- **WHEN** QIDI's stock database has an entry with a vendor filament's name, such as Bambu ABS
- **THEN** the catalog leaves that filament out, and its tags set QIDI's entry

#### Scenario: Operator entry with the same name
- **WHEN** the database already has an entry with a catalog filament's name or ID
- **THEN** that entry is kept and the catalog filament is not added

### Requirement: Filaments the nozzle cannot reach
At each Klipper start, Valve Oil configuration SHALL move out of every QIDI `filament-*.json` each entry whose nozzle maximum (`int(nozzle_temperature[1])`) is above the printer's `[extruder]` `max_temp`, and SHALL NOT add a catalog filament above it. Each moved entry that is not the catalog's own SHALL be recorded, with the entry before it, in `~/printer_data/.vo_removed_filaments.json` before its file is written.

#### Scenario: No readable record
- **WHEN** the record can't be read or written
- **THEN** no entry is moved out

#### Scenario: Limit reaches a recorded entry
- **WHEN** Klipper starts with a `max_temp` that reaches a recorded entry, or Valve Oil is uninstalled
- **THEN** the entry goes back after the entry recorded before it, unless its name or filament ID has been taken, and leaves the record

#### Scenario: Smart 5
- **WHEN** Klipper starts on a Smart 5, whose `max_temp` is 315 °C, with QIDI's list holding PPS-CF at 300–350 °C
- **THEN** PPS-CF is moved out of every nozzle size's file and recorded, and the catalog's filaments above 315 °C are not added

#### Scenario: Firmware update puts QIDI's list back
- **WHEN** a QIDI firmware update has replaced the filament files
- **THEN** the next Klipper start moves the same entries out again and records QIDI's new copies

### Requirement: Spool tag reports
Valve Oil's configuration SHALL save a report in Klipper's log folder for each distinct tag a Box with the Valve Oil Box firmware reads but cannot use, and `VO_BOX_RFID_REPORT SLOT=`, also answering to its earlier name `TLTG_BOX_RFID_REPORT`, SHALL read a slot's tag without slot motion into a report. Reports MUST NOT contain tag UID bytes.

#### Scenario: Unknown tag during a QIDI read
- **WHEN** QIDI reads a tag whose layout is unknown, that opens with no known key, or whose type is unsupported
- **THEN** one report with the tag's type and readable data is saved for that tag contents

#### Scenario: Report on request
- **WHEN** an operator runs `VO_BOX_RFID_REPORT` and turns the spool past the slot's reader
- **THEN** the full readable tag memory and its decoding are saved without the spool's serial number, and the console names the file

### Requirement: Bed soak test
Valve Oil's configuration SHALL provide an operator-run bed soak test that sets up as print start does, measures one full-bed mesh with the bed and chamber heaters off, then heats the bed and, optionally, the chamber and measures further meshes until it ends. The nozzle SHALL stay at print start's probing temperature throughout, and Z tilt adjust SHALL run only during setup.

#### Scenario: Test runs to the end
- **WHEN** an operator starts the test while the printer is idle, giving a bed target, an optional chamber target, a mesh size, a time limit, whether to stop once the bed stops moving, and whether to keep heating afterwards
- **THEN** the nozzle heats to print start's probing temperature, and the printer homes, wipes the nozzle at the chute, runs Z tilt adjust, homes Z again, and measures one mesh, all before the bed and chamber heaters turn on
- **AND** the bed and chamber temperatures, the step the test is on, and each new mesh's results are available live while it runs
- **AND** with stopping enabled, the test ends once the bed has stopped moving and the chamber, if heated, has reached its wait temperature or stopped warming. Otherwise it ends at the time limit
- **AND** the run's settings, temperatures, meshes, and results are saved as a run file that stays after the test

#### Scenario: Test is refused
- **WHEN** a print is running or paused, a test is already running, a target is outside that heater's limits, or a chamber target is given on a printer without a chamber heater
- **THEN** nothing moves or heats, and the console says why

#### Scenario: Operator stops the test
- **WHEN** an operator stops the test
- **THEN** the heaters the test turned on turn off at once, unless the operator asked to keep heating, and the test ends no later than the end of the mesh being measured
- **AND** when it is stopped through Klipper's API, as Valve Oil UI's and Fluidd's **Stop** do, the probing in progress ends before its next probe sample, with the test reported as stopped
- **AND** the results so far are reported and saved

#### Scenario: Something else takes over the printer
- **WHEN** a print starts, or something other than the test changes the bed, chamber, or nozzle target, while the test runs
- **THEN** the test ends, leaves the heaters as they now are, and says why

#### Scenario: Homing or probing fails
- **WHEN** homing, Z tilt adjust, or a probe fails during the test
- **THEN** the test ends, its heaters turn off, and the console and the saved run say what failed

### Requirement: Bed soak results
The bed soak test SHALL report, counting from when the heaters turned on, when the bed reached print start's bed wait temperature, when the chamber reached print start's chamber wait temperature, when the bed stopped moving, and when the printer was ready to print, the later of the chamber and stopped-moving times. For each mesh it SHALL report the whole bed's height change since the first mesh, its shape change with that height change removed, and its speed of change since the previous mesh.

#### Scenario: Bed stops moving
- **WHEN** after the bed reaches its wait temperature, the bed's speed stays under the stopped-moving limit for three meshes in a row through the end of the test
- **THEN** the stopped-moving time is the first mesh of that stretch

#### Scenario: Bed starts moving again
- **WHEN** the bed's speed rises back over the stopped-moving limit after three meshes under it
- **THEN** the stopped-moving time is cleared and taken again from the next stretch under the limit

#### Scenario: Chamber can't reach its target
- **WHEN** the chamber stops warming before it reaches its wait temperature
- **THEN** the results name the highest chamber temperature reached instead of a chamber time, and the bed's times are still reported

### Requirement: Bed soak problem points
The bed soak test SHALL flag probe points and meshes whose readings can't be trusted, show them with the results, and keep them out of the reported bed movement.

#### Scenario: Point needs a retry
- **WHEN** a point's probe samples disagree and the probe retries
- **THEN** that point is flagged in that mesh with its number of tries and how far apart its samples were

#### Scenario: Point out of line with the bed
- **WHEN** a point's change between two meshes taken after the bed reached its wait temperature differs from the change of the points around it by more than the out-of-line limit
- **THEN** that point is flagged in that mesh, and it doesn't change the mesh's speed

#### Scenario: Probe readings jump
- **WHEN** after the bed reached its wait temperature, the check point at the bed centre, probed between meshes, moves during one mesh by more than the jump limit beyond the movement of the meshes before and after it
- **THEN** that mesh isn't used, heights after it are corrected by the size of the jump, and the results say when the jump happened and how large it was

#### Scenario: Bed heating unevenly
- **WHEN** the bed moves unevenly while it heats, before it reaches its wait temperature
- **THEN** no point is flagged out of line and no jump is found for those meshes

#### Scenario: Results with problems
- **WHEN** the test ends with a point flagged in more than one mesh, or after a jump
- **THEN** the results open with a warning that names the points and the jump and suggests checking the plate and running the test again

### Requirement: Probe retries stop at the configured limit
A probe point whose samples keep disagreeing SHALL be retried at most `samples_tolerance_retries` times and then fail with `Probe samples exceed samples_tolerance`, as upstream Klipper does. The load cell SHALL be re-zeroed for each retry after the nozzle has lifted off the bed. The fix SHALL apply only when QIDI's probe sampling code matches the vendor original it was written for, and SHALL be logged like the other Klipper fixes.

#### Scenario: Samples never agree
- **WHEN** a point's samples still disagree after `samples_tolerance_retries` retries, during any probe, mesh, or Z tilt adjust
- **THEN** the command fails with `Probe samples exceed samples_tolerance` instead of probing that point forever

#### Scenario: Samples agree after a retry
- **WHEN** a point's samples agree within that number of retries
- **THEN** each retry's samples are measured from the bed, not from where the nozzle lifted to, and probing carries on

#### Scenario: Changed vendor probe code
- **WHEN** QIDI's probe sampling code differs from the original the fix was written for
- **THEN** it is left unchanged and `klippy.log` says the fix was skipped

### Requirement: Problem points from any bed mesh
Valve Oil's configuration SHALL record, for every bed mesh measured, including print start's, the points whose probe samples disagreed and needed a retry, with each point's number of tries and sample spread. It SHALL publish them for the most recent mesh measured since Klipper started, without changing how the mesh is probed.

#### Scenario: Mesh with retried points
- **WHEN** a bed mesh is measured and a point needs a retry
- **THEN** the point, its tries, and its sample spread are available with the time the mesh was measured, until the next mesh is measured or Klipper restarts

#### Scenario: Fluidd shows them
- **WHEN** the package's Fluidd build is served and the loaded mesh is the most recent one measured
- **THEN** the Bed mesh card marks those points on the mesh and lists them, and Bed mesh controls shows how many there were

### Requirement: Bed soak leaves the printer as found
When the bed soak test ends for any reason, no saved mesh profile SHALL have been added, changed, or removed, the test SHALL have left no config save pending, and the mesh loaded before the test SHALL be loaded again. The nozzle heater SHALL be off. The bed and chamber heaters SHALL be off unless the operator asked to keep heating and the test reached its end normally. Print start, its waits, and its mesh SHALL be unchanged by the test and its results.

#### Scenario: Test ends
- **WHEN** a bed soak test ends after measuring meshes
- **THEN** the bed mesh profiles and pending config save state match what they were before the test, and the previously loaded mesh is loaded

### Requirement: Bed soak in Fluidd
The package's Fluidd build SHALL show a Bed soak card under Bed mesh on its Tune page when the bed soak module is present.

#### Scenario: Operator uses the card
- **WHEN** an operator opens the Tune page
- **THEN** the card starts and stops the test, follows it live, shows the results and problem points, and lists, opens, compares, and deletes saved runs

### Requirement: Plus 5 motion follows its own hardware
On the Plus 5, Valve Oil's macros SHALL use the Plus 5's homing sequence, positions, cutter, wiper, and waste-chute coordinates under the same macro names as on the Max 4, and SHALL issue no QIDI closed-loop driver command.

#### Scenario: Plus 5 homing uses QIDI's sensorless currents without staging moves
- **WHEN** X or Y homes on a Plus 5
- **THEN** X and Y don't move before they home, and a full or X/Y home homes Y once, then X
- **AND** both X/Y drivers use QIDI's homing current during the home, `run_current` is restored afterwards, and each axis backs off as QIDI's Plus 5 macros do
- **AND** no closed-loop homing mode or enforce-mode command is sent

#### Scenario: Plus 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, park, or print-start moves run on a Plus 5
- **THEN** they use the Plus 5's coordinates, all inside its configured X −7–326 and Y −5–340 travel

#### Scenario: Plus 5 rear moves stay inside the chute window
- **WHEN** a Valve Oil macro or a project Plus 5 slicer pack moves the toolhead behind Y 320 on a Plus 5
- **THEN** the toolhead stays between X 75 and X 231 for the whole move, including where it crosses Y 320
- **AND** a move from behind Y 320 onto the bed comes straight forward to Y 320 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Plus 5 cut presses the cutter once
- **WHEN** the filament is cut on a Plus 5, by QIDI's tool change and unload or by Valve Oil's macros
- **THEN** the extruder motor is released and the toolhead presses the Plus 5 cutter once at QIDI's Plus 5 cutter speed, with no dwell at the cutter

#### Scenario: Plus 5 chute approach is fast up to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Plus 5
- **THEN** from the bed the toolhead moves in one travel move straight to the chute entrance at Y 320 at the package's chute travel speed and acceleration, then pushes from Y 320 into the chute

#### Scenario: Max 4 chute approach is one straight move to the chute entrance
- **WHEN** QIDI's or Valve Oil's move to the waste chute runs on a Max 4 from the bed
- **THEN** the toolhead moves in one travel move straight to the chute entrance at X 116 Y 383 at the package's chute travel speed and acceleration, then goes into the chute as QIDI's Max 4 macros do

#### Scenario: Plus 5 mainboard fan runs with the X/Y motors
- **WHEN** any X, Y, or Z motor is on on a Plus 5
- **THEN** the mainboard fan runs, where QIDI ran it only with the Z motors

#### Scenario: Plus 5 X/Y drivers switch at 400 V/µs
- **WHEN** Klipper starts on a Plus 5 with Valve Oil installed
- **THEN** both TMC2240 X/Y drivers run with `slope_control` 2, and QIDI's `printer.cfg` driver sections are unchanged

#### Scenario: Plus 5 top speed and probing travel are 400 mm/s
- **WHEN** install or update runs on a Plus 5
- **THEN** `max_velocity` at QIDI's 600, Z tilt `speed` and bed mesh `speed` at QIDI's 150 or this project's earlier 565, and any of them above 400, including an operator's own value, become 400
- **AND** a different value at or below 400 is left unchanged
- **AND** uninstall restores QIDI's value where this project set it, and otherwise the value the operator had

#### Scenario: Plus 5 slicer start uses its own prime line
- **WHEN** a print sliced with the project's Plus 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Plus 5 start-print contract, including the Plus 5 prime line and `M1006 Z` temperature compensation

### Requirement: Plus 5 and Smart 5 extruder current
On the Plus 5 and Smart 5, Valve Oil SHALL run the extruder motor at 0.7 A, below QIDI's 0.857 A, so its toolhead driver doesn't overheat in a hot chamber.

#### Scenario: Extruder runs at 0.7 A
- **WHEN** Klipper starts on a Plus 5 or Smart 5 with Valve Oil installed
- **THEN** the TMC2209 extruder driver's `run_current` is 0.7 A, where QIDI set 0.857 A

#### Scenario: An install at 0.6 A moves to 0.7 A
- **WHEN** Valve Oil is installed over a release that set the extruder to 0.6 A (26.11.23.3 to 26.11.29.1)
- **THEN** the extruder's `run_current` becomes 0.7 A
- **AND** uninstall puts back QIDI's 0.857 A

### Requirement: Writing a slot's filament to a spool tag
On a USB Box running the Valve Oil Box firmware, Valve Oil configuration SHALL, on operator request, write a filament from the printer's filament database, by default the slot's own, and up to four colors to the tag of the spool in that slot, then read the tag back and report whether the write took. It MUST NOT write a tag that is locked, a Bambu Lab tag, or a tag holding another brand's data.

#### Scenario: Blank tag is written
- **WHEN** an operator asks to write a slot's filament and a spool with a blank MIFARE Classic 1K or NTAG213/215/216 tag comes past the slot's reader
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it

#### Scenario: Tag in QIDI's layout is written
- **WHEN** an operator asks to write a slot's filament to a tag holding QIDI's original material, color, and maker codes padded with zeros or `0xFF`, as QIDI's spools and other tag apps write them, opened with the default key or QIDI's `D3F7D3F7D3F7`
- **THEN** the tag holds the filament and colors, the read-back confirms it, and QIDI's next read of that spool sets the slot from it
- **AND** a tag whose QIDI block sits beside other data is not written

#### Scenario: Empty slot's spool is turned
- **WHEN** the slot is empty and its spool sits on the rollers with no filament fed
- **THEN** the slot's motor turns the spool backward until the tag is written or about one turn has passed

#### Scenario: Slot with filament fed
- **WHEN** filament is fed from the slot
- **THEN** no slot motor moves, and the operator turns the spool by hand while the write waits for the tag

#### Scenario: Tag names an entry this printer holds under another ID
- **WHEN** a written tag carries its entry's name and this printer's filament database has an entry of that name with another ID
- **THEN** reading the spool sets the slot to this printer's entry for that name

#### Scenario: Tag can't be written
- **WHEN** the tag is locked, is a Bambu Lab tag, holds another brand's data, or leaves the field before the read-back confirms the write
- **THEN** no further data is written and the console says why

#### Scenario: Box without the Valve Oil Box firmware
- **WHEN** an operator asks to write a tag in a Box on any other firmware
- **THEN** nothing is written and the console says the Box firmware is needed

### Requirement: Smart 5 motion follows its own hardware
On the Smart 5, Valve Oil's macros SHALL use the Smart 5's homing sequence, positions, cutter, wiper, scrape, and waste-chute coordinates under the same macro names as on the other printers, and SHALL issue no TMC driver or QIDI closed-loop driver command.

#### Scenario: Smart 5 homing uses QIDI's touches without staging moves
- **WHEN** X or Y homes on a Smart 5
- **THEN** X and Y don't move before they home, and a full or X/Y home homes X, then Y
- **AND** each axis takes QIDI's single touch at QIDI's homing current, then QIDI's checked second homing, then backs off 20 mm
- **AND** no `SET_TMC_CURRENT`, closed-loop homing mode, or enforce-mode command is sent

#### Scenario: Smart 5 nozzle moves stay within its travel
- **WHEN** Valve Oil's cut, wipe, chute, scrape, park, or print-start moves run on a Smart 5
- **THEN** they use the Smart 5's coordinates, all inside its configured X −2–185 and Y −4–200 travel

#### Scenario: Smart 5 rear moves stay inside its chute window
- **WHEN** a Valve Oil macro or a project Smart 5 slicer pack moves the toolhead behind Y 180 on a Smart 5
- **THEN** the toolhead stays between X 66 and X 100 for the whole move, including where it crosses Y 180
- **AND** a move from behind Y 180 onto the bed comes straight forward to Y 180 first, including the travel after a filament change, pause, or cancelled part, and before probing

#### Scenario: Smart 5 rear-bed scrape follows the probed strip height
- **WHEN** Valve Oil's print start scrapes the nozzle behind the bed on a Smart 5
- **THEN** it probes the strip once and scrapes 0.1 mm above the probed height, as QIDI's Smart 5 nozzle clean does

#### Scenario: Smart 5 speed and homing values stay at QIDI's
- **WHEN** install or update runs on a Smart 5
- **THEN** `max_velocity`, bed mesh `speed`, X/Y homing speeds and retract distances, and Z homing retract keep the Smart 5's own values

#### Scenario: Smart 5 slicer start keeps the prime line clear of the cutter
- **WHEN** a print sliced with the project's Smart 5 OrcaSlicer or QIDI Studio pack starts
- **THEN** its start path follows the Smart 5 start-print contract, with no chamber command, and the prime line starts no further right than X 160

### Requirement: Leveling steps run only on printers that have them
Valve Oil's macros SHALL run `Z_TILT_ADJUST` only when Klipper has a `z_tilt` object, and the bed screw check only when screw positions are configured.

#### Scenario: Print start without Z tilt
- **WHEN** a Valve Oil print start or bed soak test runs on a printer without `[z_tilt]`
- **THEN** it skips the Z tilt step and its sub-status and continues to the bed mesh

#### Scenario: Bed screw check without screw positions
- **WHEN** `VO_CORNER_BED_SCREW_CHECK` runs on a printer without `[screws_tilt_adjust]`
- **THEN** it stops before homing and says the printer has no bed screw positions set up

### Requirement: Pending configuration status reflects unsaved values

Valve Oil SHALL report pending configuration changes when current saveable values or deleted saved sections differ from confirmed persisted state, or an attempted save remains unconfirmed. With confirmed persistence, repeating or reverting an edit SHALL not leave a false pending indication. Save failure SHALL not acknowledge unsaved values.

#### Scenario: An edit repeats or returns to a saved value

- **WHEN** a configuration setter repeats a saved value, an edit returns to that value, or a newly added section is removed before saving
- **THEN** those operations leave no pending item unless other unsaved changes remain
- **AND** saved values outside the generated autosave block are also recognized

#### Scenario: A background or native save succeeds

- **WHEN** configuration values are written and flushed to storage and the persisted state is read back
- **THEN** the pending items reflect differences from that saved state
- **AND** with no newer differences the native pending flag is false for all UI consumers

#### Scenario: A saved value spans several lines

- **WHEN** a bed mesh profile's indented `points` are saved and read back with the indentation stripped
- **THEN** the saved profile is not pending

#### Scenario: A re-added section lacks a saved option

- **WHEN** a saved autosave section is removed and added again without one of its saved options
- **THEN** the section is pending, since saving would drop that option

#### Scenario: A native save without restart is confirmed

- **WHEN** QIDI's `SAVE_CONFIG_QD` has written printer.cfg
- **THEN** reading it back to confirm the save runs off Klipper's main loop, and later saves wait for it

#### Scenario: A native save is refused before writing

- **WHEN** a native save fails before printer.cfg changes, such as for an option that conflicts with an included file
- **THEN** persistence is not marked unconfirmed
- **AND** reverting the edit leaves nothing pending

#### Scenario: Edits arrive while a background save is running

- **WHEN** the worker saves one snapshot and newer values or section removals arrive before completion is reconciled
- **THEN** only the snapshot confirmed on disk becomes the saved baseline
- **AND** newer differences remain pending, including an edit back to a value from before the save
- **AND** a delayed older completion cannot replace a newer acknowledged save

#### Scenario: Saving or confirming persistence fails

- **WHEN** a write, storage flush or persisted-state read fails
- **THEN** the prior confirmed baseline remains authoritative and unsaved changes remain pending
- **AND** the error is reported rather than announcing a completed save
- **AND** reverting an edit after a failed write or flush does not claim that disk contents are unchanged; the pending indication remains until a save is confirmed

#### Scenario: A saved section is removed

- **WHEN** an operator removes a previously saved section
- **THEN** its removal remains pending until it is absent from the persisted configuration
- **AND** background saving supports removal of the final autosave section
