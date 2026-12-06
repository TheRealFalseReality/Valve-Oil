## ADDED Requirements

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
