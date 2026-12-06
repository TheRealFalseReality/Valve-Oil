// Valve Oil's saved settings (docs/settings.md), for Settings → Printer: what each one is, its default, its range, and
// which printers have it. Kept apart from src/state/printer.ts so the commands they send can be tested.
import { gcode } from '../components/control/gcode'

export type VoSettingGroup = 'print' | 'motion' | 'box' | 'calibration' | 'diagnostics'

/** What the section knows about the printer, to leave out settings it doesn't have. */
export type VoSettingContext = {
  /** Klipper objects. */
  objects: string[]
  /** QIDI's closed-loop X/Y drivers (the Max 4). */
  closedLoop: boolean
  /** A QIDI Box is connected. */
  box: boolean
}

type Base = {
  /** The saved variable. Its title and help are settings.printer.<name> and settings.printer.<name>_sub. */
  name: string
  group: VoSettingGroup
  /** The docs/ page and heading that explain it. */
  doc: string
  /** Whether this printer has it; every printer when left out. */
  when?: (c: VoSettingContext) => boolean
  /** Another switch that must be on for this one to do anything. */
  needs?: string
  /** It takes effect when Klipper next restarts. */
  restart?: boolean
}
export type VoSwitch = Base & { kind: 'switch'; default: boolean }
export type VoNumber = Base & { kind: 'number'; default: number; min: number; max: number; step: number; digits: number; unit: string }
export type VoMeshProfile = Base & { kind: 'mesh'; default: '' }
export type VoSetting = VoSwitch | VoNumber | VoMeshProfile

const has = (object: string) => (c: VoSettingContext) => c.objects.includes(object)
const usbBox = (c: VoSettingContext) => c.box && c.objects.includes('vo_box_circulation')

export const VO_SETTINGS: VoSetting[] = [
  { name: 'vo_start_bed_mesh_profile', group: 'print', kind: 'mesh', default: '', doc: 'print-start.md#reuse-a-saved-bed-mesh' },
  { name: 'vo_staggered_start_heating', group: 'print', kind: 'switch', default: false, doc: 'print-start.md#staggered-heating' },
  { name: 'vo_staggered_start_heating_dwell_seconds', group: 'print', kind: 'number', default: 10, min: 0, max: 300, step: 5, digits: 0, unit: 's', needs: 'vo_staggered_start_heating', doc: 'print-start.md#staggered-heating' },
  { name: 'vo_pause_timeout_hours', group: 'print', kind: 'number', default: 72, min: 1, max: 720, step: 1, digits: 0, unit: 'h', when: has('vo_pause_timeout'), doc: 'print-start.md#long-pauses' },
  { name: 'vo_bed_mesh_fade_end', group: 'print', kind: 'number', default: 10, min: 0, max: 100, step: 1, digits: 0, unit: 'mm', restart: true, when: has('vo_bed_mesh_fade'), doc: 'print-start.md#bed-mesh-fade' },
  { name: 'vo_polar_cooler_attached', group: 'print', kind: 'switch', default: false, when: has('output_pin polar_cooler'), doc: 'print-start.md#polar-cooler' },
  { name: 'vo_keep_loaded_between_prints', group: 'print', kind: 'switch', default: true, when: (c) => c.box, doc: 'print-start.md#end-of-print-filament' },

  { name: 'vo_homing_guard', group: 'motion', kind: 'switch', default: true, when: (c) => c.closedLoop, doc: 'fixes.md#xy-homing-grinding-into-the-frame' },
  { name: 'vo_step_loss_monitor', group: 'motion', kind: 'switch', default: true, when: (c) => c.closedLoop, doc: 'tools.md#xy-step-loss-monitor' },
  { name: 'vo_step_loss_recovery', group: 'motion', kind: 'switch', default: false, needs: 'vo_step_loss_monitor', when: (c) => c.closedLoop, doc: 'tools.md#correcting-the-position-after-a-slip' },

  { name: 'vo_box_spool_roll', group: 'box', kind: 'switch', default: false, when: (c) => c.box && c.objects.includes('vo_box_spool_roll'), doc: 'qidi-box.md#turning-spools-while-the-box-heats' },
  { name: 'vo_box_humidity_warning', group: 'box', kind: 'switch', default: true, when: (c) => c.box && c.objects.includes('vo_box_humidity'), doc: 'qidi-box.md#box-humidity' },
  { name: 'vo_box_humidity_threshold', group: 'box', kind: 'number', default: 40, min: 10, max: 90, step: 5, digits: 0, unit: '%', needs: 'vo_box_humidity_warning', when: (c) => c.box && c.objects.includes('vo_box_humidity'), doc: 'qidi-box.md#box-humidity' },
  { name: 'vo_box_fan_threshold', group: 'box', kind: 'number', default: 35, min: 35, max: 45, step: 1, digits: 0, unit: '°C', when: usbBox, doc: 'qidi-box.md#box-fans-on-a-warm-printer' },
  { name: 'vo_box_fan_hysteresis', group: 'box', kind: 'number', default: 0.5, min: 0, max: 2, step: 0.1, digits: 1, unit: '°C', when: usbBox, doc: 'qidi-box.md#box-fans-on-a-warm-printer' },
  { name: 'vo_box_heater_pwm_cycle_time', group: 'box', kind: 'number', default: 0.1, min: 0.01, max: 0.1, step: 0.01, digits: 2, unit: 's', restart: true, when: usbBox, doc: 'qidi-box.md#box-heater-switching-speed' },

  { name: 'vo_resonance_sweep', group: 'calibration', kind: 'switch', default: true, when: has('vo_resonance_sweep'), doc: 'tools.md#input-shaper-calibration' },

  { name: 'vo_box_link_monitor', group: 'diagnostics', kind: 'switch', default: false, when: (c) => c.box && c.objects.includes('vo_box_link_monitor'), doc: 'troubleshooting.md#box-link-monitor' },
]

export const VO_SETTING_GROUPS: VoSettingGroup[] = ['print', 'motion', 'box', 'calibration', 'diagnostics']

const TRUE_WORDS = ['1', 'true', 'yes', 'on', 'enable', 'enabled']

/** The setting's value from save_variables, or its default when it isn't saved, read as Valve Oil's modules read it. */
export function voSettingValue(setting: VoSetting, variables: Record<string, unknown>): boolean | number | string {
  const raw = variables[setting.name]
  if (raw === undefined || raw === null) return setting.default
  if (setting.kind === 'switch') return typeof raw === 'string' ? TRUE_WORDS.includes(raw.trim().toLowerCase()) : Number(raw) !== 0
  if (setting.kind === 'number') {
    const n = Number(raw)
    return Number.isFinite(n) ? Math.min(setting.max, Math.max(setting.min, n)) : setting.default
  }
  return String(raw)
}

/** The command that saves `value`. A bed mesh profile is saved quoted, as docs/settings.md asks. */
export function voSettingCommand(setting: VoSetting, value: boolean | number | string) {
  if (setting.kind === 'switch') return gcode`SAVE_VARIABLE VARIABLE=${setting.name} VALUE=${value ? 1 : 0}`
  if (setting.kind === 'number') return gcode`SAVE_VARIABLE VARIABLE=${setting.name} VALUE=${Number(value)}`
  const name = String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
  return `SAVE_VARIABLE VARIABLE=${setting.name} VALUE='"${name}"'`
}

export const voDocUrl = (doc: string) => `https://github.com/thelegendtubaguy/Valve-Oil/blob/main/docs/${doc}`
