from __future__ import annotations

import json
import os
import pwd
import shutil
import signal
import socket
import subprocess
import sys
import threading
from pathlib import Path

PRINTER_DATA_ROOT_ENV = "VO_PRINTER_DATA_ROOT"
DEFAULT_PRINTER_DATA_ROOT = "/home/qidi/printer_data"
BUNDLE_DIRECTORY = "valve-oil"  # naming.BUNDLE_ROOT_NAME; this module imports nothing from the bundle


class BootstrapError(RuntimeError):
    pass


# The root helper (start_root_helper). The installer's end of the socket pair sends one byte per command, carrying four
# descriptors: the command's own stream socket, then its standard input, output, and error. On that socket the
# installer sends one JSON line, {argv, cwd, env, new_session}, and may then send {"signal": N}; the helper answers
# {"pid": N} once the command started and {"returncode": N} when it ended.
ROOT_HELPER_FDS = 4
ROOT_HELPER_MAX_REQUEST = 1024 * 1024
ROOT_HELPER_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGKILL)
# A command's environment when the request names none: what sudo gives one on QIDI's firmware (env_reset with
# Debian's secure_path), keeping these from the installer.
SUDO_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
SUDO_KEPT = ("TERM", "LANG", "LANGUAGE", "TZ")


# A run another installer run started without a terminal: an earlier release's update check or Update now handing over
# to this release, or the QIDI firmware update's install. The starting run sets this to "1" and holds the installer
# lock (installer/runtime/auto_update.py LOCK_HELD_ENV, here under the name releases before 26.11.22.3 used too).
HANDED_OVER_ENV = ("VO_INSTALLER_LOCK_HELD", "TLTG_OPTIMIZED_INSTALLER_LOCK_HELD")
# Not needed as root, and kept off systemd-run's command line, which any process can read.
NOT_PASSED_ENV = ("VO_SUDO_PASSWORD", "TLTG_OPTIMIZED_SUDO_PASSWORD")
SYSTEMD_RUN = ("systemd-run", "--quiet", "--wait", "--pipe", "--collect", "--property=KillMode=process")
SYSTEMD_RUN_PROBE_SECONDS = 60


def handed_over_without_root() -> bool:
    """Whether this run was started by another installer run, as the printer's user and without a terminal: one that
    can't ask for the password, and would sudo with QIDI's default."""
    if os.geteuid() == 0 or not any(os.environ.get(name) == "1" for name in HANDED_OVER_ENV):
        return False
    try:
        return not os.isatty(0)
    except OSError:
        return True


