"""Valve Oil's status service (installer/system/vo_status.py) as the VO screen asks it, as Valve Oil UI's
ui/src/state/valve-oil.ts does: the status and the Wi-Fi body, read while a screen shows them, and the actions both UIs
start through it (Check now, Update now, uninstall, the touchscreen switch, a Wi-Fi scan).

The service listens on loopback only. Valve Oil UI reaches it through nginx, which checks Moonraker's authorization
first, and the VO screen, on the printer itself, reaches it directly. Every request runs on the poller's thread or its
own, so the screen never waits on one.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from .session import Failed

SERVICE = "http://127.0.0.1:7133"
ACTION_HEADER = ("X-Valve-Oil", "status")
TIMEOUT = 10.0
# Valve Oil UI's VO_STATUS_POLL_BUSY_MS and VO_STATUS_POLL_IDLE_MS.
POLL_BUSY = 2.0
POLL_IDLE = 10.0
# How long a screen's interest in a reading lasts after it last asked; a shown screen asks on each redraw.
WATCH_SECONDS = 15.0
READINGS = ("status", "wifi")

LOG = logging.getLogger(__name__)

Done = Callable[[Optional[Mapping[str, Any]], Optional["ServiceError"]], None]


@dataclass(frozen=True)
class Blocker:
    code: str
    message: str


class ServiceError(Exception):
    """A refused or failed request: the service's own error, and every reason it gave when it refused (409)."""

    def __init__(self, message: str, blocked_by: Sequence[Blocker] = ()):
        super().__init__(message)
        self.blocked_by = tuple(blocked_by)


def blockers(value: Any) -> Tuple[Blocker, ...]:
    """A blocked_by list as the service sends it, without entries it couldn't have sent."""
    if not isinstance(value, list):
        return ()
    return tuple(Blocker(str(item.get("code") or ""), str(item.get("message") or ""))
                 for item in value if isinstance(item, Mapping))


def blocked_text(blocked_by: Sequence[Blocker], words: Mapping[str, str], *, none: str = "Not available right now.",
                 other: str = "Not available now: {message}.") -> str:
    """Each reason in `words`, or as the printer says it: a recovery's message names what to run first."""
    if not blocked_by:
        return none
    return " ".join(words[item.code] if item.code in words
                    else sentence(item.message) if item.code == "recovery_required"
                    else other.format(message=item.message) for item in blocked_by)


def sentence(text: str) -> str:
    """voSentence: the printer's message as a sentence."""
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text.endswith((".", "!", "?")) else text + "."


def busy_reading(name: str, value: Any) -> bool:
    """Whether a reading is changing quickly: a run, job, or check under way, or a Wi-Fi scan."""
    if not isinstance(value, Mapping):
        return False
    if name == "wifi":
        scan = value.get("scan")
        return isinstance(scan, Mapping) and scan.get("state") == "scanning"
    check = value.get("check")
    return bool(value.get("busy")) or (isinstance(check, Mapping) and bool(check.get("running")))


class StatusService:
    """The status service's readings, polled only while a screen watches them, and its actions."""

    def __init__(self, *, on_change: Callable[[], None], base: str = SERVICE,
                 urlopen: Callable = urllib.request.urlopen, monotonic: Callable[[], float] = time.monotonic):
        self._on_change, self._base, self._urlopen, self._monotonic = on_change, base, urlopen, monotonic
        self._lock = threading.Lock()  # guards the dictionaries below
        self._data: Dict[str, Any] = {}
        self._watched: Dict[str, float] = {}  # until when each reading is wanted
        self._due: Dict[str, float] = {}  # when each reading is read next
        self._wake = threading.Event()
        self._stopped = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._poll, name="vo-status", daemon=True).start()

    def close(self) -> None:
        self._stopped.set()
        self._wake.set()

    # ---- readings ----

    def status(self) -> Any:
        """The status: a mapping, None before the first answer, or Failed when the service didn't answer."""
        return self._watch("status")

    def wifi(self) -> Any:
        """The Wi-Fi body, as status() answers."""
        return self._watch("wifi")

    def peek(self, name: str) -> Any:
        """A reading as last read, without asking for it to be kept fresh."""
        with self._lock:
            return self._data.get(name)

    def refresh(self, name: str) -> None:
        """Read `name` again now, as after an action changed it."""
        with self._lock:
            self._due[name] = 0.0
        self._wake.set()

    def _watch(self, name: str) -> Any:
        with self._lock:
            first = self._watched.get(name, 0.0) <= self._monotonic()
            self._watched[name] = self._monotonic() + WATCH_SECONDS
            value = self._data.get(name)
        if first:
            self._wake.set()
        return value

    # ---- actions ----

    def post(self, action: str, body: Mapping[str, Any], done: Done) -> None:
        """POST api/<action> on its own thread; `done` gets the answer or a ServiceError, then the readings the
        action changes are read again."""
        threading.Thread(target=self._post, args=(action, dict(body), done), name=f"vo-status-{action}",
                         daemon=True).start()

    def _post(self, action: str, body: dict, done: Done) -> None:
        request = urllib.request.Request(f"{self._base}/api/{action}", data=json.dumps(body).encode(), method="POST",
                                         headers={"Content-Type": "application/json", ACTION_HEADER[0]: ACTION_HEADER[1]})
        try:
            answer, error = self._send(request), None
        except ServiceError as exc:
            answer, error = None, exc
        done(answer, error)
        self.refresh("wifi" if action == "wifi-scan" else "status")
        self._on_change()

    def _send(self, request: urllib.request.Request) -> Mapping[str, Any]:
        try:
            with self._urlopen(request, timeout=TIMEOUT) as response:
                return _json(response.read())
        except urllib.error.HTTPError as exc:
            body = _json(exc.read())
            raise ServiceError(str(body.get("error") or f"HTTP {exc.code}"), blockers(body.get("blocked_by"))) from exc
        except (OSError, ValueError) as exc:
            raise ServiceError(f"Valve Oil's status service didn't answer: {exc}") from exc

    # ---- the poller's thread ----

    def _poll(self) -> None:
        while not self._stopped.is_set():
            wait = self.poll_once()
            self._wake.wait(wait)
            self._wake.clear()

    def poll_once(self) -> Optional[float]:
        """Read each watched reading that is due; seconds until the next is due, or None while none is watched."""
        now = self._monotonic()
        with self._lock:
            due = [name for name in READINGS if self._watched.get(name, 0.0) > now and self._due.get(name, 0.0) <= now]
        for name in due:
            request = urllib.request.Request(f"{self._base}/api/{name}")
            try:
                value: Any = self._send(request)
            except ServiceError as exc:
                LOG.info("The status service's %s couldn't be read: %s", name, exc)
                value = Failed(str(exc))
            with self._lock:
                self._data[name] = value
                self._due[name] = self._monotonic() + (POLL_BUSY if busy_reading(name, value) else POLL_IDLE)
            self._on_change()
        with self._lock:
            now = self._monotonic()
            waits = [max(0.0, self._due.get(name, 0.0) - now) for name in READINGS if self._watched.get(name, 0.0) > now]
        return min(waits) if waits else None


def _json(raw: bytes) -> Mapping[str, Any]:
    try:
        value = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return value if isinstance(value, Mapping) else {}
