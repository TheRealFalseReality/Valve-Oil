import { LogoMark } from './Logo'
import { useLogo } from '../state/identity'

/**
 * The top-left logo. It's the printer's own tab icon when one is set, so each printer's pages are told apart at a
 * glance, or else Valve Oil's oil can. The icon is only ever drawn as an image, where an SVG's scripts don't run.
 */
export function PrinterLogo({ height }: { height: number }) {
  const logo = useLogo()
  if (!logo) return <LogoMark height={height} />
  return <img src={logo} alt="" aria-hidden height={height} width={height} className="block object-contain" style={{ height, width: height }} />
}
