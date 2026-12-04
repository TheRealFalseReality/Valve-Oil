# valve-oil-home-controls Specification

## Purpose

Keep print actions and fan controls on the Valve Oil Home screen readable and usable as labels, card width, and printer status change.

## Requirements

### Requirement: Home print actions contain their complete labels

Home's current-print actions SHALL display their complete localized labels within their own buttons without overlapping adjacent controls. When the actions cannot fit on one row, they SHALL wrap within the card instead of clipping labels or reducing them to abbreviations.

#### Scenario: Unequal labels in a narrow print card

- **WHEN** a printing, paused, or resuming job is displayed in a card too narrow for all action labels on one row
- **THEN** each action and its label remain inside the card and its own button
- **AND** actions wrap in their existing reading order
- **AND** pause, resume, resume-in-progress disabling, tuning, and cancellation retain their existing behavior

#### Scenario: Sufficient width for a single action row

- **WHEN** the current-print card can accommodate all action labels and spacing on one row
- **THEN** the actions occupy one row with widths that accommodate their individual labels

### Requirement: Fan status updates preserve the control layout

In Home's expanded Fans and lights card, the Fans tab SHALL show the shutdown action whenever controllable fans exist, disabling it when none are running. The action SHALL sit beside the title when space permits. The tab selector SHALL sit on its own row below the switch and light power pills, directly above the panes it chooses between. Narrower layouts SHALL keep all controls and labels contained.

#### Scenario: A controllable fan starts or stops

- **WHEN** fan status changes between all controllable fans stopped and at least one running, at a fixed card width
- **THEN** only the shutdown action's enabled state changes, without moving or resizing the title, action, or tab selector
- **AND** activating the enabled action retains the existing fan shutdown commands

#### Scenario: Light controls or a folded phone card

- **WHEN** the operator selects Light control or folds the card on a phone
- **THEN** the fan shutdown action is not shown
- **AND** switching tabs does not change the title row's height
- **AND** the existing tab selection and folding behavior is preserved
