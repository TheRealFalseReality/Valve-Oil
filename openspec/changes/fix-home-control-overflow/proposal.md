# Proposal

## Why

Home's print controls assign equal widths to unequal labels, so Russian text can paint over adjacent buttons. The Fans and lights card also changes its header layout when the fan shutdown button appears, and its controls can exceed the card width.

## What Changes

- Size print actions to their complete labels and wrap them when the card cannot hold one row.
- Keep fan shutdown visible but disabled when no controllable fan is running, so status updates do not shift the controls.
- Place fan shutdown beside the card title when space permits, with the Fans/Light control selector on its own row below.
- Preserve translations, print cancellation confirmation/hold behavior, fan commands, and phone folding.

## Capabilities

### New Capabilities

- `valve-oil-home-controls`: Readable, contained print actions and stable fan controls on the Valve Oil Home screen.

### Modified Capabilities

None. The existing specifications cover printer and installer behavior rather than these Home control layouts.

## Impact

UI changes are limited to the Home screen, OutputsDeck, and its local styles. Package version metadata and the changelog advance together because the release bundle differs from the published version. No new dependencies, firmware changes, command changes, or stored-setting migrations are required.
