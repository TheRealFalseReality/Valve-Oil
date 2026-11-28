// Minimal Moonraker JSON-RPC websocket client with reconnect.
import { t } from '../i18n'
import { readLocal, saveLocal } from '../lib/browser'

export type ConnectionState = 'connecting' | 'open' | 'closed'

// For requests that end when Klipper finishes, however long that takes; a lost connection still rejects them.
const UNTIL_DONE_MS = 24 * 3600 * 1000

type Pending = { resolve: (value: unknown) => void; reject: (error: Error) => void; timer: ReturnType<typeof setTimeout> }

export class RpcError extends Error {
  readonly code: number
  constructor(code: number, message: string) {
    super(message)
    this.code = code
  }
}

export type NotificationHandler = (params: unknown[]) => void

export class MoonrakerClient {
  readonly wsUrl: string
  readonly httpBase: string
  private ws: WebSocket | null = null
  private nextId = 1
  private pending = new Map<number, Pending>()
  private handlers = new Map<string, Set<NotificationHandler>>()
  private stateHandlers = new Set<(s: ConnectionState) => void>()
  private retryMs = 1000
  state: ConnectionState = 'closed'

  constructor(origin: string) {
    const url = new URL(origin)
    this.httpBase = `${url.protocol}//${url.host}`
    this.wsUrl = `${url.protocol === 'https:' ? 'wss' : 'ws'}://${url.host}/websocket`
  }

  connect() {
    this.setState('connecting')
    const ws = new WebSocket(this.wsUrl)
    this.ws = ws
    ws.onopen = () => {
      this.retryMs = 1000
      this.setState('open')
    }
    ws.onmessage = (ev) => this.onMessage(ev.data)
    ws.onclose = () => {
      if (this.ws !== ws) return
      this.ws = null
      for (const [, p] of this.pending) {
        clearTimeout(p.timer)
        p.reject(new Error(t('app.moonraker.connection_closed')))
      }
      this.pending.clear()
      this.setState('closed')
      setTimeout(() => this.connect(), this.retryMs)
      this.retryMs = Math.min(this.retryMs * 2, 10000)
    }
  }

  call<T = unknown>(method: string, params?: Record<string, unknown>, timeoutMs = 30000): Promise<T> {
    const ws = this.ws
    if (!ws || ws.readyState !== WebSocket.OPEN) return Promise.reject(new Error(t('app.moonraker.not_connected')))
    const id = this.nextId++
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id)
        reject(new Error(t('app.moonraker.timed_out', { method })))
      }, timeoutMs)
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer })
      ws.send(JSON.stringify({ jsonrpc: '2.0', method, params, id }))
    })
  }

  /** Runs G-code. Resolves when Klipper finishes it; no timeout, as homing or heating can take minutes. */
  gcode(script: string) {
    return this.call<string>('printer.gcode.script', { script }, UNTIL_DONE_MS)
  }

  /** Starts, pauses, resumes, or cancels the print. Moonraker answers when Klipper finishes the macro, and a resume
   * that reheats the nozzle and purges, or a pause that parks and cuts, takes minutes; so no timeout, as G-code. */
  print(action: 'start' | 'pause' | 'resume' | 'cancel' | 'power_off_print', params?: Record<string, unknown>) {
    return this.call<string>(`printer.print.${action}`, params, UNTIL_DONE_MS)
  }

  on(method: string, fn: NotificationHandler) {
    let set = this.handlers.get(method)
    if (!set) this.handlers.set(method, (set = new Set()))
    set.add(fn)
    return () => set!.delete(fn)
  }

  onState(fn: (s: ConnectionState) => void) {
    this.stateHandlers.add(fn)
    return () => this.stateHandlers.delete(fn)
  }

  fileUrl(root: string, path: string) {
    return `${this.httpBase}/server/files/${root}/${path.split('/').map(encodeURIComponent).join('/')}`
  }

  private setState(s: ConnectionState) {
    this.state = s
    for (const fn of this.stateHandlers) fn(s)
  }

  private onMessage(raw: string) {
    let msg: { id?: number; method?: string; params?: unknown[]; result?: unknown; error?: { code: number; message: string } }
    try {
      msg = JSON.parse(raw)
    } catch {
      return
    }
    if (msg.id !== undefined) {
      const p = this.pending.get(msg.id)
      if (!p) return
      this.pending.delete(msg.id)
      clearTimeout(p.timer)
      if (msg.error) p.reject(new RpcError(msg.error.code, msg.error.message))
      else p.resolve(msg.result)
      return
    }
    if (msg.method) for (const fn of this.handlers.get(msg.method) ?? []) fn(msg.params ?? [])
  }
}

/** Where Moonraker is: same origin by default, or `?moonraker=host:port` (remembered) for development. */
export function resolveMoonrakerOrigin(): string {
  const q = new URLSearchParams(location.search).get('moonraker')
  if (q) {
    const origin = q.includes('://') ? q : `http://${q}`
    saveLocal('vo-moonraker', origin)
    return origin
  }
  const saved = readLocal('vo-moonraker')
  return saved && import.meta.env.DEV ? saved : location.origin
}
