## ADDED Requirements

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
