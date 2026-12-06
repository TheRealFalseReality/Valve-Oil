// The touchscreen switch: the status service's screen block and POST api/screen (installer/system/vo_status.py), which
// runs the installer's switch as a job (installer/runtime/screen_switch.py).
//
// Pick the state with `--screen <state>`, or switch at runtime with `VO_SCREEN_STATE NAME=<state>`:
//   vo             the Valve Oil screen chosen and running (the default)
//   qidi           the QIDI screen chosen and running, as after --keep-stock-screen
//   fallback       the Valve Oil screen chosen, the QIDI screen running because the Valve Oil screen kept stopping
//   unsupported    the same, because the Valve Oil screen doesn't support the panel
//   not-installed  the QIDI screen chosen and running, the Valve Oil screen not installed
//   switch-fails   the Valve Oil screen chosen and running; the next switch fails partway with its output
//   absent         a status service without the screen block
// A switch runs for 3 seconds and is refused during a print.

const STATES = ['vo', 'qidi', 'fallback', 'unsupported', 'not-installed', 'switch-fails', 'absent']
const ERRORS = {
  failed: "ConnectionRefusedError: [Errno 111] Connection refused: '/home/qidi/printer_data/comms/moonraker.sock'",
  unsupported_panel: 'the panel is 1024x600, which the Valve Oil screen has no layout for',
}

export function install(fake) {
  const sc = { state: 'vo', selected: 'valve_oil', running: 'valve_oil', installed: true, fallback: null, fails: false, absent: false, job: null }

  function apply(name) {
    if (!STATES.includes(name)) name = 'vo'
    Object.assign(sc, { state: name, selected: 'valve_oil', running: 'valve_oil', installed: true, fallback: null, fails: name === 'switch-fails', absent: name === 'absent', job: null })
    if (name === 'qidi' || name === 'not-installed') Object.assign(sc, { selected: 'qidi', running: 'qidi', installed: name === 'qidi' })
    if (name === 'fallback' || name === 'unsupported') {
      const reason = name === 'fallback' ? 'failed' : 'unsupported_panel'
      Object.assign(sc, { running: 'qidi', fallback: { reason, error: ERRORS[reason], at: new Date(Date.now() - 20 * 60 * 1000).toISOString() } })
    }
  }

  const printing = () => ['printing', 'paused'].includes(fake.state.status.print_stats?.state)
  const switching = () => sc.job?.state === 'running'
  const onScreen = () => sc.running ?? (sc.fallback || sc.selected === 'qidi' ? 'qidi' : 'valve_oil')

  function blockers(use) {
    const out = []
    if (printing()) out.push({ code: 'printing', message: 'a print is running, paused, or starting' })
    if (switching()) out.push({ code: 'run_in_progress', message: 'another update is still running' })
    if (use === 'valve_oil' && !sc.installed) out.push({ code: 'vo_screen_unavailable', message: "the VO screen isn't installed; run the Valve Oil installer" })
    return out
  }

  function block() {
    const to = onScreen() === 'valve_oil' ? 'qidi' : 'valve_oil'
    const blocked = blockers(to)
    return {
      selected: sc.selected,
      installed: sc.installed,
      running: switching() ? null : sc.running,
      fallback: sc.selected === 'valve_oil' ? sc.fallback : null,
      switch: { to, allowed: blocked.length === 0, blocked_by: blocked },
    }
  }

  const jobBody = () => ({ ...sc.job, log: [...sc.job.log], message: sc.job.log.at(-1) ?? '', run_id: null })

  function change(use) {
    const started = new Date().toISOString()
    sc.job = { id: `screen-${Date.now()}`, kind: 'screen', state: 'running', started_at: started, finished_at: null, log: [] }
    setTimeout(() => {
      if (sc.fails) {
        sc.fails = false
        sc.job.log.push("The touchscreen app couldn't be switched: Could not start vo-screen.service.")
        Object.assign(sc.job, { state: 'failed', finished_at: new Date().toISOString() })
        return
      }
      Object.assign(sc, { selected: use, running: use, fallback: null })
      sc.job.log.push(use === 'valve_oil' ? 'The touchscreen shows the VO screen.' : "The touchscreen shows QIDI's app.")
      Object.assign(sc.job, { state: 'succeeded', finished_at: new Date().toISOString() })
    }, 3000)
  }

  const send = (res, code, body) => {
    res.writeHead(code, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
    res.end(JSON.stringify(body))
    return true
  }

  fake.voStatus((body) => {
    if (sc.absent) return
    body.screen = block()
    // The switch's job is the service's last job while it is the newest.
    if (sc.job && (!body.job || (body.job.started_at ?? '') <= sc.job.started_at)) body.job = jobBody()
    if (switching()) body.busy = true
  })

  fake.http(async (req, res, path) => {
    if (path !== '/vo-status/api/screen' || sc.absent) return false
    if (req.method !== 'POST') return send(res, 405, { error: 'Use POST.' })
    if (req.headers['x-valve-oil'] !== 'status') return send(res, 403, { error: 'Missing X-Valve-Oil header.' })
    let raw = ''
    for await (const chunk of req) raw += chunk
    let body
    try {
      body = raw ? JSON.parse(raw) : {}
    } catch {
      return send(res, 400, { error: 'Expected a JSON request.' })
    }
    if (!['valve_oil', 'qidi'].includes(body.use) || !['ui', 'screen', undefined].includes(body.source) || Object.keys(body).some((key) => !['use', 'source'].includes(key)))
      return send(res, 400, { error: 'Expected {"use": "valve_oil"} or {"use": "qidi"}, with an optional "source" of "ui" or "screen".' })
    await new Promise((r) => setTimeout(r, 300))
    const blocked = blockers(body.use)
    if (blocked.length) return send(res, 409, { error: `The touchscreen app can't be switched now: ${blocked.map((b) => b.message).join('; ')}.`, blocked_by: blocked })
    change(body.use)
    return send(res, 202, { job: jobBody() })
  })

  fake.gcode((C, p) => {
    if (C !== 'VO_SCREEN_STATE') return false
    apply((p.NAME ?? 'vo').toLowerCase())
    fake.pushConsole(`// Touchscreen switch: ${sc.state}`)
    return true
  })

  fake.commands({ VO_SCREEN_STATE: `Fake: set the touchscreen switch's state (NAME=${STATES.join('|')})` })

  apply(fake.args.screen ?? 'vo')
}
