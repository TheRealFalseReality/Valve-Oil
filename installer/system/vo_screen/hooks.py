"""Features the VO screen draws but can't offer yet, because what they need from Klipper doesn't exist.

Each is one hook, named for the OpenSpec change that adds its backend. A control behind a hook is drawn disabled with
the hook's note; when the change lands, the hook becomes available and the control is wired to it. Nothing here
imitates the missing backend.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Hook:
    change: str  # the OpenSpec change that adds the backend
    note: str  # shown with the disabled control

    @property
    def available(self) -> bool:
        return False


# A bed mesh for one print, adaptive (KAMP) or a saved mesh by name: Valve Oil UI sends a one-print hand-off command
# to Klipper before starting the file. The choice never writes vo_start_bed_mesh_profile. The same change defines how
# a polar cooler is known to be attached; until then the screen offers no polar cooler choice at all.
CHOOSE_MESH_PER_PRINT = Hook("choose-mesh-and-polar-cooler-per-print",
                             "Choosing a mesh for one print comes in a later Valve Oil.")

# Resuming a print paused by a Box runout from another loaded slot.
CONTINUE_FROM_ANOTHER_SLOT = Hook("continue-from-another-slot-after-runout",
                                  "Continuing from another slot comes in a later Valve Oil.")
