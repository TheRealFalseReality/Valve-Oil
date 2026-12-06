// Settings → Network: how the printer is connected, and the Wi-Fi networks it sees, from Valve Oil's status service
// (GET api/wifi, POST api/wifi-scan). The scan asks the wpa_supplicant QIDI's firmware runs, so it agrees with QIDI's
// own Wi-Fi page, and is refused during a print. Joining a network is left to the printer's touchscreen for now.
import { useCallback, useEffect, useRef, useState } from 'react'
import { EthernetPort, Lock, RefreshCw, Wifi, WifiHigh, WifiLow, WifiOff, WifiZero } from 'lucide-react'
import { Card, Empty, Loading, Notice, Spinner } from '../ui'
import { statusRequest } from '../../state/valve-oil'
import { errorText } from '../../lib/browser'
import { VoStatusRequestError } from '../../qidi/vo-status'
import { parseWifi, WIFI_BLOCKERS, WIFI_POLL_MS, wifiBand, wifiBars, type NetworkLink, type WifiBlocker, type WifiNetwork, type WifiStatus } from './wifi'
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
  const scannedOnOpen = useRef(false)

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const parsed = parseWifi(await statusRequest('/wifi', 'GET', signal))
      if (signal?.aborted) return
      setAbsent(false)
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

  // While a scan runs, ask again every 2 seconds until it finishes.
  const scanning = wifi?.scan.state === 'scanning'
  useEffect(() => {
    if (!scanning) return
    const controller = new AbortController()
    const timer = setTimeout(() => load(controller.signal), WIFI_POLL_MS)
    return () => {
      clearTimeout(timer)
      controller.abort()
    }
  }, [scanning, wifi, failures, load])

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
          {wifi && !wifi.scanAllowed && !busy && wifi.blockedBy.length > 0 && <div className="text-[12.5px] text-ink-3">{blockedText(wifi.blockedBy)}</div>}
          {error && (
            <Notice tone="bad" onClose={() => setError('')}>
              {error}
            </Notice>
          )}
          {wifi?.scan.state === 'failed' && <Notice tone="warn">{t('settings.network.scan_failed', { error: wifi.scan.error ?? '' })}</Notice>}
          {wifi && wifi.scan.networks.length > 0 ? (
            <ul className="m-0 grid list-none divide-y divide-line p-0" aria-busy={busy}>
              {wifi.scan.networks.map((network) => (
                <NetworkRow key={network.ssid} network={network} />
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
        {wifi?.adapter && <div className="mt-3 border-t border-line pt-2.5 text-[12px] text-ink-3">{t('settings.network.join_on_screen')}</div>}
      </Card>
    </>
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

function NetworkRow({ network }: { network: WifiNetwork }) {
  const band = wifiBand(network.frequency)
  const security = network.security ? t(`settings.network.security.${network.security}` as MessageKey) : null
  const details = [band ? t('settings.network.band', { band }) : null, security].filter(Boolean).join(' · ')
  return (
    <li className="flex items-center gap-3 py-2 first:pt-0 last:pb-0">
      <SignalIcon signal={network.signal} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="truncate font-medium">{network.ssid}</span>
          {network.current && <span className="pill tone-good py-0.5!">{t('settings.network.current')}</span>}
        </div>
        {details && <div className="text-[12.5px] text-ink-3">{details}</div>}
      </div>
      {network.security && network.security !== 'open' && <Lock size={13} className="flex-none text-ink-3" aria-hidden />}
    </li>
  )
}
