import { useEffect, useRef, useState } from 'react'
import { Monitor, Moon, RotateCcw, SlidersHorizontal, Sun, TriangleAlert, Upload, X } from 'lucide-react'
import { confirm, Segmented } from '../ui'
import { attempt, toast } from '../toast'
import { setTheme, useThemePreference } from '../../lib/theme'
import { deleteItem, getItem, VALVE_OIL_UI } from '../../state/database'
import { Row, SettingsCard, TextField, UiToggleRow } from './common'
import { useUiSetting } from './fluidd'
import { browserLanguage, LANGUAGES, languageStore, setLanguage, t, type LangChoice } from '../../i18n'
import { useStore } from '../../lib/store'
import { valveOil } from '../../state/valve-oil'
import { ICON_MAX_BYTES, iconFileProblem, iconHref, isSvgIcon, PALETTE } from '../../lib/identity'
import type { MessageKey } from '../../i18n'
import { previewColor, useAccentColor, useCurrentIcon, useIcon } from '../../state/identity'
import { fmtBytes } from '../../lib/format'

export function GeneralSettings() {
  const theme = useThemePreference()
  const [name, setName] = useUiSetting('general.instanceName')
  const model = useStore(valveOil, (s) => s.status?.printer.name ?? '')

  return (
    <>
      <SettingsCard title={t('settings.general.title')} icon={<SlidersHorizontal size={14} />}>
        <Row title={t('settings.general.printer_name')} sub={t('settings.general.printer_name_sub')} wide>
          <TextField value={name} onSave={setName} placeholder={model} label={t('settings.general.printer_name')} />
        </Row>
        <ColorRow />
        <IconRow />
        <LanguageRow />
        <Row title={t('settings.general.theme')} sub={t('settings.general.theme_sub')}>
          <Segmented
            label={t('settings.general.theme')}
            value={theme}
            onChange={setTheme}
            options={[
              { value: 'system', label: <><Monitor size={14} /> {t('app.nav.system')}</> },
              { value: 'dark', label: <><Moon size={14} /> {t('settings.general.theme_dark')}</> },
              { value: 'light', label: <><Sun size={14} /> {t('settings.general.theme_light')}</> },
            ]}
          />
        </Row>
        <UiToggleRow path="general.confirmOnEstop" title={t('settings.general.confirm_estop')} />
      </SettingsCard>

      <SettingsCard title={t('settings.general.warnings')} icon={<TriangleAlert size={14} />} footer={t('settings.general.warnings_footer')}>
        <UiToggleRow path="warnings.warnOnCpuThrottled" title={t('settings.general.warn_cpu')} sub={t('settings.general.warn_cpu_sub')} />
        <UiToggleRow path="warnings.warnOnStepperDriverOverheating" title={t('settings.general.warn_drivers')} sub={t('settings.general.warn_drivers_sub')} />
      </SettingsCard>

      <SettingsCard title="Valve Oil UI" icon={<RotateCcw size={14} />}>
        <Row title={t('settings.general.reset')} sub={t('settings.general.reset_sub')}>
          <button className="btn btn-sm btn-danger" onClick={resetPreferences}>
            <RotateCcw size={13} /> {t('settings.general.reset_button')}
          </button>
        </Row>
      </SettingsCard>
    </>
  )
}

/** The language picker. Kept in this browser; Fluidd's language is its own. */
function LanguageRow() {
  const choice = useStore(languageStore, (s) => s.choice)
  const auto = LANGUAGES.find((l) => l.code === browserLanguage())!.name
  return (
    <Row title={t('settings.general.language')} sub={t('settings.general.language_sub')}>
      <select className="field w-auto" aria-label={t('settings.general.language')} value={choice} onChange={(e) => void setLanguage(e.target.value as LangChoice)}>
        <option value="auto">{t('settings.general.language_auto', { name: auto })}</option>
        {LANGUAGES.map((l) => (
          <option key={l.code} value={l.code}>
            {l.name}
          </option>
        ))}
      </select>
    </Row>
  )
}

