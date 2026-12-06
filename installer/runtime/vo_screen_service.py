"""The VO screen's host files: its unit, its fallback unit, the start check both touchscreen apps run, the drop-in that
gives QIDI's app that check, the backlight rule, and the checked copy of the app the unit runs.

The units, the check program, the drop-in, and the rule are guarded host patches (system_optimizations.py), which
every install makes and uninstall removes. touchscreen.py says how the two apps share the screen.

The app runs as qidi, from a copy under APP_DIR that only root can change, and never from ~/valve-oil, which qidi can
write and an update replaces under a running process. The copy holds the VO screen's package, the drawing modules it
builds on, and their images (APP_FILES, APP_TREES), with a marker that records the copied files' digest, written into
the copy before it takes APP_DIR's place in two renames. An install replaces it once the installed bundle has settled
(runner.py, after settle_installed_bundle), and an update that is rolled back puts the restored bundle's copy back
(auto_update.py); each then restarts the VO screen if it runs (touchscreen.restart). A directory at APP_DIR without the
marker isn't Valve Oil's and is left alone, and then the VO screen counts as not installed, so QIDI's app keeps the
screen. Uninstall removes the copy after the units.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from . import messages
from .errors import InstallerError
from .naming import CACHE_DIRECTORY, has_marker
from .touchscreen import FALLBACK_FILE, QIDI_APP, VO_SCREEN

CHECK_OPERATION = "vo_screen_check"
FALLBACK_UNIT_OPERATION = "vo_screen_fallback_unit"
UNIT_OPERATION = "vo_screen_unit"
QIDI_DROPIN_OPERATION = "vo_screen_qidi_dropin"
BACKLIGHT_RULE_OPERATION = "vo_screen_backlight_rule"

UNIT_FILE = f"/etc/systemd/system/{VO_SCREEN}"
FALLBACK_UNIT = "vo-screen-fallback.service"
FALLBACK_UNIT_FILE = f"/etc/systemd/system/{FALLBACK_UNIT}"
CHECK_FILE = "/usr/local/lib/vo_screen_check.py"
CHECK_PAYLOAD = Path(__file__).resolve().parents[1] / "system/vo_screen_check.py"
QIDI_DROPIN_FILE = f"/etc/systemd/system/{QIDI_APP}.d/vo-screen.conf"
BACKLIGHT_RULE_FILE = "/etc/udev/rules.d/99-vo-screen-backlight.rules"
APP_DIR = "/usr/local/lib/vo-screen"
APP_MARKER_NAME = ".vo-screen"
APP_MARKER = f"{APP_DIR}/{APP_MARKER_NAME}"
# The VO screen's entry point, run from APP_DIR; the boot animation knows the VO screen by it in a command line.
APP_MODULE = "installer.system.vo_screen"

CHECK_MARKER = "# vo:screen-check\n"
UNIT_MARKER = "# vo:screen-unit\n"
FALLBACK_UNIT_MARKER = "# vo:screen-fallback-unit\n"
QIDI_DROPIN_MARKER = "# vo:screen-qidi-dropin\n"
BACKLIGHT_RULE_MARKER = "# vo:screen-backlight-rule\n"

_CHECK = f"/usr/bin/python3 -I {CHECK_FILE}"

# Started at boot like QIDI's app, and by the touchscreen helper; it starts only while it is the chosen app. It runs
# as qidi with the framebuffer's and touchscreen's groups, off Klipper's CPUs (1 and 2), behind every print-critical
# service, and within a CPU and memory ceiling. -E and -s keep the environment and the user's packages out; the copy
# is the working directory, which -m puts first on the import path. A crash restarts it a few times; once the start
# limit is hit, or at once for a panel it can't draw on, systemd marks it failed and the fallback unit gives the
# screen to QIDI's app.
UNIT_CONTENT = UNIT_MARKER + f"""\
# Valve Oil's touchscreen app, the VO screen, when it is the touchscreen app chosen. Installed by Valve Oil.
[Unit]
Description=Valve Oil touchscreen app (VO screen)
After=network.target
ConditionPathExists={APP_MARKER}
StartLimitIntervalSec=120
StartLimitBurst=4
OnFailure={FALLBACK_UNIT}

