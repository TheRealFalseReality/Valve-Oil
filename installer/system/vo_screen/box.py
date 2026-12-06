"""QIDI Box slots and the commands that act on them, as Valve Oil UI derives and sends them.

Ported from ui/src/qidi/qidi-box.ts, ui/src/qidi/qidi-box-task.ts, ui/src/state/box-model.ts, and the save in
ui/src/components/box/FilamentDialog.tsx; keep them in step. Box 1 holds slots 0-3 (1A-1D), Box 2 slots 4-7, and so
on; slot 16 is the external spool.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .gcode import gcode_number
from .printer import TOOLHEAD_SENSOR, PrinterModel

EXTERNAL_SLOT = 16
ACTIVE = ("printing", "paused")
LEGACY_LIST_PATH = "officiall_filas_list.cfg"
DATABASE_PATH = "qidi_filament_config/filament-0.4.json"
_DATABASE_ID = re.compile(r"^[A-Z]+\d+$")
_LEGACY_ID = re.compile(r"^\d+$")
_HEX = re.compile(r"^#?([0-9a-fA-F]{6})$")


# ---- qidi-box.ts ----------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Slot:
    index: int
    label: str
    present: bool
    filament_id: Optional[str]
    name: Optional[str]
    type: Optional[str]
    vendor: Optional[str]
    color: Optional[str]
    box_max_temp: Optional[float]
    reading: bool
    from_tag: bool


@dataclass(frozen=True)
class Filament:
    """An entry of the firmware's filament database (filament-0.4.json), keyed by its QF filament ID."""

    id: str
    name: str
    type: str
    vendor: str


@dataclass(frozen=True)
class Lists:
    """QIDI's filament lists as read from the printer: officiall_filas_list.cfg before 01.01.07.01, and the filament
    database after it."""

    legacy: Optional[Dict[str, Dict[str, str]]] = None
    database: Optional[Tuple[Filament, ...]] = None


def slot_label(index: int) -> str:
    """qidiBoxSlotLabel."""
    return "Ext" if index == EXTERNAL_SLOT else f"{index // 4 + 1}{chr(65 + index % 4)}"


def slot_number(value: Any) -> Optional[int]:
    """qidiBoxSlotNumber: saved slot references such as value_tN and slot_sync read 'slotN'."""
    match = re.match(r"^slot(\d+)$", str(value if value is not None else ""))
    return int(match.group(1)) if match else None


def parse_filament_list(text: str) -> Dict[str, Dict[str, str]]:
    """parseQidiFilamentList."""
    sections: Dict[str, Dict[str, str]] = {}
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        header = re.match(r"^\[(.+)\]$", line)
        if header:
            section = sections.setdefault(header.group(1).strip(), {})
        elif section is not None and line.find("=") > 0:
            key, _, value = line.partition("=")
            section[key.strip()] = re.sub(r"['\"]", "", value.strip())
    return sections


def parse_filament_database(text: str) -> Tuple[Filament, ...]:
    """parseQidiFilamentDatabase, from the file's text; empty when it isn't a JSON object."""
    try:
        data = json.loads(text)
    except ValueError:
        return ()
    if not isinstance(data, dict):
        return ()
    return tuple(Filament(str(entry["filament_id"]), name, str(entry.get("type") or ""),
                          str(entry.get("filament_vendor") or ""))
                 for name, entry in data.items()
                 if isinstance(entry, dict) and isinstance(entry.get("filament_id"), str)
                 and _DATABASE_ID.match(entry["filament_id"]))


def normalize_color(value: Any) -> Optional[str]:
    """normalizeQidiColor: '#RRGGBB' or None."""
    color = value[0] if isinstance(value, list) and value else value
    match = _HEX.match(color.strip()) if isinstance(color, str) else None
    return f"#{match.group(1).upper()}" if match else None


def rgb(color: Optional[str]) -> Optional[Tuple[int, int, int]]:
    hex_color = normalize_color(color)
    if hex_color is None:
        return None
    return int(hex_color[1:3], 16), int(hex_color[3:5], 16), int(hex_color[5:7], 16)


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) != float("inf") else None


