## Purpose

The VO screen is Valve Oil's touchscreen app. This capability covers the operator's choice between it and QIDI's app, keeping the screen from going blank, how the VO screen looks and performs, and what it shows and controls.

## ADDED Requirements

### Requirement: One touchscreen app at a time, chosen by the operator
While Valve Oil is installed, exactly one of QIDI's app and the VO screen SHALL run on the touchscreen, the one the operator chose. The operator SHALL be able to change the choice from the VO screen and from VO UI, and from nowhere else, and the choice SHALL hold across reboots, updates, QIDI firmware updates, and power cuts.

#### Scenario: Installed
- **WHEN** an install finishes without the operator keeping QIDI's app at the install prompt or with `--keep-stock-screen`, and the printer reboots
- **THEN** the touchscreen shows the VO screen, QIDI's app is on the printer but not running, and VO UI shows the VO screen as chosen

#### Scenario: Switched from either UI
- **WHEN** an operator switches the touchscreen from the VO screen or from VO UI while no print is running
- **THEN** the other app takes the touchscreen, only it runs, and it is still the app on the screen after a reboot, a Valve Oil update, an automatic update, and a QIDI firmware update

#### Scenario: Switch refused during a print
- **WHEN** an operator asks to switch while a print is running, paused, or starting, or while an install, update, or QIDI firmware update is in progress
- **THEN** the switch is refused with the reason, and the app on the screen keeps running

#### Scenario: The app that isn't chosen is started
- **WHEN** something starts or restarts the app that isn't chosen, such as Fluidd's service control or a QIDI firmware update
- **THEN** that app does not start, and the chosen app keeps running on the touchscreen

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled from SSH, VO UI, or the VO screen
- **THEN** QIDI's app takes the touchscreen once the uninstall has finished its other work, and no VO screen service remains

### Requirement: The touchscreen is never left blank
When the VO screen is chosen but can't run, QIDI's app SHALL take the touchscreen and VO UI SHALL say that the VO screen failed and why; the next boot SHALL try the VO screen again. While Valve Oil updates QIDI firmware or flashes a board, the update's progress screen SHALL own the touchscreen, and the chosen app SHALL return when it finishes.

#### Scenario: The VO screen keeps failing
- **WHEN** the VO screen is chosen and fails to start repeatedly, or doesn't support the printer's panel
- **THEN** QIDI's app runs on the touchscreen, the choice stays on the VO screen, and VO UI shows the failure with the VO screen's last error

#### Scenario: Firmware work
- **WHEN** Valve Oil installs a QIDI firmware update or flashes a board while the VO screen is on the touchscreen
- **THEN** the VO screen stops before the progress screen is drawn, takes no touches meanwhile, and starts again when the work ends

### Requirement: Printer functions outside the screen keep working
With the VO screen on the touchscreen, the functions QIDI's app performs for the printer besides drawing the screen SHALL keep working.

#### Scenario: QIDI Box is connected
- **WHEN** an operator connects a QIDI Box to a printer with the VO screen on the touchscreen
- **THEN** the Box becomes usable as it would on a printer with QIDI's app on the screen

### Requirement: The VO screen offers what VO UI offers, for the printer it is on
The VO screen SHALL read and control the printer only through what VO UI uses, SHALL offer a heater, fan, or tool only when the printer reports having it, and SHALL apply the same guards and confirmations as VO UI. It SHALL keep no printer state that VO UI can't see, and a change made on either SHALL show on the other.

#### Scenario: A printer without a chamber heater
- **WHEN** the VO screen runs on a printer whose Klipper reports no chamber heater or no auxiliary fan
- **THEN** the VO screen offers no chamber or auxiliary fan control anywhere, including in presets and the print start

#### Scenario: Moves while printing
- **WHEN** an operator tries to jog, home, turn the motors off, or save Klipper's configuration from the VO screen while a print is running or paused
- **THEN** the VO screen refuses, as VO UI does

#### Scenario: Presets
- **WHEN** an operator applies a temperature preset made in VO UI from the VO screen
- **THEN** the printer gets the same commands as when the preset is applied from VO UI

### Requirement: System actions go through Valve Oil's status service
The VO screen SHALL offer Valve Oil updates, update checks, uninstall, the touchscreen switch, and Wi-Fi only through the status-service actions VO UI uses, with the same refusals and progress. The VO screen SHALL run no system commands itself and SHALL NOT run as root.

#### Scenario: Update from the VO screen
- **WHEN** an operator starts a Valve Oil update from the VO screen
- **THEN** the update runs as it would from VO UI, and both show its progress and result