[Service]
Type=simple
User=qidi
SupplementaryGroups=video input
WorkingDirectory={APP_DIR}
ExecCondition={_CHECK} vo-screen
ExecStart=/usr/bin/python3 -E -s -B -m {APP_MODULE}
Environment=PYTHONUNBUFFERED=1 MALLOC_ARENA_MAX=2
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=78
Nice=10
CPUAffinity=0 3
CPUQuota=60%
MemoryMax=128M
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
"""

FALLBACK_UNIT_CONTENT = FALLBACK_UNIT_MARKER + f"""\
# Gives the touchscreen to QIDI's app when the VO screen keeps failing, recording why in {FALLBACK_FILE}.
# Installed by Valve Oil.
[Unit]
Description=Valve Oil touchscreen fallback to QIDI's app
ConditionPathExists={CHECK_FILE}

[Service]
Type=oneshot
ExecStart={_CHECK} fallback
"""

# Without the check program, as partway through an uninstall, QIDI's app starts. QIDI's unit restarts the app
# always, and systemd 247 restarts even a start the check skipped, every RestartSec, so the drop-in restarts on
# failure and forces a restart on every exit "always" restarts on: a skipped start stays stopped.
QIDI_DROPIN_CONTENT = QIDI_DROPIN_MARKER + f"""\
# QIDI's touchscreen app starts only when it is the touchscreen app chosen, or the VO screen can't run. Installed by
# Valve Oil.
[Service]
ExecCondition=/bin/sh -c 'test ! -e {CHECK_FILE} || exec {_CHECK} qidi-client'
Restart=on-failure
RestartForceExitStatus=0 SIGHUP SIGINT SIGTERM SIGPIPE
"""

# The kernel makes the backlight's brightness writable by root only; the VO screen dims and wakes the panel.
BACKLIGHT_RULE_CONTENT = BACKLIGHT_RULE_MARKER + """\
# Lets the video group set the touchscreen's backlight, for the VO screen. Installed by Valve Oil.
SUBSYSTEM=="backlight", ACTION=="add|change", RUN+="/bin/chgrp video /sys%p/brightness", RUN+="/bin/chmod g+w /sys%p/brightness"
"""

# The files the VO screen runs, relative to the bundle: the drawing modules it builds on (touch_ui imports the rest),
# its package, and the images both draw. installer/runtime/__init__.py only adds the bundle's vendored packages,
# which the copy doesn't carry.
APP_FILES = (
    "installer/runtime/__init__.py",
    "installer/runtime/touch_ui.py",
    "installer/runtime/touch_canvas.py",
    "installer/runtime/update_screen.py",
    "installer/runtime/qr_code.py",
)
APP_TREES = ("installer/system/vo_screen", "installer/system/touchscreen")
# Written into the copy, so `installer` is a regular package there and no other `installer` on the import path wins.
APP_PACKAGE_INIT = "installer/__init__.py"
APP_PACKAGE_INIT_TEXT = "# The VO screen's copy of the Valve Oil bundle (installer/runtime/vo_screen_service.py).\n"

ABSENT, CURRENT, OUTDATED, FOREIGN = "absent", "current", "outdated", "foreign"


class VoScreenAppError(InstallerError):
    pass


@lru_cache(maxsize=1)
def check_source() -> str:
    try:
        source = CHECK_PAYLOAD.read_text(encoding="utf-8")
    except OSError as exc:
        raise InstallerError(f"The touchscreen start check is missing from the package: {exc}") from exc
    if not source.startswith(CHECK_MARKER):
        raise InstallerError("The touchscreen start check lacks its package marker.")
    compile(source, "vo_screen_check.py", "exec")
    return source


def _patch_created(current: str, desired: str, marker: str, name: str) -> str:
    if current == "" or has_marker(current, marker):
        return desired
    raise InstallerError(f"Existing {name} is unrecognized and was preserved.")


def patch_check(current: str) -> str:
    return _patch_created(current, check_source(), CHECK_MARKER, CHECK_FILE)


def patch_unit(current: str) -> str:
    return _patch_created(current, UNIT_CONTENT, UNIT_MARKER, UNIT_FILE)


def patch_fallback_unit(current: str) -> str:
    return _patch_created(current, FALLBACK_UNIT_CONTENT, FALLBACK_UNIT_MARKER, FALLBACK_UNIT_FILE)


def patch_qidi_dropin(current: str) -> str:
    return _patch_created(current, QIDI_DROPIN_CONTENT, QIDI_DROPIN_MARKER, QIDI_DROPIN_FILE)


def patch_backlight_rule(current: str) -> str:
    return _patch_created(current, BACKLIGHT_RULE_CONTENT, BACKLIGHT_RULE_MARKER, BACKLIGHT_RULE_FILE)


# ---- the checked copy ------------------------------------------------------------------------------------------------


def app_files(bundle_root: Path) -> dict[str, bytes]:
    """The copy's files and their contents, read from the bundle; VoScreenAppError when one is missing or a Python
    file doesn't compile."""
    bundle_root = Path(bundle_root)
    names = list(APP_FILES)
    for tree in APP_TREES:
        directory = bundle_root / tree
        if not directory.is_dir() or directory.is_symlink():
            raise VoScreenAppError(f"The VO screen is missing from the package: {tree}")
        for path in sorted(directory.rglob("*")):
            relative = path.relative_to(bundle_root)
            if "__pycache__" in relative.parts or path.suffix == ".pyc" or path.is_dir():
                continue
            if path.is_symlink() or not path.is_file():
                raise VoScreenAppError(f"The VO screen's files hold something other than a file: {relative.as_posix()}")
            names.append(relative.as_posix())
    files = {}
    for name in names:
        try:
            data = (bundle_root / name).read_bytes()
        except OSError as exc:
            raise VoScreenAppError(f"The VO screen is missing from the package: {name}") from exc
        if name.endswith(".py"):
            try:
                compile(data, name, "exec")
            except (SyntaxError, ValueError) as exc:
                raise VoScreenAppError(f"The VO screen's {name} doesn't compile: {exc}") from exc
        files[name] = data
    files[APP_PACKAGE_INIT] = APP_PACKAGE_INIT_TEXT.encode("utf-8")
    return files


