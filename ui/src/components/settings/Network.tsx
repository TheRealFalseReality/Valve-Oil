// Settings → Network: how the printer is connected, the Wi-Fi networks it sees, and joining one, from Valve Oil's status
// service (GET api/wifi, POST api/wifi-scan, POST api/wifi-join). The scan and the join go through the wpa_supplicant
// QIDI's firmware runs, so they agree with QIDI's own Wi-Fi page, and are refused during a print. A join keeps the
// printer on its network until the new one works, and the page may lose the printer meanwhile: it keeps asking, and
// shows the outcome once the printer answers again. The password stays in the form until it's sent, and is cleared
// after.
import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { EthernetPort, Lock, RefreshCw, Wifi, WifiHigh, WifiLow, WifiOff, WifiZero } from 'lucide-react'
import { Card, Empty, Loading, Notice, Spinner } from '../ui'
import { statusRequest } from '../../state/valve-oil'
import { errorText } from '../../lib/browser'
import { VoStatusRequestError } from '../../qidi/vo-status'
import { joinable, parseWifi, WIFI_BLOCKERS, WIFI_POLL_MS, wifiBand, wifiBars, wifiPasswordProblem, type NetworkLink, type WifiBlocker, type WifiJoin, type WifiNetwork, type WifiStatus } from './wifi'
import { Row, SettingsCard } from './common'
import { t, type MessageKey } from '../../i18n'

const BAR_ICONS = [WifiZero, WifiLow, WifiHigh, Wifi, Wifi]

function blockedText(blockedBy: WifiBlocker[]) {
  return blockedBy.map((b) => (WIFI_BLOCKERS.includes(b.code) ? t(`settings.network.blocked.${b.code}` as MessageKey) : t('settings.network.blocked.other', { message: b.message }))).join(' ')
}

