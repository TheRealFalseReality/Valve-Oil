## ADDED Requirements

### Requirement: Valve Oil's services run from one native program
Normal install and update SHALL run each moved Valve Oil service (`vo-qidi-block`, `vo-remote-screen`, `vo-qidi-agent`, `vo-addons`, `vo-status`) from one package-built native program, under its existing unit name, user, groups, sandboxing, priority, CPU pinning, memory ceiling, and restart policy. Every interface those services offer SHALL stay as the other requirements describe it.

#### Scenario: A moved service keeps its interfaces
- **WHEN** a release moves a service to the program and the operator, VO UI, the Fluidd fork, a Klipper module, or QIDI's Moonraker extension uses it
- **THEN** the service answers on the same address, routes, headers, messages, and agent methods, reads and writes the same files, and behaves as before
- **AND** a VO UI or Fluidd page loaded before the update keeps working once it reconnects, without a reload

#### Scenario: A moved service needs no Python
- **WHEN** a moved service starts
- **THEN** no Python interpreter runs for it, and it starts whether or not the system Python or Moonraker's virtualenv is present or was changed by a QIDI update

#### Scenario: A service not yet moved
- **WHEN** a release has moved some services and not others
- **THEN** each service not yet moved runs as it did, and services on either side work together as before

### Requirement: Valve Oil's services stay within a resource budget
The moved services together SHALL hold at most 15 MB of proportional memory and use less CPU than the Python services they replace, measured at idle on each supported printer over 60 s from `/proc`, with Klipper ready and no browser connected.

#### Scenario: The budget is checked before a service moves
- **WHEN** a release would move a service to the program
- **THEN** the services the program runs are measured on a Max 4, a Plus 5, and a Smart 5 with that release installed, and the release moves the service only when the measurements are within the budget

#### Scenario: The remote screen while watched
- **WHEN** one viewer watches the touchscreen while the screen changes
- **THEN** the remote screen uses no more CPU than the Python service did on the same printer for the same screen

### Requirement: The services' program is installed and removed with the package
Install, update, rollback, and uninstall SHALL manage the services' program, the units that run it, and the Python files of moved services with the same recognition, journaling, preservation, and restoration as the other guarded host patches, independently of optional OS optimization policy.

#### Scenario: Install and update put the package's program in place
- **WHEN** install or update finds the program's path absent or holding an earlier package build
- **THEN** it puts the package build there owned by root and writable only by root, replaces the moved services' units, and restarts each changed service once, after the other host changes in the transaction
- **AND** a file at that path the package didn't put there is left unchanged and reported, and the services that would run from it keep running as before

#### Scenario: A moved service's Python files are removed
- **WHEN** a release moves a service and its Python files on the printer are the package's
- **THEN** install and update remove them once the service runs from the program
- **AND** a Python file an operator changed is left in place and reported, and is not run

#### Scenario: A moved service that doesn't start
- **WHEN** a moved service doesn't start, or doesn't answer on its interface, after install or update replaces it
- **THEN** the run reports which service failed, and the host transaction puts that release's earlier files and units back, so the earlier service runs again

#### Scenario: Rollback and uninstall
- **WHEN** an update rolls back, or Valve Oil is uninstalled
- **THEN** rollback puts back the earlier release's program, Python files, and units, and uninstall stops and disables the services and removes the unchanged program and units, as for the other package services
