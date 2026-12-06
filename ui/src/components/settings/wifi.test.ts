import { describe, expect, it } from 'vitest'
import { joinable, parseWifi, wifiBand, wifiBars, wifiPasswordProblem } from './wifi'

const body = {
  adapter: true,
  wifi: { present: true, up: true, address: '192.168.1.50' },
  ethernet: { present: true, up: false, address: null },
  scan: {
    state: 'done',
    started_at: '2026-12-06T10:00:00Z',
    finished_at: '2026-12-06T10:00:06Z',
    error: null,
    current: { ssid: 'Home:Upstairs', frequency: 5180, signal: -61, security: 'wpa' },
    networks: [
      { ssid: 'Home:Upstairs', frequency: 2437, signal: -48, security: 'wpa', current: true },
      { ssid: 'Cafe', frequency: null, signal: null, security: 'psk', current: false },
      { ssid: '', frequency: 2412, signal: -70, security: 'open' },
      'not a network',
    ],
  },
  scan_allowed: true,
  blocked_by: [],
}

describe('parseWifi', () => {
  it('reads the links and the networks, leaving out a network without a name', () => {
    const wifi = parseWifi(body)!
    expect(wifi.wifi).toEqual({ present: true, up: true, address: '192.168.1.50' })
    expect(wifi.ethernet).toEqual({ present: true, up: false, address: null })
    expect(wifi.scan.current).toEqual({ ssid: 'Home:Upstairs', frequency: 5180, signal: -61, security: 'wpa' })
    expect(wifi.scan.networks).toEqual([
      { ssid: 'Home:Upstairs', frequency: 2437, signal: -48, security: 'wpa', current: true },
      { ssid: 'Cafe', frequency: null, signal: null, security: null, current: false },
    ])
  })

  it('is no answer for a body that is not one, such as an older service', () => {
    expect(parseWifi({ error: 'Not found.' })).toBeNull()
    expect(parseWifi('<!doctype html>')).toBeNull()
  })

  it('reads why a scan is refused, and a state it does not know as idle', () => {
    const wifi = parseWifi({ ...body, scan: { ...body.scan, state: 'later' }, scan_allowed: false, blocked_by: [{ code: 'printing', message: 'a print is running or paused' }, { message: 'no code' }] })!
    expect(wifi.scan.state).toBe('idle')
    expect(wifi.scanAllowed).toBe(false)
    expect(wifi.blockedBy).toEqual([{ code: 'printing', message: 'a print is running or paused' }])
  })
})

describe('joining', () => {
  it('reads the last join, and none from an older service as idle', () => {
    const join = { state: 'failed', ssid: 'Shop', started_at: '2026-12-06T10:01:00Z', finished_at: '2026-12-06T10:01:20Z', outcome: 'wrong_password', error: "The network didn't accept the password.", address: null }
    expect(parseWifi({ ...body, join })!.join).toEqual(join)
    expect(parseWifi(body)!.join).toEqual({ state: 'idle', ssid: null, started_at: null, finished_at: null, outcome: null, error: null, address: null })
    expect(parseWifi({ ...body, join: { state: 'moving', outcome: 'maybe', address: 7 } })!.join).toMatchObject({ state: 'idle', outcome: null, address: null })
  })

  it('offers to join an open or WPA network the printer is not on', () => {
    const network = { ssid: 'Shop', frequency: 2437, signal: -50, current: false }
    expect((['open', 'wpa', 'wep', 'enterprise', null] as const).map((security) => joinable({ ...network, security }))).toEqual([true, true, false, false, false])
    expect(joinable({ ...network, security: 'wpa', current: true })).toBe(false)
  })

  it('checks a password as the printer does: 8 to 63 printable ASCII characters, or 64 hexadecimal digits', () => {
    expect(wifiPasswordProblem('seven77')).toBe('length')
    expect(wifiPasswordProblem('x'.repeat(64))).toBe('length')
    expect(wifiPasswordProblem('contraseña')).toBe('characters')
    expect(wifiPasswordProblem('tab\there')).toBe('characters')
    expect(wifiPasswordProblem('my "Wi-Fi" pass')).toBeNull()
    expect(wifiPasswordProblem('0123456789abcdef'.repeat(4))).toBeNull()
  })
})

describe('wifiBars and wifiBand', () => {
  it('shows signal as bars and frequency as a band', () => {
    expect([-40, -60, -70, -80, -90, null].map(wifiBars)).toEqual([4, 3, 2, 1, 0, 0])
    expect([2437, 5180, 5955, null].map(wifiBand)).toEqual(['2.4', '5', '6', null])
  })
})