def app_digest(files: dict[str, bytes]) -> str:
    listing = "".join(f"{name} {hashlib.sha256(data).hexdigest()}\n" for name, data in sorted(files.items()))
    return hashlib.sha256(listing.encode("utf-8")).hexdigest()


def app_state(root: Path, files: dict[str, bytes]) -> str:
    """ABSENT, CURRENT (the marker matches and every file is as copied), OUTDATED, or FOREIGN (not Valve Oil's)."""
    directory = Path(root) / APP_DIR.lstrip("/")
    if not directory.exists() and not directory.is_symlink():
        return ABSENT
    marker = directory / APP_MARKER_NAME
    if directory.is_symlink() or not directory.is_dir() or marker.is_symlink() or not marker.is_file():
        return FOREIGN
    try:
        if marker.read_text(encoding="utf-8").strip() != app_digest(files):
            return OUTDATED
        for name, data in files.items():
            path = directory / name
            if path.is_symlink() or not path.is_file() or path.read_bytes() != data:
                return OUTDATED
    except OSError:
        return OUTDATED
    return CURRENT


def deploy_app(bundle_root: Path, *, root: Path, sudo, work: Path) -> bool:
    """Put the copy of `bundle_root`'s VO screen in place; whether it changed. `sudo(command)` runs a command as root,
    and is None under a test's system root. `work` is a directory the printer user writes the copy in first.
    VoScreenAppError when it can't."""
    files = app_files(bundle_root)
    state = app_state(root, files)
    if state == CURRENT:
        return False
    if state == FOREIGN:
        raise VoScreenAppError(f"{APP_DIR} isn't Valve Oil's and was left alone; QIDI's app keeps the touchscreen.")
    digest = app_digest(files)
    if sudo is None:
        _deploy_directly(Path(root) / APP_DIR.lstrip("/"), files, digest)
        return True
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    staged = Path(tempfile.mkdtemp(prefix="vo-screen-", dir=work))
    try:
        _write_tree(staged, files, digest)
        staging, previous = f"{APP_DIR}.vo-staging", f"{APP_DIR}.vo-previous"
        commands = [
            ["rm", "-rf", "--one-file-system", staging, previous],
            ["cp", "-R", str(staged), staging],
            ["chown", "-R", "root:root", staging],
            ["chmod", "-R", "u=rwX,go=rX", staging],
            # Compiled ahead, as root, so the VO screen starts without compiling what it can't write.
            ["/usr/bin/python3", "-m", "compileall", "-q", "-d", APP_DIR, staging],
            ["sync"],
        ]
        if state == OUTDATED:
            commands.append(["mv", "-T", APP_DIR, previous])
        commands += [["mv", "-T", staging, APP_DIR], ["rm", "-rf", "--one-file-system", previous]]
        for command in commands:
            if sudo(command).returncode:
                raise VoScreenAppError(f"The VO screen could not be copied to {APP_DIR}: {' '.join(command[:2])} failed.")
    finally:
        shutil.rmtree(staged, ignore_errors=True)
    return True


