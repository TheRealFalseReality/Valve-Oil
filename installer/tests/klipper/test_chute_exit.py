"""vo_box_flow_recovery's chute exit: a travel from behind the bed to the bed goes straight forward to the bed's rear
edge first. It reads the toolhead's Y instead of asking the next move transform for its position only when that
transform can't change Y (the toolhead itself, or Klipper's bed mesh), since asking the bed mesh costs a Z lookup on
every move. The whole flows are in installer/tests/gcode_flow/test_slicer_filament_change.py."""
from __future__ import annotations

import unittest

from installer.tests.klipper_fakes import load_extra

box_flow_recovery = load_extra("box_flow_recovery")
REAR_Y = 399.


class Toolhead:
    def __init__(self, position):
        self.commanded_pos = list(position)
        self.moves = []

    def get_position(self):
        return list(self.commanded_pos)

    def move(self, newpos, speed):
        self.moves.append(list(newpos))
        self.commanded_pos[:] = newpos


class Skew:
    """A transform below the chute exit that changes Y, as Klipper's skew_correction does."""

    def __init__(self, toolhead, y_shift):
        self.toolhead, self.y_shift = toolhead, y_shift

    def get_position(self):
        x, y, z, e = self.toolhead.get_position()
        return [x, y + self.y_shift, z, e]

    def move(self, newpos, speed):
        x, y, z, e = newpos
        self.toolhead.move([x, y - self.y_shift, z, e], speed)


class GcodeMove:
    def __init__(self, below):
        self.below = below

    def set_move_transform(self, transform, force=False):
        return self.below


def chute_exit(below, toolhead):
    return box_flow_recovery._ChuteExit(GcodeMove(below), REAR_Y, toolhead)


class ChuteExitTests(unittest.TestCase):
    def test_a_travel_from_behind_the_bed_exits_straight_forward_first(self):
        """X past rear_y on the way out (the Max 4's bed is 400 mm wide) must not hide the exit."""
        for target_y in (200., REAR_Y):
            with self.subTest(target_y=target_y):
                toolhead = Toolhead([100., 405., 5., 0.])
                chute_exit(toolhead, toolhead).move([420., target_y, 5., 0.], 100.)
                self.assertEqual(toolhead.moves, [[100., REAR_Y, 5., 0.], [420., target_y, 5., 0.]])

    def test_moves_on_the_bed_go_straight_through(self):
        toolhead = Toolhead([100., 300., 5., 0.])
        chute_exit(toolhead, toolhead).move([150., 200., 5., 1.], 100.)
        self.assertEqual(toolhead.moves, [[150., 200., 5., 1.]])

    def test_below_a_transform_that_changes_y_it_asks_that_transform(self):
        """The toolhead's own Y is in front of the bed's edge here while the G-code position is behind it."""
        toolhead = Toolhead([100., 395., 5., 0.])
        skew = Skew(toolhead, 10.)
        exit_ = chute_exit(skew, toolhead)
        self.assertIsNone(exit_.toolhead)
        exit_.move([150., 200., 5., 0.], 100.)
        self.assertEqual(toolhead.moves, [[100., REAR_Y - 10., 5., 0.], [150., 190., 5., 0.]])


if __name__ == "__main__":
    unittest.main()
