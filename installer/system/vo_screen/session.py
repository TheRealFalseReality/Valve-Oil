"""Moonraker and Klipper as the screens see them: the connection, what Klipper reports having, its status, and the
data the screens ask Moonraker for (file lists, metadata, history, presets, QIDI's filament lists).

Each time Moonraker connects or Klipper becomes ready, a worker thread reads Klipper's objects, settings, and commands,
builds the printer model, and subscribes to the fields the screens use, as Valve Oil UI's printer.ts initKlippy does.
Until Klipper is ready it asks again every 2 seconds. on_change() is called, from any thread, whenever any of it
changes, so the screen can redraw.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, FrozenSet, Mapping, Optional, Set, Tuple

from . import moonraker
from .moonraker import Connection, Disconnected, Reply, RpcError
from .printer import PrinterModel, build_model, subscription
from .status import Status, StatusStore

HTTP = "http://127.0.0.1:7125"
CLIENT_NAME = "VO screen"
RETRY_SECONDS = 2.0
REFETCH_SECONDS = 1.0  # a key is fetched again at most this often, so a burst of file changes can't keep Moonraker busy
FAILED_REFETCH_SECONDS = 30.0

LOG = logging.getLogger(__name__)


class Failed:
    """What a fetch that failed stores, so a screen can say so instead of asking again and again."""

    def __init__(self, reason: str):
        self.reason = reason


@dataclass(frozen=True)
class State:
    connected: bool
    klippy: str  # Moonraker's klippy_state: ready, startup, shutdown, error, or disconnected
    message: str
    model: Optional[PrinterModel]
    status: Status
    components: FrozenSet[str]

    @property
    def ready(self) -> bool:
        return self.connected and self.klippy == "ready" and self.model is not None


class Session:
    def __init__(self, *, on_change: Callable[[], None], version: str = "", http: str = HTTP,
                 connect: Callable = moonraker.unix_socket, wait: Optional[Callable[[float], bool]] = None,
                 urlopen: Callable = urllib.request.urlopen, monotonic: Callable[[], float] = time.monotonic):
        self._on_change, self._version, self._http, self._urlopen = on_change, version, http, urlopen
        self._monotonic = monotonic
        self._status = StatusStore()
        self._lock = threading.Lock()  # guards the fields below
        self._connected = False
        self._klippy, self._message = "disconnected", ""
        self._model: Optional[PrinterModel] = None
        self._components: FrozenSet[str] = frozenset()
        self._data: Dict[str, Any] = {}
        self._stale: Set[str] = set()
        self._loading: Set[str] = set()
        self._fetched: Dict[str, float] = {}
        self._events: "queue.Queue[str]" = queue.Queue()
        self._stopped = threading.Event()
        self.connection = Connection(on_notify=self._notified, on_state=self._connection_changed, connect=connect,
                                     wait=wait)
        self._worker: Optional[threading.Thread] = None

    def start(self) -> None:
        self._worker = threading.Thread(target=self._sync, name="klipper-sync", daemon=True)
        self._worker.start()
        self.connection.start()

    def close(self) -> None:
        self._stopped.set()
        self._events.put("stop")
        self.connection.close()

    def state(self) -> State:
        with self._lock:
            return State(self._connected, self._klippy, self._message, self._model, self._status.snapshot(),
                         self._components)

    # ---- sending ----

    def gcode(self, script: str, done: Optional[Reply] = None) -> None:
        self.connection.request("printer.gcode.script", {"script": script}, done)

    def rpc(self, method: str, params: Optional[dict] = None, done: Optional[Reply] = None) -> None:
        self.connection.request(method, params, done)

    # ---- data the screens ask for, fetched once until forgotten ----

    def fetch(self, key: str, method: str, params: Optional[dict] = None) -> Any:
        """The answer to `method`: the last one while a newer one is on its way, None before the first, or Failed."""
        value, claimed = self._claim(key)
        if claimed:
            self.connection.request(method, params, lambda result, error: self._store(key, result, error))
        return value

    def fetch_file(self, key: str, root: str, path: str) -> Any:
        """A file's text from Moonraker's file API, as fetch() answers."""
        value, claimed = self._claim(key)
        if claimed:
            url = f"{self._http}/server/files/{root}/{urllib.parse.quote(path)}"
            threading.Thread(target=self._download, args=(key, url), name="moonraker-file", daemon=True).start()
        return value

    def forget(self, *prefixes: str) -> None:
        """Fetch these keys again when next asked for, keeping what they hold until the new answer comes."""
        with self._lock:
            self._stale.update(key for key in self._data if key.startswith(prefixes))
        self._on_change()

    def _claim(self, key: str) -> Tuple[Any, bool]:
        """What `key` holds, and whether this caller should fetch it: it is missing, stale, or failed, isn't on its
        way, and wasn't asked for too recently."""
        with self._lock:
            now = self._monotonic()
            failed = isinstance(self._data.get(key), Failed)
            wanted = key not in self._data or key in self._stale or failed
            wait = FAILED_REFETCH_SECONDS if failed else REFETCH_SECONDS
            claimed = wanted and key not in self._loading and now - self._fetched.get(key, -wait) >= wait
            if claimed:
                self._loading.add(key)
                self._fetched[key] = now
            return self._data.get(key), claimed

    def _store(self, key: str, result: Any, error: Optional[Exception]) -> None:
        with self._lock:
            self._loading.discard(key)
            self._stale.discard(key)
            self._data[key] = Failed(str(error)) if error is not None else result
        self._on_change()

    def _download(self, key: str, url: str) -> None:
        try:
            with self._urlopen(url, timeout=10) as response:
                text = response.read().decode("utf-8", errors="replace")
        except (OSError, urllib.error.URLError) as exc:
            self._store(key, None, exc)
            return
        self._store(key, text, None)

    # ---- Moonraker's events (on the connection's thread) ----

    def _connection_changed(self, connected: bool) -> None:
        with self._lock:
            self._connected = connected
            if not connected:
                self._klippy, self._message = "disconnected", ""
                self._data.clear()
                self._stale.clear()
                self._loading.clear()
                self._fetched.clear()
        if connected:
            self._events.put("open")
        self._on_change()

    def _notified(self, method: str, params: list) -> None:
        if method == "notify_status_update" and params and isinstance(params[0], Mapping):
            self._status.update(params[0])
        elif method in ("notify_klippy_ready", "notify_klippy_shutdown", "notify_klippy_disconnected"):
            if method != "notify_klippy_ready":  # ready once the model is read again
                with self._lock:
                    self._klippy = method[len("notify_klippy_"):]
            self._events.put(method)
        elif method == "notify_filelist_changed":
            self.forget("files", "meta:")
            return
        elif method == "notify_history_changed":
            self.forget("history")
            return
        else:
            return
        self._on_change()

    # ---- the worker thread ----

    def _sync(self) -> None:
        event = self._events.get()
        while event != "stop":
            if event == "open":
                self._identify()
            ready = self._load_klippy()
            try:
                event = self._events.get(timeout=None if ready else RETRY_SECONDS)
            except queue.Empty:
                event = "retry"

    def _identify(self) -> None:
        params = {"client_name": CLIENT_NAME, "version": self._version, "type": "display",
                  "url": "https://github.com/thelegendtubaguy/Valve-Oil"}
        try:
            self.connection.call("server.connection.identify", params)
        except (RpcError, Disconnected, TimeoutError) as exc:
            LOG.info("Moonraker didn't take the VO screen's identification: %s", exc)

    def _load_klippy(self) -> bool:
        """Read what Klipper has and subscribe; False when Klipper isn't ready or a request failed."""
        try:
            info = _mapping(self.connection.call("server.info"))
            with self._lock:
                self._components = frozenset(info.get("components") or ())
            if info.get("klippy_state") != "ready":
                message = _mapping(self.connection.call("printer.info")).get("state_message", "")
                self._set_klippy(str(info.get("klippy_state") or "startup"), str(message))
                return False
            objects = [str(obj) for obj in _mapping(self.connection.call("printer.objects.list")).get("objects") or ()]
            query = _mapping(self.connection.call("printer.objects.query",
                                                  {"objects": {"configfile": ["settings"], "gcode": ["commands"]}}))
            status = _mapping(query.get("status"))
            model = build_model(objects, _mapping(_mapping(status.get("configfile")).get("settings")),
                                list(_mapping(_mapping(status.get("gcode")).get("commands"))))
            self._subscribe(objects)
        except (RpcError, Disconnected, TimeoutError) as exc:
            LOG.info("Klipper's state couldn't be read: %s", exc)
            return False
        with self._lock:
            self._model, self._klippy, self._message = model, "ready", ""
            # Klipper reads the filament lists as it starts, so they are read again too.
            self._stale.update(key for key in self._data if key.startswith("lists:"))
        self._on_change()
        return True

    def _subscribe(self, objects: list) -> None:
        done = threading.Event()
        failure: list = []

        def subscribed(result: Any, error: Optional[Exception]) -> None:
            # On the connection's thread, before any update sent after this answer is merged.
            if error is None and isinstance(result, Mapping):
                self._status.replace(result.get("status") or {})
            else:
                failure.append(error or Disconnected("no status"))
            done.set()

        self.connection.request("printer.objects.subscribe", {"objects": subscription(objects)}, subscribed)
        if not done.wait(moonraker.CALL_TIMEOUT):
            raise TimeoutError("printer.objects.subscribe: no answer")
        if failure:
            raise failure[0]

    def _set_klippy(self, klippy: str, message: str) -> None:
        with self._lock:
            self._klippy, self._message = klippy, message
        self._on_change()


def _mapping(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}
