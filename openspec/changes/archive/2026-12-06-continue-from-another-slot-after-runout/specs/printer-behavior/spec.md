## ADDED Requirements

### Requirement: Continue from another slot after a Box runout
While a print is paused because a QIDI Box slot ran out, VO UI SHALL show which slot ran out, suggest a loaded slot holding the same filament, and let the operator continue the print from any loaded slot or after loading a new spool into the empty slot. Continuing SHALL be refused unless the print is paused for a Box slot runout and the chosen slot has filament.

#### Scenario: Continue from another slot
- **WHEN** an operator continues a print paused by a Box slot runout from another loaded slot
- **THEN** the slot loads, the print resumes feeding from it, VO UI shows it as the feeding slot, and later tool changes to that tool use it

#### Scenario: Refill the same slot
- **WHEN** the operator loads a new spool into the slot that ran out and continues from it
- **THEN** the print resumes feeding from that slot

#### Scenario: Load fails
- **WHEN** the chosen slot fails to load
- **THEN** the print stays paused and VO UI shows why