/** The accent color: shown while it's picked, saved once the picker closes. */
function ColorRow() {
  const [color, setColor] = useAccentColor()
  const [draft, setDraft] = useState<string | null>(null)
  const input = useRef<HTMLInputElement>(null)
  const save = useRef(setColor)
  save.current = setColor

  useEffect(() => {
    const el = input.current
    if (!el) return
    // React's onChange follows every move of the picker; the native change event comes once it closes.
    const commit = () => {
      const picked = el.value
      void attempt(() => save.current(picked)).finally(() => {
        setDraft((d) => (d === picked ? null : d))
        previewColor(null)
      })
    }
    el.addEventListener('change', commit)
    return () => {
      el.removeEventListener('change', commit)
      previewColor(null)
    }
  }, [])

  return (
    <Row title={t('settings.general.color')} sub={t('settings.general.color_sub')}>
      <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label={t('settings.general.palette')}>
        {PALETTE.map((p) => {
          const name = t(`settings.general.palette_colors.${p.id}` as MessageKey)
          const on = (draft ?? color) === p.hex
          return (
            <button
              key={p.id}
              type="button"
              className={`h-6 w-6 cursor-pointer rounded-full border border-line ${on ? 'ring-2 ring-ink ring-offset-2 ring-offset-[var(--surface)]' : ''}`}
              style={{ background: p.hex }}
              title={name}
              aria-label={name}
              aria-pressed={on}
              onClick={() => (setDraft(null), previewColor(null), void attempt(() => setColor(p.hex)))}
            />
          )
        })}
      </div>
      <input
        ref={input}
        type="color"
        className="h-8 w-12 cursor-pointer rounded-md border-0 bg-transparent p-0"
        aria-label={t('settings.general.color')}
        // i18n-ignore: Valve Oil's amber, the default accent
        value={draft ?? color ?? '#f2b05a'}
        onChange={(e) => (setDraft(e.target.value), previewColor(e.target.value))}
      />
      <button className="btn btn-sm" disabled={!color} onClick={() => void attempt(() => setColor(null))}>
        <RotateCcw size={13} /> {t('settings.general.color_default')}
      </button>
    </Row>
  )
}

/** Whether the browser can draw `href` as an image, which a broken SVG file fails. */
const drawable = (href: string) =>
  new Promise<boolean>((resolve) => {
    const img = new Image()
    img.onload = () => resolve(true)
    img.onerror = () => resolve(false)
    img.src = href
  })

/** The tab icon: an SVG file kept on the printer, used only as an image, never put into the page. */
function IconRow() {
  const [icon, setIcon] = useIcon()
  const shown = useCurrentIcon()
  const input = useRef<HTMLInputElement>(null)

  const pick = async (file: File | undefined) => {
    if (!file) return
    const problem = iconFileProblem(file)
    if (problem === 'type') return toast(t('settings.general.icon_not_svg', { name: file.name }), 'error')
    if (problem === 'size') return toast(t('settings.general.icon_too_large', { name: file.name, size: fmtBytes(ICON_MAX_BYTES) }), 'error')
    const text = await file.text()
    if (!isSvgIcon(text) || !(await drawable(iconHref(text)))) return toast(t('settings.general.icon_unreadable', { name: file.name }), 'error')
    await attempt(() => setIcon(text))
  }

  return (
    <Row title={t('settings.general.icon')} sub={t('settings.general.icon_sub', { size: fmtBytes(ICON_MAX_BYTES) })}>
      <img src={shown} alt={t('settings.general.icon_preview')} width={28} height={28} className="h-7 w-7 flex-none object-contain" />
      <button className="btn btn-sm" onClick={() => input.current?.click()}>
        <Upload size={13} /> {t('settings.general.icon_upload')}
      </button>
      {icon && (
        <button className="btn btn-sm" onClick={() => void attempt(() => setIcon(null))}>
          <X size={13} /> {t('common.remove')}
        </button>
      )}
      <input ref={input} type="file" accept=".svg,image/svg+xml" hidden onChange={(e) => (void pick(e.target.files?.[0]), (e.target.value = ''))} />
    </Row>
  )
}

// localStorage keys that aren't preferences: the dev server's Moonraker address, and this printer's name, color, and
// icon as last shown, which the reset leaves as they are.
const KEEP = new Set(['vo-moonraker', 'vo-identity'])
// Database keys the reset leaves: the printer's color and icon (identity.color, identity.icon), which aren't one
// browser's preferences.
const KEEP_DB = new Set(['identity'])

async function resetPreferences() {
  const ok = await confirm({
    title: t('settings.general.reset'),
    body: t('settings.general.reset_confirm'),
    confirm: t('settings.general.reset_button'),
    danger: true,
  })
  if (!ok) return
  await attempt(async () => {
    const stored = await getItem<Record<string, unknown>>(VALVE_OIL_UI)
    for (const key of Object.keys(stored ?? {})) if (!KEEP_DB.has(key)) await deleteItem(VALVE_OIL_UI, key)
    try {
      for (const key of Object.keys(localStorage)) if (key.startsWith('vo-') && !KEEP.has(key)) localStorage.removeItem(key)
    } catch {
      // Private browsing can refuse storage; there's nothing kept there then.
    }
    // Screens keep what they read when the page loaded, so start again from the defaults.
    location.reload()
  })
}
