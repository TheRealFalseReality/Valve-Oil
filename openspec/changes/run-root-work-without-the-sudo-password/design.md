## Context

`installer/runtime/sudo.py` authenticates with `PUBLIC_DEFAULT_SUDO_PASSWORD` (`qiditech`), or the password an operator types during an SSH run. `vo-auto-update.service` and `vo-status.service` run as `qidi` and start installer runs that sudo with the default. The bundle they run from, `/home/qidi/valve-oil`, is writable by `qidi`. Nothing in QIDI's stock configuration or observed behaviour is known to use the `qidi` password, but that hasn't been checked for every firmware.

## Goals / Non-Goals

**Goals:** unattended privileged work keeps working after the password changes; no password stored anywhere; nothing running as `qidi` can get root through Valve Oil.

**Non-Goals:** changing how SSH installs authenticate; hardening QIDI's own services; other accounts.

## Decisions

### A root service with a fixed set of requests

A root-owned service listens on a Unix socket that only `qidi` can reach and accepts a small, fixed set of requests with validated arguments: install a named release, uninstall, scan Wi-Fi, switch the touchscreen app, and change the `qidi` password. It refuses anything else and runs no shell.

The service's own code and every release it runs live in root-owned directories under `/usr/local/lib/`. To install a release it downloads the archive itself, verifies it against the release's published checksum, and unpacks it into a root-owned directory before running the installer from there. Uninstall runs from the root-owned copy of the installed release. It never runs code from `/home/qidi/valve-oil`.

Requests that can end a print go through the same print checks as today (`printer_disruption.py`). The service refuses one request while another is running, and reports progress the way the status service's jobs do now.

Alternatives: storing the new password where Valve Oil's services read it keeps root one file read away from anything running as `qidi`, so changing the password would protect SSH logins only. A sudoers rule for root-owned entry points needs a verified entry point for every privileged path and still trusts what each one runs.

### Password change

Valve Oil UI asks for the current and the new password and sends both to the root service, which checks the current one against the system before setting the new one, and refuses a weak or empty new password. The password never reaches logs, status, or support bundles.

### Moving existing installs

The first install or update of this version is run as today, with sudo, and installs the root service. After that, unattended runs use the service. Uninstall removes the service and its root-owned copies last.

## Risks / Trade-offs

- [A bug in a root service is a privilege escalation] → a fixed request set, strict argument validation, no shell, no code from writable paths, and tests that try every request with hostile arguments.
- [Something in QIDI's firmware relies on the default password] → inventory each supported firmware before the password change ships (task 1.1).
- [An operator changes the password before upgrading to this version] → the update over SSH asks for it, as today, and automatic updates stay stopped with a clear message until then.
