# vo:screen-check
"""Which touchscreen app may start, and the VO screen's fallback to QIDI's app.

Installed by Valve Oil as /usr/local/lib/vo_screen_check.py and run as root by systemd:

  vo_screen_check.py vo-screen     ExecCondition= of vo-screen.service
  vo_screen_check.py qidi-client   ExecCondition= in Valve Oil's drop-in on qidi-client.service
  vo_screen_check.py fallback      vo-screen-fallback.service, the VO screen's OnFailure= unit

The VO screen may start when the operator's choice (CHOICE, written by the installer's switch) is the VO screen, it
is installed, and it hasn't fallen back this boot. QIDI's app may start in every other case. Exit 0 lets the start go
on and exit 1 skips it; systemd counts 1 to 254 from ExecCondition= as a skipped start, not a failure, and leaves the
app that is running alone. A choice that is missing or can't be read means the VO screen. An error reading anything
else lets QIDI's app start and keeps the VO screen from starting, so the touchscreen never has neither app.

The fallback runs once the VO screen's unit has given up restarting it: it records why, with the VO screen's last
error from the journal, in FALLBACK under /run, which the next boot clears, and starts QIDI's app, which the record
allows. The choice stays the VO screen, so the next boot tries it again.
"""
import json
import os
import subprocess
import sys
import time

PRINTER_DATA = "/home/qidi/printer_data"
CHOICE = PRINTER_DATA + "/.vo_screen.json"
FALLBACK = "/run/vo-screen-fallback.json"
VO_SCREEN = "vo-screen.service"
QIDI_APP = "qidi-client.service"
UNIT_FILE = "/etc/systemd/system/" + VO_SCREEN
# The checked copy the VO screen runs from carries this marker once it is complete (vo_screen_service.py).
APP_MARKER = "/usr/local/lib/vo-screen/.vo-screen"
VALVE_OIL, QIDI = "valve_oil", "qidi"
# The VO screen exits with this (EX_CONFIG) on a panel whose size or rotation it doesn't know; its unit doesn't
# restart it then (RestartPreventExitStatus=), so QIDI's app takes the screen at once.
UNSUPPORTED_PANEL = 78
START, SKIP = 0, 1
MAX_ERROR = 300


def at(root, path):
    return os.path.join(root, path.lstrip("/"))


def choice(root="/"):
    """The operator's choice: "valve_oil" or "qidi"."""
    try:
        with open(at(root, CHOICE), encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return VALVE_OIL
    use = data.get("use") if isinstance(data, dict) else None
    return use if use in (VALVE_OIL, QIDI) else VALVE_OIL


def fallen_back(root="/"):
    return os.path.lexists(at(root, FALLBACK))


def installed(root="/"):
    return os.path.isfile(at(root, UNIT_FILE)) and os.path.isfile(at(root, APP_MARKER))


def vo_screen_chosen(root="/"):
    """Whether the VO screen is the app that should be on the touchscreen now."""
    try:
        return choice(root) == VALVE_OIL and installed(root) and not fallen_back(root)
    except (OSError, ValueError):
        return False


def allowed(unit, root="/"):
    return vo_screen_chosen(root) == (unit == VO_SCREEN)


def last_error(run=subprocess.run):
    """The VO screen's own last line in this boot's journal, without systemd's lines about the unit."""
    try:
        result = run(["journalctl", "_SYSTEMD_UNIT=" + VO_SCREEN, "-b", "-n", "20", "-o", "cat", "--no-pager"],
                     capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    return lines[-1][:MAX_ERROR] if lines else None


def fallback(root="/", run=subprocess.run, now=time.time):
    """Record why the VO screen stopped, and start QIDI's app in its place."""
    try:
        shown = run(["systemctl", "show", VO_SCREEN, "--property=ActiveState", "--property=Result",
                     "--property=ExecMainStatus"], capture_output=True, text=True, timeout=20)
        values = dict(line.split("=", 1) for line in (shown.stdout or "").splitlines() if "=" in line)
    except (OSError, subprocess.SubprocessError):
        values = {}
    if values and values.get("ActiveState") != "failed":
        return 0  # it is restarting, or something started it again
    status = values.get("ExecMainStatus", "")
    record = {
        "reason": "unsupported_panel" if status == str(UNSUPPORTED_PANEL) else "failed",
        "result": values.get("Result") or None,
        "exit_status": int(status) if status.isdigit() else None,
        "error": last_error(run),
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now())),
    }
    path = at(root, FALLBACK)
    temporary = path + ".tmp"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    except OSError as exc:
        sys.stderr.write("could not record the VO screen's fallback: %s\n" % exc)
        return 1
    # Without --no-block, systemctl would wait here for QIDI's app, whose start may wait on this unit's job.
    try:
        started = run(["systemctl", "--no-block", "start", QIDI_APP], timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        started = False
    return 0 if started else 1


def main(argv):
    if argv == ["fallback"]:
        return fallback()
    if len(argv) == 1 and argv[0] in ("vo-screen", "qidi-client"):
        return START if allowed(argv[0] + ".service") else SKIP
    sys.stderr.write("usage: vo_screen_check.py vo-screen | qidi-client | fallback\n")
    # An unknown call never keeps QIDI's app off the screen: only the VO screen's check is ever skipped by it.
    return SKIP if argv[:1] == ["vo-screen"] else START


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
