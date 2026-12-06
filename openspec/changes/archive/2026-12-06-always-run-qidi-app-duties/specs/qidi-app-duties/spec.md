## MODIFIED Requirements

### Requirement: QIDI's app only draws and answers its operator
Valve Oil SHALL patch the touchscreen app so that, besides drawing the screen and acting on what an operator does on it, it does none of the duties this capability gives Valve Oil, none of its QIDI cloud work, and does not register as a Moonraker extension agent. The app's power-loss resume prompt SHALL keep working. While Valve Oil is installed, its services SHALL do these duties without checking which app build is on disk.

#### Scenario: Patched app running
- **WHEN** the patched app runs, a print runs, a Box or USB drive is connected, and the network comes up
- **THEN** the app writes no `print_state`, `MCU_ID.cfg`, or `box_count`, deletes no `printer-*.cfg`, mounts nothing, pauses no print for QIDI's AI service, sends QIDI's cloud nothing an operator didn't start, announces nothing on the LAN, starts no FRP or P2P, and is not among Moonraker's agents

#### Scenario: Account screen of QIDI's app
- **WHEN** an operator opens the patched app's account screen
- **THEN** it shows LAN Only Mode instead of a cloud login QR code

#### Scenario: Unreviewed app
- **WHEN** Valve Oil is installed and the touchscreen app on disk isn't a reviewed build, or isn't running, as with the VO screen on the touchscreen
- **THEN** Valve Oil's services still do the duties this capability gives Valve Oil, and the printer is kept off QIDI's servers
