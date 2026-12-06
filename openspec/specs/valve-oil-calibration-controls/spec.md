# valve-oil-calibration-controls Specification

## Purpose

Let operators understand calibration state and options without confusing homed coordinates with readiness, or display settings with physical printer actions.

## Requirements

### Requirement: Homing status does not claim printer readiness

The calibration homing card SHALL show whether coordinates are homed without claiming that the printer is ready for calibration. It SHALL retain the homing prerequisite hint when axes are not fully homed and keep homing disabled while the printer is busy.

#### Scenario: Homed printer is printing or paused

- **WHEN** all axes are homed and a print is running or paused
- **THEN** the card shows the homed status without a readiness message
- **AND** the homing action is disabled

#### Scenario: Idle printer with or without homed coordinates

- **WHEN** an idle printer's axes change from not fully homed to fully homed
- **THEN** the prerequisite hint is shown only before all axes are homed
- **AND** the existing homing action remains available without a generic readiness message

### Requirement: Russian calibration labels describe their effects

Russian labels SHALL describe the bed-soak option as completing the test when bed geometry stabilizes and the wireframe option as showing mesh lines. Relabeling SHALL preserve their settings, commands, and existing behavior.

#### Scenario: Operator reads bed-soak and mesh controls

- **WHEN** the operator opens bed-soak setup or the 3D bed mesh in Russian
- **THEN** the controls read "Завершить тест, когда геометрия стола стабилизируется" and "Показать линии сетки", respectively
- **AND** each complete label remains visible within its control area

### Requirement: Pending configuration notice separates heading and action

The pending-save notice SHALL give its heading a full-width row above the change description and save action. Its Russian heading SHALL read "Несохранённые изменения". Its description SHALL name what is not yet saved to printer.cfg, or, with nothing listed, say that the last save couldn't be confirmed. All content SHALL remain contained at narrow widths, preserving pending-item filtering, save confirmation and print-state safeguards.

#### Scenario: Pending changes during printing or pause

- **WHEN** pending configuration changes are shown while a print is running or paused
- **THEN** the heading occupies its own full-width row
- **AND** the description and disabled save button appear below without overlapping the heading or exceeding the notice

#### Scenario: Operator requests saving while idle

- **WHEN** the printer is idle and the operator activates the notice's save button
- **THEN** the existing confirmation explains the configuration write and restart
- **AND** dismissing it sends no save command
