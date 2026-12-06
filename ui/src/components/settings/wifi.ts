// Settings → Network: the printer's network links and the Wi-Fi networks it sees, from Valve Oil's status service
// (GET api/wifi and POST api/wifi-scan in installer/system/vo_status.py, whose scan asks the wpa_supplicant QIDI's
// firmware runs). This file reads what the service sends, defensively, as src/qidi/vo-status.ts does: a body it doesn't
// understand is no answer, and a network without a name is left out. Network names are shown as they arrive.
//
// Kept free of the printer store, so its tests don't load src/state/printer.ts.

export type WifiScanState = 'idle' | 'scanning' | 'done' | 'failed'
export type WifiSecurity = 'open' | 'wep' | 'wpa' | 'enterprise'

export interface NetworkLink {
  present: boolean
  up: boolean
  address: string | null
}

export interface WifiNetwork {
  ssid: string
  /** MHz. */
  frequency: number | null
  /** dBm. */
  signal: number | null
  security: WifiSecurity | null
  /** The network the printer is on. */
  current: boolean
}

export interface WifiScan {
  state: WifiScanState
  started_at: string | null
  finished_at: string | null
  error: string | null
  current: Omit<WifiNetwork, 'current'> | null
  networks: WifiNetwork[]
}

export interface WifiBlocker {
  code: string
  message: string
}

export interface WifiStatus {
  /** The printer has a Wi-Fi adapter. */
  adapter: boolean
  wifi: NetworkLink
  ethernet: NetworkLink
  scan: WifiScan
  scanAllowed: boolean
  blockedBy: WifiBlocker[]
}

/** The reasons for not scanning that the page words itself; another is shown as the printer says it. */
export const WIFI_BLOCKERS: readonly string[] = ['scan_running', 'no_wifi_adapter', 'printing', 'printer_state_unknown']
/** How often the section asks again while a scan runs. */
export const WIFI_POLL_MS = 2000

const SCAN_STATES: WifiScanState[] = ['idle', 'scanning', 'done', 'failed']
const SECURITIES: WifiSecurity[] = ['open', 'wep', 'wpa', 'enterprise']

const isRecord = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value)
const record = (value: unknown) => (isRecord(value) ? value : {})
const optionalText = (value: unknown): string | null => (typeof value === 'string' && value !== '' ? value : null)
const integer = (value: unknown): number | null => (typeof value === 'number' && Number.isInteger(value) ? value : null)

const parseLink = (value: unknown): NetworkLink => {
  const link = record(value)
  return { present: link.present === true, up: link.up === true, address: optionalText(link.address) }
}

const parseNetwork = (value: unknown): WifiNetwork | null => {
  if (!isRecord(value) || typeof value.ssid !== 'string' || value.ssid === '') return null
  return {
    ssid: value.ssid,
    frequency: integer(value.frequency),
    signal: integer(value.signal),
    security: SECURITIES.includes(value.security as WifiSecurity) ? (value.security as WifiSecurity) : null,
    current: value.current === true,
  }
}

/** The service's Wi-Fi body, or null when it isn't one. */
export function parseWifi(value: unknown): WifiStatus | null {
  if (!isRecord(value) || typeof value.adapter !== 'boolean' || !isRecord(value.scan)) return null
  const scan = value.scan
  const current = parseNetwork(scan.current)
  return {
    adapter: value.adapter,
    wifi: parseLink(value.wifi),
    ethernet: parseLink(value.ethernet),
    scan: {
      state: SCAN_STATES.includes(scan.state as WifiScanState) ? (scan.state as WifiScanState) : 'idle',
      started_at: optionalText(scan.started_at),
      finished_at: optionalText(scan.finished_at),
      error: optionalText(scan.error),
      current: current && { ssid: current.ssid, frequency: current.frequency, signal: current.signal, security: current.security },
      networks: Array.isArray(scan.networks) ? scan.networks.map(parseNetwork).filter((n): n is WifiNetwork => n != null) : [],
    },
    scanAllowed: value.scan_allowed === true,
    blockedBy: Array.isArray(value.blocked_by)
      ? value.blocked_by.filter(isRecord).flatMap((b) => (typeof b.code === 'string' && b.code ? [{ code: b.code, message: typeof b.message === 'string' ? b.message : b.code }] : []))
      : [],
  }
}

/** Signal bars, 0 to 4, from a signal level in dBm. */
export function wifiBars(signal: number | null): number {
  if (signal == null) return 0
  if (signal >= -55) return 4
  if (signal >= -65) return 3
  if (signal >= -75) return 2
  if (signal >= -85) return 1
  return 0
}

/** The band a frequency in MHz is in. */
export function wifiBand(frequency: number | null): '2.4' | '5' | '6' | null {
  if (frequency == null) return null
  if (frequency < 3000) return '2.4'
  if (frequency < 5925) return '5'
  return '6'
}
