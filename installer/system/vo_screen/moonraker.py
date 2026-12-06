"""One JSON-RPC connection to Moonraker, over the Unix socket it serves at printer_data/comms/moonraker.sock.

Each message is a JSON-RPC object followed by ETX (0x03), as Moonraker's Unix socket API frames them. A thread reads
the socket: replies go to the callback their request named, notifications to `on_notify`. Requests can be sent from
any thread; their ids come from one counter under a lock. A frame longer than MAX_FRAME closes the connection, which
then comes back like any dropped one, after a growing wait.

Callbacks run on the reading thread. They must not wait for a reply themselves: call() would wait for the thread that
is running it.
"""
from __future__ import annotations

import itertools
import json
import logging
import socket
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

SOCKET = Path.home() / "printer_data/comms/moonraker.sock"
ETX = b"\x03"
MAX_FRAME = 8 * 1024 * 1024
# Seconds between attempts to connect, growing while Moonraker stays away; the last repeats.
BACKOFF = (0.5, 1.0, 2.0, 5.0, 10.0, 20.0)
CALL_TIMEOUT = 30.0

LOG = logging.getLogger(__name__)

Reply = Callable[[Any, Optional[Exception]], None]


class RpcError(Exception):
    """An error Moonraker answered a request with."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class Disconnected(Exception):
    """The connection closed before the request was answered."""


def unix_socket(path: Path = SOCKET) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.connect(str(path))
    except OSError:
        sock.close()
        raise
    return sock


class Connection:
    """Moonraker's API, connected again whenever it drops.

    on_notify(method, params) gets each notification; on_state(connected) each time the connection opens or closes.
    `connect` makes a connected socket; `wait(seconds)` waits between attempts and returns True once close() is called.
    """

    def __init__(self, *, on_notify: Callable[[str, list], None], on_state: Callable[[bool], None],
                 connect: Callable[[], socket.socket] = unix_socket, wait: Callable[[float], bool] | None = None):
        self._on_notify, self._on_state, self._connect = on_notify, on_state, connect
        self._closed = threading.Event()
        self._wait = wait or self._closed.wait
        self._ids = itertools.count(1)
        self._ids_lock = threading.Lock()
        self._lock = threading.Lock()  # guards _sock and _pending
        self._send_lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._pending: Dict[int, Reply] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="moonraker", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closed.set()
        with self._lock:
            sock = self._sock
        if sock is not None:
            _shut(sock)
        if self._thread is not None:
            self._thread.join(timeout=5)

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._sock is not None

    def _next_id(self) -> int:
        with self._ids_lock:
            return next(self._ids)

    def request(self, method: str, params: dict | None = None, reply: Reply | None = None) -> None:
        """Send a request; `reply(result, error)` gets its answer, or Disconnected when there is none."""
        request_id = self._next_id()
        message = {"jsonrpc": "2.0", "method": method, "id": request_id}
        if params is not None:
            message["params"] = params
        data = json.dumps(message, separators=(",", ":")).encode("utf-8") + ETX
        with self._lock:
            sock = self._sock
            if sock is not None:
                self._pending[request_id] = reply or _ignore
        if sock is None:
            if reply is not None:
                reply(None, Disconnected(f"{method}: Moonraker isn't connected"))
            return
        try:
            with self._send_lock:
                sock.sendall(data)
        except OSError as exc:
            with self._lock:
                lost = self._pending.pop(request_id, None)
            if lost is not None:
                lost(None, Disconnected(f"{method}: {exc}"))
            _shut(sock)

    def call(self, method: str, params: dict | None = None, timeout: float = CALL_TIMEOUT) -> Any:
        """The result of a request, waited for; RpcError, Disconnected, or TimeoutError when there is none. Not from a
        callback (see the module's notes)."""
        done = threading.Event()
        answer: list = []

        def reply(result: Any, error: Optional[Exception]) -> None:
            answer.append((result, error))
            done.set()

        self.request(method, params, reply)
        if not done.wait(timeout):
            raise TimeoutError(f"{method}: no answer from Moonraker in {timeout:g} s")
        result, error = answer[0]
        if error is not None:
            raise error
        return result

    # ---- the reading thread ----

    def _run(self) -> None:
        attempt = 0
        while not self._closed.is_set():
            try:
                sock = self._connect()
            except OSError as exc:
                LOG.info("Moonraker isn't reachable yet: %s", exc)
            else:
                attempt = 0
                self._serve(sock)
            if self._wait(BACKOFF[min(attempt, len(BACKOFF) - 1)]):
                return
            attempt += 1

    def _serve(self, sock: socket.socket) -> None:
        with self._lock:
            self._sock = sock
        if self._closed.is_set():
            _shut(sock)
        self._on_state(True)
        try:
            self._read(sock)
        finally:
            with self._lock:
                self._sock = None
                pending, self._pending = self._pending, {}
            sock.close()
            for reply in pending.values():
                reply(None, Disconnected("Moonraker's connection closed"))
            self._on_state(False)

    def _read(self, sock: socket.socket) -> None:
        buffer = bytearray()
        while True:
            try:
                chunk = sock.recv(65536)
            except OSError as exc:
                LOG.info("Moonraker's connection dropped: %s", exc)
                return
            if not chunk:
                return
            buffer += chunk
            while True:
                end = buffer.find(ETX)
                if end < 0:
                    break
                frame = bytes(buffer[:end])
                del buffer[:end + 1]
                if len(frame) > MAX_FRAME:
                    LOG.warning("Moonraker sent a %d-byte message; reconnecting", len(frame))
                    return
                self._dispatch(frame)
            if len(buffer) > MAX_FRAME:
                LOG.warning("Moonraker sent over %d bytes without ending a message; reconnecting", MAX_FRAME)
                return

    def _dispatch(self, frame: bytes) -> None:
        try:
            message = json.loads(frame)
        except ValueError:
            LOG.warning("Moonraker sent a message that isn't JSON")
            return
        if not isinstance(message, dict):
            return
        if "method" in message:
            params = message.get("params")
            self._on_notify(str(message["method"]), params if isinstance(params, list) else [])
            return
        request_id = message.get("id")
        with self._lock:
            reply = self._pending.pop(request_id, None) if isinstance(request_id, int) else None
        if reply is None:
            return
        error = message.get("error")
        if isinstance(error, dict):
            reply(None, RpcError(int(error.get("code", -1)), str(error.get("message", "Moonraker refused"))))
        else:
            reply(message.get("result"), None)


def _ignore(result: Any, error: Optional[Exception]) -> None:
    if error is not None:
        LOG.info("A request failed: %s", error)


def _shut(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
