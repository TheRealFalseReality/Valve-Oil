// Settings → Network and Password: Valve Oil's status service at /vo-status/api/wifi, /vo-status/api/wifi-scan,
// /vo-status/api/wifi-join, and /vo-status/api/password (installer/system/vo_status.py Wifi, running
// installer/runtime/wifi_scan.py and wifi_join.py as root, and change_password). Pick the printer's network with `--wifi <scenario>`, or switch at runtime with
// `VO_WIFI NAME=<scenario>`:
//
//   wifi           on Wi-Fi, Ethernet unplugged; a scan finds a few networks, one named with a colon (the default)
//   ethernet       on Ethernet with a Wi-Fi adapter not connected to any network
//   no-adapter     on Ethernet, without a Wi-Fi adapter
//   no-ethernet    on Wi-Fi, on a printer with no Ethernet port an operator can reach, like the Smart 5
//   root-refused   on Wi-Fi; a scan fails because systemd-run can't start it as root
//   absent         an older Valve Oil without it (404)
//
// A scan runs for about 3 seconds, and is refused while the printer prints, as the service refuses it. A join takes
// about 5 seconds, and every network's password is `valve-oil-1`. Neighbours turns out to be out of range and
// ☕ Kitchen never answers, so those joins fail. On Wi-Fi the printer doesn't answer the Wi-Fi requests while it joins,
// as a page that reaches it over Wi-Fi loses it, and after a join the printer is on the new network. The qidi
// password starts as QIDI's default, `qiditech`; a change takes about a second, and in `root-refused` it fails.

const SCENARIOS = ['wifi', 'ethernet', 'no-adapter', 'no-ethernet', 'root-refused', 'absent']
const SCAN_MS = 3000
const JOIN_MS = 5000
const JOIN_PASSWORD = 'valve-oil-1'
const JOIN_ERRORS = {
  wrong_password: "The network didn't accept the password.",
  not_found: "The printer couldn't find the network.",
  timed_out: "The printer didn't connect to the network in time.",
}
const NETWORKS = [
  { ssid: 'Workshop:2G', frequency: 2437, signal: -47, security: 'wpa' },
  { ssid: 'Workshop:5G', frequency: 5180, signal: -58, security: 'wpa' },
  { ssid: 'Neighbours', frequency: 2462, signal: -71, security: 'wpa' },
  { ssid: 'Cafe "Free" WiFi', frequency: 2412, signal: -79, security: 'open' },
  { ssid: 'Office', frequency: 5745, signal: -84, security: 'enterprise' },
  { ssid: '☕ Kitchen', frequency: 2437, signal: -88, security: 'wpa' },
]
const ROOT_REFUSED = "systemd-run couldn't start it as root; QIDI's firmware lets the qidi user do that without a password, unless that was changed on this printer."
const PASSWORD_MS = 1000
const BLOCKERS = {
  scan_running: 'a Wi-Fi scan is running',
  join_running: 'a Wi-Fi network is being joined',
  no_wifi_adapter: 'this printer has no Wi-Fi adapter',
  printing: 'a print is running or paused',
}

