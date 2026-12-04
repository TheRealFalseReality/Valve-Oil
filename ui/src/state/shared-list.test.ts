import { describe, expect, it, vi } from 'vitest'

// Each server.files.list waits for an explicit answer, so tests can overlap callers with a request under way.
const fake = vi.hoisted(() => ({ calls: [] as { method: string; params: unknown; resolve: (v: unknown) => void; reject: (e: Error) => void }[] }))
vi.mock('./printer', () => ({
  client: { call: (method: string, params: unknown) => new Promise((resolve, reject) => fake.calls.push({ method, params, resolve, reject })) },
  afterKlipperAnswers: () => null,
  useConnected: () => false,
  useFilesRev: () => 0,
  usePrinter: () => 0,
}))
import { callShared } from './files'

const tick = () => new Promise((r) => setTimeout(r, 0))
const list = (rev: number, root = 'gcodes') => callShared<string[]>('server.files.list', { root }, rev)

describe('callShared (issue #489)', () => {
  it('sends one request for every caller while it waits or runs', async () => {
    fake.calls.length = 0
    const callers = [list(0), list(0), list(0)]
    await tick()
    expect(fake.calls).toHaveLength(1)
    fake.calls[0].resolve(['a.gcode'])
    expect(await Promise.all(callers)).toEqual([['a.gcode'], ['a.gcode'], ['a.gcode']])
  })

  it('reads once more after a change, for every caller since, once the request under way ends', async () => {
    fake.calls.length = 0
    const first = list(1)
    await tick()
    // Files changed after the first request was sent: those callers need a list read after it.
    const later = [list(2), list(3), list(3)]
    await tick()
    expect(fake.calls).toHaveLength(1)
    fake.calls[0].resolve(['a.gcode'])
    expect(await first).toEqual(['a.gcode'])
    await tick()
    expect(fake.calls).toHaveLength(2)
    fake.calls[1].resolve(['a.gcode', 'b.gcode'])
    expect(await Promise.all(later)).toEqual([['a.gcode', 'b.gcode'], ['a.gcode', 'b.gcode'], ['a.gcode', 'b.gcode']])
  })

  it('keeps roots apart, and a failed request is sent again by the next caller', async () => {
    fake.calls.length = 0
    const gcodes = list(4)
    const config = list(4, 'config')
    await tick()
    expect(fake.calls.map((c) => (c.params as { root: string }).root)).toEqual(['gcodes', 'config'])
    fake.calls[0].reject(new Error('Klippy Disconnected'))
    fake.calls[1].resolve(['printer.cfg'])
    await expect(gcodes).rejects.toThrow('Klippy Disconnected')
    expect(await config).toEqual(['printer.cfg'])
    const again = list(4)
    await tick()
    expect(fake.calls).toHaveLength(3)
    fake.calls[2].resolve(['a.gcode'])
    expect(await again).toEqual(['a.gcode'])
  })
})
