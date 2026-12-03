# Design

## Context

See proposal.md for the two reported overflows. JobCard uses an equal three-column action grid. OutputsDeck places an optional shutdown action and the tab selector in one header group. Both use shared buttons whose labels are not allowed to wrap by default.

## Goals / Non-Goals

**Goals:** Use the existing control components and intrinsic label sizes; keep the changes local to these Home cards.

**Non-Goals:** Change translations, cancellation gestures, printer commands, phone-fold persistence, or shared button sizing throughout the application.

## Decisions

- Replace only the print action grid with wrapping flex layout and auto-based flexible buttons. Unlike equal columns or a viewport breakpoint, intrinsic sizing respects the actual card width and the current pause/resume/cancel labels.
- Keep fan shutdown mounted for controllable fans and use its native disabled state when none are running. Conditional mounting causes the observed status-driven layout shift; an invisible placeholder would reserve space without explaining the available action.
- Separate the outputs tab selector from the title/action row. Let the existing title wrap on narrow cards and allow these tab labels to wrap locally. Do not truncate translations, shrink typography, or change all segmented controls.

## Risks / Trade-offs

- Narrow cards can need additional action rows. Preserve reading order and verify text bounds and button containment rather than forcing one row.
- Cancellation's hold hint contributes to its intrinsic width at larger card sizes. Preserve the hint and both existing cancellation paths; include that width in browser checks.
- Fan shutdown remains visible when unavailable. Native disabling communicates availability without reflow and prevents invocation.

## Migration Plan

Ship through the existing UI build and release path; no configuration or data migration is needed. Reverting the three UI file changes restores the previous layout.
