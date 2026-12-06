"""Valve Oil's updates as Valve Oil UI's Updates screen reads them from the status service (ui/src/qidi/vo-status.ts
updateView and updateNowView, and ui/src/screens/Updates.tsx), in its English wording.

The VO screen ships in the same bundle as the status service, so the fallbacks Valve Oil UI keeps for older services
aren't needed here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, List, Mapping, Optional, Tuple

from .system import Blocker, blockers

RUNNING = {"update_now": "Updating…", "automatic": "Automatic update running…",
           "install": "The Valve Oil installer is running…"}
RESULTS = {
    "succeeded": {"update_now": "The update finished", "automatic": "The automatic update finished",
                  "install": "The Valve Oil installer finished", "": "The update finished"},
    "failed": {"update_now": "The update failed", "automatic": "The automatic update failed",
               "install": "The Valve Oil installer failed", "": "The update failed"},
    "interrupted": {"update_now": "The update stopped before it finished",
                    "automatic": "The automatic update stopped before it finished",
                    "install": "The Valve Oil installer stopped before it finished",
                    "": "The update stopped before it finished"},
}
UPDATE_BLOCKED = {
    "run_in_progress": "Available once the running update finishes.",
    "installer_busy": "Valve Oil is checking for updates or installing. Available once it finishes.",
    "check_running": "Valve Oil is checking for updates. Available once the check finishes.",
    "printing": "A print is running or paused. Available once it finishes.",
    "heaters_on": "A heater is on. Available once every heater is off.",
    "printer_state_unknown": "Klipper hasn't said whether the printer is idle. Available once it's ready.",
    "installer_missing": "Valve Oil's installer is missing from the printer. Install Valve Oil again to use Update "
                         "now.",
}
UNINSTALL_BLOCKED = {
    **UPDATE_BLOCKED,
    "firmware_update_pending": "A QIDI firmware update hasn't finished. Finish it with Update now first.",
    "installer_missing": "Valve Oil's installer is missing from the printer. Uninstall over SSH instead.",
}
DONT_POWER_OFF = "Don't turn the printer off until it finishes."


@dataclass(frozen=True)
class Update:
    """An update running, or the last one's result."""

    kind: str  # update_now, automatic, install, or another the service names
    state: str  # running, succeeded, failed, or interrupted
    step: str  # what it is doing, or where it stopped
    message: str
    can_continue: bool

    @property
    def headline(self) -> str:
        if self.state == "running":
            return RUNNING.get(self.kind, "Updating…")
        results = RESULTS.get(self.state, RESULTS["failed"])
        return results.get(self.kind, results[""])


@dataclass(frozen=True)
class UpdateNow:
    offered: bool
    action: str  # install, continue, or finish
    allowed: bool
    blocked_by: Tuple[Blocker, ...]


def _record(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def update(status: Mapping[str, Any]) -> Optional[Update]:
    """updateView: the run record says what an update does and how it ended, and Update now's job stands in for it
    until the run record is written. A run older than the job is an earlier update's."""
    run = _record(status.get("run"))
    job = _record(status.get("job"))
    if job.get("kind") in ("uninstall", "screen"):
        job = {}  # shown where they were asked for
    busy = bool(status.get("busy"))
    started, run_started = str(job.get("started_at") or ""), str(run.get("started_at") or "")
    older = bool(job) and bool(started) and bool(run_started) and run_started < started
    if run and (job.get("run_id") == run.get("id") or not older):
        state = "running" if busy else str(run.get("state") or "")
        stopped = state != "running" and run.get("state") in ("interrupted", "failed")
        return Update(kind=str(run.get("kind") or ""), state=state,
                      step=str(run.get("step_label") or "") if state == "running" or stopped else "",
                      message=str(run.get("message") or ""),
                      can_continue=state == "failed" and bool(run.get("can_continue")))
    if job:
        state = "running" if busy else str(job.get("state") or "")
        return Update(kind="update_now", state=state, step="",
                      message=str(job.get("message") or "") if state == "failed" else "", can_continue=False)
    return None


def update_now(status: Mapping[str, Any], current: Optional[Update]) -> UpdateNow:
    """updateNowView: what Update now would do, and whether it can start."""
    experimental = _record(status.get("auto_update"))
    source_changed = (experimental.get("experimental") is True and _record(status.get("release")).get("channel") != "dev"
                      and experimental.get("source_checked") is False)
    waiting = bool(status.get("pending")) or source_changed
    unfinished = current is not None and current.state in ("failed", "interrupted")
    live = _record(status.get("update_now"))
    blocked = list(blockers(live.get("blocked_by")))
    if status.get("busy") and not any(item.code == "run_in_progress" for item in blocked):
        blocked.insert(0, Blocker("run_in_progress", "another update is still running"))
    action = "continue" if current is not None and current.can_continue else "install" if waiting else "finish"
    return UpdateNow(offered=waiting or unfinished, action=action, allowed=bool(live.get("allowed", True)) and not blocked,
                     blocked_by=tuple(blocked))


def waiting(status: Mapping[str, Any]) -> List[str]:
    """What is waiting to be installed, one line each (waitingText)."""
    boards = {str(board.get("id")): str(board.get("name") or "") for board in status.get("boards") or ()
              if isinstance(board, Mapping)}
    lines = []
    for item in status.get("pending") or ():
        if not isinstance(item, Mapping):
            continue
        kind, version, current = item.get("kind"), item.get("version"), item.get("current")
        if kind == "release":
            if item.get("reinstall"):
                lines.append("Valve Oil needs to be installed again (its files on the printer are missing or changed)")
            elif not version:
                lines.append("A new Valve Oil release")
            else:
                lines.append(f"Valve Oil {version} (this printer has {current})" if current else f"Valve Oil {version}")
        elif kind == "firmware":
            if not version:
                lines.append("A QIDI firmware update")
            else:
                lines.append(f"QIDI firmware {version} (this printer has {current})" if current
                             else f"QIDI firmware {version}")
        else:
            name = boards.get(str(item.get("board"))) or str(item.get("board") or "")
            lines.append(f"New firmware for {name}" if name else "New firmware for a board")
    return lines


def confirm_text(status: Mapping[str, Any], now: UpdateNow) -> str:
    """confirmText: what Update now's confirmation says it will do."""
    pending = [item for item in status.get("pending") or () if isinstance(item, Mapping)]
    release = next((item for item in pending if item.get("kind") == "release"), {})
    if now.action == "continue":
        return ("Continue the QIDI firmware update that stopped? The printer can't be used until the update finishes, "
                "which can take a while. Don't turn the printer off until the update finishes.")
    if now.action == "finish":
        return ("Finish the update that stopped? The printer can't be used until it finishes, which can take a while. "
                "Don't turn the printer off until the update finishes.")
    if any(item.get("kind") != "release" for item in pending):
        return ("Install everything that's waiting now, including QIDI firmware and board firmware? The printer can't "
                "be used until the update finishes, which can take a while. Don't turn the printer off until the "
                "update finishes.")
    version = release.get("version")
    if release.get("reinstall") and version:
        return (f"Install Valve Oil {version} again now? Its files on the printer are missing or changed. Klipper "
                "restarts while it installs, so the printer can't be used for a few minutes.")
    if version:
        return (f"Install Valve Oil {version} now? Klipper restarts while it installs, so the printer can't be used "
                "for a few minutes.")
    return ("Install the latest Valve Oil release now? Klipper restarts while it installs, so the printer can't be used "
            "for a few minutes.")
