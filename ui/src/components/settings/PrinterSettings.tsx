import type { ReactNode } from 'react'
import { Activity, Box, CircleHelp, Gauge, Play, RotateCcw, ShieldCheck } from 'lucide-react'
import { Stepper, Toggle } from '../ui'
import { attempt } from '../toast'
import { runGcode, usePrinter } from '../../state/printer'
import { useBoxPresent } from '../../state/box'
import { VO_SETTING_GROUPS, VO_SETTINGS, voDocUrl, voSettingCommand, voSettingValue, type VoSetting, type VoSettingContext, type VoSettingGroup } from '../../state/vo-settings'
import { Row, SettingsCard } from './common'
import { t, type MessageKey } from '../../i18n'

// Valve Oil's saved settings, the ones docs/settings.md lists, grouped as cards. Each is saved on the printer with
// SAVE_VARIABLE and takes effect at once unless it says otherwise. A printer without the hardware a setting is for
// doesn't show it.

const GROUP_ICONS: Record<VoSettingGroup, ReactNode> = {
  print: <Play size={14} />,
  motion: <ShieldCheck size={14} />,
  box: <Box size={14} />,
  calibration: <Gauge size={14} />,
  diagnostics: <Activity size={14} />,
}

export function PrinterSettings() {
  const objects = usePrinter((s) => s.objects)
  const closedLoop = usePrinter((s) => !!s.settings['closed_loop x'])
  const box = useBoxPresent()
  const variables = usePrinter((s) => s.status.save_variables?.variables ?? {})
  const ready = usePrinter((s) => s.klippy === 'ready')
  const context: VoSettingContext = { objects, closedLoop, box }
  const shown = VO_SETTINGS.filter((s) => !s.when || s.when(context))
  const value = (name: string) => {
    const setting = VO_SETTINGS.find((s) => s.name === name)
    return setting ? voSettingValue(setting, variables) : undefined
  }

  return (
    <>
      <p className="m-0 text-[12.5px] text-ink-3">{t('settings.printer.intro')}</p>
      {VO_SETTING_GROUPS.map((group) => {
        const rows = shown.filter((s) => s.group === group)
        if (!rows.length) return null
        return (
          <SettingsCard key={group} title={t(`settings.printer.groups.${group}` as MessageKey)} icon={GROUP_ICONS[group]}>
            {rows.map((s) => (
              <SettingRow key={s.name} setting={s} value={voSettingValue(s, variables)} disabled={!ready} inactive={!!s.needs && value(s.needs) === false} />
            ))}
          </SettingsCard>
        )
      })}
    </>
  )
}

function SettingRow({ setting, value, disabled, inactive }: { setting: VoSetting; value: boolean | number | string; disabled: boolean; inactive: boolean }) {
  const name = t(`settings.printer.${setting.name}` as MessageKey)
  const save = (v: boolean | number | string) => attempt(() => runGcode(voSettingCommand(setting, v)))
  const changed = value !== setting.default
  const title = (
    <span className="inline-flex items-center gap-1.5">
      {name}
      <a className="inline-flex text-ink-3 hover:text-accent-ink" href={voDocUrl(setting.doc)} target="_blank" rel="noreferrer" aria-label={t('settings.printer.more_named', { name })} title={t('settings.printer.more')}>
        <CircleHelp size={13} />
      </a>
    </span>
  )
  const sub = (
    <>
      {t(`settings.printer.${setting.name}_sub` as MessageKey)}
      {setting.restart && <> {t('settings.printer.restart')}</>}
      {changed && (
        <>
          {' '}
          <button type="button" className="inline-flex items-center gap-1 border-0 bg-transparent p-0 align-baseline font-medium text-accent-ink hover:underline" disabled={disabled} onClick={() => save(setting.default)}>
            <RotateCcw size={11} /> {t('settings.printer.reset', { value: shownDefault(setting) })}
          </button>
        </>
      )}
    </>
  )
  const className = inactive ? 'opacity-55' : ''
  if (setting.kind === 'switch')
    return (
      <Row title={title} sub={sub} className={className}>
        <Toggle checked={value as boolean} disabled={disabled} label={name} onChange={save} />
      </Row>
    )
  return (
    <Row title={title} sub={sub} wide className={className}>
      {setting.kind === 'number' ? (
        <Stepper label={name} value={value as number} onChange={save} step={setting.step} min={setting.min} max={setting.max} digits={setting.digits} unit={unitLabel(setting.unit)} disabled={disabled} />
      ) : (
        <MeshProfile value={value as string} disabled={disabled} onChange={save} label={name} />
      )}
    </Row>
  )
}

function MeshProfile({ value, disabled, onChange, label }: { value: string; disabled: boolean; onChange: (v: string) => void; label: string }) {
  const profiles = usePrinter((s) => Object.keys(s.status.bed_mesh?.profiles ?? {}))
  const names = value && !profiles.includes(value) ? [...profiles, value] : profiles
  return (
    <select className="field" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">{t('settings.printer.mesh_fresh')}</option>
      {names.map((name) => (
        <option key={name} value={name}>
          {profiles.includes(name) ? t('settings.printer.mesh_load', { name }) : t('settings.printer.mesh_missing', { name })}
        </option>
      ))}
    </select>
  )
}

function shownDefault(setting: VoSetting) {
  if (setting.kind === 'switch') return t(setting.default ? 'settings.printer.on' : 'settings.printer.off')
  if (setting.kind === 'number') return `${setting.default.toFixed(setting.digits)} ${unitLabel(setting.unit)}`
  return t('settings.printer.mesh_fresh')
}

/** Seconds and hours are words in some languages; °C and % stay as they are. */
const unitLabel = (unit: string) => (unit === 's' ? t('settings.printer.unit_s') : unit === 'h' ? t('settings.printer.unit_h') : unit)
