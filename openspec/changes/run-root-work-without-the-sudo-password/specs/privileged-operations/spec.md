## Purpose

How Valve Oil does work that needs root without the `qidi` password, so operators can change that password and Valve Oil keeps working.

## ADDED Requirements

### Requirement: Unattended work needs no password
Valve Oil's automatic updates and the actions Valve Oil UI and the VO screen start (updates, uninstall, the Wi-Fi scan, and the touchscreen switch) SHALL work whatever the `qidi` password is, and SHALL NOT store the password anywhere.

#### Scenario: Password changed
- **WHEN** an operator has changed the `qidi` password, from Valve Oil UI or over SSH
- **THEN** automatic updates, **Update now**, **Uninstall**, and the Wi-Fi scan still work

### Requirement: Nothing running as the printer's user gets root through Valve Oil
The privileged work Valve Oil does SHALL be limited to a fixed set of actions, SHALL run only code Valve Oil verified and keeps where the `qidi` user can't change it, and SHALL refuse any other request.

#### Scenario: Tampered bundle
- **WHEN** a program running as `qidi` changes the files in `~/valve-oil` and then asks Valve Oil for an update or uninstall
- **THEN** the changed files are not run as root

### Requirement: The operator changes the password from Valve Oil UI
Valve Oil UI SHALL let the operator change the `qidi` password after entering the current one, and the password SHALL never appear in logs, status, or support bundles.

#### Scenario: Wrong current password
- **WHEN** an operator enters a wrong current password
- **THEN** the password stays as it was and Valve Oil UI says the current password was wrong
