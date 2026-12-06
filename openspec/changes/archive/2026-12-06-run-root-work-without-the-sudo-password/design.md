## Context

`installer/runtime/sudo.py` authenticates with `PUBLIC_DEFAULT_SUDO_PASSWORD` (`qiditech`), or the password an operator types during an SSH run. `vo-auto-update.service` and the QIDI firmware update unit run as `qidi`, and `vo-status.service` and `vo-addons.service` start installer runs as `qidi`. All of them sudo with the default password. When `bootstrap.py` starts as root (a USB install, `sudo ./install.sh`), it switches to the user who owns `printer_data` and then sudos like any other run.

QIDI's firmware gives `qidi` root without a password through polkit (`openspec/observations/qidi-platform.md`, "The `qidi` password and root"). Moonraker needs that rule to control services, and the polkit on these printers can't narrow it to particular units.

## Goals / Non-Goals

**Goals:** unattended privileged work keeps working after the password changes, and no password is stored anywhere.

**Non-Goals:** keeping processes running as `qidi` from getting root (QIDI's polkit rule already allows it); changing how SSH runs as `qidi` authenticate; hardening QIDI's own services.

## Decisions

### Root through `systemd-run`

Valve Oil's services start their runs with `systemd-run --wait --pipe --collect`, which polkit allows for `qidi` without a password. The run gets a transient unit with `KillMode=process`, so whatever it starts to outlive it survives, as a run started from the status service does today. `--pipe` keeps the run's output and exit status on the service's side, so the status and add-on services track jobs as they do now. The update check unit and the QIDI firmware update unit lose `User=qidi` and start as root directly.

Alternatives: a root service with a fixed request set behind a socket only `qidi` can reach. It would keep `qidi` from getting root through Valve Oil, but `qidi` has root through QIDI's polkit rule anyway, so it would be a lot of code that buys nothing. `systemd-run` for every privileged command in place of sudo would need no helper, but it costs a D-Bus round trip and a transient unit per command, and an install runs hundreds.

### A root helper in the installer

`bootstrap.py` started as root forks a helper before it switches to the printer's user. The helper stays root, in its own session, and runs the commands the installer sends it over a socket pair: the command line, the working directory, the input, output, and error file descriptors (passed with `SCM_RIGHTS`), and whether to start a new session. It answers with the exit status, and on request it stops the command. Its commands get sudo's environment (`secure_path`, root's `HOME`), unless the request carries one, as starting an update's new installer does. `sudo.py` sends `run_sudo` and `popen_sudo` commands to the helper when there is one, `authenticate_sudo` returns without asking, and the password is ignored. Without a helper, `sudo.py` works as today.

Every file the installer writes still gets the printer user's owner. Since the installer no longer has root, the kernel marks it non-dumpable (`suid_dumpable` is 0), and other `qidi` processes can't trace it.

An update's new installer is started through the helper as root, so it forks its own helper.

### Password change

Valve Oil UI asks for the current and the new password and sends both to the status service. The service checks the current one with `sudo -k -S -v`, which checks the `qidi` password. It refuses an empty new password, one shorter than 8 characters, QIDI's default, and one with a colon or a line break. Then it sets the new one with `chpasswd` through `systemd-run`, with the password on standard input. The password never reaches a command line, an environment, logs, status, or support bundles.

### Moving existing installs

An earlier release's update check or **Update now** runs this release's `install.sh --yes` as `qidi`, without a terminal, with `VO_INSTALLER_LOCK_HELD=1` and the installer lock held. A run started that way can't ask for the password, so `bootstrap.py` starts itself again as root through `systemd-run`, passing the run's `VO_` environment but not `VO_SUDO_PASSWORD`, and returns its exit status. It first checks that `systemd-run` starts a unit as root, and otherwise goes on as `qidi` with sudo as before. So the update to this version works whatever the password is. That install rewrites the units, and later unattended runs start as root.

## Risks / Trade-offs

- [QIDI or the operator removes the polkit rule] → unattended runs fail and say `systemd-run` couldn't start them as root. SSH runs still work with the password.
- [A command depended on sudo's environment or working directory] → the helper gives commands sudo's environment and the installer's working directory.
- [An old release can't use the helper] → its own steps sudo with the default password as before. The installer it hands over to starts itself as root.
