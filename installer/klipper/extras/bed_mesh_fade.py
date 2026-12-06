# Bed mesh fade for Valve Oil.
#
# QIDI's [bed_mesh] sets no fade_end, so Klipper applies the mesh at every
# height and splits every move of a print along the mesh, about 5 us of the
# main loop per move on a Mac and ten times that on the printer, for the
# whole print. This module fades the mesh out from 1 mm to the height in the
# saved variable vo_bed_mesh_fade_end, 10 mm unless it's set, converging on
# the mesh's average as Klipper does, so moves above it aren't split. 0
# leaves fade off, as QIDI has it. It's applied when Klipper starts, before
# any mesh loads, so a change takes effect when Klipper next restarts.
#
# Klipper refuses to load a mesh with a point further from Z0 than the fade
# distance (fade_end - fade_start): "Mesh extends outside of the fade range".
# A print start's mesh would then fail, so a fade_end below MIN_FADE_END,
# other than 0, is raised to it: 4 mm of fade distance. The furthest point
# seen in a field log was 1.5 mm below Z0 (issue #368).
#
# A fade_start, fade_end, or fade_target set in printer.cfg's [bed_mesh] is
# the operator's own, and the mesh's fade stays as configured. Klipper only
# checks fade_target while fade is on, and refuses a mesh whose Z range
# doesn't hold it, so a fade_target left from a configuration without fade
# would fail every mesh load once this turned fade on.
#
# Its status, fade_end, is the height in use, 0 with fade off. Klipper lists
# only objects with a status, and Valve Oil UI shows the setting when this
# module is listed.

import logging
import math

FADE_END_VARIABLE = "vo_bed_mesh_fade_end"
DEFAULT_FADE_END = 10.
MIN_FADE_END = 5.
# Klipper's default fade_start.
FADE_START = 1.


class BedMeshFade:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.configured = False
        if config.has_section("bed_mesh"):
            mesh_config = config.getsection("bed_mesh")
            self.configured = any(
                mesh_config.get(option, None) is not None
                for option in ("fade_start", "fade_end", "fade_target"))
        self.status = {"fade_end": 0.}
        self.printer.register_event_handler("klippy:connect", self._connect)

    def get_status(self, eventtime=None):
        return self.status

    def fade_end(self):
        """The fade_end to use, in mm; 0 for none."""
        variables = getattr(self.printer.lookup_object("save_variables", None),
                            "allVariables", None) or {}
        if FADE_END_VARIABLE not in variables:
            return DEFAULT_FADE_END
        value = variables[FADE_END_VARIABLE]
        try:
            fade_end = float(value)
        except (TypeError, ValueError):
            fade_end = -1.
        if isinstance(value, bool) or not math.isfinite(fade_end) \
                or fade_end < 0.:
            logging.warning("vo_bed_mesh_fade: %s=%r is not a height of 0"
                            " or more; fading out by %g mm",
                            FADE_END_VARIABLE, value, DEFAULT_FADE_END)
            return DEFAULT_FADE_END
        if 0. < fade_end < MIN_FADE_END:
            logging.warning("vo_bed_mesh_fade: %s=%r is below %g mm; fading"
                            " out by %g mm", FADE_END_VARIABLE, value,
                            MIN_FADE_END, MIN_FADE_END)
            return MIN_FADE_END
        return fade_end

    def _connect(self):
        bed_mesh = self.printer.lookup_object("bed_mesh", None)
        if bed_mesh is None or not all(
                hasattr(bed_mesh, attr) for attr in (
                    "fade_start", "fade_end", "fade_dist", "FADE_DISABLE")):
            logging.info("vo_bed_mesh_fade: no Klipper bed_mesh; fade "
                         "unchanged")
            return
        if self.configured:
            logging.info("vo_bed_mesh_fade: printer.cfg sets the fade; "
                         "%s not applied", FADE_END_VARIABLE)
            if bed_mesh.fade_end != bed_mesh.FADE_DISABLE:
                self.status = {"fade_end": float(bed_mesh.fade_end)}
            return
        fade_end = self.fade_end()
        if not fade_end:
            bed_mesh.fade_start = bed_mesh.fade_end = bed_mesh.FADE_DISABLE
            bed_mesh.fade_dist = fade_end - FADE_START
            logging.info("vo_bed_mesh_fade: bed mesh fade off")
        else:
            bed_mesh.fade_start = FADE_START
            bed_mesh.fade_end = fade_end
            bed_mesh.fade_dist = fade_end - FADE_START
            logging.info("vo_bed_mesh_fade: bed mesh fades out from %g to "
                         "%g mm", FADE_START, fade_end)
        self.status = {"fade_end": float(fade_end)}
        mesh = getattr(bed_mesh, "z_mesh", None)
        if mesh is not None:
            # Work the mesh's fade out again; nothing loads one this early.
            try:
                bed_mesh.set_mesh(mesh)
            except Exception:
                logging.exception("vo_bed_mesh_fade: reloading the mesh "
                                  "failed")


def load_config(config):
    return BedMeshFade(config)
