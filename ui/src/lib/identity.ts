// A printer's identity in Valve Oil UI, so tabs open on several printers can be told apart: the name in the top bar and
// the tab title, an accent color, and the tab icon. This file is the pure part (colors, titles, icon checks); the
// values are kept on the printer and applied by src/state/identity.ts.

/** The tab title when no name is set, as index.html has it. */
export const DEFAULT_TITLE = 'Valve Oil UI'

/** The tab title for a printer's name. */
export function pageTitle(name: string | null | undefined): string {
  const n = name?.trim()
  return n ? `${n} · Valve Oil` : DEFAULT_TITLE
}

// ---- color ----

type Rgb = [number, number, number]

/** `#rrggbb` in lower case, from `#rgb` or `#rrggbb`, or null for anything else. */
export function normalizeHex(value: unknown): string | null {
  if (typeof value !== 'string') return null
  const v = value.trim().toLowerCase()
  if (/^#[0-9a-f]{6}$/.test(v)) return v
  if (/^#[0-9a-f]{3}$/.test(v)) return `#${v[1]}${v[1]}${v[2]}${v[2]}${v[3]}${v[3]}`
  return null
}

/**
 * Suggested accent colors. TubaMakes' brand orange and red come first. The rest are companions at the brand red's
 * saturation and lightness, so several printers can each have their own color that still sits with the brand.
 */
export const PALETTE = [
  { id: 'orange', hex: '#f0b158' },
  { id: 'red', hex: '#c94558' },
  { id: 'teal', hex: '#30a6a6' },
  { id: 'blue', hex: '#3f82cf' },
  { id: 'purple', hex: '#8b5ec9' },
  { id: 'green', hex: '#3ea35f' },
  { id: 'pink', hex: '#d161a2' },
  { id: 'slate', hex: '#6f819b' },
] as const

const rgb = (hex: string): Rgb => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as Rgb
const hex = (c: Rgb) => `#${c.map((v) => Math.round(Math.min(255, Math.max(0, v))).toString(16).padStart(2, '0')).join('')}`
const mix = (a: Rgb, b: Rgb, t: number): Rgb => [0, 1, 2].map((i) => a[i] + (b[i] - a[i]) * t) as Rgb

function toHsl([r, g, b]: Rgb): Rgb {
  const [R, G, B] = [r / 255, g / 255, b / 255]
  const max = Math.max(R, G, B)
  const min = Math.min(R, G, B)
  const l = (max + min) / 2
  const d = max - min
  if (!d) return [0, 0, l]
  const s = d / (1 - Math.abs(2 * l - 1))
  const h = max === R ? ((G - B) / d + 6) % 6 : max === G ? (B - R) / d + 2 : (R - G) / d + 4
  return [h * 60, s, l]
}

function fromHsl([h, s, l]: Rgb): Rgb {
  const c = (1 - Math.abs(2 * l - 1)) * s
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1))
  const m = l - c / 2
  const [r, g, b] = h < 60 ? [c, x, 0] : h < 120 ? [x, c, 0] : h < 180 ? [0, c, x] : h < 240 ? [0, x, c] : h < 300 ? [x, 0, c] : [c, 0, x]
  return [(r + m) * 255, (g + m) * 255, (b + m) * 255]
}

/** The color with its HSL lightness moved `t` of the way to black (`toward` 0) or white (1), keeping its hue and saturation. */
const lighten = (c: Rgb, toward: 0 | 1, t: number): Rgb => {
  const [h, s, l] = toHsl(c)
  return fromHsl([h, s, l + (toward - l) * t])
}

function luminance(c: Rgb): number {
  const [r, g, b] = c.map((v) => {
    const s = Math.round(v) / 255
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  })
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}

/** WCAG contrast ratio between two `#rrggbb` colors, 1 to 21. */
export function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(rgb(a)), luminance(rgb(b))].sort((x, y) => y - x)
  return (hi + 0.05) / (lo + 0.05)
}

// The backgrounds accent text sits on in each theme (styles.css: page, canvas, surface, inset, hover), and how strong
// the accent tint is there. Text in the accent is also drawn on the tint, as on a chosen option.
const THEMES = {
  light: { backgrounds: ['#ffffff', '#f3f4f6', '#f1f3f6', '#eceff3'], tint: 0.2, toward: 0 as const },
  dark: { backgrounds: ['#0b0f15', '#0d1117', '#161c25', '#1d2530', '#253040'], tint: 0.14, toward: 1 as const },
}
const DARK_INK = '#14100a'
/** The contrast accent text needs, WCAG AA for normal text. */
export const TEXT_CONTRAST = 4.5

