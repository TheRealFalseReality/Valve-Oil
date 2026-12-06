# printer-network Specification

## Purpose

What Valve Oil UI shows about the printer's network connections, and how it lists and joins Wi-Fi networks without ever leaving the printer off its network.

## Requirements

### Requirement: Joining a Wi-Fi network from Valve Oil UI
Valve Oil UI SHALL join a listed Wi-Fi network, asking for its password when it needs one. The printer SHALL keep its current network until the new one connects and has an address, and a join that fails or doesn't finish in time SHALL leave the printer on its previous network. Joining SHALL be refused while a print is running or paused, and no password SHALL appear in any answer, log, or support bundle.

#### Scenario: Joined
- **WHEN** an operator joins a listed network with the right password
- **THEN** the printer moves to that network and stays on it after a reboot, and QIDI's Wi-Fi page shows it as the connected network

#### Scenario: Wrong password
- **WHEN** an operator joins a network with a wrong password
- **THEN** the printer stays on its previous network and Valve Oil UI says the password was wrong
