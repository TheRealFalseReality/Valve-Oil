## ADDED Requirements

### Requirement: Configure Spoolman from Valve Oil
Valve Oil SHALL let an operator configure an existing Spoolman server in Settings → Add-ons without installing Spoolman. It SHALL accept HTTP and HTTPS base URLs, including a reverse-proxy path prefix, without embedded credentials, query, or fragment.

#### Scenario: An idle printer applies a reachable address
- **WHEN** an operator saves a new, reachable address while the printer is idle
- **THEN** Valve Oil changes only the `[spoolman]` server setting in Moonraker's configuration and requests a Moonraker restart
- **AND** existing spool assignments and unrelated settings are preserved

#### Scenario: A save cannot safely proceed
- **WHEN** the address is invalid or unreachable, the saved address no longer matches the operator's copy, or the printer is printing, paused, or its state cannot be verified
- **THEN** Valve Oil reports the problem without writing the configuration or restarting Moonraker

#### Scenario: HTTPS identity cannot be verified
- **WHEN** the HTTPS server presents an untrusted certificate or one that does not match the hostname
- **THEN** Valve Oil rejects the address without writing the configuration or downgrading to HTTP

#### Scenario: The HTTP API is reachable but the connection is not ready
- **WHEN** the Spoolman HTTP API responds but Moonraker has not connected to its WebSocket
- **THEN** Valve Oil does not show Spoolman as connected until Moonraker reports it connected

#### Scenario: Moonraker does not load the new setting
- **WHEN** Moonraker does not confirm the new address after a bounded wait
- **THEN** Valve Oil reports that the change was not applied and restores the previous file if no other process has changed it in the meantime
