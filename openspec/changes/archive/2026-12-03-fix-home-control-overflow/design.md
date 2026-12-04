# Design

## Context

Home uses equal-width print actions and combines fan actions with navigation. Calibration confuses homed coordinates with readiness, uses ambiguous Russian labels, and places the pending-save heading in a column narrowed by its button.

## Goals / Non-Goals

**Goals:** Keep localized controls contained and status truthful, using existing components and state owners. Give the save notice a full-width heading and a lower description/action row.

**Non-Goals:** Change cancellation gestures, printer commands, calibration or save eligibility, restart behavior, phone-fold persistence, or shared button sizing. Do not rewrite other languages.

## Decisions

- Replace only the print action grid with wrapping flex layout and auto-based flexible buttons. Intrinsic sizing respects actual card width and unequal labels.
- Keep fan shutdown mounted for controllable fans and use its native disabled state when none are running. On Light control it stays mounted but hidden, so the title row keeps its height when the tab changes. The tabs sit on their own row below the switch and light power pills, directly above the panes they choose between. Preserve local wrapping rather than truncating labels or shrinking typography.
- Remove the generic calibration readiness message rather than inventing another readiness calculation. Homed coordinates remain meaningful during printing. Keep the existing unhomed hint and busy guard; remove the now-unused readiness key from all catalogs because the i18n check rejects unused source keys.
- Change only Russian bed-soak and wireframe labels to describe geometry stabilization and visible mesh lines. Keep their keys, state and handlers unchanged.
- In SaveConfigNotice, give the icon and heading their own full-width flex row. Keep the description and existing button below, preserving pending-item filtering, confirmation, and printing/paused disabling. Rename only the Russian heading to describe unsaved changes.

## Risks / Trade-offs

- Narrow cards can need additional rows. Verify text and control containment rather than forcing one row.
- Cancellation's hold hint contributes to button width; preserve the hint and both cancellation paths.
- A homed badge does not mean the printer is idle. Check printing, paused, idle-homed and unhomed states separately.
- Longer Russian labels need rendered checks; catalog parity alone does not establish fit.

## Pending configuration state

- Keep native `configfile.save_config_pending` and its pending items authoritative for every consumer. The owned background-save module wraps the supported native setters and section removal; it compares current autosave values with the loaded persisted configuration, including values outside the autosave block. Repeating a value or reverting an edit does not leave a pending flag.
- Compare values line by line with surrounding whitespace stripped, as configparser strips continuation lines on read-back; a bed mesh's indented `points` would otherwise never match. A saved autosave option missing from the current section is pending, since a save would drop it.
- Read back a durable write before adopting its baseline. Background I/O stays off the reactor thread, including the read-back after QIDI's native `SAVE_CONFIG_QD`, which runs in the save thread later saves wait for. `SAVE_CONFIG` reads back inline because Klipper restarts after it; completion reconciles on the reactor against current values, not a blanket flag reset. A monotonically ordered completion prevents a delayed background callback from replacing a newer save baseline.
- On write, flush or read-back failure, retain the previous confirmed baseline and mark persistence unconfirmed until a later save succeeds. Even an edit reverted to the prior baseline cannot clear that uncertainty, because a failed flush may follow an already-replaced file. A native save that fails before printer.cfg changes (same inode, modification time and size) leaves the baseline and certainty as they were. Deleted saved sections remain pending until absent on disk; an added then removed section is not pending. Allow the existing background writer to persist an empty autosave block.
- Preserve existing native save commands and restart behavior. Cover the bundled split ConfigAutoSave API and the older PrinterConfig API without changing vendored sources or hiding warnings in the UI.

## Migration Plan

Use the existing package and UI release path; no configuration or data migration. The owned Klipper module takes effect when the updated package is installed and Klipper restarts. Reverting the presentation changes restores the previous UI; reverting the save-module change restores the prior pending-state behavior without rewriting operator settings.
