# Proposal

## Why

Home's localized print actions can overlap, and fan status changes shift the card controls. Calibration also shows misleading readiness and Russian labels, while the pending-save heading competes with its description and button for width.

## What Changes

- Size Home print actions to their complete labels and wrap them when needed.
- Keep fan shutdown visible but disabled when no controllable fan runs, beside the title when it fits, with tabs below.
- Remove the calibration readiness claim; retain homing status, the prerequisite hint for unhomed axes, and existing busy-state disabling.
- Clarify the Russian bed-soak completion and mesh wireframe labels without changing their behavior.
- Label the Russian pending-save notice as unsaved changes; give its heading a full-width row with the description and save button below.
- Preserve print cancellation, fan and calibration commands, save confirmation and printing safeguards, and phone folding.

## Capabilities

### New Capabilities

- `valve-oil-home-controls`: Readable, contained print actions and stable fan controls on Home.
- `valve-oil-calibration-controls`: Accurate calibration status and labels, with a readable pending-save notice.

### Modified Capabilities

None. Existing printer-behavior requirements own homing, bed-soak measurements and configuration persistence; this change adjusts their UI presentation, not those underlying contracts.

## Impact

Home, OutputsDeck and its local styles, calibration homing and save-notice components, and Russian calibration messages. The unused readiness key is removed from all catalogs to preserve catalog parity. Package version metadata and the changelog advance together because the release bundle differs from the published version. No new dependencies, firmware behavior, printer commands, or stored-setting migrations.
