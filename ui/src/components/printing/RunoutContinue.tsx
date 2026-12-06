import { useState } from 'react'
import { Loader2, Play } from 'lucide-react'
import { attempt } from '../toast'
import { runGcode } from '../../state/printer'
import { useBox, type QidiBoxSlot } from '../../state/box'
import { runoutChoices, type RunoutStatus } from '../../state/runout'
import { t } from '../../i18n'

/**
 * On a print paused because its Box slot ran out: which slot ran out, a loaded slot with the same filament, and every
 * other loaded slot, each continuing the print from that slot with VO_RUNOUT_CONTINUE. A new spool in the slot that
 * ran out shows up as a choice too. The print's Resume tries the slot that ran out again.
 */
export function RunoutContinue({ runout, resuming }: { runout: RunoutStatus; resuming: boolean }) {
  const box = useBox()
  // From the click until Klipper reports the continue, so a second click doesn't wait on the next status.
  const [sent, setSent] = useState<number | null>(null)
  const { ranOut, suggested, others } = runoutChoices(box.slots, runout.slot)
  const loading = runout.continuing ?? sent
  const busy = loading != null || resuming
  const label = ranOut?.label ?? String(runout.slot)
  const go = async (slot: number) => {
    if (busy) return
    setSent(slot)
    try {
      await attempt(() => runGcode(`VO_RUNOUT_CONTINUE SLOT=${slot}`))
    } finally {
      setSent(null)
    }
  }
  const choice = (slot: QidiBoxSlot, suggestion = false) => (
    <button key={slot.index} className={`btn h-auto min-h-9 justify-start gap-2 py-1.5 text-left ${suggestion ? 'btn-primary' : ''}`} disabled={busy} onClick={() => go(slot.index)}>
      {loading === slot.index ? <Loader2 size={14} className="spin flex-none" /> : <Play size={14} className="flex-none" />}
      {slot.color ? <span className="swatch flex-none" style={{ background: slot.color }} /> : null}
      <span className="min-w-0">
        <span className="font-semibold">{slot.label}</span>
        <span className="opacity-80"> · {slot.index === runout.slot ? t('home.runout.refilled') : (slot.name ?? slot.type ?? t('home.runout.unknown_filament'))}</span>
        {suggestion && <span className="block text-[11.5px] font-medium opacity-80">{t('home.runout.same_filament')}</span>}
      </span>
    </button>
  )

  return (
    <div className="tone-warn grid gap-2 rounded-lg px-3 py-2 text-ink">
      <div>
        <div className="font-semibold">{t('home.runout.title', { slot: label })}</div>
        <div className="text-[12.5px] text-ink-2">
          {loading != null ? t('home.runout.continuing', { slot: box.slots.find((s) => s.index === loading)?.label ?? String(loading) }) : t('home.runout.hint', { slot: label })}
        </div>
      </div>
      {runout.error && loading == null && <div className="tone-bad rounded-md px-2.5 py-1.5 text-[12.5px]">{runout.error}</div>}
      {suggested || others.length ? (
        <div className="grid gap-1.5 @min-[400px]:grid-cols-2">
          {suggested && choice(suggested, true)}
          {others.map((s) => choice(s))}
        </div>
      ) : (
        <div className="text-[12.5px] text-ink-2">{t('home.runout.none_loaded')}</div>
      )}
    </div>
  )
}