export function install(fake) {
  let scenario = 'wifi'
  let generation = 0
  let scan = null
  let join = null
  // The network the printer is on, once it has joined one.
  let joined = null
  // A join on Wi-Fi took the printer off the page's network.
  let away = false

  const iso = (date = new Date()) => date.toISOString().replace(/\.\d+Z$/, 'Z')
  const printing = () => ['printing', 'paused'].includes(fake.state.status.print_stats?.state)
  // The page reaches the printer over Wi-Fi in these; over Ethernet in the others.
  const startsOnWifi = () => scenario === 'wifi' || scenario === 'root-refused'
  const onWifi = () => joined != null || startsOnWifi()
  const adapter = () => scenario !== 'no-adapter'
  const current = () => (joined ? { ...NETWORKS.find((n) => n.ssid === joined) } : onWifi() ? { ...NETWORKS[0] } : null)

  const apply = (name) => {
    if (!SCENARIOS.includes(name)) throw fake.rpcError(`Unknown Wi-Fi scenario ${name}: use ${SCENARIOS.join(', ')}`)
    generation++
    scenario = name
    scan = { state: 'idle', started_at: null, finished_at: null, error: null, current: null, networks: [] }
    join = { state: 'idle', ssid: null, started_at: null, finished_at: null, outcome: null, error: null, address: null }
    joined = null
    away = false
  }

  const body = () => {
    const codes = [scan.state === 'scanning' ? 'scan_running' : null, join.state === 'joining' ? 'join_running' : null, adapter() ? null : 'no_wifi_adapter', printing() ? 'printing' : null].filter(Boolean)
    return {
      adapter: adapter(),
      wifi: adapter() ? { present: true, up: onWifi(), address: joined ? '192.168.7.42' : onWifi() ? '192.168.1.166' : null } : { present: false, up: false, address: null },
      ethernet: scenario === 'no-ethernet' ? { present: false, up: false, address: null } : { present: true, up: !startsOnWifi(), address: startsOnWifi() ? null : '192.168.1.167' },
      scan,
      join,
      scan_allowed: codes.length === 0,
      blocked_by: codes.map((code) => ({ code, message: BLOCKERS[code] })),
    }
  }

  const send = (res, code, answer) => res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' }).end(JSON.stringify(answer))

  let password = 'qiditech'
  let changing = false
  fake.http(async (req, res, path) => {
    if (path !== '/vo-status/api/password') return false
    if (fake.statusServiceDown) return false
    if (scenario === 'absent') return send(res, 404, { error: 'Not found.' })
    if (req.method !== 'POST') return send(res, 405, { error: 'Use POST.' })
    if (req.headers['x-valve-oil'] !== 'status') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    let request
    try {
      request = JSON.parse(raw || '{}')
    } catch {
      request = null
    }
    if (typeof request?.current !== 'string' || typeof request?.new !== 'string') return send(res, 400, { error: 'Expected {"current": "...", "new": "..."}.' })
    const next = request.new
    const weak =
      next.length < 8 ? 'The new password needs at least 8 characters.' : next.length > 128 ? 'The new password can have at most 128 characters.' : next === 'qiditech' ? "The new password can't be QIDI's default." : /[:\u0000-\u001f\u007f]/.test(next) ? "The new password can't have a colon or a control character." : null
    if (weak) return send(res, 400, { error: weak, code: 'weak_password' })
    if (changing) return send(res, 409, { error: 'A password change is already running.', code: 'password_change_running' })
    changing = true
    await new Promise((resolve) => setTimeout(resolve, PASSWORD_MS))
    changing = false
    if (request.current !== password) return send(res, 403, { error: 'The current password is wrong.', code: 'wrong_password' })
    if (scenario === 'root-refused') return send(res, 500, { error: ROOT_REFUSED, code: 'failed' })
    password = next
    fake.pushConsole('// qidi password changed')
    return send(res, 200, { changed: true })
  })

  fake.http(async (req, res, path) => {
    if (path !== '/vo-status/api/wifi' && path !== '/vo-status/api/wifi-scan' && path !== '/vo-status/api/wifi-join') return false
    // The core answers for the status service while it's away.
    if (fake.statusServiceDown) return false
    if (away) return res.destroy()
    if (scenario === 'absent') return send(res, 404, { error: 'Not found.' })
    if (path.endsWith('/wifi-join')) return joinRoute(req, res)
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
      if (scenario === 'root-refused') scan = { ...scan, state: 'failed', finished_at: iso(), error: ROOT_REFUSED }
      else {
        const here = current()
        scan = { ...scan, state: 'done', finished_at: iso(), current: here, networks: NETWORKS.map((n) => ({ ...n, current: n.ssid === here?.ssid })) }
      }
    }, SCAN_MS)
    return send(res, 202, body())
  })

  const joinRoute = async (req, res) => {
    if (req.method !== 'POST') return send(res, 405, { error: 'Use POST.' })
    if (req.headers['x-valve-oil'] !== 'status') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    let request
    try {
      request = JSON.parse(raw || '{}')
    } catch {
      request = null
    }
    if (typeof request?.ssid !== 'string' || !request.ssid) return send(res, 400, { error: 'Expected {"ssid": "...", "password": "..."}.' })
    const now = body()
    if (!now.scan_allowed) return send(res, 409, { error: `Wi-Fi can't be joined now: ${now.blocked_by.map((b) => b.message).join('; ')}.`, blocked_by: now.blocked_by })
    const network = scan.networks.find((n) => n.ssid === request.ssid)
    if (!network) return send(res, 400, { error: "The last scan didn't see that network. Scan again." })
    if (network.security === 'enterprise' || network.security === 'wep') return send(res, 400, { error: "The printer can't join an enterprise or WEP network." })
    const password = network.security === 'open' ? null : request.password
    if (network.security !== 'open' && !password) return send(res, 400, { error: 'This network needs a password.' })
    if (password && !(/^[\x20-\x7e]{8,63}$/.test(password) || /^[0-9a-fA-F]{64}$/.test(password))) return send(res, 400, { error: 'A Wi-Fi password has 8 to 63 characters, letters, digits, spaces, and symbols only.' })
    const ssid = network.ssid
    join = { state: 'joining', ssid, started_at: iso(), finished_at: null, outcome: null, error: null, address: null }
    const answer = body()
    away = startsOnWifi()
    const mine = generation
    const outcome = ssid === 'Neighbours' ? 'not_found' : ssid === '☕ Kitchen' ? 'timed_out' : password != null && password !== JOIN_PASSWORD ? 'wrong_password' : 'joined'
    setTimeout(() => {
      if (generation !== mine) return
      away = false
      if (outcome === 'joined') {
        joined = ssid
        const here = current()
        scan = { ...scan, current: { ...here }, networks: scan.networks.map((n) => ({ ...n, current: n.ssid === ssid })) }
      }
      join = { ...join, state: outcome === 'joined' ? 'joined' : 'failed', finished_at: iso(), outcome, error: JOIN_ERRORS[outcome] ?? null, address: outcome === 'joined' ? '192.168.7.42' : null }
      fake.pushConsole(`// Wi-Fi: ${outcome === 'joined' ? `joined ${ssid}` : `${ssid} not joined (${outcome})`}`)
    }, JOIN_MS)
    return send(res, 202, answer)
  }

  fake.gcode((C, p) => {
    if (C !== 'VO_WIFI') return false
    apply((p.NAME ?? 'wifi').toLowerCase())
    fake.pushConsole(`// Wi-Fi: ${scenario}`)
    return true
  })
  fake.commands({ VO_WIFI: `Fake: switch the printer's network to a scenario (NAME=${SCENARIOS.join('|')})` })

  apply(fake.args.wifi ?? 'wifi')
}
