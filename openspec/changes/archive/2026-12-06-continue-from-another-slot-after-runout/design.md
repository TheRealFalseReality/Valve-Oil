## Context

On a Box slot runout, Valve Oil's runout handling sets `SUB_STATUS=box_filament_exhausted` and pauses (`installer/klipper/macros/filament.cfg`). QIDI's Box code first tries its automatic reload from a slot in the same filament group. Each tool's slot is saved as `value_tN`. QIDI's `PAUSE` turns the nozzle off, and Valve Oil's `RESUME` reheats, purges, and wipes before printing. Box loads and unloads during a paused print have caused incidents before (#348, #367), so this reuses the existing load and resume paths rather than adding new motion.

## Goals / Non-Goals

**Goals:** continue a runout pause from a slot the operator picks, through one Klipper command both UIs call.

**Non-Goals:** changing QIDI's automatic reload; continuing after an external spool runout; continuing from a slot of a different material without the operator choosing it.

## Decisions

### One command in Klipper

A Valve Oil command takes the slot to continue from. It runs only while the print is paused for a Box slot runout and the slot reports filament at its inlet. It saves the slot as the running tool's `value_tN` and runs `RESUME`. QIDI's resume with the Box enabled loads `value_t<tool>` with the same slot load a tool change uses, unloading `last_load_slot` first when filament is still at the hub, so the slot loads with one heat and one purge, and a failed load leaves no Box flow behind. While it runs it reports progress in Klipper's status, the way resuming does, and a request made while it runs is refused. If the load fails, the tool's slot goes back to what it was, the print stays paused, and the error says why, with QIDI's error codes.

Alternatives: loading first with `LOAD_FILAMENT_CONTROL` runs a separate Box flow that purges, turns the nozzle off, and wipes before `RESUME` heats and purges again, and a failed load leaves a paused flow. The prototype's UI-built `SAVE_VARIABLE` + `LOAD_FILAMENT_CONTROL` + `RESUME` script puts motion sequencing in the UI, where a dropped connection can leave it half done.

### The suggestion

The suggested slot holds the same filament as the slot that ran out, matched as QIDI's automatic reload matches it (type, vendor, and color). Other loaded slots are listed after it, with their material shown, so continuing with a different material is a visible choice.

## Risks / Trade-offs

- [Box motion during a pause] → only through QIDI's existing load path and Valve Oil's resume, with the existing caught-filament and flow-stop protections, and a hardware test on each printer with a Box before release.

## Open Questions

None. The remapped tool keeps its new slot until the print ends, when every print's tool mappings return to identity.
