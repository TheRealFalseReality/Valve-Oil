"""Klipper's status as the screens read it: the subscription's first answer, then each notify_status_update merged in.

Klipper sends only the fields that changed. QIDI's multi_color_controller also sends only the changed keys of its
nested objects (task, box, operation, extra), so those merge one level deeper, as Valve Oil UI's printer.ts merges
them. The connection's thread writes and the screen's thread reads, each under the lock.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, Mapping

DEEP_MERGE = frozenset({"multi_color_controller"})

Status = Dict[str, Dict[str, Any]]


def merge_fields(obj: str, previous: Mapping[str, Any] | None, changed: Mapping[str, Any]) -> Dict[str, Any]:
    merged = dict(previous or {})
    if obj not in DEEP_MERGE or previous is None:
        merged.update(changed)
        return merged
    for key, value in changed.items():
        old = merged.get(key)
        merged[key] = {**old, **value} if isinstance(old, dict) and isinstance(value, dict) else value
    return merged


class StatusStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._status: Status = {}

    def replace(self, status: Mapping[str, Mapping[str, Any]]) -> None:
        with self._lock:
            self._status = {obj: dict(fields) for obj, fields in status.items() if isinstance(fields, Mapping)}

    def update(self, changes: Mapping[str, Mapping[str, Any]]) -> None:
        with self._lock:
            for obj, fields in changes.items():
                if isinstance(fields, Mapping):
                    self._status[obj] = merge_fields(obj, self._status.get(obj), fields)

    def clear(self) -> None:
        with self._lock:
            self._status = {}

    def snapshot(self) -> Status:
        """A copy the caller can read without the lock: each object's fields are replaced, never changed, on update."""
        with self._lock:
            return dict(self._status)
