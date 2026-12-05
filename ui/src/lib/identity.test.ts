import { readFileSync } from 'node:fs'
import { runInNewContext } from 'node:vm'
import { describe, expect, it } from 'vitest'
import { accentCss, accentVars, contrast, DEFAULT_TITLE, ICON_MAX_BYTES, iconFileProblem, iconHref, isSvgIcon, normalizeHex, pageTitle, PALETTE, TEXT_CONTRAST, tintedFavicon } from './identity'

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')

describe('pageTitle', () => {
  it.each([
    ['', DEFAULT_TITLE],
    ['   ', DEFAULT_TITLE],
    [null, DEFAULT_TITLE],
    [undefined, DEFAULT_TITLE],
    ['Max 4 left', 'Max 4 left · Valve Oil'],
    ['  Plus 5  ', 'Plus 5 · Valve Oil'],
  ])('%j gives %j', (name, title) => expect(pageTitle(name)).toBe(title))

  it('matches the title index.html starts with', () => expect(read('../../index.html')).toContain(`<title>${DEFAULT_TITLE}</title>`))
})

describe('normalizeHex', () => {
  it.each([
    ['#F2B05A', '#f2b05a'],
    [' #abc ', '#aabbcc'],
    ['#12345', null],
    ['f2b05a', null],
    ['red', null],
    ['#f2b05a; color: red', null],
    [42, null],
    [null, null],
  ])('%j gives %j', (value, hex) => expect(normalizeHex(value)).toBe(hex))
})

// The backgrounds accent text sits on (styles.css), with the accent's tint over each.
const BACKGROUNDS = { light: ['#ffffff', '#f3f4f6', '#f1f3f6', '#eceff3'], dark: ['#0b0f15', '#0d1117', '#161c25', '#1d2530', '#253040'] }
const over = (color: string, alpha: number, bg: string) => {
  const c = (h: string, i: number) => parseInt(h.slice(i, i + 2), 16)
  return `#${[1, 3, 5].map((i) => Math.round(c(bg, i) + (c(color, i) - c(bg, i)) * alpha).toString(16).padStart(2, '0')).join('')}`
}
const hue = (hex: string) => {
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255)
  const max = Math.max(r, g, b)
  const d = max - Math.min(r, g, b)
  return (max === r ? ((g - b) / d + 6) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4) * 60
}

describe('accentVars', () => {
  const colors = ['#f2b05a', '#ffff00', '#ffffff', '#000000', '#1a237e', '#00c853', '#e91e63', '#808080', '#00bcd4', '#7c4dff', '#3a2a10', ...PALETTE.map((p) => p.hex)]

  it.each(colors.flatMap((c) => [[c, 'light'], [c, 'dark']] as const))('%s in %s: accent text reads on every background and the tint', (color, theme) => {
    const v = accentVars(color, theme)
    const tint = theme === 'light' ? 0.2 : 0.14
    for (const bg of BACKGROUNDS[theme]) {
      expect(contrast(v['--accent-ink'], bg)).toBeGreaterThanOrEqual(TEXT_CONTRAST)
      expect(contrast(v['--accent-ink'], over(color, tint, bg))).toBeGreaterThanOrEqual(TEXT_CONTRAST)
    }
    expect(contrast(v['--on-accent'], color)).toBeGreaterThanOrEqual(TEXT_CONTRAST)
    expect(v['--accent']).toBe(color)
    expect(v['--accent-tint']).toMatch(new RegExp(`^rgb\\(\\d+ \\d+ \\d+ / ${tint}\\)$`))
  })

  it('leaves a color that already reads as it is', () => {
    expect(accentVars('#f2b05a', 'dark')['--accent-ink']).toBe('#f2b05a')
    expect(accentVars('#1a237e', 'light')['--accent-ink']).toBe('#1a237e')
  })

  it('darkens for the light theme and lightens for the dark one, keeping the hue', () => {
    const light = accentVars('#e91e63', 'light')['--accent-ink']
    const dark = accentVars('#e91e63', 'dark')['--accent-ink']
    expect(contrast(light, '#000000')).toBeLessThan(contrast('#e91e63', '#000000'))
    expect(contrast(dark, '#ffffff')).toBeLessThan(contrast('#e91e63', '#ffffff'))
    for (const c of [light, dark]) expect(Math.abs(hue(c) - hue('#e91e63'))).toBeLessThan(3)
  })

  it('writes near-black on light colors and white on dark ones', () => {
    expect(accentVars('#f2b05a', 'light')['--on-accent']).toBe('#14100a')
    expect(accentVars('#1a237e', 'dark')['--on-accent']).toBe('#ffffff')
  })
})

