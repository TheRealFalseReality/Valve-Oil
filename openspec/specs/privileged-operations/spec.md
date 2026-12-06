# privileged-operations Specification

## Purpose

How Valve Oil does work that needs root without the `qidi` password, so operators can change that password and Valve Oil keeps working.

## Requirements

### Requirement: Unattended work needs no password
Valve Oil's automatic updates, the QIDI firmware update continuing after a restart, USB installs, and the actions Valve Oil UI starts (**Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan) SHALL work whatever the `qidi` password is. Valve Oil SHALL NOT store the password anywhere. An install or update the operator runs over SSH as `qidi` SHALL ask for the password when it isn't QIDI's default, as before.

#### Scenario: Password changed
- **WHEN** an operator has changed the `qidi` password, from Valve Oil UI or over SSH
- **THEN** automatic updates, **Update now**, **Uninstall**, add-on changes, and the Wi-Fi scan still work

### Requirement: The operator changes the password from Valve Oil UI
Valve Oil UI SHALL let the operator change the `qidi` password after entering the current one. It SHALL refuse an empty or weak new password, and the password SHALL never appear in logs, status, or support bundles.

#### Scenario: Wrong current password
- **WHEN** an operator enters a wrong current password
- **THEN** the password stays as it was and Valve Oil UI says the current password was wrong

#### Scenario: Password changed from Valve Oil UI
- **WHEN** an operator enters the current password and an acceptable new one
- **THEN** the `qidi` password is the new one, for SSH logins and sudo
