# Spec Delta

## ADDED Requirements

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