### Requirement: Prints run from the touchscreen
The VO screen SHALL list print files with their time and filaments, start a chosen file, and show a running print's progress, time left, and feeding slot. It SHALL pause, resume, and tune a print, and SHALL cancel one only after a deliberate confirmation. During a print start it SHALL show the start's stages by name with the current one marked, whichever UI started the print.

#### Scenario: Print started from the touchscreen
- **WHEN** an operator starts a file from the VO screen
- **THEN** the print starts as it would from VO UI, and the screen shows the start's stages and then the print's progress

#### Scenario: Accidental cancel
- **WHEN** an operator touches Cancel during a print without confirming
- **THEN** the print continues

### Requirement: Print options on the touchscreen
Before starting a file, the VO screen SHALL offer the same one-print choices as VO UI's print dialog, through the same Klipper command. While printing, Tune SHALL set the heater targets, speed, flow, Z offset, and the fans the printer has.

#### Scenario: Box slots or the external spool
- **WHEN** an operator starts a file from the VO screen with each filament matched to a Box slot or the external spool
- **THEN** the screen saves each tool's slot and whether the print uses the Box before the print starts, as QIDI's app does, and refuses to start when a filament is matched to an external spool with no filament detected

#### Scenario: Mesh chosen for one print
- **WHEN** an operator picks a saved mesh on the VO screen and starts the print
- **THEN** the print uses that mesh and probes no other, and the next print started from VO UI or a slicer uses the printer's mesh setting

### Requirement: Continue from another slot after a runout
When a print pauses because a Box slot ran out, the VO screen SHALL offer the same continue choices as VO UI, through the same Klipper command.

#### Scenario: Operator picks another slot
- **WHEN** an operator continues a paused print from another slot
- **THEN** the print resumes feeding from that slot, and VO UI shows that slot as the one feeding

### Requirement: Moving and homing on the touchscreen
The VO screen SHALL home X, Y, and Z each on their own and all together. Its Z controls SHALL call moving the bed toward the nozzle up and away from it down, and SHALL send Z all the way up and all the way down in one touch each, within the printer's limits.

#### Scenario: Home Z before X and Y
- **WHEN** an operator touches Home Z while X or Y is not homed
- **THEN** the printer homes X and Y first, then Z

### Requirement: QIDI Box slots on the touchscreen
The VO screen SHALL show each QIDI Box slot's filament, color, and state as VO UI shows them, and SHALL let an operator set a slot's filament and load or unload a slot. The materials and brands it offers SHALL be the lists edited in VO UI.

#### Scenario: Slot changed on the touchscreen
- **WHEN** an operator sets a slot's filament from the VO screen
- **THEN** VO UI shows the same filament for that slot

### Requirement: Klipper's stop reason on the touchscreen
When Klipper stops with an error, the VO screen SHALL show Klipper's own message and the action that restarts it.

#### Scenario: Klipper shuts down during a print
- **WHEN** Klipper shuts down with the VO screen on the touchscreen
- **THEN** the touchscreen shows the shutdown reason Klipper reported and offers a firmware restart

### Requirement: The VO screen yields to printing
The VO screen SHALL run with lower priority than the print-critical services, off the CPUs reserved for Klipper, and within a CPU and memory limit. On every supported printer it SHALL use at most 1% of a core while the printer is idle and 2% while it prints, hold at most 10 MB resident, show a tap's result on the panel within 20 ms, and draw its first frame within 1 second of starting.

#### Scenario: Print with the VO screen on the touchscreen
- **WHEN** a print runs with the VO screen on the touchscreen
- **THEN** the VO screen's service stays within its limits and off Klipper's CPUs, and uses at most 2% of a core

#### Scenario: Tap during a print
- **WHEN** an operator taps a button on the VO screen during a print
- **THEN** the panel shows the result within 20 ms

### Requirement: The VO screen looks like VO UI
The VO screen SHALL use VO UI's dark theme: its colors, type, spacing, corner radii, and components, and the same layout for a thing both show. Each screen SHALL fit and stay readable and tappable on every supported printer's panel, including the smaller glass of the Plus 5 and Smart 5.

#### Scenario: The same thing in both UIs
- **WHEN** an operator looks at a Box slot, a heater, or the print card on the VO screen and in VO UI
- **THEN** both show it with the same colors, type, and layout

#### Scenario: Smaller glass
- **WHEN** the VO screen runs on a Smart 5
- **THEN** every screen fits its panel, its text is readable, and its buttons are large enough to tap with a finger