it('accentCss sets both themes with selectors that outrank styles.css', () => {
  const css = accentCss('#00bcd4')
  expect(css).toMatch(/^html:root:not\(\.dark\)\{--accent:#00bcd4;[^}]*--accent-ink:#[0-9a-f]{6};[^}]*\}html:root\.dark\{--accent:#00bcd4;[^}]*\}$/)
  expect(css).not.toMatch(/[<>]/)
})

describe('icon files', () => {
  it.each([
    [{ name: 'a.svg', type: 'image/svg+xml', size: 100 }, null],
    [{ name: 'A.SVG', type: '', size: 100 }, null],
    [{ name: 'icon', type: 'image/svg+xml', size: ICON_MAX_BYTES }, null],
    [{ name: 'a.svg', type: 'image/svg+xml', size: ICON_MAX_BYTES + 1 }, 'size'],
    [{ name: 'a.png', type: 'image/png', size: 100 }, 'type'],
    [{ name: 'a.html', type: 'text/html', size: 100 }, 'type'],
  ])('%j: %s', (file, problem) => expect(iconFileProblem(file)).toBe(problem))

  const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><circle cx="5" cy="5" r="4"/></svg>'
  it.each([
    [svg, true],
    [`﻿<?xml version="1.0" encoding="UTF-8"?>\n<!-- made in Inkscape -->\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n${svg}\n`, true],
    ['<svg xmlns="http://www.w3.org/2000/svg"/>', true],
    [read('../../public/favicon.svg'), true],
    ['<html><body><svg></svg></body></html>', false],
    ['<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg>&a;</svg>', false],
    ['<svg xmlns="http://www.w3.org/2000/svg">', false],
    ['not an image', false],
    [`<svg>${' '.repeat(ICON_MAX_BYTES)}</svg>`, false],
    [`<svg>${'é'.repeat(ICON_MAX_BYTES / 2)}</svg>`, false],
    [null, false],
    [42, false],
  ])('isSvgIcon %#', (text, ok) => expect(isSvgIcon(text)).toBe(ok))

  it('is used as a data URL only', () => {
    const href = iconHref(`${svg}<!-- #é -->`)
    expect(href.startsWith('data:image/svg+xml,')).toBe(true)
    expect(href).not.toMatch(/[<>"#\s]/)
    expect(decodeURIComponent(href.slice('data:image/svg+xml,'.length))).toBe(`${svg}<!-- #é -->`)
  })

  it("colors Valve Oil's own icon", () => {
    const tinted = tintedFavicon(read('../../public/favicon.svg'), '#00BCD4')
    expect(tinted).not.toMatch(/#f2b05a|#e39a3e/i)
    expect(tinted).toContain('fill="#00bcd4"')
    expect(isSvgIcon(tinted)).toBe(true)
  })
})

describe("index.html's first paint", () => {
  const script = [...read('../../index.html').matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]).find((s) => s.includes('vo-identity'))!

  function paint(saved: string | null) {
    const page = { title: 'Valve Oil UI', icon: './favicon.svg', styles: [] as { id: string; textContent: string }[] }
    const document = {
      set title(v: string) { page.title = v },
      get title() { return page.title },
      createElement: () => ({ id: '', textContent: '' }),
      head: { appendChild: (el: { id: string; textContent: string }) => page.styles.push(el) },
      querySelector: () => ({ setAttribute: (_name: string, value: string) => { page.icon = value } }),
    }
    runInNewContext(script, { document, localStorage: { getItem: () => saved } })
    return page
  }

  it('applies the last look', () => {
    const icon = iconHref('<svg/>')
    const page = paint(JSON.stringify({ title: 'Max 4 left · Valve Oil', css: accentCss('#00bcd4'), icon }))
    expect(page).toEqual({ title: 'Max 4 left · Valve Oil', icon, styles: [{ id: 'vo-accent', textContent: accentCss('#00bcd4') }] })
  })

  it.each([null, '', 'not json', 'null', '42'])('keeps the defaults for %j', (saved) => {
    expect(paint(saved)).toEqual({ title: 'Valve Oil UI', icon: './favicon.svg', styles: [] })
  })

  it.each(['https://example.com/x.svg', 'javascript:alert(1)', 'data:text/html,<script>', './favicon.svg?x'])('refuses the icon %j', (icon) => {
    expect(paint(JSON.stringify({ icon })).icon).toBe('./favicon.svg')
  })
})

describe('PALETTE', () => {
  it("starts with TubaMakes' brand orange and red", () => expect(PALETTE.slice(0, 2).map((p) => p.hex)).toEqual(['#f0b158', '#c94558']))
  it('has unique, normalized colors', () => {
    expect(new Set(PALETTE.map((p) => p.hex)).size).toBe(PALETTE.length)
    for (const p of PALETTE) expect(normalizeHex(p.hex)).toBe(p.hex)
  })
})
