import { useEffect, useState } from 'react'
import { t } from '../../i18n'
import { errorText } from '../../lib/browser'
import { VoAddonsRequestError } from '../../qidi/vo-addons'
import { addonsRequest } from '../../state/addons'
import { Notice } from '../ui'

const PATH = '/addons/spoolman'
// The service answers a save within about a minute, refusing it or with Moonraker restarted. Waiting longer means the
// page never reports a failure for a save that then goes through.
const SAVE_TIMEOUT_MS = 90_000
// Each poll reads Moonraker's whole configuration, so it polls often only for a minute after the screen opens or a
// save, while Moonraker connects to Spoolman.
const FAST_POLL_MS = 3000
const FAST_POLL_FOR_MS = 60_000
const SLOW_POLL_MS = 15_000
const EXAMPLE_ADDRESS = 'http://spoolman.local:7912'
type SpoolmanStatus = { server: string | null; connected: boolean; printer_busy: boolean }

function isStatus(value: unknown): value is SpoolmanStatus {
  return value !== null && typeof value === 'object' && 'server' in value &&
    (value.server === null || typeof value.server === 'string') &&
    'connected' in value && typeof value.connected === 'boolean' &&
    'printer_busy' in value && typeof value.printer_busy === 'boolean'
}

export function SpoolmanSettings({ addonBusy }: { addonBusy: boolean }) {
  const [status, setStatus] = useState<SpoolmanStatus>()
  const [draft, setDraft] = useState<{ value: string; previous: string | null }>()
  const [saving, setSaving] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const [error, setError] = useState('')

  useEffect(() => {
    if (saving) return
    const controller = new AbortController()
    let next: ReturnType<typeof setTimeout> | undefined
    let running = false
    const fastUntil = Date.now() + FAST_POLL_FOR_MS
    const poll = async () => {
      clearTimeout(next)
      if (document.hidden || running || controller.signal.aborted) return
      running = true
      try {
        const value = await addonsRequest(PATH, 'GET', controller.signal)
        if (!isStatus(value)) throw new Error(t('spoolman.setup.unavailable'))
        if (!controller.signal.aborted) {
          setStatus(value)
          setUnavailable(false)
        }
      } catch {
        if (!controller.signal.aborted) setUnavailable(true)
      } finally {
        running = false
        if (!controller.signal.aborted && !document.hidden) next = setTimeout(poll, Date.now() < fastUntil ? FAST_POLL_MS : SLOW_POLL_MS)
      }
    }
    const onVisibility = () => { if (!document.hidden) void poll() }
    document.addEventListener('visibilitychange', onVisibility)
    void poll()
    return () => {
      controller.abort()
      clearTimeout(next)
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [saving])

  // A save the page stopped waiting for, or that Moonraker applied late, can still go through. Once the saved
  // address is the one entered, there is nothing left to save or report.
  useEffect(() => {
    if (draft && status && draft.value.trim() === status.server) {
      setDraft(undefined)
      setError('')
    }
  }, [draft, status])

  const address = draft?.value ?? status?.server ?? ''
  const stale = draft !== undefined && draft.previous !== status?.server
  const disabled = !status || unavailable || saving || addonBusy || status.printer_busy

  const save = async () => {
    if (!status || disabled || stale || !address.trim() || address.trim() === status.server) return
    setSaving(true)
    setError('')
    try {
      const value = await addonsRequest(`${PATH}/configure`, 'POST', AbortSignal.timeout(SAVE_TIMEOUT_MS), {
        server: address.trim(), previous: status.server,
      })
      if (!isStatus(value)) throw new Error(t('spoolman.setup.unavailable'))
      setStatus(value)
      setDraft(undefined)
    } catch (e) {
      setError(e instanceof VoAddonsRequestError && e.status ? errorText(e) : t('spoolman.setup.unavailable'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <section className="card space-y-3" aria-labelledby="spoolman-setup-title">
      <h3 id="spoolman-setup-title" className="m-0 text-[15px] font-bold">Spoolman</h3>
      <p className="text-[13px] text-ink-2" role="status">
        {saving ? t('spoolman.setup.connecting') : unavailable ? t('spoolman.setup.unavailable') : !status ? t('settings.addons.loading') :
          status.connected ? t('spoolman.setup.connected') : status.server ? t('spoolman.setup.disconnected') : t('spoolman.setup.not_configured')}
      </p>
      <form className="space-y-2" onSubmit={(event) => { event.preventDefault(); void save() }}>
        <label htmlFor="spoolman-address" className="block text-[13px] font-medium">{t('spoolman.setup.address')}</label>
        <div className="flex flex-wrap gap-2">
          <input id="spoolman-address" className="field min-w-[min(100%,16rem)] flex-1" type="url" maxLength={200} required
            autoComplete="off" spellCheck={false} placeholder={EXAMPLE_ADDRESS}
            value={address} disabled={!status || saving}
            onChange={(event) => { setDraft({ value: event.target.value, previous: status?.server ?? null }); setError('') }} />
          <button type="submit" className="btn btn-primary" disabled={disabled || stale || !address.trim() || address.trim() === status?.server}>
            {t('spoolman.setup.save')}
          </button>
        </div>
      </form>
      {stale ? <Notice tone="warn">{t('spoolman.setup.stale')}</Notice> :
        error ? <div role="alert"><Notice tone="bad">{error}</Notice></div> :
        !saving && (addonBusy || status?.printer_busy) ? <Notice tone="info">{t('spoolman.setup.busy')}</Notice> :
        status?.server && draft && address.trim() !== status.server ? <Notice tone="info">{t('spoolman.setup.inventory')}</Notice> : null}
    </section>
  )
}
