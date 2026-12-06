"""The root helper: a run Valve Oil's services start as root does its privileged steps without the `qidi` password.

Operators may change the password; automatic updates, Update now, Uninstall, add-on changes, and the QIDI firmware
update continuing at boot must keep working. bootstrap.py, started as root, forks the helper and switches to the
printer's user, and sudo.py sends what it would run with sudo to the helper. These tests run the real helper in a
thread of the test process, as the test's user, and check the commands behave as they do through sudo.
"""
from __future__ import annotations

import io
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from installer.runtime import bootstrap, sudo


def _no_run(*args, **kwargs):
    raise AssertionError(f"sudo was run: {args}")


class RootHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        installer_end, helper_end = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server = threading.Thread(target=bootstrap.serve_root_helper, args=(helper_end,), daemon=True)
        self.server.start()
        self.helper_end = helper_end
        sudo.use_root_helper(installer_end)
        self.addCleanup(self._stop, installer_end)

    def _stop(self, installer_end: socket.socket) -> None:
        sudo.use_root_helper(None)
        installer_end.close()
        self.server.join(5)
        self.helper_end.close()

    def test_commands_need_no_password(self) -> None:
        # The password a run started from a service would have tried is QIDI's default, which no longer works.
        password = sudo.authenticate_sudo(run=_no_run, environ={}, reporter=None, input_stream=None)
        self.assertEqual(password, "")
        result = sudo.run_sudo(["sh", "-c", "echo out; echo err >&2; exit 3"], run=_no_run, password=password,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (3, "out\n", "err\n"))

    def test_command_reads_no_password_from_its_input(self) -> None:
        # sudo took the password from the first line of input, leaving the command an empty input; so does the helper.
        result = sudo.run_sudo(["cat"], run=_no_run, password="qiditech", stdout=subprocess.PIPE, timeout=30)
        self.assertEqual((result.returncode, result.stdout), (0, ""))

    def test_input_binary_output_and_merged_error(self) -> None:
        result = sudo.run_as_root(["sh", "-c", "cat; echo done >&2"], input=b"\x00\xffdata", stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=30)
        self.assertEqual(result.stdout, b"\x00\xffdatadone\n")
        reading = sudo.run_sudo(["printf", "\\001\\377"], run=_no_run, password="", text=False,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
        self.assertEqual((reading.returncode, reading.stdout, reading.stderr), (0, b"\x01\xff", b""))

    def test_output_to_a_file(self) -> None:
        # The firmware update's installer run writes into the update's log.
        with tempfile.TemporaryFile() as log:
            result = sudo.run_as_root(["echo", "logged"], stdout=log, stderr=subprocess.STDOUT, timeout=30)
            log.seek(0)
            self.assertEqual((result.returncode, log.read()), (0, b"logged\n"))

    def test_missing_command_fails_as_with_sudo(self) -> None:
        result = sudo.run_sudo(["/nonexistent/vo-command"], run=_no_run, password="", stderr=subprocess.PIPE,
                               timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertIn("/nonexistent/vo-command", result.stderr)

    def test_runs_where_the_installer_is_with_sudos_environment(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            os.chdir(folder)
            self.addCleanup(os.chdir, previous)
            os.environ["VO_ROOT_HELPER_TEST"] = "leaked"
            self.addCleanup(os.environ.pop, "VO_ROOT_HELPER_TEST", None)
            result = sudo.run_sudo(["sh", "-c", 'pwd; echo "$HOME|$PATH|${VO_ROOT_HELPER_TEST-}"'], run=_no_run,
                                   password="", stdout=subprocess.PIPE, timeout=30)
        cwd, env = result.stdout.splitlines()
        self.assertEqual(Path(cwd).resolve(), Path(folder).resolve())
        self.assertEqual(env, f"/root|{bootstrap.SUDO_PATH}|")

    def test_another_installer_run_keeps_its_environment(self) -> None:
        # An update's new installer, and the firmware update's, read the lock and run kind from their environment.
        result = sudo.run_installer(["sh", "-c", 'echo "$VO_LOCK_TEST"'], run=_no_run,
                                    env={"PATH": os.environ.get("PATH", ""), "VO_LOCK_TEST": "held"},
                                    stdout=subprocess.PIPE, text=True)
        self.assertEqual(result.stdout, "held\n")

    def test_timeout_stops_the_command(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pid_file = Path(folder) / "pid"
            with self.assertRaises(subprocess.TimeoutExpired):
                sudo.run_sudo(["sh", "-c", f'echo $$ > {pid_file}; exec sleep 600'], run=_no_run, password="",
                              timeout=0.01)
            self.assertFalse(_running(pid_file))

    def test_new_session(self) -> None:
        # board_guard.detached keeps a firmware write away from the terminal's hangup and Ctrl-C.
        leader = [sys.executable, "-I", "-S", "-c", "import os; print(os.getsid(0) == os.getpid())"]
        detached = sudo.run_sudo(leader, run=_no_run, password="", start_new_session=True, stdout=subprocess.PIPE,
                                 timeout=30)
        self.assertEqual(detached.stdout, "True\n")

    def test_reader_that_stays_running_is_stopped(self) -> None:
        # The USB installer's touch reader (touch_ui.Touch) reads a root process's output until it kills it.
        process = sudo.popen_sudo(["sh", "-c", "echo ready; exec sleep 600"], password="")
        self.assertEqual(os.read(process.stdout.fileno(), 6), b"ready\n")
        self.assertIsNone(process.poll())
        process.kill()
        self.assertEqual(process.wait(timeout=30), -signal.SIGKILL)
        process.stdout.close()

    def test_helper_ends_with_the_installer(self) -> None:
        # Its commands keep running; the helper itself goes once the installer's end closes.
        process = sudo.popen_sudo(["sh", "-c", "exec sleep 600"], password="")
        self.addCleanup(_kill, process.pid)
        self.addCleanup(process.stdout.close)
        channel = sudo._helper
        sudo.use_root_helper(None)
        channel.close()
        self.server.join(5)
        self.assertFalse(self.server.is_alive())
        os.kill(process.pid, 0)
        with self.assertRaises(OSError):
            sudo.run_as_root(["true"])


class HandOverTests(unittest.TestCase):
    """An earlier release's update check or Update now runs this release's installer as qidi, without a terminal. That
    installer starts itself again as root through systemd-run, so the update installs after the operator changed the
    qidi password, which the earlier release's sudo couldn't."""

    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, {"VO_INSTALLER_LOCK_HELD": "1", "VO_STATUS_JOB": "job-1",
                                               "VO_SUDO_PASSWORD": "secret", "HOME": "/home/qidi"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_only_a_handed_over_run_without_root_or_terminal(self) -> None:
        cases = ((1001, False, {}, True), (0, False, {}, False), (1001, True, {}, False),
                 (1001, False, {"VO_INSTALLER_LOCK_HELD": "0"}, False),
                 (1001, False, {"VO_INSTALLER_LOCK_HELD": "", "TLTG_OPTIMIZED_INSTALLER_LOCK_HELD": "1"}, True))
        for uid, tty, env, expected in cases:
            with self.subTest(uid=uid, tty=tty, env=env), mock.patch.dict(os.environ, env), \
                    mock.patch.object(bootstrap.os, "geteuid", return_value=uid), \
                    mock.patch.object(bootstrap.os, "isatty", return_value=tty):
                self.assertEqual(bootstrap.handed_over_without_root(), expected)

    def test_runs_again_as_root_with_the_run_s_environment_but_no_password(self) -> None:
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            return subprocess.CompletedProcess(command, 0 if len(calls) == 1 else 7)

        with mock.patch.object(bootstrap.shutil, "which", return_value="/bin/systemd-run"), \
                mock.patch.object(bootstrap.subprocess, "run", side_effect=run):
            self.assertEqual(bootstrap.run_again_as_root(["install", "--yes", "--plain"]), 7)
        probe, again = calls
        self.assertEqual(probe, [*bootstrap.SYSTEMD_RUN, "/bin/true"])
        self.assertEqual(again[:len(bootstrap.SYSTEMD_RUN)], list(bootstrap.SYSTEMD_RUN))
        self.assertIn("--setenv=VO_INSTALLER_LOCK_HELD=1", again)
        self.assertIn("--setenv=VO_STATUS_JOB=job-1", again)
        self.assertFalse(any("secret" in item or "HOME=" in item for item in again))
        self.assertEqual(again[-4:], [os.path.abspath(bootstrap.__file__), "install", "--yes", "--plain"])

    def test_goes_on_as_the_printer_user_when_systemd_run_is_refused(self) -> None:
        refused = subprocess.CompletedProcess([], 1)
        with mock.patch.object(bootstrap.shutil, "which", return_value="/bin/systemd-run"), \
                mock.patch.object(bootstrap.subprocess, "run", return_value=refused) as run:
            self.assertIsNone(bootstrap.run_again_as_root(["install"]))
        self.assertEqual(run.call_count, 1)

    def test_main_returns_the_root_run_s_status(self) -> None:
        with mock.patch.object(bootstrap, "handed_over_without_root", return_value=True), \
                mock.patch.object(bootstrap, "run_again_as_root", return_value=3) as again, \
                mock.patch.object(bootstrap, "run_as_printer_user", side_effect=AssertionError("ran here")):
            self.assertEqual(bootstrap.main(["install", "--yes"]), 3)
        again.assert_called_once_with(["install", "--yes"])


class WithoutHelperTests(unittest.TestCase):
    """A run started as `qidi`, as an operator's over SSH, uses sudo and the password as before."""

    def test_sudo_with_the_password(self) -> None:
        calls = []

        def run(command, **kwargs):
            calls.append((command, kwargs.get("input")))
            return subprocess.CompletedProcess(command, 0, "", "")

        sudo.run_sudo(["systemctl", "daemon-reload"], run=run, password="secret")
        self.assertEqual(calls, [(["sudo", "-S", "-p", "", "systemctl", "daemon-reload"], "secret\n")])

    def test_asks_when_the_default_is_refused(self) -> None:
        def run(command, **kwargs):
            return subprocess.CompletedProcess(command, 0 if kwargs.get("input") == "mine\n" else 1)

        class Reporter:
            def prepare_for_prompt(self): pass
            def line(self, text): pass

        sudo._entered = None
        self.addCleanup(setattr, sudo, "_entered", None)
        password = sudo.authenticate_sudo(run=run, environ={}, reporter=Reporter(), input_stream=io.StringIO("mine\n"))
        self.assertEqual(password, "mine")


def _running(pid_file: Path) -> bool:
    try:
        os.kill(int(pid_file.read_text(encoding="utf-8")), 0)
    except (OSError, ValueError):
        return False
    return True


def _kill(pid) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
