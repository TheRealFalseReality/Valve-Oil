# Design

## Context

Home uses equal-width print actions and combines fan actions with navigation. Calibration confuses homed coordinates with readiness, uses ambiguous Russian labels, and places the pending-save heading in a column narrowed by its button.

## Goals / Non-Goals

**Goals:** Keep localized controls contained and status truthful, using existing components and state owners. Give the save notice a full-width heading and a lower description/action row.

**Non-Goals:** Change cancellation gestures, printer commands, calibration or save eligibility, firmware behavior, phone-fold persistence, or shared button sizing. Do not rewrite other languages.

## Decisions

- Replace only the print action grid with wrapping flex layout and auto-based flexible buttons. Intrinsic sizing respects actual card width and unequal labels.
- Keep fan shutdown mounted for controllable fans and use its native disabled state when none are running; separate the tabs from the title/action row. Preserve local wrapping rather than truncating labels or shrinking typography.
- Remove the generic calibration readiness message rather than inventing another readiness calculation. Homed coordinates remain meaningful during printing. Keep the existing unhomed hint and busy guard; remove the now-unused readiness key from all catalogs because the i18n check rejects unused source keys.
- Change only Russian bed-soak and wireframe labels to describe geometry stabilization and visible mesh lines. Keep their keys, state and handlers unchanged.
- In SaveConfigNotice, give the icon and heading their own full-width flex row. Keep the description and existing button below, preserving pending-item filtering, confirmation, and printing/paused disabling. Rename only the Russian heading to describe unsaved changes.

## Risks / Trade-offs

- Narrow cards can need additional rows. Verify text and control containment rather than forcing one row.
- Cancellation's hold hint contributes to button width; preserve the hint and both cancellation paths.
- A homed badge does not mean the printer is idle. Check printing, paused, idle-homed and unhomed states separately.
- Longer Russian labels need rendered checks; catalog parity alone does not establish fit.

## Migration Plan

Use the existing UI build and release path; no configuration or data migration. Reverting the presentation and locale changes restores the previous UI without changing printer state.
