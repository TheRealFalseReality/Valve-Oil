import { describe, expect, it } from 'vitest'
import { runoutChoices } from './box-model'
import type { QidiBoxSlot } from '../qidi/qidi-box'

const slot = (index: number, present: boolean, name: string | null, color: string | null, vendor = 'QIDI'): QidiBoxSlot => ({
  index,
  label: `${Math.floor(index / 4) + 1}${'ABCD'[index % 4]}`,
  present,
  filamentId: null,
  name,
  type: name?.split(' ')[1] ?? null,
  vendor,
  color,
  minTemp: null,
  maxTemp: null,
  boxMaxTemp: null,
  reading: false,
})

const SLOTS = [
  slot(0, false, 'QIDI PLA Basic', '#1D1D1F'),
  slot(1, true, 'QIDI PETG Tough', '#1D1D1F'),
  slot(2, false, null, null),
  slot(3, true, 'QIDI PLA Basic', '#FFFFFF'),
  slot(4, true, 'QIDI PLA Basic', '#1D1D1F', 'Other'),
  slot(5, true, 'QIDI PLA Basic', '#1D1D1F'),
  slot(6, true, 'QIDI PLA Basic', '#1D1D1F'),
  slot(16, true, 'QIDI PLA Basic', '#1D1D1F'),
]

describe('runoutChoices', () => {
  it('suggests the first loaded slot with the same filament, color, and vendor, and lists the other loaded Box slots', () => {
    const c = runoutChoices(SLOTS, 0)
    expect(c.ranOut?.index).toBe(0)
    expect(c.suggested?.index).toBe(5)
    expect(c.others.map((s) => s.index)).toEqual([1, 3, 4, 6])
  })

  it('lists the slot that ran out once a new spool is in it, and never the external spool', () => {
    const refilled = SLOTS.map((s) => (s.index === 0 ? { ...s, present: true } : s))
    const c = runoutChoices(refilled, 0)
    expect(c.suggested?.index).toBe(5)
    expect(c.others.map((s) => s.index)).toEqual([0, 1, 3, 4, 6])
  })

  it('suggests nothing when no loaded slot matches or the slot that ran out has no filament recorded', () => {
    expect(runoutChoices(SLOTS, 1).suggested).toBeNull()
    expect(runoutChoices(SLOTS, 2).suggested).toBeNull()
    expect(runoutChoices(SLOTS, 2).others.map((s) => s.index)).toEqual([1, 3, 4, 5, 6])
  })
})
