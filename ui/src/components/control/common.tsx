import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from 'react'
import { attempt, toast } from '../toast'
import { MenuButton } from '../ui'
import { printer, runGcode, usePrinter } from '../../state/printer'
import { clampJog, moveGcode } from './gcode'
import { t } from '../../i18n'
import './control.css'

/** Runs G-code, logging it to the console and toasting a failure. */
export const send = (gcode: string) => attempt(() => runGcode(gcode))

/** The axes Klipper has homed, such as 'xyz'. */
export const useHomedAxes = () => usePrinter((s) => (s.status.toolhead?.homed_axes as string | undefined) ?? '')

/** The speed or flow factor, in percent. */
export const usePercent = (factor: 'speed_factor' | 'extrude_factor') => usePrinter((s) => Math.round(((s.status.gcode_move?.[factor] as number | undefined) ?? 1) * 100))

/** The G-code Z offset, in mm. */
export const useZOffset = () => usePrinter((s) => (s.status.gcode_move?.homing_origin?.[2] as number | undefined) ?? 0)

/**
 * Jogs an axis by a relative distance, shortened to stay within the axis limits. Says so instead of moving when the
 * toolhead is already at the end of travel. Rates are mm/s.
 */
export function jog(axis: 'X' | 'Y' | 'Z', distance: number, rate: number, clientMacro: string | null) {
  const th = printer.get().status.toolhead ?? {}
  const i = 'XYZ'.indexOf(axis)
  const d = clampJog(th.position?.[i], distance, th.axis_minimum?.[i], th.axis_maximum?.[i])
  if (d === 0) return toast(t('control.end_of_travel', { axis }), 'error')
  return send(moveGcode({ [axis]: d }, rate, false, clientMacro))
}

/** How far a finger moves sideways before a slider takes it as a drag. */
const TOUCH_SLOP_PX = 10
/** The slider thumb's width (`.vo-range`), which the browser keeps inside the track. */
const THUMB_PX = 18

type SliderDrag = { pointer: number; mouse: boolean; x: number; y: number; from: number; dragging: boolean }

/**
 * A range slider that sends its value when released, not while dragging, so a drag doesn't flood the printer with
 * commands. It follows the printer's value whenever it isn't being dragged.
 *
 * The pointer is handled here, not by the browser's slider. A mouse works as on any slider. A finger changes the value
 * only by dragging sideways, from wherever it lands, and a tap does nothing: on a phone the sliders fill the page's
 * width, and a tap to stop a scroll set a fan to wherever it landed (#453). A finger that moves up or down scrolls the
 * page and leaves the slider as it was.
 */
export function Slider({
  value,
  onCommit,
  min = 0,
  max = 100,
  step = 1,
  disabled,
  label,
  format = (v) => `${v}`,
  presets,
}: {
  value: number
  onCommit: (v: number) => void
  min?: number
  max?: number
  step?: number
  disabled?: boolean
  label: string
  format?: (v: number) => string
  /** Values offered in a menu from the value beside the slider. */
  presets?: number[]
}) {
  const [draft, setDraftState] = useState<number | null>(null)
  // The draft as of the last event, for the pointer handlers, which can run before React renders it.
  const latest = useRef<number | null>(null)
  const setDraft = (v: number | null) => {
    latest.current = v
    setDraftState(v)
  }
  useEffect(() => {
    latest.current = null
    setDraftState(null)
  }, [value])
  const commit = () => {
    const v = latest.current
    if (v != null && v !== value) onCommit(v)
    else setDraft(null)
  }
  const input = useRef<HTMLInputElement>(null)
  const drag = useRef<SliderDrag | null>(null)
  const snap = (v: number) => Math.min(max, Math.max(min, min + Math.round((v - min) / step) * step))
  const track = () => {
    const r = input.current!.getBoundingClientRect()
    return { left: r.left + THUMB_PX / 2, width: Math.max(1, r.width - THUMB_PX) }
  }
  const down = (e: PointerEvent<HTMLDivElement>) => {
    if (disabled || !e.isPrimary || (e.pointerType === 'mouse' && e.button !== 0)) return
    const mouse = e.pointerType === 'mouse'
    drag.current = { pointer: e.pointerId, mouse, x: e.clientX, y: e.clientY, from: value, dragging: mouse }
    if (!mouse) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    input.current!.focus()
    const tr = track()
    setDraft(snap(min + ((e.clientX - tr.left) / tr.width) * (max - min)))
  }
  const move = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (!d || d.pointer !== e.pointerId) return
    const tr = track()
    if (d.mouse) return setDraft(snap(min + ((e.clientX - tr.left) / tr.width) * (max - min)))
    const dx = e.clientX - d.x
    if (!d.dragging) {
      // An upright move is the page's to scroll; the browser cancels the pointer once it starts scrolling.
      if (Math.abs(dx) < TOUCH_SLOP_PX || Math.abs(dx) < Math.abs(e.clientY - d.y)) return
      d.dragging = true
      d.x = e.clientX
      d.from = latest.current ?? value
      e.currentTarget.setPointerCapture(e.pointerId)
      return
    }
    setDraft(snap(d.from + (dx / tr.width) * (max - min)))
  }
  const up = (e: PointerEvent<HTMLDivElement>) => {
    const d = drag.current
    if (!d || d.pointer !== e.pointerId) return
    drag.current = null
    if (d.dragging) commit()
  }
  const cancel = (e: PointerEvent<HTMLDivElement>) => {
    if (drag.current?.pointer !== e.pointerId) return
    drag.current = null
    setDraft(null)
  }
  const shown = draft ?? value
  return (
    <div className="flex items-center gap-3">
      <div className={`vo-range-hit min-w-0 flex-1 ${disabled ? 'disabled' : ''}`} onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={cancel}>
        <input
          ref={input}
          type="range"
          className="vo-range w-full"
          aria-label={label}
          min={min}
          max={max}
          step={step}
          value={shown}
          disabled={disabled}
          style={{ ['--fill' as string]: `${((shown - min) / (max - min || 1)) * 100}%` }}
          onChange={(e) => setDraft(Number(e.target.value))}
          onKeyUp={commit}
          onBlur={() => latest.current != null && !drag.current && commit()}
        />
      </div>
      {presets && !disabled ? (
        <MenuButton
          button={format(shown)}
          className="slider-value num"
          menuClassName="min-w-0!"
          label={t('control.outputs.presets_named', { name: label })}
          items={presets.map((p) => ({ label: <span className="num">{format(p)}</span>, onSelect: () => p !== value && onCommit(p) }))}
        />
      ) : (
        <span className="num w-[52px] flex-none text-right font-semibold">{format(shown)}</span>
      )}
    </div>
  )
}

