## ADDED Requirements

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

### Requirement: Any part-fan command ends the cancel cooldown
After a cancel starts its nozzle cooldown, any command that sets the part fan's speed, `M106`, `M107`, or `SET_FAN_SPEED FAN=cooling_fan` from the console, Fluidd, or Valve Oil UI, SHALL end the cooldown, so the cooldown no longer changes the fan. `M107` during the cancel's own print end SHALL still leave the fan at full.

#### Scenario: Fan slider during the cooldown
- **WHEN** an operator sets the part fan with a fan slider while the cancel cooldown holds it at full
- **THEN** the fan stays at the operator's speed after the nozzle cools below 170 °C

#### Scenario: Commands with no cooldown running
- **WHEN** a print sends part-fan commands and no cancel cooldown is active
- **THEN** the cooldown's state is not written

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