def _write_tree(target: Path, files: dict[str, bytes], digest: str) -> None:
    for name, data in files.items():
        path = target / name
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o644)
    (target / APP_MARKER_NAME).write_text(digest + "\n", encoding="utf-8")


def _deploy_directly(directory: Path, files: dict[str, bytes], digest: str) -> None:
    staging = directory.with_name(directory.name + ".vo-staging")
    previous = directory.with_name(directory.name + ".vo-previous")
    for leftover in (staging, previous):
        shutil.rmtree(leftover, ignore_errors=True)
    staging.parent.mkdir(parents=True, exist_ok=True)
    _write_tree(staging, files, digest)
    if directory.exists():
        os.rename(directory, previous)
    os.rename(staging, directory)
    shutil.rmtree(previous, ignore_errors=True)


def remove_app(*, root: Path, sudo) -> bool:
    """Uninstall: remove the copy when it is Valve Oil's; whether it removed one."""
    directory = Path(root) / APP_DIR.lstrip("/")
    marker = directory / APP_MARKER_NAME
    if directory.is_symlink() or not directory.is_dir() or not marker.is_file():
        return False
    if sudo is None:
        shutil.rmtree(directory)
        return True
    removing = f"{APP_DIR}.vo-removing"
    for command in (["rm", "-rf", "--one-file-system", removing], ["mv", "-T", APP_DIR, removing],
                    ["rm", "-rf", "--one-file-system", removing]):
        if sudo(command).returncode:
            raise VoScreenAppError(f"{APP_DIR} could not be removed.")
    return True


def work_directory(paths) -> Path:
    return Path(paths.printer_data_root).parent / CACHE_DIRECTORY / "vo-screen"


def light_backlight_rule(*, sudo) -> None:
    """Apply the backlight rule now rather than at the next boot."""
    try:
        sudo(["udevadm", "trigger", "--subsystem-match=backlight", "--action=change"])
    except (OSError, subprocess.SubprocessError):
        pass


def settle_app(paths, *, environ, reporter=None, run=subprocess.run, input_stream=None) -> bool:
    """Once the installed bundle has settled, or an update's bundle was rolled back: put paths.bundle_root's copy of
    the VO screen in place and restart the VO screen on it if it runs, or give it the touchscreen when it is chosen and
    QIDI's app runs. An install holding the touchscreen starts the chosen app itself when it ends. Whether the copy
    changed. A copy that can't be made is reported and leaves QIDI's app on the screen; it never fails the run."""
    from . import touchscreen
    from .auto_update import INSTALLED_BUNDLE
    from .install_screen import touchscreen_held
    from .sudo import SudoError, authenticate_sudo, run_sudo

    root = touchscreen.system_root(environ)
    test_root = root != Path("/")
    if not test_root and Path(paths.printer_data_root) != INSTALLED_BUNDLE.parent / "printer_data":
        return False  # not on a printer
    try:
        password = None if test_root else authenticate_sudo(run=run, environ=environ, reporter=reporter,
                                                            input_stream=input_stream)
    except SudoError as exc:
        _say(reporter, messages.VO_SCREEN_NOT_UPDATED.format(reason=exc.message))
        return False

    def sudo(command):
        return run_sudo(command, run=run, password=password or "", timeout=300)

    try:
        changed = deploy_app(paths.bundle_root, root=root, sudo=None if test_root else sudo, work=work_directory(paths))
    except (VoScreenAppError, OSError) as exc:
        _say(reporter, messages.VO_SCREEN_NOT_UPDATED.format(reason=getattr(exc, "message", None) or exc))
        return False
    if not changed:
        return False
    if not test_root:
        light_backlight_rule(sudo=sudo)
    if touchscreen_held():
        return True
    try:
        touchscreen.restart(paths, run=run, sudo=sudo, root=root, units=(touchscreen.VO_SCREEN,))
    except touchscreen.TouchscreenError as exc:
        _say(reporter, messages.VO_SCREEN_NOT_RESTARTED.format(reason=exc))
    return True


def _say(reporter, line: str) -> None:
    if reporter is not None:
        reporter.line(line)
