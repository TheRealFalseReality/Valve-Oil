"""The bed mesh and polar cooler chosen for the one print the print setup starts (ui/src/state/print-choice.ts).

The choice starts from what the print would do without it, and VO_PRINT_CHOICE is sent for only what the operator
changed, so a setup left as it opened starts the print exactly as a slicer would. The printer's own settings are never
written.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Collection, Mapping, Optional

TRUE_WORDS = ("1", "true", "yes", "on")
POLAR_COOLER_PIN = "output_pin polar_cooler"
# Drops a choice whose print didn't start.
CLEAR_COMMAND = "VO_PRINT_CHOICE CLEAR=1"


@dataclass(frozen=True)
class PrintChoice:
    mesh: str  # a saved mesh's name, or "" for a fresh adaptive mesh of the print's area
    polar_cooler: Optional[bool]  # whether the polar cooler runs, or None where it isn't offered


def _truthy(value: object) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in TRUE_WORDS
    try:
        return float(value) > 0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def polar_cooler_offered(objects: Collection[str], variables: Mapping[str, object]) -> bool:
    """The printer has the cooler's pin and the operator says one is attached."""
    return POLAR_COOLER_PIN in objects and _truthy(variables.get("vo_polar_cooler_attached"))


def defaults(variables: Mapping[str, object], offered: bool, slicer: Optional[str]) -> PrintChoice:
    """What the print does without a choice. Valve Oil's OrcaSlicer start G-code turns the polar cooler on, so it
    starts on for an OrcaSlicer file; otherwise it starts from QIDI's enable_polar_cooler."""
    mesh = variables.get("vo_start_bed_mesh_profile")
    cooler = None
    if offered:
        cooler = bool(re.search("orca", slicer or "", re.IGNORECASE)) or _truthy(variables.get("enable_polar_cooler"))
    return PrintChoice("" if mesh is None else str(mesh), cooler)


def _quoted(value: str) -> str:
    """Always quoted, so Klipper reads a name such as 1e5 or one with spaces as the text it is."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def command(filename: str, chosen: PrintChoice, start: PrintChoice) -> Optional[str]:
    """VO_PRINT_CHOICE for what `chosen` changes from `start`, for the print of `filename`, or None if nothing."""
    words = []
    if chosen.mesh != start.mesh:
        words.append(f"MESH_PROFILE={_quoted(chosen.mesh)}")
    if chosen.polar_cooler is not None and chosen.polar_cooler != start.polar_cooler:
        words.append(f"POLAR_COOLER={1 if chosen.polar_cooler else 0}")
    return f"VO_PRINT_CHOICE FILE={_quoted(filename)} {' '.join(words)}" if words else None
