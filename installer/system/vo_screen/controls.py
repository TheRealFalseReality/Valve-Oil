"""What the VO screen asks the printer to do, with Valve Oil UI's guards and commands.

Every action checks the state the screen drew from, raises Refused with the reason when Valve Oil UI would refuse it,
and otherwise sends Valve Oil UI's command through Moonraker. Moves, homing, motors off, and SAVE_CONFIG are refused
while a print is printing or paused. Cancel and cool down ask first; the screens do the asking, as Valve Oil UI's
dialogs do. A failure Moonraker reports goes to `report`.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Dict, Mapping, Optional, Protocol, Sequence

from . import box as qidi_box
from . import print_choice
from .gcode import (clamp_jog, fan_speed_gcode, gcode_number, heater_gcode, js_round, move_gcode, preset_gcode,
                    target_error, target_steps, tune_fan_gcode, z_ends)
from .job import RunoutStatus, read_job, resuming
from .moonraker import Reply
from .printer import Fan, TuneFan
from .session import State

# Move.tsx: Fluidd's speeds, 130 mm/s for X and Y and 10 mm/s for Z, and Z jogs of at most 25 mm.
XY_SPEED, Z_SPEED, Z_STEP_MAX = 130, 10, 25
PRESETS = ("fluidd", "uiSettings.dashboard.tempPresets")  # presets.ts: Fluidd's namespace and key
DRY_RUNS = ("valve_oil_ui", "box_dry")  # box-dry.ts

LOCKED_IN_PRINT = "The toolhead can't be moved or homed during a print."
SAVE_CONFIG_WAITS = "Save config restarts Klipper, so it waits until the print ends."


class Refused(Exception):
    """An action Valve Oil UI wouldn't take now; the message says why."""


class Sender(Protocol):
    def gcode(self, script: str, done: Optional[Reply] = None) -> None: ...

    def rpc(self, method: str, params: Optional[dict] = None, done: Optional[Reply] = None) -> None: ...


