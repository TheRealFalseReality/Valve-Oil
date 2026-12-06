## ADDED Requirements

### Requirement: Valve Oil UI shows the printer's network
Valve Oil UI SHALL show whether the printer is connected over Wi-Fi and, on a printer with an Ethernet port an operator can reach, over Ethernet, with its address on each, and SHALL list the Wi-Fi networks the printer sees, strongest first, with the one it is on, each network's signal and band, and whether it needs a password.

#### Scenario: Networks are listed
- **WHEN** the operator opens Settings → Network on a printer that isn't printing
- **THEN** the printer scans and Valve Oil UI lists the networks it found by name, including names with colons, quotes, or characters outside ASCII exactly as broadcast, and marks the one the printer is on

#### Scenario: A link with no network
- **WHEN** an interface has a link but only the address the printer gives itself when no network answers (169.254.x.x)
- **THEN** Valve Oil UI shows that interface as not connected

#### Scenario: No reachable Ethernet port
- **WHEN** the operator opens Settings → Network on a printer whose Ethernet port is inside the case, such as the Smart 5
- **THEN** Valve Oil UI shows no Ethernet

### Requirement: Listing Wi-Fi networks changes nothing
The status service SHALL list networks through the `wpa_supplicant` QIDI's firmware runs, through its control interface, sending it nothing that changes a network or the connection, one scan at a time. It SHALL return no Wi-Fi password and no access point's hardware address.

#### Scenario: The scan can't run
- **WHEN** sudo doesn't accept the printer's default password, or `wpa_supplicant` isn't running on the Wi-Fi adapter
- **THEN** Valve Oil UI says why the scan failed, and the last list stays

### Requirement: Wi-Fi is not scanned during a print
A scan SHALL be refused while a print is running or paused, while the print state can't be read, and on a printer without a Wi-Fi adapter.

#### Scenario: A print is running
- **WHEN** a scan is asked for while a print is running or paused
- **THEN** it is refused with that reason, and nothing is sent to `wpa_supplicant`