export function NetworkSettings() {
  const [wifi, setWifi] = useState<WifiStatus | null>(null)
  const [loaded, setLoaded] = useState(false)
  // An older Valve Oil, whose status service doesn't list networks.
  const [absent, setAbsent] = useState(false)
  const [error, setError] = useState('')
  const [starting, setStarting] = useState(false)
  const [failures, setFailures] = useState(0)
  // The network whose join form is open.
  const [choosing, setChoosing] = useState<string | null>(null)
  // The page couldn't reach the printer while a join it started was running.
  const [lost, setLost] = useState(false)
  // The finished join whose outcome was closed.
  const [dismissed, setDismissed] = useState<string | null>(null)
  const scannedOnOpen = useRef(false)

  const joining = wifi?.join.state === 'joining'

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const parsed = parseWifi(await statusRequest('/wifi', 'GET', signal))
      if (signal?.aborted) return
      setAbsent(false)
      setLost(false)
      if (parsed) {
        setWifi(parsed)
        setError('')
      } else setAbsent(true)
    } catch (e) {
      if (signal?.aborted) return
      if (e instanceof VoStatusRequestError && e.status === 404) setAbsent(true)
      else {
        setError(errorText(e))
        setFailures((n) => n + 1)
      }
    }
    setLoaded(true)
  }, [])

  const scan = useCallback(async () => {
    setStarting(true)
    setError('')
    try {
      const parsed = parseWifi(await statusRequest('/wifi-scan', 'POST'))
      if (parsed) setWifi(parsed)
    } catch (e) {
      // The printer's reason, such as a print having started.
      setError(errorText(e))
      if (e instanceof VoStatusRequestError && e.status === 409) load()
    } finally {
      setStarting(false)
    }
  }, [load])

  /** Starts joining; the printer's reason when it refuses, or '' once it's joining. */
  const join = useCallback(
    async (ssid: string, password: string | null) => {
      setError('')
      try {
        const parsed = parseWifi(await statusRequest('/wifi-join', 'POST', undefined, { ssid, password }))
        if (parsed) setWifi(parsed)
        setChoosing(null)
        return ''
      } catch (e) {
        if (e instanceof VoStatusRequestError && e.status === 409) load()
        return errorText(e)
      }
    },
    [load],
  )

  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal)
    return () => controller.abort()
  }, [load])

  // The first time the section opens with no list yet, it scans.
  useEffect(() => {
    if (!wifi || scannedOnOpen.current) return
    scannedOnOpen.current = true
    if (wifi.scan.state === 'idle' && wifi.scanAllowed) scan()
  }, [wifi, scan])

  // While a scan or a join runs, ask again every 2 seconds until it finishes. A join may take the printer off the
  // network this page reaches it on, so failures then mean it's away, not that something broke.
  const scanning = wifi?.scan.state === 'scanning'
  useEffect(() => {
    if (!scanning && !joining) return
    if (joining && failures > 0) setLost(true)
    const controller = new AbortController()
    const timer = setTimeout(() => load(controller.signal), WIFI_POLL_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [scanning, joining, wifi, failures, load])

  if (absent)
    return (
      <Card title={t('settings.network.title')} icon={<Wifi size={14} />}>
        <p className="m-0 text-ink-2">{t('settings.network.needs_newer')}</p>
      </Card>
    )
  if (!loaded)
    return (
      <Card title={t('settings.network.title')} icon={<Wifi size={14} />}>
        <Loading />
      </Card>
    )

  const busy = scanning || starting
  const finished = wifi && (wifi.join.state === 'joined' || wifi.join.state === 'failed') && wifi.join.finished_at !== dismissed ? wifi.join : null
  return (
    <>
      <SettingsCard title={t('settings.network.connection')} icon={<EthernetPort size={14} />}>
        <Row title={t('settings.network.wifi')} sub={wifi ? wifiLinkText(wifi) : undefined}>
          {wifi?.scan.current && <SignalIcon signal={wifi.scan.current.signal} />}
        </Row>
        {/* A printer with no Ethernet port an operator can reach, such as the Smart 5, shows no Ethernet. */}
        {wifi?.ethernet.present && <Row title={t('settings.network.ethernet')} sub={linkText(wifi.ethernet)} />}
      </SettingsCard>

      <Card
        title={t('settings.network.networks')}
        icon={<Wifi size={14} />}
        aside={
          wifi?.adapter ? (
            <button className="btn btn-sm" disabled={busy || !wifi.scanAllowed} onClick={scan}>
              {busy ? <Spinner size={13} /> : <RefreshCw size={13} />} {t('settings.network.scan')}
            </button>
          ) : undefined
        }
      >
        <div className="grid gap-2.5">
          {wifi && joining && <JoiningNotice join={wifi.join} lost={lost} />}
          {finished && <JoinOutcome join={finished} onClose={() => setDismissed(finished.finished_at)} />}
          {wifi && !wifi.scanAllowed && !busy && !joining && wifi.blockedBy.length > 0 && <div className="text-[12.5px] text-ink-3">{blockedText(wifi.blockedBy)}</div>}
          {error && !lost && (
            <Notice tone="bad" onClose={() => setError('')}>
              {error}
            </Notice>
          )}
          {wifi?.scan.state === 'failed' && <Notice tone="warn">{t('settings.network.scan_failed', { error: wifi.scan.error ?? '' })}</Notice>}
          {wifi && wifi.scan.networks.length > 0 ? (
            <ul className="m-0 grid list-none divide-y divide-line p-0" aria-busy={busy}>
              {wifi.scan.networks.map((network) => (
                <NetworkRow
                  key={network.ssid}
                  network={network}
                  canJoin={wifi.scanAllowed && !busy && joinable(network)}
                  choosing={choosing === network.ssid}
                  onChoose={() => setChoosing(choosing === network.ssid ? null : network.ssid)}
                  onJoin={join}
                />
              ))}
            </ul>
          ) : busy ? (
            <div className="flex items-center gap-2 text-ink-2">
              <Spinner size={14} /> {t('settings.network.scanning')}
            </div>
          ) : wifi?.adapter ? (
            <Empty>{wifi.scan.state === 'done' ? t('settings.network.none_found') : t('settings.network.not_scanned')}</Empty>
          ) : null}
          {busy && wifi && wifi.scan.networks.length > 0 && <div className="shimmer text-[12px] text-ink-3">{t('settings.network.scanning')}</div>}
        </div>
        {wifi?.adapter && <div className="mt-3 border-t border-line pt-2.5 text-[12px] text-ink-3">{t('settings.network.join.footer')}</div>}
      </Card>
    </>
  )
}

function JoiningNotice({ join, lost }: { join: WifiJoin; lost: boolean }) {
  const ssid = join.ssid ?? ''
  return (
    <Notice tone={lost ? 'warn' : 'info'} icon={<Spinner size={14} />}>
      <div className="font-medium">{t('settings.network.join.joining', { ssid })}</div>
      <div className="mt-1">{lost ? t('settings.network.join.lost', { ssid }) : t('settings.network.join.joining_sub', { ssid })}</div>
    </Notice>
  )
}

function JoinOutcome({ join, onClose }: { join: WifiJoin; onClose: () => void }) {
  const ssid = join.ssid ?? ''
  if (join.state === 'joined')
    return (
      <Notice tone="good" onClose={onClose}>
        {join.address ? t('settings.network.join.joined_at', { ssid, address: join.address }) : t('settings.network.join.joined', { ssid })}
      </Notice>
    )
  const outcome = join.outcome && join.outcome !== 'joined' && join.outcome !== 'failed' ? join.outcome : null
  return (
    <Notice tone="bad" onClose={onClose}>
      {outcome ? t(`settings.network.join.outcome.${outcome}` as MessageKey, { ssid }) : t('settings.network.join.outcome.failed', { ssid, error: join.error ?? '' })}
    </Notice>
  )
}

function wifiLinkText(wifi: WifiStatus) {
  if (!wifi.adapter) return t('settings.network.no_adapter')
  const current = wifi.scan.current
  if (current && wifi.wifi.address) return t('settings.network.connected_to_at', { ssid: current.ssid, address: wifi.wifi.address })
  if (current) return t('settings.network.connected_to', { ssid: current.ssid })
  return linkText(wifi.wifi)
}

function linkText(link: NetworkLink) {
  if (!link.present) return t('settings.network.not_present')
  if (!link.up) return t('settings.network.not_connected')
  return link.address ? t('settings.network.connected_at', { address: link.address }) : t('settings.network.connected')
}

function SignalIcon({ signal }: { signal: number | null }) {
  if (signal == null) return <WifiOff size={16} className="text-ink-3" aria-hidden />
  const Icon = BAR_ICONS[wifiBars(signal)]
  // i18n-ignore: a signal level in dBm
  return <Icon size={16} className="text-ink-2" aria-label={`${signal} dBm`} />
}

interface NetworkRowProps {
  network: WifiNetwork
  canJoin: boolean
  choosing: boolean
  onChoose: () => void
  onJoin: (ssid: string, password: string | null) => Promise<string>
}

function NetworkRow({ network, canJoin, choosing, onChoose, onJoin }: NetworkRowProps) {
  const band = wifiBand(network.frequency)
  const security = network.security ? t(`settings.network.security.${network.security}` as MessageKey) : null
  const details = [band ? t('settings.network.band', { band }) : null, security].filter(Boolean).join(' · ')
  return (
    <li className="py-2 first:pt-0 last:pb-0">
      <div className="flex items-center gap-3">
        <SignalIcon signal={network.signal} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="truncate font-medium">{network.ssid}</span>
            {network.current && <span className="pill tone-good py-0.5!">{t('settings.network.current')}</span>}
          </div>
          {details && <div className="text-[12.5px] text-ink-3">{details}</div>}
        </div>
        {network.security && network.security !== 'open' && <Lock size={13} className="flex-none text-ink-3" aria-hidden />}
        {joinable(network) && (
          <button className="btn btn-sm flex-none" disabled={!canJoin && !choosing} aria-expanded={choosing} onClick={onChoose}>
            {choosing ? t('common.cancel') : t('settings.network.join.action')}
          </button>
        )}
      </div>
      {choosing && <JoinForm network={network} canJoin={canJoin} onJoin={onJoin} />}
    </li>
  )
}

function JoinForm({ network, canJoin, onJoin }: { network: WifiNetwork; canJoin: boolean; onJoin: NetworkRowProps['onJoin'] }) {
  const open = network.security === 'open'
  const [password, setPassword] = useState('')
  const [tried, setTried] = useState(false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState('')
  const problem = open ? null : wifiPasswordProblem(password)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setTried(true)
    setError('')
    if (problem || !canJoin) return
    setSending(true)
    const refused = await onJoin(network.ssid, open ? null : password)
    setSending(false)
    if (refused) setError(refused)
    else setPassword('')
  }

  return (
    <form className="mt-2.5 grid gap-2.5 rounded-lg border border-line p-3" onSubmit={submit} noValidate>
      {open ? (
        <p className="m-0 text-[13px] text-ink-2">{t('settings.network.join.open', { ssid: network.ssid })}</p>
      ) : (
        <label className="grid gap-1 text-[13px]">
          <span className="text-ink-2">{t('settings.network.join.password_for', { ssid: network.ssid })}</span>
          <input className="field w-full" type="password" autoComplete="off" autoFocus maxLength={128} value={password} onChange={(e) => setPassword(e.target.value)} aria-invalid={tried && problem != null} />
        </label>
      )}
      <p className="m-0 text-[12.5px] text-ink-3">{t('settings.network.join.stays', { ssid: network.ssid })}</p>
      {tried && problem && <Notice tone="warn">{t(`settings.network.join.problem.${problem}` as MessageKey)}</Notice>}
      {error && (
        <Notice tone="bad" onClose={() => setError('')}>
          {error}
        </Notice>
      )}
      <div className="flex justify-end">
        <button type="submit" className="btn btn-primary btn-sm" disabled={sending || !canJoin}>
          {sending && <Spinner size={13} />} {t('settings.network.join.join_named', { ssid: network.ssid })}
        </button>
      </div>
    </form>
  )
}