class Controls:
    def __init__(self, sender: Sender, report: Callable[[str], None], clock: Callable[[], float] = time.time):
        self._sender, self._report, self._clock = sender, report, clock

    # ---- sending ----

    def _reply(self, then: Optional[Callable[[Any], None]] = None) -> Reply:
        def reply(result: Any, error: Optional[Exception]) -> None:
            if error is not None:
                self._report(str(error))
            elif then is not None:
                then(result)
        return reply

    def _gcode(self, script: str, then: Optional[Callable[[Any], None]] = None) -> None:
        self._sender.gcode(script, self._reply(then))

    def _rpc(self, method: str, params: Optional[dict] = None, then: Optional[Callable[[Any], None]] = None) -> None:
        self._sender.rpc(method, params, self._reply(then))

    # ---- guards ----

    @staticmethod
    def _ready(state: State) -> None:
        if not state.ready:
            raise Refused("Klipper isn't ready.")

    def _idle(self, state: State, reason: str = LOCKED_IN_PRINT) -> None:
        self._ready(state)
        if read_job(state.status).active:
            raise Refused(reason)

    # ---- Klipper stopped (App.tsx KlippyStrip) ----

    def restart_klipper(self, state: State) -> None:
        self._rpc("printer.restart")

    def firmware_restart(self, state: State) -> None:
        self._rpc("printer.firmware_restart")

    # ---- moving (Move.tsx ToolheadCard, common.tsx jog, home-deck/ToolheadCard.tsx) ----

    def jog(self, state: State, axis: str, distance: float) -> None:
        self._idle(state)
        toolhead = state.status.get("toolhead", {})
        if axis.lower() not in str(toolhead.get("homed_axes") or ""):
            raise Refused("Home an axis before moving it.")
        index = "XYZ".index(axis)
        if axis == "Z":
            distance = max(-Z_STEP_MAX, min(Z_STEP_MAX, distance))

        def limit(name: str) -> Optional[float]:
            values = toolhead.get(name)
            return float(values[index]) if isinstance(values, list) and len(values) > index else None

        moved = clamp_jog(limit("position"), distance, limit("axis_minimum"), limit("axis_maximum"))
        if moved == 0:
            raise Refused(f"{axis} is at the end of its travel.")
        rate = Z_SPEED if axis == "Z" else XY_SPEED
        self._gcode(move_gcode({axis: moved}, rate, False, state.model.client_macro))

    def z_end(self, state: State, top: bool) -> None:
        """useZEnds: the bed up to Z 10, or down to 10 mm short of max Z, in one move."""
        self._idle(state)
        toolhead = state.status.get("toolhead", {})
        if "z" not in str(toolhead.get("homed_axes") or ""):
            raise Refused("Home an axis before moving it.")
        maximum = toolhead.get("axis_maximum")
        up, down = z_ends(float(maximum[2]) if isinstance(maximum, list) and len(maximum) > 2 else None)
        if (up if top else down) is None:
            raise Refused("Klipper reports no Z travel to move to.")
        self._gcode(move_gcode({"Z": up if top else down}, Z_SPEED, True, state.model.client_macro))

    def home(self, state: State, axes: str = "") -> None:
        """G28, or G28 with the axes: Valve Oil's homing homes X and Y first when Z is homed without them."""
        self._idle(state)
        self._gcode(f"G28 {' '.join(axes.upper())}".strip())

    def motors_off(self, state: State) -> None:
        self._idle(state)
        self._gcode("M84")

    def save_config(self, state: State) -> None:
        """save-config.tsx confirmAndSaveConfig, after the screen's confirmation: SAVE_CONFIG only after a fresh read
        of the print's state finds no print."""
        self._idle(state, SAVE_CONFIG_WAITS)

        def checked(result: Any) -> None:
            stats = ((result or {}).get("status") or {}).get("print_stats") or {}
            if stats.get("state") in ("printing", "paused"):
                self._report(SAVE_CONFIG_WAITS)
            elif stats.get("state") in ("standby", "complete", "cancelled", "error"):
                self._gcode("SAVE_CONFIG")
            else:
                self._report("The print's state couldn't be read, so SAVE_CONFIG wasn't sent.")

        self._rpc("printer.objects.query", {"objects": {"print_stats": ["state"]}}, checked)

    # ---- the print (screens/Home.tsx JobCard, PrintDialog.tsx) ----

    def pause(self, state: State) -> None:
        self._ready(state)
        self._rpc("printer.print.pause")

    def resume(self, state: State) -> None:
        self._ready(state)
        self._rpc("printer.print.resume")

    def cancel(self, state: State) -> None:
        """After the screen's confirmation."""
        self._ready(state)
        self._rpc("printer.print.cancel")

    def clear_finished(self, state: State) -> None:
        """JobCard's Done."""
        self._ready(state)
        self._gcode("SDCARD_RESET_FILE")

    def use_box(self, state: State, on: bool) -> None:
        """PrintDialog's Use QIDI Box switch."""
        self._idle(state, "A print is running. Start this one after it finishes.")
        self._gcode(qidi_box.use_box_command(on))

    def start_print(self, state: State, filename: str, tools: Sequence[qidi_box.FileTool], named: bool,
                    mapping: Mapping[int, Optional[int]], box: qidi_box.BoxState,
                    choice: Optional[str] = None) -> None:
        """PrintDialog's start: each tool's slot saved first when the print uses the Box, then the one-print choice
        (print_choice.command), then the print. A choice whose print doesn't start is dropped. A print from the
        external spool with no filament at the toolhead isn't started."""
        self._idle(state, "A print is running. Start this one after it finishes.")
        uses_box = box.box_count > 0 and box.enabled
        lines = []
        if uses_box:
            missing = [tool for tool in tools if mapping.get(tool.tool) is None]
            if missing and (named or len(missing) == len(tools)):
                raise Refused("Choose a Box slot for every filament, or turn off the QIDI Box to print from the "
                              "external spool.")
            lines = [qidi_box.map_tool_command(tool.tool, mapping[tool.tool]) for tool in tools
                     if mapping.get(tool.tool) is not None]
        elif box.toolhead_filament is False:
            raise Refused("No filament is detected at the toolhead. Load the external spool before printing.")

        def started(_: Any, error: Optional[Exception]) -> None:
            if error is not None:
                if choice:
                    self._sender.gcode(print_choice.CLEAR_COMMAND)
                self._report(str(error))

        def start(_: Any = None) -> None:
            self._sender.rpc("printer.print.start", {"filename": filename}, started)

        def chosen(_: Any = None) -> None:
            if choice:
                self._gcode(choice, start)
            else:
                start()

        if lines:
            self._gcode("\n".join(lines), chosen)
        else:
            chosen()

    def runout_continue(self, state: State, runout: Optional[RunoutStatus], slot: int) -> None:
        """RunoutContinue.tsx: continue a print paused by a Box slot runout from `slot`, which Klipper's
        VO_RUNOUT_CONTINUE saves for the running tool before it resumes. One continue at a time."""
        self._ready(state)
        if runout is None:
            raise Refused("The print isn't paused for a Box slot that ran out.")
        if runout.continuing is not None or resuming(state.status) is not None:
            raise Refused("The print is already resuming.")
        self._gcode(f"VO_RUNOUT_CONTINUE SLOT={int(slot)}")

    def delete_file(self, state: State, filename: str) -> None:
        """PrintDialog's delete, after the screen's confirmation; not the file a print is running."""
        self._ready(state)
        job = read_job(state.status)
        if job.active and job.filename == filename:
            raise Refused("This file is printing.")
        self._rpc("server.files.delete_file", {"path": f"gcodes/{filename}"})

    # ---- heaters, fans, and the print's factors (TunePanel.tsx, Thermals.tsx, Outputs.tsx) ----

    def set_heater(self, state: State, obj: str, target: float) -> None:
        self._ready(state)
        heater = state.model.heater(obj)
        if heater is None:
            raise Refused("This printer has no such heater.")
        error = target_error(target, heater.limits)
        if error:
            raise Refused(error)
        self._gcode(heater_gcode(obj, target))

    def step_heater(self, state: State, obj: str, up: bool, step: int, start: int) -> None:
        """TargetStepper's − and +."""
        self._ready(state)
        heater = state.model.heater(obj)
        if heater is None:
            raise Refused("This printer has no such heater.")
        target = float(state.status.get(obj, {}).get("target") or 0)
        down_to, up_to = target_steps(target, heater.limits, step, start)
        self.set_heater(state, obj, up_to if up else down_to)

    def cool_down(self, state: State) -> None:
        """use-cool-down.ts, after the screen's confirmation during a print."""
        self._ready(state)
        self._gcode("TURN_OFF_HEATERS")

    def set_fan(self, state: State, fan: Fan, percent: float) -> None:
        """Outputs.tsx FanRow: a speed below the fan's off_below starts it at off_below."""
        self._ready(state)
        off_below = fan.off_below * 100
        if off_below and 0 < percent < off_below:
            percent = off_below
        self._gcode(fan_speed_gcode(fan.obj, percent, state.model.m106_macro))

    def set_tune_fan(self, state: State, fan: TuneFan, percent: float) -> None:
        self._ready(state)
        self._gcode(tune_fan_gcode(fan.p_index, percent))

    def set_speed(self, state: State, percent: float) -> None:
        self._ready(state)
        self._gcode(f"M220 S{js_round(percent)}")

    def set_flow(self, state: State, percent: float) -> None:
        self._ready(state)
        self._gcode(f"M221 S{js_round(percent)}")

    def adjust_z_offset(self, state: State, change: float) -> None:
        """TunePanel's ZOffsetTile."""
        self._ready(state)
        self._gcode(f"SET_GCODE_OFFSET Z_ADJUST={gcode_number(js_round(change * 1000) / 1000)} MOVE=1")

    def apply_preset(self, state: State, preset: Mapping) -> None:
        """presets.ts applyPreset, for the heaters and fans this printer reports."""
        self._ready(state)
        values = preset.get("values") if isinstance(preset.get("values"), Mapping) else {}
        script = preset_gcode({name: value for name, value in values.items()
                               if name in state.model.objects and isinstance(value, Mapping)},
                              str(preset.get("gcode") or ""))
        if script:
            self._gcode(script)

    # ---- QIDI Box (box/SlotPanel.tsx, FilamentDialog.tsx, HeaterDialog.tsx, box-dry.ts) ----

    def _slot_action(self, state: State, box: qidi_box.BoxState, allowed: bool, command: str) -> None:
        """SlotPanel's buttons, each enabled as slotActions enables it."""
        self._ready(state)
        if not allowed:
            raise Refused("Loading and unloading are unavailable while printing." if box.print_state == "printing"
                          else "The Box can't do that with this slot now.")
        self._gcode(command)

    def load(self, state: State, box: qidi_box.BoxState, slot: qidi_box.Slot) -> None:
        self._slot_action(state, box, qidi_box.slot_actions(box, slot).load, qidi_box.load_command(box, slot.index))

    def unload(self, state: State, box: qidi_box.BoxState, slot: qidi_box.Slot) -> None:
        self._slot_action(state, box, qidi_box.slot_actions(box, slot).unload,
                          qidi_box.unload_command(box, slot.index))

    def read_tag(self, state: State, box: qidi_box.BoxState, slot: qidi_box.Slot) -> None:
        self._slot_action(state, box, qidi_box.slot_actions(box, slot).rfid, qidi_box.rfid_command(box, slot.index))

    def retry_flow(self, state: State) -> None:
        self._ready(state)
        self._gcode(qidi_box.RETRY_COMMAND)

    def stop_flow(self, state: State) -> None:
        self._ready(state)
        self._gcode(qidi_box.STOP_COMMAND)

    def set_filament(self, state: State, box: qidi_box.BoxState, slot: qidi_box.Slot, filament: str,
                     color: Optional[str], vendor: Optional[str] = None) -> None:
        self._ready(state)
        if box.busy:
            raise Refused("Wait for the Box to finish what it is doing.")
        saved = (state.status.get("save_variables", {}).get("variables") or {}).get(f"vendor_slot{slot.index}")
        try:
            lines = qidi_box.filament_commands(box, slot, filament, color, vendor,
                                               str(saved) if saved is not None else None)
        except ValueError as exc:
            raise Refused(str(exc)) from exc
        if lines:
            self._gcode("\n".join(lines))

    def start_dry(self, state: State, box: qidi_box.BoxState, box_number: int, temp: int, hours: int) -> None:
        """startDryRun: the dry is recorded in Moonraker's database, where Valve Oil UI reads its time, then started."""
        self._ready(state)
        blocker = qidi_box.dry_blocker(box, box_number)
        if blocker:
            raise Refused(blocker)
        namespace, key = DRY_RUNS
        record = {"start": self._clock(), "hours": hours, "temp": temp}

        def recorded(_: Any) -> None:
            self._gcode(qidi_box.dry_command(box_number, temp, hours))

        def read(result: Any) -> None:
            runs = _runs(result)
            runs[str(box_number)] = record
            self._rpc("server.database.post_item", {"namespace": namespace, "key": key, "value": runs}, recorded)

        self._sender.rpc("server.database.get_item", {"namespace": namespace, "key": key},
                         lambda result, error: read(result if error is None else None))

    def box_heater_off(self, state: State, box_number: int) -> None:
        """HeaterDialog's Turn off for a Box that is heating, not drying."""
        self._ready(state)
        self._gcode(qidi_box.heater_off_command(box_number))

    def stop_dry(self, state: State, box_number: int) -> None:
        """stopDryRun: the record is forgotten, then the dry stopped."""
        self._ready(state)
        namespace, key = DRY_RUNS

        def stop(_: Any = None) -> None:
            self._gcode(qidi_box.stop_dry_command(box_number))

        def read(result: Any) -> None:
            runs = _runs(result)
            runs.pop(str(box_number), None)
            if runs:
                self._rpc("server.database.post_item", {"namespace": namespace, "key": key, "value": runs}, stop)
            else:
                self._sender.rpc("server.database.delete_item", {"namespace": namespace, "key": key},
                                 lambda result, error: stop())

        self._sender.rpc("server.database.get_item", {"namespace": namespace, "key": key},
                         lambda result, error: read(result if error is None else None))


def _runs(result: Any) -> Dict[str, Any]:
    value = result.get("value") if isinstance(result, Mapping) else None
    return dict(value) if isinstance(value, Mapping) else {}