/** Text on the filled color: Valve Oil's near-black or white, whichever reads better, or black where neither reads. */
function onAccent(accent: string): string {
  const best = contrast(accent, DARK_INK) >= contrast(accent, '#ffffff') ? DARK_INK : '#ffffff'
  return contrast(accent, best) >= TEXT_CONTRAST ? best : '#000000'
}

export type AccentVars = Record<'--accent' | '--accent-2' | '--accent-ink' | '--accent-tint' | '--on-accent', string>

/**
 * The accent variables for one theme from the chosen color. The color itself fills buttons and bars; text in it is
 * darkened (light theme) or lightened (dark theme) only as far as it needs to read on every background and on the
 * tint; text on the filled color is near-black or white, whichever reads better.
 */
export function accentVars(color: string, theme: 'light' | 'dark'): AccentVars {
  const c = rgb(normalizeHex(color) ?? '#f2b05a')
  const { backgrounds, tint, toward } = THEMES[theme]
  const behind = [...backgrounds, ...backgrounds.map((b) => hex(mix(rgb(b), c, tint)))]
  const reads = (t: number) => behind.every((b) => contrast(hex(lighten(c, toward, t)), b) >= TEXT_CONTRAST)
  let lo = 0
  let hi = 1
  if (!reads(0)) {
    for (let i = 0; i < 24; i++) {
      const t = (lo + hi) / 2
      if (reads(t)) hi = t
      else lo = t
    }
  } else hi = 0
  const accent = hex(c)
  return {
    '--accent': accent,
    '--accent-2': hex(mix(c, [0, 0, 0], 0.08)),
    '--accent-ink': hex(lighten(c, toward, hi)),
    '--accent-tint': `rgb(${c.map(Math.round).join(' ')} / ${tint})`,
    '--on-accent': onAccent(accent),
  }
}

/**
 * A style sheet that replaces styles.css's accent variables with ones derived from `color`, in both themes. The
 * selectors outrank styles.css's `:root` and `.dark` whichever comes first in the page.
 */
export function accentCss(color: string): string {
  const block = (vars: AccentVars) => Object.entries(vars).map(([k, v]) => `${k}:${v}`).join(';')
  return `html:root:not(.dark){${block(accentVars(color, 'light'))}}html:root.dark{${block(accentVars(color, 'dark'))}}`
}

// ---- icon ----

/** The largest icon file accepted. */
export const ICON_MAX_BYTES = 64 * 1024

export type IconProblem = 'type' | 'size' | 'svg'

/** Why a picked file can't be the tab icon (not an SVG file, or too large), or null. */
export function iconFileProblem(file: { name: string; type: string; size: number }): IconProblem | null {
  if (file.type !== 'image/svg+xml' && !/\.svg$/i.test(file.name)) return 'type'
  if (file.size > ICON_MAX_BYTES) return 'size'
  return null
}

/**
 * Whether `text` is an SVG document no larger than the limit: an `<svg>` root after an optional XML declaration,
 * comments, and a doctype without an internal subset.
 */
export function isSvgIcon(text: unknown): text is string {
  if (typeof text !== 'string' || new TextEncoder().encode(text).length > ICON_MAX_BYTES) return false
  const body = text
    .replace(/^\uFEFF/, '')
    .replace(/^\s*<\?xml[^>]*\?>/, '')
    .replace(/^(\s*<!--[\s\S]*?-->)+/, '')
    .replace(/^\s*<!DOCTYPE\s+svg[^>[]*>/i, '')
    .replace(/^(\s*<!--[\s\S]*?-->)+/, '')
    .trimStart()
  return /^<svg[\s>/]/.test(body) && /<\/svg\s*>\s*$|\/>\s*$/.test(body.trimEnd())
}

/**
 * The icon as a `data:` URL. The markup is only ever loaded as an image (the tab icon and an `<img>` preview), where
 * scripts in it don't run and it can't fetch anything; it is never put into the page.
 */
export const iconHref = (svg: string) => `data:image/svg+xml,${encodeURIComponent(svg)}`

/** Valve Oil's own icon (public/favicon.svg) with its amber parts in the chosen color. */
export function tintedFavicon(svg: string, color: string): string {
  const vars = accentVars(color, 'dark')
  return svg.replace(/#f2b05a/gi, vars['--accent']).replace(/#e39a3e/gi, vars['--accent-2'])
}
