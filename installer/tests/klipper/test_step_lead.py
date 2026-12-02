"""Valve Oil's Klipper keeps about 2 s of steps queued on the boards.

QIDI's mainboards run steps that arrive late at once instead of shutting down,
so a main-loop block longer than the steps already sent slips the Max 4's X/Y
motors. Upstream v0.14 generates steps 0.45-0.70 s ahead; QIDI's Klipper kept
2-3 s. Steps can only be generated for planned moves, so the toolhead's
BUFFER_TIME_HIGH has to stay ahead of the step generation lead."""
from __future__ import annotations

import ast
import unittest

from installer.tests.helpers import REPO_ROOT

KLIPPY = REPO_ROOT / "klipper" / "klippy"
# Longest main-loop block seen before a slip: 1.65 s, forced, issue #454.
LONGEST_BLOCK_SEEN = 1.65
# Upstream v0.14's spacing between the constants.
UPSTREAM_SG_BATCH = 0.700 - 0.450
UPSTREAM_PLANNED_PAST_STEPS = 1.0 - 0.700


def _constants(path):
    values = {}
    for node in ast.parse(path.read_text()).body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    values[target.id] = node.value.value
    return values


class StepLeadTests(unittest.TestCase):
    def setUp(self):
        self.queuing = _constants(KLIPPY / "extras" / "motion_queuing.py")
        self.toolhead = _constants(KLIPPY / "toolhead.py")

    def test_steps_queued_outlast_the_longest_block_seen(self):
        self.assertGreater(self.queuing["BGFLUSH_SG_LOW_TIME"], LONGEST_BLOCK_SEEN)

    def test_step_generation_batches_as_upstream(self):
        self.assertAlmostEqual(
            self.queuing["BGFLUSH_SG_HIGH_TIME"] - self.queuing["BGFLUSH_SG_LOW_TIME"],
            UPSTREAM_SG_BATCH)

    def test_planned_moves_stay_ahead_of_step_generation_as_upstream(self):
        self.assertAlmostEqual(
            self.toolhead["BUFFER_TIME_HIGH"] - self.queuing["BGFLUSH_SG_HIGH_TIME"],
            UPSTREAM_PLANNED_PAST_STEPS)

    def test_no_printer_tree_overrides_the_constants(self):
        for printer in (REPO_ROOT / "klipper" / "printers").iterdir():
            for name in ("toolhead.py", "extras/motion_queuing.py"):
                self.assertFalse((printer / "klippy" / name).exists(), printer / "klippy" / name)


if __name__ == "__main__":
    unittest.main()
