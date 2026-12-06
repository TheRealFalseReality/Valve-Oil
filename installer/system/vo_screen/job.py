"""The print as Valve Oil UI reads it (ui/src/state/job.ts), and the print start's stages from Klipper's
print_stats_manager.

Progress has one source at a time, as in jobProgress: QIDI's M73 display progress once the slicer sends it, else the
file position. The start's stage is print_stats_manager.sub_status while main_status is print_start; Valve Oil's
macros set it (macros/start_end.cfg, heaters.cfg, filament.cfg, and each printer's homing.cfg).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

from .printer import NOZZLE, PrinterModel

ACTIVE = ("printing", "paused")
FINISHED = ("complete", "cancelled", "error")
RUNOUT_STATUSES = ("box_filament_exhausted", "ext_filament_exhausted")


@dataclass(frozen=True)
class Job:
    state: str
    filename: str
    print_duration: float
    total_duration: float
    filament_used: float
    message: str
    current_layer: Optional[int]
    total_layers: Optional[int]
    file_progress: float
    display_progress: float
    speed_factor: float
    extrude_factor: float
    z_offset: float
    main_status: str
    sub_status: str

    @property
    def active(self) -> bool:
        """isActive: printing or paused."""
        return self.state in ACTIVE

    @property
    def finished(self) -> bool:
        return self.state in FINISHED

    @property
    def progress(self) -> float:
        """jobProgress."""
        return self.display_progress if self.display_progress > 0 else self.file_progress

    @property
    def starting(self) -> bool:
        return self.state == "printing" and self.main_status == "print_start"

    @property
    def ran_out(self) -> bool:
        """Paused by a runout: a Box slot's or the external spool's."""
        return self.state == "paused" and self.sub_status in RUNOUT_STATUSES


def _number(value, default: float = 0.0) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default


def _layer(value) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def read_job(status: Mapping[str, Mapping]) -> Job:
    """useJob."""
    stats = status.get("print_stats", {})
    info = stats.get("info") if isinstance(stats.get("info"), Mapping) else {}
    move = status.get("gcode_move", {})
    origin = move.get("homing_origin")
    manager = status.get("print_stats_manager", {})
    return Job(
        state=str(stats.get("state") or "standby"),
        filename=str(stats.get("filename") or ""),
        print_duration=_number(stats.get("print_duration")),
        total_duration=_number(stats.get("total_duration")),
        filament_used=_number(stats.get("filament_used")),
        message=str(stats.get("message") or ""),
        current_layer=_layer(info.get("current_layer")),
        total_layers=_layer(info.get("total_layer")),
        file_progress=_number(status.get("virtual_sdcard", {}).get("progress")),
        display_progress=_number(status.get("display_status", {}).get("progress")),
        speed_factor=_number(move.get("speed_factor"), 1.0),
        extrude_factor=_number(move.get("extrude_factor"), 1.0),
        z_offset=_number(origin[2]) if isinstance(origin, list) and len(origin) > 2 else 0.0,
        main_status=str(manager.get("main_status") or ""),
        sub_status=str(manager.get("sub_status") or ""),
    )


def remaining_seconds(job: Job, estimated_time: Optional[float]) -> Optional[float]:
    """remainingSeconds: the slicer's estimate early on, blended into the file-based extrapolation by progress."""
    progress, elapsed = job.progress, job.print_duration
    slicer = max(0.0, estimated_time - elapsed) if estimated_time else None
    extrapolated = elapsed / progress - elapsed if progress > 0.02 and elapsed > 60 else None
    if slicer is None:
        return extrapolated
    if extrapolated is None:
        return slicer
    weight = min(1.0, max(0.0, (progress - 0.05) / 0.45))
    return slicer * (1 - weight) + extrapolated * weight


@dataclass(frozen=True)
class Resuming:
    heating: bool
    target: int


def resuming(status: Mapping[str, Mapping]) -> Optional[Resuming]:
    """useResuming: a paused print's RESUME while it runs, as vo_pause_timeout reports it."""
    if status.get("print_stats", {}).get("state") != "paused":
        return None
    if status.get("vo_pause_timeout", {}).get("resuming") is not True:
        return None
    nozzle = status.get(NOZZLE, {})
    target, temperature = _number(nozzle.get("target")), _number(nozzle.get("temperature"))
    return Resuming(target > 0 and temperature < target - 2, round(target))


@dataclass(frozen=True)
class RunoutStatus:
    slot: int  # the tool's slot that ran out
    tool: int
    continuing: Optional[int]  # the slot VO_RUNOUT_CONTINUE is loading
    error: str  # why the last continue didn't load


def read_runout(status: Mapping[str, Mapping]) -> Optional[RunoutStatus]:
    """useRunout (ui/src/state/runout.ts): a print paused because a QIDI Box slot ran out, as Valve Oil's
    vo_box_runout_continue reports it."""
    report = status.get("vo_box_runout_continue", {})
    if status.get("print_stats", {}).get("state") != "paused" or report.get("runout") is not True:
        return None
    slot = report.get("runout_slot")
    if not isinstance(slot, int) or slot < 0:
        return None
    continuing = report.get("continuing")
    return RunoutStatus(slot, int(report.get("tool", -1)),
                        continuing if isinstance(continuing, int) and continuing >= 0 else None,
                        str(report.get("error") or ""))


@dataclass(frozen=True)
class Stage:
    key: str
    label: str
    statuses: Tuple[str, ...]


# The start's stages in the order a start usually runs them; which run, and when, depends on the start's branch.
STAGES = (
    Stage("bed", "Warm the bed", ("bed_heating", "wait_bed_temp")),
    Stage("chamber", "Warm the chamber", ("chamber_heating", "wait_chamber_temp")),
    Stage("home", "Home", ("tool_head_reset", "homing")),
    Stage("load", "Load the filament", ("change_filament",)),
    Stage("purge", "Purge", ("flush_filament",)),
    Stage("wipe", "Wipe the nozzle", ("clear_nozzle",)),
    Stage("level", "Level the bed", ("z_tilt_adjust",)),
    Stage("mesh", "Bed mesh", ("auto_bed_adjust",)),
    Stage("nozzle", "Heat the nozzle", ("extruder_heating",)),
)


def stages_for(model: PrinterModel) -> Tuple[Stage, ...]:
    """The stages a start on this printer can have: warming the chamber only with a chamber heater, and leveling only
    with [z_tilt]."""
    return tuple(stage for stage in STAGES
                 if (stage.key != "chamber" or model.chamber is not None) and (stage.key != "level" or model.z_tilt))


def stage_of(sub_status: str) -> Optional[str]:
    return next((stage.key for stage in STAGES if sub_status in stage.statuses), None)
