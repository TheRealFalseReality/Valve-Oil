## ADDED Requirements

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