def run_again_as_root(argv: list[str]) -> int | None:
    """Run this run again as root through systemd-run, which QIDI's firmware lets the printer's user use without a
    password, and return its exit status. Then an earlier release's automatic update installs this one whatever the
    qidi password is. None when systemd-run can't start it as root, and this run goes on as the printer's user."""
    if shutil.which("systemd-run") is None:
        return None
    try:
        probe = subprocess.run([*SYSTEMD_RUN, "/bin/true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=SYSTEMD_RUN_PROBE_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return None
    if probe.returncode != 0:
        return None
    passed = [f"--setenv={name}={value}" for name, value in os.environ.items()
              if (name.startswith(("VO_", "TLTG_")) or name == "PYTHONUNBUFFERED") and name not in NOT_PASSED_ENV]
    command = [*SYSTEMD_RUN, f"--working-directory={os.getcwd()}", *passed,
               sys.executable or "/usr/bin/python3", "-I", "-S", os.path.abspath(__file__), *argv]
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.run(command, stdin=subprocess.DEVNULL).returncode


def start_root_helper() -> socket.socket | None:
    """Fork the root helper and return the installer's end of its socket pair; None when this run isn't root.

    The installer then switches to the printer's user (run_as_printer_user), and the commands it would run with sudo
    go to the helper instead (sudo.py), so a run started as root, as Valve Oil's services start theirs, needs no
    password. The helper runs in its own session, as board_guard.detached runs commands, and ends when the
    installer's end of the pair closes; the commands it started keep running.
    """
    if os.geteuid() != 0:
        return None
    installer_end, helper_end = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - the forked helper; serve_root_helper is tested directly
        code = 0
        try:
            installer_end.close()
            os.setsid()
            serve_root_helper(helper_end)
        except BaseException:
            code = 1
        finally:
            os._exit(code)
    helper_end.close()
    return installer_end


def serve_root_helper(channel: socket.socket) -> None:
    """Run each command the installer sends, as this process's user, until the installer's end closes."""
    while True:
        try:
            data, fds, _flags, _address = socket.recv_fds(channel, 1, ROOT_HELPER_FDS)
        except InterruptedError:
            continue
        if not data:
            for fd in fds:
                os.close(fd)
            return
        if len(fds) != ROOT_HELPER_FDS:
            for fd in fds:
                os.close(fd)
            continue
        threading.Thread(target=_serve_command, args=tuple(fds), daemon=True).start()


def _serve_command(conn_fd: int, stdin: int, stdout: int, stderr: int) -> None:
    conn = socket.socket(fileno=conn_fd)
    with conn, conn.makefile("rb") as reader:
        try:
            request = _helper_request(reader.readline(ROOT_HELPER_MAX_REQUEST))
            if request is None:
                _helper_reply(conn, returncode=1)
                return
            argv, cwd, env, new_session = request
            try:
                process = subprocess.Popen(argv, stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd, env=env,
                                           start_new_session=new_session)
            except OSError as exc:
                # As sudo answers a command it can't run.
                try:
                    os.write(stderr, f"sudo: {argv[0]}: {exc.strerror or exc}\n".encode("utf-8", "replace"))
                except OSError:
                    pass
                _helper_reply(conn, returncode=1)
                return
        finally:
            for fd in (stdin, stdout, stderr):
                os.close(fd)
        _helper_reply(conn, pid=process.pid)
        threading.Thread(target=_forward_signals, args=(reader, process), daemon=True).start()
        _helper_reply(conn, returncode=process.wait())


def _helper_request(line: bytes):
    """(argv, cwd, env, new_session) from a request line, or None when it isn't one."""
    try:
        request = json.loads(line)
    except ValueError:
        return None
    if not isinstance(request, dict):
        return None
    argv, cwd, env = request.get("argv"), request.get("cwd"), request.get("env")
    if not isinstance(argv, list) or not argv or not all(isinstance(item, str) for item in argv):
        return None
    if cwd is not None and not isinstance(cwd, str):
        return None
    if env is None:
        env = {name: value for name, value in os.environ.items() if name in SUDO_KEPT or name.startswith("LC_")}
        env.update(PATH=SUDO_PATH, HOME="/root", USER="root", LOGNAME="root", SHELL="/bin/sh")
    elif not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        return None
    return argv, cwd, env, request.get("new_session") is True


def _forward_signals(reader, process: subprocess.Popen) -> None:
    try:
        for line in reader:
            try:
                number = json.loads(line).get("signal")
            except (ValueError, AttributeError):
                continue
            if number in ROOT_HELPER_SIGNALS and process.poll() is None:
                process.send_signal(number)
    except (OSError, ValueError):
        pass


def _helper_reply(conn: socket.socket, **message) -> None:
    try:
        conn.sendall(json.dumps(message).encode("utf-8") + b"\n")
    except OSError:
        pass



def run_as_printer_user(bundle_root: Path) -> Path:
    """Switch a root run to the user who owns printer_data; return the bundle to run.

    Every file the installer writes then gets the owner and mode an
    unprivileged run gives it, and privileged steps use sudo as they always
    do. A bundle that user can't reach, such as one unpacked under /root by
    `sudo`, is copied into the user's home first. Runs only stdlib code, so
    nothing in the bundle is compiled or written as root.
    """
    if os.geteuid() != 0:
        return bundle_root
    printer_data = Path(os.environ.get(PRINTER_DATA_ROOT_ENV, DEFAULT_PRINTER_DATA_ROOT))
    try:
        owner = pwd.getpwuid(printer_data.stat().st_uid)
    except (OSError, KeyError) as exc:
        raise BootstrapError(f"Could not find the user that owns {printer_data}.") from exc
    if owner.pw_uid == 0:
        raise BootstrapError(f"{printer_data} is owned by root; it should belong to the printer's user, such as qidi.")
    home = Path(owner.pw_dir)
    if not bundle_root.resolve().is_relative_to(home.resolve()):
        bundle_root = copy_bundle(bundle_root, home / BUNDLE_DIRECTORY, owner)
    os.chdir(bundle_root)
    os.initgroups(owner.pw_name, owner.pw_gid)
    os.setgid(owner.pw_gid)
    os.setuid(owner.pw_uid)
    os.environ.update(HOME=owner.pw_dir, USER=owner.pw_name, LOGNAME=owner.pw_name)
    return bundle_root



def copy_bundle(source: Path, target: Path, owner: pwd.struct_passwd) -> Path:
    staging = target.with_name(f".{target.name}.{os.getpid()}")
    previous = target.with_name(f".{target.name}.{os.getpid()}.previous")
    shutil.rmtree(staging, ignore_errors=True)
    shutil.copytree(source, staging, symlinks=True, ignore=shutil.ignore_patterns("__pycache__"))
    for directory, dirnames, filenames in os.walk(staging):
        os.lchown(directory, owner.pw_uid, owner.pw_gid)
        for name in dirnames + filenames:
            os.lchown(os.path.join(directory, name), owner.pw_uid, owner.pw_gid)
    if target.exists() or target.is_symlink():
        os.replace(target, previous)
    os.replace(staging, target)
    shutil.rmtree(previous, ignore_errors=True)
    return target



def bundle_root_from_file(file_path: str) -> Path:
    return Path(file_path).resolve().parents[2]



def prepare_sys_path(bundle_root: Path) -> Path:
    vendor_root = bundle_root / "installer" / "runtime" / "vendor"
    cwd = Path.cwd().resolve()
    cleaned = []
    for entry in sys.path:
        if not entry:
            continue
        try:
            resolved = Path(entry).resolve()
        except OSError:
            cleaned.append(entry)
            continue
        if resolved == cwd:
            continue
        if str(resolved) in {str(bundle_root), str(vendor_root)}:
            continue
        cleaned.append(entry)
    sys.path[:] = [str(vendor_root), str(bundle_root)] + cleaned
    return vendor_root



def validate_vendored_imports(vendor_root: Path) -> None:
    from installer.runtime.vendor_imports import (
        VendoredImportError,
        import_required_vendored_module,
    )

    try:
        import_required_vendored_module("yaml", vendor_root)
    except VendoredImportError as exc:
        raise BootstrapError(
            "Vendored yaml import did not resolve inside installer/runtime/vendor."
        ) from exc


def main(argv: list[str] | None = None) -> int:
    bundle_root = bundle_root_from_file(__file__)
    if handed_over_without_root():
        code = run_again_as_root(list(argv or []))
        if code is not None:
            return code
    try:
        helper = start_root_helper()
        bundle_root = run_as_printer_user(bundle_root)
    except (BootstrapError, OSError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    try:
        vendor_root = prepare_sys_path(bundle_root)
        validate_vendored_imports(vendor_root)
        if helper is not None:
            from installer.runtime.sudo import use_root_helper

            use_root_helper(helper)
        if argv and argv[0] == "update-now":
            # The status service's "update now" run (installer/runtime/update_now.py).
            from installer.runtime.update_now import main as update_now_main

            def cli_main(*, argv, bundle_root):
                return update_now_main(argv=argv[1:], bundle_root=bundle_root)
        elif argv and argv[0] == "thr-rescue":
            # vo-thr-firmware.service, after its THR tool step (installer/runtime/thr_firmware.py).
            from installer.runtime.thr_firmware import boot_main as thr_rescue_main

            def cli_main(*, argv, bundle_root):
                return thr_rescue_main(argv=argv[1:], bundle_root=bundle_root)
        elif argv and argv[0] == "firmware-update":
            # vo-firmware-update.service: the QIDI firmware update run (installer/runtime/firmware_update.py).
            from installer.runtime.firmware_update import main as firmware_update_main

            def cli_main(*, argv, bundle_root):
                return firmware_update_main(argv=argv[1:], bundle_root=bundle_root)
        else:
            from installer.runtime.cli import main as cli_main
    except KeyboardInterrupt:
        sys.stderr.write("Interrupted. No further installer actions will run.\n")
        return 130
    except (BootstrapError, ImportError) as exc:
        sys.stderr.write(f"{exc}\n")
        return 1
    try:
        return cli_main(argv=argv, bundle_root=bundle_root)
    except KeyboardInterrupt:
        sys.stderr.write("Interrupted. No further installer actions will run.\n")
        return 130



if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
