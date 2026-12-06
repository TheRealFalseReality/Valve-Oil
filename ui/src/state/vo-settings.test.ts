import { describe, expect, it } from 'vitest'
import { VO_SETTINGS, voSettingCommand, voSettingValue, type VoSettingContext } from './vo-settings'

const setting = (name: string) => {
  const s = VO_SETTINGS.find((x) => x.name === name)
  if (!s) throw new Error(name)
  return s
}

describe('Valve Oil settings', () => {
  it('saves switches as 1 or 0, numbers in plain decimals, and a mesh profile quoted', () => {
    expect(voSettingCommand(setting('vo_step_loss_monitor'), false)).toBe('SAVE_VARIABLE VARIABLE=vo_step_loss_monitor VALUE=0')
    expect(voSettingCommand(setting('vo_homing_guard'), true)).toBe('SAVE_VARIABLE VARIABLE=vo_homing_guard VALUE=1')
    expect(voSettingCommand(setting('vo_box_heater_pwm_cycle_time'), 0.01)).toBe('SAVE_VARIABLE VARIABLE=vo_box_heater_pwm_cycle_time VALUE=0.01')
    expect(voSettingCommand(setting('vo_pause_timeout_hours'), 24)).toBe('SAVE_VARIABLE VARIABLE=vo_pause_timeout_hours VALUE=24')
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), 'default')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='"default"'`)
    expect(voSettingCommand(setting('vo_start_bed_mesh_profile'), '')).toBe(`SAVE_VARIABLE VARIABLE=vo_start_bed_mesh_profile VALUE='""'`)
  })

  it('reads an unsaved setting as its default, and saved ones as the modules do', () => {
    expect(voSettingValue(setting('vo_step_loss_monitor'), {})).toBe(true)
    expect(voSettingValue(setting('vo_step_loss_recovery'), {})).toBe(false)
    expect(voSettingValue(setting('vo_step_loss_monitor'), { vo_step_loss_monitor: 0 })).toBe(false)
    expect(voSettingValue(setting('vo_box_spool_roll'), { vo_box_spool_roll: 'on' })).toBe(true)
    expect(voSettingValue(setting('vo_box_humidity_threshold'), { vo_box_humidity_threshold: 95 })).toBe(90)
    expect(voSettingValue(setting('vo_pause_timeout_hours'), { vo_pause_timeout_hours: 'x' })).toBe(72)
    expect(voSettingValue(setting('vo_start_bed_mesh_profile'), { vo_start_bed_mesh_profile: 'kamp' })).toBe('kamp')
  })

  it('leaves out settings the printer has no use for', () => {
    const shown = (c: VoSettingContext) => VO_SETTINGS.filter((s) => !s.when || s.when(c)).map((s) => s.name)
    const max4 = shown({ closedLoop: true, box: true, objects: ['output_pin polar_cooler', 'vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_box_spool_roll', 'vo_box_humidity', 'vo_box_circulation', 'vo_resonance_sweep', 'vo_box_link_monitor'] })
    expect(max4).toHaveLength(VO_SETTINGS.length)
    const plus5NoBox = shown({ closedLoop: false, box: false, objects: ['vo_pause_timeout', 'vo_bed_mesh_fade', 'vo_resonance_sweep'] })
    expect(plus5NoBox).toEqual(['vo_start_bed_mesh_profile', 'vo_staggered_start_heating', 'vo_staggered_start_heating_dwell_seconds', 'vo_pause_timeout_hours', 'vo_bed_mesh_fade_end', 'vo_resonance_sweep'])
  })

  it('covers every saved setting in docs/settings.md', async () => {
    const { readFileSync } = await import('node:fs')
    const doc = readFileSync(new URL('../../../docs/settings.md', import.meta.url), 'utf8')
    const table = doc.slice(doc.indexOf('## Saved settings'), doc.indexOf('## Commands'))
    const documented = [...table.matchAll(/^\| \[`(vo_[a-z0-9_]+)`\]/gm)].map((m) => m[1]).sort()
    expect(VO_SETTINGS.map((s) => s.name).sort()).toEqual(documented)
  })

  it('has the default docs/settings.md gives each setting', async () => {
    const { readFileSync } = await import('node:fs')
    const doc = readFileSync(new URL('../../../docs/settings.md', import.meta.url), 'utf8')
    for (const [, name, value] of doc.matchAll(/^\| \[`(vo_[a-z0-9_]+)`\]\([^)]*\) \| `([^`]*)` \|/gm)) {
      const s = setting(name)
      const documented = s.kind === 'switch' ? value === '1' : s.kind === 'number' ? Number(value) : value.replace(/"/g, '')
      expect([name, s.default]).toEqual([name, documented])
    }
  })
})