/** Keys for a field that edits a draft: Enter applies it (by leaving the field), Escape drops it. */
export const draftKeys = (setDraft: (draft: null) => void) => (e: KeyboardEvent) => {
  if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
  if (e.key === 'Escape') (setDraft(null), (e.target as HTMLInputElement).blur())
}

/** A small number input that applies on Enter or when it loses focus, and shows the printer's value otherwise. */
export function NumberInput({
  value,
  onCommit,
  digits = 2,
  disabled,
  label,
  readOnly,
}: {
  value: number
  onCommit: (v: number) => void
  digits?: number
  disabled?: boolean
  label: string
  readOnly?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const commit = () => {
    if (draft == null) return
    const v = Number(draft)
    setDraft(null)
    if (draft.trim() !== '' && Number.isFinite(v) && v !== Number(value.toFixed(digits))) onCommit(v)
  }
  return (
    <input
      className={`field num text-right font-semibold ${readOnly ? 'field-readonly' : ''}`}
      inputMode="decimal"
      aria-label={label}
      disabled={disabled}
      readOnly={readOnly}
      value={draft ?? value.toFixed(digits)}
      onFocus={(e) => !readOnly && (setDraft(value.toFixed(digits)), e.target.select())}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={draftKeys(setDraft)}
    />
  )
}

/** A Control tab's two columns: the first card on the left, the rest stacked on the right; one column on a narrow screen. */
export function Columns({ left, children }: { left: ReactNode; children: ReactNode }) {
  return (
    <div className="grid grid-cols-1 items-start gap-3.5 lg:grid-cols-2">
      {left}
      <div className="grid min-w-0 grid-cols-1 gap-3.5">{children}</div>
    </div>
  )
}

/**
 * A Klipper object's name in sentence case: "temperature_sensor Chamber_Thermal_Protection_Sensor" reads "Chamber
 * thermal protection sensor", and all-caps words such as MCU stay as they are.
 */
export function objectLabel(obj: string) {
  const name = obj.includes(' ') ? obj.slice(obj.indexOf(' ') + 1) : obj
  return name
    .split(/[_\s]+/)
    .filter(Boolean)
    .map((w, i) => (w.length > 1 && w === w.toUpperCase() ? w : i === 0 ? w[0].toUpperCase() + w.slice(1).toLowerCase() : w.toLowerCase()))
    .join(' ')
}

/** A short note under a control: why it's disabled, or what it does. */
export function Note({ children, tone }: { children: ReactNode; tone?: 'warn' | 'info' }) {
  return <div className={`text-[12.5px] ${tone === 'warn' ? 'text-warn' : tone === 'info' ? 'text-info' : 'text-ink-3'}`}>{children}</div>
}

// A color input that sends only the final color: React's onChange fires on every move inside the picker, the native
// change event once it's picked.
export function ColorInput({ value, onPick, label }: { value: string; onPick: (hex: string) => void; label: string }) {
  const ref = useRef<HTMLInputElement>(null)
  const pick = useRef(onPick)
  pick.current = onPick
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const onChange = () => pick.current(el.value)
    el.addEventListener('change', onChange)
    return () => el.removeEventListener('change', onChange)
  }, [])
  useEffect(() => {
    if (ref.current) ref.current.value = value
  }, [value])
  return <input ref={ref} type="color" className="absolute inset-0 cursor-pointer opacity-0" defaultValue={value} aria-label={label} />
}
