from __future__ import annotations

import getpass
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from typing import Callable

from . import messages
from .errors import InstallerError

PUBLIC_DEFAULT_SUDO_PASSWORD = "qiditech"
SUDO_PASSWORD_ENV = "VO_SUDO_PASSWORD"
RunFn = Callable[..., subprocess.CompletedProcess]


class SudoError(InstallerError):
    pass


# The password the operator typed this run, so steps after the questions run without asking again (install_flow.py).
# Kept in this process only: never in the environment, which child processes inherit.
_entered: str | None = None
# The root helper bootstrap.py forked when this run started as root (bootstrap.start_root_helper): while there is one,
# the commands this module runs go to it instead of sudo, and no password is used or asked for.
_helper: socket.socket | None = None
_HELPER_GONE = "Valve Oil's root helper isn't running."
_HELPER_ANSWER_SECONDS = 30.0


def use_root_helper(channel: socket.socket | None) -> None:
    global _helper
    _helper = channel


def root_helper_active() -> bool:
    return _helper is not None


def authenticate_sudo(*, run: RunFn, environ: dict[str, str], reporter, input_stream) -> str:
    """The password sudo takes for this run: QIDI's default (or VO_SUDO_PASSWORD), else the operator's, asked once.

    With the root helper there is no password to find, and this returns "" without asking."""
    global _entered
    if _helper is not None:
        return ""
    password = environ.get(SUDO_PASSWORD_ENV, PUBLIC_DEFAULT_SUDO_PASSWORD)
    if _accepts(password, run=run):
        return password
    if _entered is not None and _accepts(_entered, run=run):
        return _entered
    fallback = _prompt_sudo_password(reporter=reporter, input_stream=input_stream)
    if fallback is None or not _accepts(fallback, run=run):
        raise SudoError(messages.AUTO_UPDATE_SUDO_FAILED)
    _entered = fallback
    return fallback


def _accepts(password: str, *, run: RunFn) -> bool:
    # -k ignores the credentials sudo cached for this terminal, which would pass any password once the operator had
    # typed theirs; commands run in their own session (board_guard.detached) don't get that cache.
    return run_sudo(["-k", "-v"], run=run, password=password).returncode == 0


def run_sudo_or_raise(
    command: list[str],
    message: str,
    *,
    run: RunFn,
    password: str,
) -> None:
    result = run_sudo(command, run=run, password=password)
    if result.returncode != 0:
        raise SudoError(message)


def run_sudo(
    command: list[str],
    *,
    run: RunFn,
    password: str,
    text: bool = True,
    **kwargs,
) -> subprocess.CompletedProcess:
    """`command` as root, with sudo and `password` through `run`, or through the root helper when there is one."""
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    if _helper is not None:
        return run_as_root(command, stdin=subprocess.DEVNULL, text=text, **kwargs)
    line = password + "\n"
    return run(sudo_command(command), input=line if text else line.encode("utf-8"), text=text, **kwargs)


