// A print paused because a QIDI Box slot ran out, and the slots it can continue from. Valve Oil's
// vo_box_runout_continue reports the pause and runs VO_RUNOUT_CONTINUE, which saves the chosen slot for the running
// tool and resumes, so QIDI's resume loads it.
import { usePrinter } from './printer'
export { runoutChoices, type RunoutChoices } from './box-model'


export interface RunoutStatus {
  /** The tool's slot that ran out. */
  slot: number
  tool: number
  /** The slot VO_RUNOUT_CONTINUE is loading, or null. */
  continuing: number | null
  /** Why the last continue didn't load, or ''. */
  error: string
}

export function useRunout(): RunoutStatus | null {
  return usePrinter((s) => {
    const r = s.status.vo_box_runout_continue
    if (s.status.print_stats?.state !== 'paused' || r?.runout !== true || !(r.runout_slot >= 0)) return null
    return {
      slot: r.runout_slot as number,
      tool: r.tool as number,
      continuing: r.continuing >= 0 ? (r.continuing as number) : null,
      error: (r.error ?? '') as string,
    }
  })
}
