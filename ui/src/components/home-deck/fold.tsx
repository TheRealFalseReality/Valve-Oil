// A card that folds to its title. The choice is kept in the browser, per card.
import type { ReactNode } from 'react'
import { ChevronRight } from 'lucide-react'
import { useMedia, useStored } from '../../lib/browser'

export function useFold(key: string, openByDefault = false) {
  const [v, set] = useStored(key, openByDefault ? '1' : '0')
  return [v === '1', () => set(v === '1' ? '0' : '1')] as const
}

/** The card's title as the button that folds it. */
export function FoldTitle({ open, onToggle, children }: { open: boolean; onToggle: () => void; children: ReactNode }) {
  return (
    <button type="button" className="card-fold" aria-expanded={open} onClick={onToggle}>
      <ChevronRight size={14} className={`chev ${open ? 'open' : ''}`} />
      {children}
    </button>
  )
}

/** Home in one column, as on a phone (deck.css lays it out in two from 768px). */
const ONE_COLUMN = 'not (min-width: 768px)'

export type PhoneFold = { foldable: boolean; open: boolean; toggle: () => void }

/**
 * A Home card that folds to its title when Home is one column, as on a phone, so a long page can be cut down to the
 * cards in use, and the rest can't be touched while scrolling (#453). Open until folded; the choice is kept in the
 * browser, per card. In wider layouts the card is always open.
 */
export function usePhoneFold(card: string): PhoneFold {
  const foldable = useMedia(ONE_COLUMN)
  const [open, toggle] = useFold(`vo-home-${card}-open`, true)
  return { foldable, open: open || !foldable, toggle }
}

/** A card title's icon and text: the button that folds the card when it can fold. */
export function PhoneFoldTitle({ fold, children }: { fold: PhoneFold; children: ReactNode }) {
  return fold.foldable ? (
    <FoldTitle open={fold.open} onToggle={fold.toggle}>
      {children}
    </FoldTitle>
  ) : (
    <>{children}</>
  )
}