def run_sudo_ignore_failure(
    command: list[str],
    *,
    run: RunFn,
    password: str,
) -> None:
    run_sudo(
        command,
        run=run,
        password=password,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def popen_sudo(command: list[str], *, password: str):
    """Start `command` as root with its output piped, for a reader that stays running (touch_ui.Touch)."""
    if _helper is not None:
        return RootProcess(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process = subprocess.Popen(sudo_command(command), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL)
    try:
        process.stdin.write((password + "\n").encode("utf-8"))
        process.stdin.close()
    except OSError:
        pass
    return process


def sudo_command(command: list[str]) -> list[str]:
    return ["sudo", "-S", "-p", "", *command]


def run_installer(command: list[str], *, run: RunFn, **kwargs) -> subprocess.CompletedProcess:
    """Run another installer run (`command`, with `cwd` and `env` in kwargs): as root through the root helper when there
    is one, so that run forks its own and needs no password either, and otherwise with `run`, as this run's user."""
    if _helper is not None:
        kwargs.setdefault("env", dict(os.environ))
        return run_as_root(command, **kwargs)
    return run(command, **kwargs)


def run_as_root(
    command: list[str],
    *,
    input=None,
    stdin=None,
    stdout=None,
    stderr=None,
    capture_output: bool = False,
    text: bool = False,
    timeout: float | None = None,
    check: bool = False,
    cwd=None,
    env: dict[str, str] | None = None,
    start_new_session: bool = False,
) -> subprocess.CompletedProcess:
    """subprocess.run for a command the root helper runs; OSError when there is no helper or it has gone."""
    if capture_output:
        if stdout is not None or stderr is not None:
            raise ValueError("stdout and stderr may not be used with capture_output.")
        stdout = stderr = subprocess.PIPE
    if input is not None:
        stdin = subprocess.PIPE
    process = RootProcess(command, stdin=stdin, stdout=stdout, stderr=stderr, cwd=cwd, env=env,
                          start_new_session=start_new_session, text=text)
    try:
        out, err = process.communicate(input, timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    if check and process.returncode:
        raise subprocess.CalledProcessError(process.returncode, command, out, err)
    return subprocess.CompletedProcess(command, process.returncode, out, err)


class RootProcess:
    """A command the root helper runs as root: the part of subprocess.Popen the installer uses.

    Its standard streams are this process's when None, as with Popen, or the given descriptor, file, DEVNULL, or a
    pipe for PIPE (stdin, stdout, stderr then hold this end); stderr may be STDOUT."""

    def __init__(self, args: list[str], *, stdin=None, stdout=None, stderr=None, cwd=None, env=None,
                 start_new_session: bool = False, text: bool = False):
        if _helper is None:
            raise OSError(_HELPER_GONE)
        self.args = args
        self.pid: int | None = None
        self.returncode: int | None = None
        self.stdin = self.stdout = self.stderr = None
        self._done = threading.Event()
        sent: list[int] = []
        ours: list[int] = []
        try:
            in_fd = self._stream(stdin, 0, "stdin", text, ours)
            out_fd = self._stream(stdout, 1, "stdout", text, ours)
            err_fd = out_fd if stderr == subprocess.STDOUT else self._stream(stderr, 2, "stderr", text, ours)
            self._conn, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            ours.append(theirs.detach())
            sent = [ours[-1], in_fd, out_fd, err_fd]
            if cwd is None:
                # sudo runs a command where its caller is.
                try:
                    cwd = os.getcwd()
                except OSError:
                    pass
            request = {"argv": [os.fspath(item) for item in args], "cwd": None if cwd is None else os.fspath(cwd),
                       "env": env, "new_session": bool(start_new_session)}
            self._conn.sendall(json.dumps(request).encode("utf-8") + b"\n")
            socket.send_fds(_helper, [b"R"], sent)
            # The descriptors stay open here until the helper answers: macOS can lose descriptors in flight when the
            # sender closes them straight away. A request the helper never answers is taken as a helper gone.
            self._conn.settimeout(_HELPER_ANSWER_SECONDS)
            self._reader = self._conn.makefile("rb")
            first = self._message()
            self._conn.settimeout(None)
        except BaseException:
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None:
                    stream.close()
            if hasattr(self, "_conn"):
                self._conn.close()
            raise
        finally:
            for fd in ours:
                os.close(fd)
        if not first:
            for stream in (self.stdin, self.stdout, self.stderr):
                if stream is not None:
                    stream.close()
            self._conn.close()
            raise OSError(_HELPER_GONE)
        if "pid" in first:
            self.pid = first["pid"]
            threading.Thread(target=self._await, daemon=True).start()
        else:
            self._finish(first.get("returncode"))

    def _stream(self, value, inherited: int, name: str, text: bool, ours: list[int]) -> int:
        if value is None:
            return inherited
        if value == subprocess.DEVNULL:
            fd = os.open(os.devnull, os.O_RDWR)
            ours.append(fd)
            return fd
        if value == subprocess.PIPE:
            read_fd, write_fd = os.pipe()
            mine, theirs = (write_fd, read_fd) if name == "stdin" else (read_fd, write_fd)
            ours.append(theirs)
            mode = ("w" if name == "stdin" else "r") + ("" if text else "b")
            setattr(self, name, open(mine, mode))
            return theirs
        if isinstance(value, int):
            return value
        return value.fileno()

    def _message(self) -> dict:
        try:
            line = self._reader.readline()
            message = json.loads(line) if line else {}
        except (OSError, ValueError):
            message = {}
        return message if isinstance(message, dict) else {}

    def _await(self) -> None:
        while True:
            message = self._message()
            if not message or "returncode" in message:
                self._finish(message.get("returncode"))
                return

    def _finish(self, code) -> None:
        # A helper that went away before answering leaves the command's end unknown; sudo answers 1 when it fails.
        self.returncode = code if isinstance(code, int) and not isinstance(code, bool) else 1
        self._done.set()
        try:
            self._reader.close()
            self._conn.close()
        except OSError:
            pass

    def poll(self) -> int | None:
        return self.returncode if self._done.is_set() else None

    def wait(self, timeout: float | None = None) -> int:
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired(self.args, timeout)
        return self.returncode

    def send_signal(self, number: int) -> None:
        if self._done.is_set():
            return
        try:
            self._conn.sendall(json.dumps({"signal": int(number)}).encode("utf-8") + b"\n")
        except OSError:
            pass

    def terminate(self) -> None:
        self.send_signal(signal.SIGTERM)

    def kill(self) -> None:
        self.send_signal(signal.SIGKILL)

    def communicate(self, input=None, timeout: float | None = None):
        results: dict[str, object] = {}
        threads = []
        if self.stdin is not None:
            threads.append(threading.Thread(target=self._write, args=(input,), daemon=True))
        for name in ("stdout", "stderr"):
            if getattr(self, name) is not None:
                threads.append(threading.Thread(target=self._read, args=(name, results), daemon=True))
        for thread in threads:
            thread.start()
        deadline = None if timeout is None else time.monotonic() + timeout
        for thread in threads:
            thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
            if thread.is_alive():
                raise subprocess.TimeoutExpired(self.args, timeout)
        self.wait(None if deadline is None else max(0.0, deadline - time.monotonic()))
        return results.get("stdout"), results.get("stderr")

    def _write(self, data) -> None:
        try:
            if data:
                self.stdin.write(data)
        except OSError:
            pass
        finally:
            try:
                self.stdin.close()
            except OSError:
                pass

    def _read(self, name: str, results: dict) -> None:
        stream = getattr(self, name)
        results[name] = stream.read()
        stream.close()


def _prompt_sudo_password(*, reporter, input_stream) -> str | None:
    if input_stream is None:
        return None
    reporter.prepare_for_prompt()
    use_getpass = input_stream is sys.stdin and getattr(input_stream, "isatty", lambda: False)()
    if hasattr(reporter, "emit_prompt") and not use_getpass:
        reporter.emit_prompt(
            question=messages.AUTO_UPDATE_SUDO_INITIAL_FAILED,
            instruction=messages.AUTO_UPDATE_SUDO_PASSWORD_PROMPT,
        )
    else:
        reporter.line(messages.AUTO_UPDATE_SUDO_INITIAL_FAILED)
    if use_getpass:
        try:
            return getpass.getpass(
                messages.AUTO_UPDATE_SUDO_PASSWORD_PROMPT + " ",
                stream=reporter.stream,
            )
        except EOFError:
            return None
    if not hasattr(reporter, "emit_prompt"):
        reporter.line(messages.AUTO_UPDATE_SUDO_PASSWORD_PROMPT)
    response = input_stream.readline()
    if response == "":
        return None
    return response.rstrip("\n")
