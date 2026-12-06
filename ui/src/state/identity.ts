import { useEffect } from 'react'
import { VALVE_OIL_UI, deleteItem, useDbItem } from './database'
import { createStore, useStore } from '../lib/store'
import { useUiSetting } from '../components/settings/fluidd'
import { accentCss, iconHref, isSvgIcon, normalizeHex, pageTitle, tintedFavicon } from '../lib/identity'

// The printer's name, accent color, and tab icon, applied to the page. The name is Fluidd's `general.instanceName`;
// the color and icon are kept in Valve Oil UI's namespace on the printer, so every browser shows the same ones. The
// last applied look is also kept in this browser (`vo-identity`), and index.html applies it before the first paint, so
// a printer's tab doesn't flash Valve Oil's defaults while Moonraker connects.

export const COLOR_KEY = 'identity.color'
export const ICON_KEY = 'identity.icon'
/** Browser storage for the first paint: `{ title, css, icon, logo }`, as last applied. `logo` is the printer's own
 * icon for the top-left logo, or null for Valve Oil's. */
export const IDENTITY_CACHE = 'vo-identity'
export const DEFAULT_ICON = './favicon.svg'

/** A color being picked, shown before it's saved. */
const preview = createStore<{ color: string | null }>({ color: null })
export const previewColor = (color: string | null) => preview.set({ color })

/** The saved accent color (`#rrggbb`), or null for Valve Oil's own, and whether it has loaded. */
export function useAccentColor(): [string | null, (color: string | null) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, COLOR_KEY, null)
  const set = (color: string | null) => (color ? save(color) : deleteItem(VALVE_OIL_UI, COLOR_KEY))
  return [normalizeHex(stored), set, loaded]
}

/** The saved tab icon's SVG, or null, and whether it has loaded. */
export function useIcon(): [string | null, (svg: string | null) => Promise<void>, boolean] {
  const [stored, save, loaded] = useDbItem<unknown>(VALVE_OIL_UI, ICON_KEY, null)
  const set = (svg: string | null) => (svg ? save(svg) : deleteItem(VALVE_OIL_UI, ICON_KEY))
  return [isSvgIcon(stored) ? stored : null, set, loaded]
}

let favicon: Promise<string | null> | null = null
/** Valve Oil's own icon's SVG, to color it. */
function defaultIconSvg(): Promise<string | null> {
  favicon ??= fetch(DEFAULT_ICON)
    .then((r) => (r.ok ? r.text() : null))
    .then((svg) => (isSvgIcon(svg) ? svg : null))
    .catch(() => ((favicon = null), null))
  return favicon
}

/** The tab icon's address: the printer's own, Valve Oil's in the accent color, or Valve Oil's. */
export async function faviconHref(icon: string | null, color: string | null): Promise<string> {
  if (icon) return iconHref(icon)
  const svg = color ? await defaultIconSvg() : null
  return svg && color ? iconHref(tintedFavicon(svg, color)) : DEFAULT_ICON
}

/** The tab icon shown now, for the settings preview. */
export const currentIcon = createStore<string>((typeof document !== 'undefined' && document.querySelector('link[rel="icon"]')?.getAttribute('href')) || DEFAULT_ICON)
export const useCurrentIcon = () => useStore(currentIcon, (s) => s)

function setAccentStyle(css: string | null) {
  let style = document.getElementById('vo-accent')
  if (!css) return void style?.remove()
  if (!style) {
    style = document.createElement('style')
    style.id = 'vo-accent'
    document.head.appendChild(style)
  }
  style.textContent = css
}

function setFavicon(href: string) {
  const link = document.querySelector<HTMLLinkElement>('link[rel="icon"]')
  if (link && link.getAttribute('href') !== href) link.setAttribute('href', href)
  currentIcon.set(href)
}

/** The printer's own icon's address as last shown, so the top-left logo doesn't flash Valve Oil's while it loads. */
function cachedLogo(): string | null {
  try {
    const logo = JSON.parse(localStorage.getItem(IDENTITY_CACHE) ?? 'null')?.logo
    return typeof logo === 'string' && logo.startsWith('data:image/svg+xml,') ? logo : null
  } catch {
    return null
  }
}

/** The printer's own icon's address for the top-left logo, or null for Valve Oil's. */
export function useLogo(): string | null {
  const [icon, , loaded] = useIcon()
  return loaded ? (icon ? iconHref(icon) : null) : cachedLogo()
}

function remember(look: { title: string; css: string | null; icon: string; logo: string | null }) {
  try {
    localStorage.setItem(IDENTITY_CACHE, JSON.stringify(look))
  } catch {
    // Private browsing can refuse storage, or the icon may not fit; the page then starts from the defaults.
  }
}

/** Applies the printer's name, color, and icon to the page, once each has loaded from the printer. */
export function useApplyIdentity() {
  const [name, , nameLoaded] = useUiSetting('general.instanceName')
  const [saved, , colorLoaded] = useAccentColor()
  const [icon, , iconLoaded] = useIcon()
  const picking = useStore(preview, (s) => s.color)
  const color = picking ?? saved
  const loaded = nameLoaded && colorLoaded && iconLoaded

  useEffect(() => {
    if (nameLoaded) document.title = pageTitle(name)
  }, [name, nameLoaded])

  useEffect(() => {
    if (colorLoaded || picking) setAccentStyle(color ? accentCss(color) : null)
  }, [color, colorLoaded, picking])

  useEffect(() => {
    if (!loaded) return
    let current = true
    void faviconHref(icon, color).then((href) => {
      if (!current) return
      setFavicon(href)
      // A color still being picked isn't kept for the next page.
      if (!picking) remember({ title: pageTitle(name), css: saved ? accentCss(saved) : null, icon: href, logo: icon ? iconHref(icon) : null })
    })
    return () => void (current = false)
  }, [loaded, icon, color, picking, saved, name])
}
