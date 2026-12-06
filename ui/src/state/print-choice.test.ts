import { describe, expect, it } from 'vitest'
import { misreadGcodeNumber } from '../components/control/gcode'
import { polarCoolerOffered, printChoiceCommand, printChoiceDefaults } from './print-choice'

const POLAR = ['output_pin polar_cooler']

describe('print dialog choices', () => {
  it('offers the polar cooler only where its pin is defined and the operator says one is attached', () => {
    expect(polarCoolerOffered(POLAR, {})).toBe(false)
    expect(polarCoolerOffered(POLAR, { vo_polar_cooler_attached: 0 })).toBe(false)
    expect(polarCoolerOffered(POLAR, { vo_polar_cooler_attached: 1 })).toBe(true)
    expect(polarCoolerOffered([], { vo_polar_cooler_attached: 1 })).toBe(false)
  })

  it('starts from what the print would do without a choice', () => {
    expect(printChoiceDefaults({}, false, 'OrcaSlicer')).toEqual({ mesh: '', polarCooler: null })
    expect(printChoiceDefaults({ vo_start_bed_mesh_profile: 'default' }, false, undefined).mesh).toBe('default')
    // Valve Oil's OrcaSlicer start G-code turns the cooler on whatever QIDI's setting says.
    expect(printChoiceDefaults({ enable_polar_cooler: 0 }, true, 'OrcaSlicer 2.3.1').polarCooler).toBe(true)
    expect(printChoiceDefaults({ enable_polar_cooler: 0 }, true, 'QIDIStudio').polarCooler).toBe(false)
    expect(printChoiceDefaults({ enable_polar_cooler: 1 }, true, 'QIDIStudio').polarCooler).toBe(true)
  })

  it('sends nothing for a dialog left as it opened, so the print starts as from a slicer', () => {
    const defaults = printChoiceDefaults({ vo_start_bed_mesh_profile: 'default' }, true, 'OrcaSlicer')
    expect(printChoiceCommand('cube.gcode', { ...defaults }, defaults)).toBeNull()
  })

  it('sends only what changed, quoted so Klipper reads names as they are', () => {
    const defaults = printChoiceDefaults({}, true, 'OrcaSlicer')
    expect(printChoiceCommand('cube.gcode', { mesh: 'default', polarCooler: true }, defaults)).toBe('VO_PRINT_CHOICE FILE="cube.gcode" MESH_PROFILE="default"')
    expect(printChoiceCommand('cube.gcode', { mesh: '', polarCooler: false }, defaults)).toBe('VO_PRINT_CHOICE FILE="cube.gcode" POLAR_COOLER=0')
    const named = printChoiceCommand('my parts/cube "v2".gcode', { mesh: 'cold "PEI" plate\\1', polarCooler: true }, defaults)
    expect(named).toBe('VO_PRINT_CHOICE FILE="my parts/cube \\"v2\\".gcode" MESH_PROFILE="cold \\"PEI\\" plate\\\\1"')
    // A name that reads as a number isn't refused or misread.
    expect(misreadGcodeNumber(printChoiceCommand('1e5', { mesh: '1e5', polarCooler: true }, defaults)!)).toBeNull()
  })

  it('chooses an adaptive mesh over a saved one in the settings', () => {
    const defaults = printChoiceDefaults({ vo_start_bed_mesh_profile: 'default' }, false, undefined)
    expect(printChoiceCommand('cube.gcode', { mesh: '', polarCooler: null }, defaults)).toBe('VO_PRINT_CHOICE FILE="cube.gcode" MESH_PROFILE=""')
  })
})
