// Settings → Network: Valve Oil's status service at /vo-status/api/wifi and /vo-status/api/wifi-scan
// (installer/system/vo_status.py Wifi, running installer/runtime/wifi_scan.py as root). Pick the printer's network with
// `--wifi <scenario>`, or switch at runtime with `VO_WIFI NAME=<scenario>`:
//
//   wifi           on Wi-Fi, Ethernet unplugged; a scan finds a few networks, one named with a colon (the default)
//   ethernet       on Ethernet with a Wi-Fi adapter not connected to any network
//   no-adapter     on Ethernet, without a Wi-Fi adapter
//   no-ethernet    on Wi-Fi, on a printer with no Ethernet port an operator can reach, like the Smart 5
//   sudo-refused   on Wi-Fi; a scan fails because sudo doesn't take the printer's default password
//   absent         an older Valve Oil without it (404)
//
// A scan runs for about 3 seconds, and is refused while the printer prints, as the service refuses it.

const SCENARIOS = ['wifi', 'ethernet', 'no-adapter', 'no-ethernet', 'sudo-refused', 'absent']
const SCAN_MS = 3000
const NETWORKS = [
  { ssid: 'Workshop:2G', frequency: 2437, signal: -47, security: 'wpa' },
  { ssid: 'Workshop:5G', frequency: 5180, signal: -58, security: 'wpa' },
  { ssid: 'Neighbours', frequency: 2462, signal: -71, security: 'wpa' },
  { ssid: 'Cafe "Free" WiFi', frequency: 2412, signal: -79, security: 'open' },
  { ssid: 'Office', frequency: 5745, signal: -84, security: 'enterprise' },
  { ssid: '☕ Kitchen', frequency: 2437, signal: -88, security: 'wpa' },
]
const BLOCKERS = {
  scan_running: 'a Wi-Fi scan is running',
  no_wifi_adapter: 'this printer has no Wi-Fi adapter',
  printing: 'a print is running or paused',
}

export function install(fake) {
  let scenario = 'wifi'
  let generation = 0
  let scan = null

  const iso = (date = new Date()) => date.toISOString().replace(/\.\d+Z$/, 'Z')
  const printing = () => ['printing', 'paused'].includes(fake.state.status.print_stats?.state)
  const onWifi = () => scenario === 'wifi' || scenario === 'sudo-refused'
  const adapter = () => scenario !== 'no-adapter'
  const current = () => (onWifi() ? { ...NETWORKS[0] } : null)

  const apply = (name) => {
    if (!SCENARIOS.includes(name)) throw fake.rpcError(`Unknown Wi-Fi scenario ${name}: use ${SCENARIOS.join(', ')}`)
    generation++
    scenario = name
    scan = { state: 'idle', started_at: null, finished_at: null, error: null, current: null, networks: [] }
  }

  const body = () => {
    const codes = [scan.state === 'scanning' ? 'scan_running' : null, adapter() ? null : 'no_wifi_adapter', printing() ? 'printing' : null].filter(Boolean)
    return {
      adapter: adapter(),
      wifi: adapter() ? { present: true, up: onWifi(), address: onWifi() ? '192.168.1.166' : null } : { present: false, up: false, address: null },
      ethernet: scenario === 'no-ethernet' ? { present: false, up: false, address: null } : { present: true, up: !onWifi(), address: onWifi() ? null : '192.168.1.167' },
      scan,
      scan_allowed: codes.length === 0,
      blocked_by: codes.map((code) => ({ code, message: BLOCKERS[code] })),
    }
  }

  const send = (res, code, answer) => res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end(JSON.stringify(answer))

  fake.http(async (req, res, path) => {
    if (path !== '/vo-status/api/wifi' && path !== '/vo-status/api/wifi-scan') return false
    // The core answers for the status service while it's away.
    if (fake.statusServiceDown) return false
    if (scenario === 'absent') return send(res, 404, { error: 'Not found.' })
    if (path.endsWith('/wifi')) return req.method === 'GET' ? send(res, 200, body()) : send(res, 405, { error: 'Use GET.' })
    if (req.method !== 'POST') return send(res, 405, { error: 'Use POST.' })
    if (req.headers['x-valve-oil'] !== 'status') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    if (raw && raw.trim() !== '{}') return send(res, 400, { error: 'A Wi-Fi scan takes no options.' })
    const now = body()
    if (!now.scan_allowed) return send(res, 409, { error: `Wi-Fi can't be scanned now: ${now.blocked_by.map((b) => b.message).join('; ')}.`, blocked_by: now.blocked_by })
    scan = { ...scan, state: 'scanning', started_at: iso(), finished_at: null, error: null }
    const mine = generation
    setTimeout(() => {
      if (generation !== mine) return
      if (scenario === 'sudo-refused') scan = { ...scan, state: 'failed', finished_at: iso(), error: "sudo didn't accept the printer's default password, which listing Wi-Fi networks needs." }
      else {
        const here = current()
        scan = { ...scan, state: 'done', finished_at: iso(), current: here, networks: NETWORKS.map((n) => ({ ...n, current: n.ssid === here?.ssid })) }
      }
    }, SCAN_MS)
    return send(res, 202, body())
  })

  fake.gcode((C, p) => {
    if (C !== 'VO_WIFI') return false
    apply((p.NAME ?? 'wifi').toLowerCase())
    fake.pushConsole(`// Wi-Fi: ${scenario}`)
    return true
  })
  fake.commands({ VO_WIFI: `Fake: switch the printer's network to a scenario (NAME=${SCENARIOS.join('|')})` })

  apply(fake.args.wifi ?? 'wifi')
}
