// Settings → Password: the printer user's (qidi's) password, changed through Valve Oil's status service (POST
// api/password, change_password in installer/system/vo_status.py). The service holds the new password to the same
// rules; the page checks them first so it can say why in the operator's language.
//
// Kept free of the printer store, so its tests don't load src/state/printer.ts.

export const PASSWORD_MIN = 8
export const PASSWORD_MAX = 128
const QIDI_DEFAULT_PASSWORD = 'qiditech'

export type PasswordProblem = 'too_short' | 'too_long' | 'default' | 'characters' | 'mismatch'

// What Python's str.isprintable() refuses (other and separator characters, except a plain space), and the colon
// chpasswd reads as the end of the user name. Lengths count characters, as Python does, not UTF-16 units.
const unprintable = (c: string) => c === ':' || (c !== ' ' && /[\p{C}\p{Z}]/u.test(c))

/** Why `next` can't be the new password, with `confirm` as typed again, or null. */
export function passwordProblem(next: string, confirm: string): PasswordProblem | null {
  const characters = [...next]
  if (characters.length < PASSWORD_MIN) return 'too_short'
  if (characters.length > PASSWORD_MAX) return 'too_long'
  if (next === QIDI_DEFAULT_PASSWORD) return 'default'
  if (characters.some(unprintable)) return 'characters'
  if (next !== confirm) return 'mismatch'
  return null
}