def _text(value: Any) -> Optional[str]:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _resolved(status: Mapping, index: int) -> Optional[Mapping]:
    """Firmware 01.01.07.01 publishes every slot's resolved filament as box_extras.boxes[].filament_info[]."""
    if index == EXTERNAL_SLOT:
        info = ((status.get("multi_color_controller") or {}).get("extra") or {}).get("filament_info")
        return info if isinstance(info, Mapping) else None
    boxes = (status.get("box_extras") or {}).get("boxes")
    infos = boxes[index // 4].get("filament_info") if isinstance(boxes, list) and len(boxes) > index // 4 \
        and isinstance(boxes[index // 4], Mapping) else None
    if not isinstance(infos, list):
        return None
    found = next((info for info in infos if isinstance(info, Mapping) and info.get("index") == index % 4), None)
    if found is None and len(infos) > index % 4 and isinstance(infos[index % 4], Mapping):
        found = infos[index % 4]
    return found


def _legacy(variables: Mapping, legacy: Optional[Mapping], index: int) -> Mapping:
    """Earlier firmware saves numeric IDs that resolve through officiall_filas_list.cfg."""
    legacy = legacy or {}
    filament_id = variables.get(f"filament_slot{index}")
    filament = legacy.get(f"fila{filament_id}", {})
    color_id = variables.get(f"color_slot{index}")
    colors = legacy.get("colordict", {})
    numeric = isinstance(color_id, int) or bool(re.match(r"^\d+$", str(color_id)))
    return {
        "filament_id": str(filament_id) if filament_id is not None else None,
        "filament_str": filament.get("filament"),
        "filament_type": filament.get("type"),
        "vendor_str": legacy.get("vendor_list", {}).get(str(variables.get(f"vendor_slot{index}"))),
        "color_rgb_str": colors.get(str(color_id)) if numeric else color_id,
        "box_max_temp": filament.get("box_max_temp"),
    }


def read_slots(status: Mapping, lists: Lists) -> List[Slot]:
    """qidiBoxSlots: every connected Box's slots, then the external spool."""
    variables = (status.get("save_variables") or {}).get("variables") or {}
    box_count = box_count_of(status)
    slots = []
    for index in [*range(box_count * 4), EXTERNAL_SLOT]:
        resolved = _resolved(status, index)
        info = resolved if resolved is not None else _legacy(variables, lists.legacy, index)
        stepper = status.get(f"box_stepper slot{index}") or {}
        slots.append(Slot(
            index=index,
            label=slot_label(index),
            # A Box slot's runout_button reads 0 while filament is at its inlet.
            present=index == EXTERNAL_SLOT or stepper.get("runout_button") == 0,
            filament_id=str(info["filament_id"]) if info.get("filament_id") is not None else None,
            name=_text(info.get("filament_str")),
            type=_text(info.get("filament_type")),
            vendor=_text(info.get("vendor_str")),
            color=normalize_color(info.get("color_rgb_str")),
            box_max_temp=_number(info.get("box_max_temp")),
            reading=stepper.get("rfid_state") == 1,
            from_tag=resolved is not None and _number(resolved.get("info_from_rfid")) == 1,
        ))
    return slots


def box_count_of(status: Mapping) -> int:
    variables = (status.get("save_variables") or {}).get("variables") or {}
    return int(max(0, min(4, _number(variables.get("box_count")) or 0)))


def reload_groups(slots: Sequence[Slot]) -> Dict[int, Tuple[int, ...]]:
    """qidiBoxReloadGroups: loaded slots with the same color, filament, and vendor reload into each other."""
    by_key: Dict[tuple, List[int]] = {}
    for slot in slots:
        if slot.index != EXTERNAL_SLOT and slot.present:
            by_key.setdefault((slot.color, slot.name, slot.vendor), []).append(slot.index)
    groups: Dict[int, Tuple[int, ...]] = {}
    for members in by_key.values():
        if len(members) > 1:
            for member in members:
                groups[member] = tuple(members)
    return groups


@dataclass(frozen=True)
class FileTool:
    tool: int
    type: str
    color: str


def file_tools(meta: Mapping) -> Tuple[Tuple[FileTool, ...], bool]:
    """qidiBoxFileTools with PrintDialog's boxMetadata: the tools a file prints with, and whether it names them. A
    file that names none lists every filament of its slicer project, or T0."""
    def listed(value) -> List[str]:
        if isinstance(value, str):
            return [part.strip() for part in value.split(";")]
        return [str(part) for part in value] if isinstance(value, list) else []

    colors = listed(meta.get("preset_colours") or meta.get("filament_colors") or meta.get("extruder_colors"))
    types = listed(meta.get("filament_type"))
    used = meta.get("used_extruders") or meta.get("referenced_tools") or []
    named_tools = list(dict.fromkeys(int(tool) for tool in used if isinstance(tool, int))) if isinstance(used, list) \
        else []
    tools = named_tools or list(range(max(len(colors), len(types), 1)))
    return (tuple(FileTool(tool, types[tool] if tool < len(types) else "", colors[tool] if tool < len(colors) else "")
                  for tool in tools), bool(named_tools))


def _same_type(a: Optional[str], b: str) -> bool:
    return a is not None and a.upper() == b.strip().upper()


def _color_distance(a: Optional[str], b: Optional[str]) -> int:
    first, second = rgb(a), rgb(b)
    if first is None or second is None:
        return 1 << 53
    return sum((x - y) ** 2 for x, y in zip(first, second))


def slots_for_tool(tool: FileTool, slots: Sequence[Slot]) -> List[Slot]:
    """qidiBoxSlotsForTool: loaded Box slots holding the tool's filament type."""
    return [slot for slot in slots if slot.index != EXTERNAL_SLOT and slot.present and _same_type(slot.type, tool.type)]


def match_slots(tools: Sequence[FileTool], slots: Sequence[Slot]) -> Dict[int, Optional[int]]:
    """matchQidiBoxSlots: each tool, in order, to the nearest-colored unused slot of its type."""
    used: set = set()
    result: Dict[int, Optional[int]] = {}
    for tool in tools:
        options = sorted((slot for slot in slots_for_tool(tool, slots) if slot.index not in used),
                         key=lambda slot: _color_distance(tool.color, slot.color))
        result[tool.tool] = options[0].index if options else None
        if options:
            used.add(options[0].index)
    return result


# ---- qidi-box-task.ts -----------------------------------------------------------------------------------------------

STEP_TEXT = {  # box.step.* in Valve Oil UI's English strings, by QIDI's step
    "BOX_HEAT": "Heating nozzle", "BOX_CUT": "Cutting filament", "BOX_UNLOAD": "Unloading filament",
    "BOX_LOAD": "Loading filament", "BOX_WIPE": "Wiping nozzle", "BOX_EJECT": "Ejecting filament",
    "EXT_HEAT": "Heating nozzle for the external spool", "EXT_CUT": "Cutting filament",
    "EXT_UNLOAD": "Unloading the external spool", "EXT_BITE": "Gripping the external spool's filament",
    "EXT_LOAD": "Loading the external spool", "EXT_WIPE": "Wiping nozzle",
}


@dataclass(frozen=True)
class Task:
    step: Optional[str]
    paused: bool


def read_task(status: Mapping) -> Optional[Task]:
    """qidiBoxTask: a running or failed Box flow."""
    task = (status.get("multi_color_controller") or {}).get("task") or {}
    if not (task.get("current_queue") or task.get("current_step") or task.get("is_paused")):
        return None
    step = task.get("current_step")
    return Task(step if isinstance(step, str) and step else None, task.get("is_paused") is True)


def task_text(status: Mapping, task: Task) -> str:
    """The step's text, as the Box card says it; 'failed' when the flow is paused on it."""
    text = STEP_TEXT.get(task.step or "", "Working…")
    # QIDI's wipe step purges at the chute first; Valve Oil reports when the first chute wipe starts.
    wiping = (status.get("vo_box_flow_recovery") or {}).get("wiping")
    if text == "Wiping nozzle" and not task.paused and wiping is False:
        text = "Purging"
    return f"{text} failed" if task.paused else text


def hub_sensor(status: Mapping) -> Optional[int]:
    value = (status.get("box_extras") or {}).get("b_endstop_state")
    if value is None:
        value = ((status.get("multi_color_controller") or {}).get("box") or {}).get("b_endstop_state")
    return value if isinstance(value, int) else None


def _box_slot(value: Any) -> Optional[int]:
    slot = slot_number(value)
    return slot if slot is not None and slot != EXTERNAL_SLOT else None


def hub_slot(status: Mapping, slots: Sequence[Slot]) -> Optional[int]:
    """qidiBoxHubSlot: the slot whose filament is at the hub."""
    variables = (status.get("save_variables") or {}).get("variables") or {}
    present = [slot.index for slot in slots if slot.index != EXTERNAL_SLOT and slot.present]
    named = [slot for slot in dict.fromkeys((_box_slot(variables.get("vo_box_hub_slot")),
                                             _box_slot(variables.get("last_load_slot"))))
             if slot is not None and slot in present]
    if named:
        return named[0] if len(named) == 1 else None
    return present[0] if len(present) == 1 else None


def toolhead_filament(status: Mapping) -> Optional[bool]:
    detected = (status.get(TOOLHEAD_SENSOR) or {}).get("filament_detected")
    return detected if isinstance(detected, bool) else None


def loaded_slot(status: Mapping, slots: Sequence[Slot]) -> Optional[int]:
    """qidiBoxLoadedSlot: the slot feeding the extruder."""
    sync = ((status.get("save_variables") or {}).get("variables") or {}).get("slot_sync")
    slot = slot_number(sync)
    if slot is not None:
        return slot
    if sync != "slot-1" or toolhead_filament(status) is not True:
        return None
    return hub_slot(status, slots) if hub_sensor(status) == 0 else EXTERNAL_SLOT


def _print_state(status: Mapping) -> str:
    return str((status.get("print_stats") or {}).get("state") or "standby")


def stranded(status: Mapping) -> bool:
    """qidiBoxStranded: filament stopped between the hub and the toolhead, outside a print."""
    return toolhead_filament(status) is False and hub_sensor(status) == 0 and _print_state(status) not in ACTIVE


def external_at_toolhead(status: Mapping) -> bool:
    """qidiBoxExternalAtToolhead."""
    hub = hub_sensor(status)
    return toolhead_filament(status) is True and hub is not None and hub != 0 and _print_state(status) not in ACTIVE


# ---- box-model.ts ---------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Climate:
    box: int
    humidity: Optional[int]
    temperature: Optional[float]
    target: Optional[float]
    heater: Optional[str]
    drying: bool


@dataclass(frozen=True)
class BoxState:
    box_count: int
    has_controller: bool
    rfid_via_controller: bool
    enabled: bool
    auto_reload: bool
    slots: Tuple[Slot, ...]
    reload_groups: Mapping[int, Tuple[int, ...]]
    tool_map: Mapping[int, int]
    loaded_slot: Optional[int]
    last_load_slot: Optional[int]
    hub_sensor: Optional[int]
    hub_slot: Optional[int]
    toolhead_filament: Optional[bool]
    external_at_toolhead: bool
    task: Optional[Task]
    task_text: Optional[str]
    busy: bool
    mapping_locked: bool
    stranded_recovery: bool
    stranded_slot: Optional[int]
    climates: Tuple[Climate, ...]
    print_state: str
    can_cold: bool
    can_dry: bool
    can_edit_filament: bool
    lists: Lists = field(default_factory=Lists)

    def slot(self, index: Optional[int]) -> Optional[Slot]:
        return next((slot for slot in self.slots if slot.index == index), None) if index is not None else None


def _climates(status: Mapping, box_count: int) -> Tuple[Climate, ...]:
    climates = []
    for number in range(1, box_count + 1):
        aht = status.get(f"aht20_f heater_box{number}") or {}
        heater_name = f"heater_generic heater_box{number}"
        heater = status.get(heater_name)
        boxes = (status.get("box_extras") or {}).get("boxes")
        dry = boxes[number - 1] if isinstance(boxes, list) and len(boxes) >= number else {}
        humidity = _number(aht.get("humidity"))
        temperature = _number(aht.get("temperature"))
        climates.append(Climate(
            box=number,
            humidity=round(humidity) if humidity is not None else None,
            temperature=temperature if temperature is not None else _number((heater or {}).get("temperature")),
            target=_number((heater or {}).get("target")),
            heater=heater_name if heater is not None else None,
            drying=isinstance(dry, Mapping) and _number(dry.get("dry_state")) == 1,
        ))
    return tuple(climates)


def derive(status: Mapping, model: PrinterModel, lists: Lists, *, klippy_ready: bool = True) -> BoxState:
    """deriveBox, for what the VO screen shows and the commands it sends."""
    variables = (status.get("save_variables") or {}).get("variables") or {}
    box_count = box_count_of(status)
    has_controller = model.box_controller
    slots = read_slots(status, lists)
    print_state = _print_state(status)
    task = read_task(status)
    buttons_busy = bool((status.get("box_extras") or {}).get("box_button_state"))
    busy = not klippy_ready or print_state == "printing" or buttons_busy or task is not None
    detected = toolhead_filament(status)
    loaded = (EXTERNAL_SLOT if detected is True else None) if box_count == 0 else loaded_slot(status, slots)
    hub = hub_sensor(status)
    hub_pick = hub_slot(status, slots)
    if hub != 0:
        at_hub = None
    else:
        at_hub = loaded if loaded is not None and loaded != EXTERNAL_SLOT else hub_pick
    recovery = (klippy_ready and has_controller and box_count > 0 and not buttons_busy
                and (task is None or task.paused) and stranded(status))
    tool_map = {}
    for tool in range(16):
        slot = slot_number(variables.get(f"value_t{tool}"))
        if slot is not None:
            tool_map[tool] = slot
    auto_reload = _number(variables.get("auto_reload_detect")) == 1
    can_edit = bool(lists.database) if has_controller else lists.legacy is not None
    return BoxState(
        box_count=box_count,
        has_controller=has_controller,
        rfid_via_controller=has_controller and model.can("SET_ENABLE_RFID_READ") and model.has("box485"),
        enabled=_number(variables.get("enable_box")) == 1,
        auto_reload=auto_reload,
        slots=tuple(slots),
        reload_groups=reload_groups(slots) if auto_reload else {},
        tool_map=tool_map,
        loaded_slot=loaded,
        last_load_slot=slot_number(variables.get("last_load_slot")),
        hub_sensor=hub,
        hub_slot=at_hub,
        toolhead_filament=detected,
        external_at_toolhead=external_at_toolhead(status),
        task=task,
        task_text=task_text(status, task) if task is not None else None,
        busy=busy,
        mapping_locked=busy or print_state == "paused",
        stranded_recovery=recovery,
        stranded_slot=hub_pick if recovery else None,
        climates=_climates(status, box_count),
        print_state=print_state,
        can_cold=model.can("VO_CUT_FILAMENT"),
        can_dry=model.can("BOX_START_DRYING") and model.can("BOX_STOP_DRYING"),
        can_edit_filament=can_edit,
        lists=lists,
    )


@dataclass(frozen=True)
class SlotActions:
    load: bool
    unload: bool
    eject: bool
    rfid: bool
    edit: bool


def external_spool_loads(box: BoxState) -> bool:
    """externalSpoolLoads: with no Box, the external spool loads and unloads through QIDI's controller."""
    return box.box_count == 0 and box.has_controller


def external_spool_unloads_with_box(box: BoxState) -> bool:
    """externalSpoolUnloadsWithBox."""
    return box.box_count > 0 and box.has_controller


def slot_actions(box: BoxState, slot: Slot) -> SlotActions:
    """slotActions: what the slot allows right now, as the Box card enables it."""
    is_box = slot.index != EXTERNAL_SLOT
    base = not box.busy and is_box and slot.present
    at_hub_loaded = box.hub_sensor == 0 and box.last_load_slot == slot.index
    external = not is_box and not box.busy and external_spool_loads(box)
    external_with_box = (not is_box and not box.mapping_locked and external_spool_unloads_with_box(box)
                         and box.external_at_toolhead)
    unload = (base and at_hub_loaded) or (external and box.toolhead_filament is True) or external_with_box
    eject = base
    if box.stranded_recovery and is_box and slot.present:
        unload = eject = box.stranded_slot is None or box.stranded_slot == slot.index
    return SlotActions(
        load=(base and not at_hub_loaded) or (external and box.toolhead_filament is False),
        unload=unload,
        eject=eject,
        rfid=base,
        edit=not box.busy and slot.present and box.can_edit_filament,
    )


def slot_status(box: BoxState, slot: Slot) -> str:
    """slotStatus: 'reading', 'loaded', 'hub', 'ready', or 'empty'."""
    if slot.reading:
        return "reading"
    if box.loaded_slot == slot.index:
        return "loaded"
    if box.hub_sensor == 0 and box.hub_slot == slot.index:
        return "hub"
    return "ready" if slot.present else "empty"


# box.units.status.* where Valve Oil UI has them.
SLOT_STATUS_TEXT = {"reading": "Reading tag", "loaded": "Loaded", "hub": "At hub", "ready": "Ready", "empty": "Empty"}


# ---- boxCommands (box-model.ts) --------------------------------------------------------------------------------------

def _cold(box: BoxState, slot: int) -> str:
    """The external spool's unload always heats: Valve Oil's cold flows run Box steps only."""
    return " COLD=1" if box.can_cold and box.print_state != "paused" and slot != EXTERNAL_SLOT else ""


def load_command(box: BoxState, slot: int) -> str:
    return f"LOAD_FILAMENT_CONTROL SLOT={slot}" if box.has_controller else f"E_LOAD slot={slot}"


def unload_command(box: BoxState, slot: int) -> str:
    return f"UNLOAD_FILAMENT_CONTROL SLOT={slot}{_cold(box, slot)}" if box.has_controller else f"E_UNLOAD slot={slot}"


def eject_command(box: BoxState, slot: int) -> str:
    return f"EJECT_FILAMENT_CONTROL SLOT={slot}{_cold(box, slot)}" if box.has_controller else f"E_BOX slot={slot}"


def rfid_command(box: BoxState, slot: int) -> str:
    return f"READ_RFID SLOT={slot}" if box.has_controller else f"RFID_READ SLOT=slot{slot}"


def map_tool_command(tool: int, slot: int) -> str:
    return f"SAVE_VARIABLE VARIABLE=value_t{tool} VALUE=\"'slot{slot}'\""


def use_box_command(on: bool) -> str:
    """boxCommands.setting('enable_box', on), as the print dialog's Use QIDI Box switch sends it."""
    return f"SAVE_VARIABLE VARIABLE=enable_box VALUE={1 if on else 0}"


def dry_command(box_number: int, temp: float, hours: int) -> str:
    """TIME is whole hours."""
    return f"BOX_START_DRYING BOX={box_number} TEMP={gcode_number(temp)} TIME={hours}"


def stop_dry_command(box_number: int) -> str:
    return f"BOX_STOP_DRYING BOX={box_number}"


RETRY_COMMAND, STOP_COMMAND = "FLOW_RETRY", "FLOW_STOP"


def filament_commands(box: BoxState, slot: Slot, filament: str, color: Optional[str],
                      vendor: Optional[str] = None, saved_vendor: Optional[str] = None) -> List[str]:
    """FilamentDialog's save: a QF filament ID and an RGB color on 01.01.07.01, numeric list IDs before it. Each ID is
    checked against the form its list gives it, so nothing else reaches the command."""
    lines = []
    color = normalize_color(color)
    if box.lists.database is not None and box.has_controller:
        if not _DATABASE_ID.match(filament):
            raise ValueError(f"{filament!r} isn't a filament ID from the filament list")
        if filament != slot.filament_id:
            lines.append(f"SAVE_VARIABLE VARIABLE=filament_slot{slot.index} VALUE='\"{filament}\"'")
        if color and color != slot.color:
            lines.append(f"SAVE_VARIABLE VARIABLE=color_slot{slot.index} VALUE=\"['{color[1:]}']\"")
        return lines
    color_ids = {normalize_color(value): key for key, value in (box.lists.legacy or {}).get("colordict", {}).items()}
    if not _LEGACY_ID.match(filament) or (vendor is not None and not _LEGACY_ID.match(vendor)):
        raise ValueError(f"{filament!r} isn't a filament from the filament list")
    if filament != slot.filament_id:
        lines.append(f"SAVE_VARIABLE VARIABLE=filament_slot{slot.index} VALUE={filament}")
    if vendor is not None and vendor != saved_vendor:
        lines.append(f"SAVE_VARIABLE VARIABLE=vendor_slot{slot.index} VALUE={vendor}")
    color_id = color_ids.get(color) if color else None
    if color_id is not None and _LEGACY_ID.match(color_id) and color != slot.color:
        lines.append(f"SAVE_VARIABLE VARIABLE=color_slot{slot.index} VALUE={color_id}")
    return lines


# ---- drying (box-model.ts dryBlocker, boxHeaterMax; HeaterDialog.tsx) ------------------------------------------------

DRY_TEMPS = (40, 45, 50, 55, 60, 65)
DRY_HOURS = (4, 8, 12, 24)
DRY_TEMP, DRY_TIME = 45, 12  # QIDI's filament list dries every filament in the Box at 45 °C for 12 hours.


def box_slots(box_number: int) -> Tuple[int, ...]:
    return tuple((box_number - 1) * 4 + offset for offset in range(4))


def _and(items: Sequence[str]) -> str:
    if len(items) <= 2:
        return " and ".join(items)
    return ", ".join(items[:-1]) + ", and " + items[-1]


def dry_blocker(box: BoxState, box_number: int) -> Optional[str]:
    """dryBlocker: why a Box can't start drying now, or None."""
    if box.print_state in ACTIVE:
        return "Drying can't start during a print."
    if box.task is not None:
        return "Wait for the Box to finish what it is doing."
    in_box = box_slots(box_number)
    fed = {slot.index for slot in box.slots if slot.index in in_box and slot.present}
    fed.update(index for index in (box.loaded_slot, box.hub_slot) if index is not None and index in in_box)
    if not fed:
        return None
    labels = [slot_label(index) for index in sorted(fed)]
    return (f"Eject {_and(labels)} first. Drying turns every slot's motor, which would move filament fed into the "
            "Box. Leave the spools on the rollers.")


def dry_temp_max(model: PrinterModel, box_number: int) -> float:
    """HeaterDialog's cfgMax: the Box heater's target_max_temp, else its max_temp, else 65 °C."""
    config = model.box_settings.get(f"heater_generic heater_box{box_number}", {})
    return float(config.get("target_max_temp") or config.get("max_temp") or 65)


def dry_left(run: Optional[Mapping], climate: Optional[Climate], now: float) -> Optional[float]:
    """box-dry.ts dryLeft: seconds left in a dry Valve Oil recorded, counting down in whole minutes and never past the
    length asked for; None when the Box isn't drying or no record matches its temperature."""
    if climate is None or not climate.drying or not isinstance(run, Mapping):
        return None
    hours, start, temp = _number(run.get("hours")), _number(run.get("start")), _number(run.get("temp"))
    if hours is None or start is None or temp != climate.target:
        return None
    total = hours * 3600
    left = start + total - now
    return min(total, max(0.0, -(-left // 60) * 60)) if left > -300 else None


def heater_off_command(box_number: int) -> str:
    """boxCommands.heater with 0: turns a Box's heater off."""
    return f"SET_HEATER_TEMPERATURE HEATER=heater_box{box_number} TARGET=0"
