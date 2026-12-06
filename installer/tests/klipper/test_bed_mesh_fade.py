"""vo_bed_mesh_fade fades the bed mesh out by vo_bed_mesh_fade_end (10 mm unless set, 0 off). Fade changes how a
print's upper layers follow the bed, and Klipper refuses a mesh deeper than the fade distance, so the setting's
values have to land on Klipper's bed mesh as Klipper's own fade_end would. Klipper's bed_mesh is Valve Oil's
(klipper/klippy/extras/bed_mesh.py); QIDI's has the same fade code."""
from __future__ import annotations

import types
import unittest

from installer.tests.helpers import REPO_ROOT, load_source
from installer.tests.klipper_fakes import CommandError, load_extra

bed_mesh_fade = load_extra("bed_mesh_fade")


def klipper_bed_mesh():
    package = types.ModuleType("vo_test_klippy_extras")
    package.__path__ = []
    package.probe = types.ModuleType("vo_test_klippy_extras.probe")
    return load_source("vo_test_klippy_extras.bed_mesh", REPO_ROOT / "klipper/klippy/extras/bed_mesh.py",
                       stand_ins={"vo_test_klippy_extras": package, "vo_test_klippy_extras.probe": package.probe})


bed_mesh = klipper_bed_mesh()


class Mesh:
    def __init__(self, low, high):
        self.low, self.high = low, high

    def get_z_range(self):
        return self.low, self.high

    def get_z_average(self):
        return (self.low + self.high) / 2.


class Printer:
    def __init__(self, objects):
        self.objects = objects
        self.handlers = {}

    def lookup_object(self, name, default=None):
        return self.objects.get(name, default)

    def register_event_handler(self, event, callback):
        self.handlers[event] = callback


class Config:
    def __init__(self, printer, bed_mesh_options):
        self.printer, self.options = printer, bed_mesh_options

    def get_printer(self):
        return self.printer

    def has_section(self, name):
        return name == "bed_mesh"

    def getsection(self, name):
        options = self.options
        return types.SimpleNamespace(get=lambda option, default=None: options.get(option, default))


def klipper_mesh(printer, options):
    """Klipper's BedMesh with its fade read from [bed_mesh] as Klipper reads it (no fade in QIDI's)."""
    mesh = object.__new__(bed_mesh.BedMesh)
    mesh.printer = printer
    mesh.fade_start = float(options.get("fade_start", 1.))
    mesh.fade_end = float(options.get("fade_end", 0.))
    mesh.fade_dist = mesh.fade_end - mesh.fade_start
    if mesh.fade_dist <= 0.:
        mesh.fade_start = mesh.fade_end = bed_mesh.BedMesh.FADE_DISABLE
    mesh.base_fade_target = None
    mesh.fade_target = 0.
    mesh.log_fade_complete = False
    mesh.z_mesh = None
    mesh.gcode = types.SimpleNamespace(error=CommandError)
    mesh.splitter = types.SimpleNamespace(initialize=lambda mesh, target: None)
    mesh.update_status = lambda: None
    return mesh


def started(variables, options=None):
    """Klipper's bed mesh once Klipper has started with these saved variables."""
    printer = Printer({"save_variables": types.SimpleNamespace(allVariables=variables),
                       "gcode_move": types.SimpleNamespace(reset_last_position=lambda: None)})
    mesh = printer.objects["bed_mesh"] = klipper_mesh(printer, options or {})
    printer.objects["vo_bed_mesh_fade"] = bed_mesh_fade.load_config(Config(printer, options or {}))
    printer.handlers["klippy:connect"]()
    return mesh


class BedMeshFadeTests(unittest.TestCase):
    def test_the_mesh_fades_out_by_10_mm_unless_set(self):
        mesh = started({})
        mesh.set_mesh(Mesh(-.3, .2))
        self.assertEqual(mesh.get_z_factor(.5), 1.)
        self.assertAlmostEqual(mesh.get_z_factor(5.5), .5)
        self.assertEqual(mesh.get_z_factor(10.), 0.)
        self.assertAlmostEqual(mesh.fade_target, -.05)
        for value, factor_at_20 in ((20, 0.), (30.5, (30.5 - 20.) / 29.5)):
            with self.subTest(value=value):
                mesh = started({"vo_bed_mesh_fade_end": value})
                mesh.set_mesh(Mesh(-.3, .2))
                self.assertAlmostEqual(mesh.get_z_factor(20.), factor_at_20)

    def test_0_leaves_the_mesh_at_every_height(self):
        mesh = started({"vo_bed_mesh_fade_end": 0})
        mesh.set_mesh(Mesh(-.3, .2))
        self.assertEqual(mesh.get_z_factor(200.), 1.)
        self.assertEqual(mesh.fade_target, 0.)

    def test_a_setting_that_would_refuse_print_start_meshes_isnt_used(self):
        """Klipper refuses, and drops, a mesh with a point further from Z0 than the fade distance; a print start's
        mesh would fail. A field Max 4's mesh reached 1.5 mm below Z0 (issue #368)."""
        mesh = started({"vo_bed_mesh_fade_end": 2})
        mesh.set_mesh(Mesh(-1.5, .3))
        self.assertEqual(mesh.fade_end, bed_mesh_fade.MIN_FADE_END)
        mesh = started({})
        with self.assertRaises(CommandError):
            mesh.set_mesh(Mesh(-9.5, .3))
        self.assertIsNone(mesh.z_mesh)

    def test_unusable_values_fade_by_10_mm(self):
        for value in (-1, "high", True, float("nan"), None):
            with self.subTest(value=value):
                self.assertEqual(started({"vo_bed_mesh_fade_end": value}).fade_end, 10.)

    def test_an_operators_own_fade_settings_stay(self):
        """A fade_target alone counts too: Klipper checks it only while fade is on, and refuses a mesh whose Z range
        doesn't hold it, so turning fade on under it would fail every mesh load."""
        for option in ("fade_start", "fade_target"):
            with self.subTest(option=option):
                mesh = started({"vo_bed_mesh_fade_end": 10}, {option: "0.5"})
                self.assertEqual(mesh.fade_end, bed_mesh.BedMesh.FADE_DISABLE)
                self.assertEqual(mesh.printer.objects["vo_bed_mesh_fade"].get_status(0.), {"fade_end": 0.})
                mesh.fade_target = .5
                mesh.set_mesh(Mesh(-.3, .2))
                self.assertIsNotNone(mesh.z_mesh)
        mesh = started({"vo_bed_mesh_fade_end": 10}, {"fade_end": "25"})
        self.assertEqual(mesh.fade_end, 25.)
        self.assertEqual(mesh.printer.objects["vo_bed_mesh_fade"].get_status(0.), {"fade_end": 25.})

    def test_its_status_lists_it_and_gives_the_height_in_use(self):
        """Klipper lists only objects with a status, and Valve Oil UI shows the setting when vo_bed_mesh_fade is
        listed."""
        for variables, expected in (({}, 10.), ({"vo_bed_mesh_fade_end": 2}, 5.), ({"vo_bed_mesh_fade_end": 0}, 0.)):
            with self.subTest(variables=variables):
                mesh = started(variables)
                status = mesh.printer.objects["vo_bed_mesh_fade"].get_status(0.)
                self.assertEqual(status, {"fade_end": expected})


if __name__ == "__main__":
    unittest.main()
