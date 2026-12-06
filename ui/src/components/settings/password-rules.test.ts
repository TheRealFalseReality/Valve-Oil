import { describe, expect, it } from 'vitest'
import { passwordProblem } from './password-rules'

// The page and the status service hold a new password to the same rules; one the page lets through and the service
// refuses would show the operator the service's English reason.
describe('passwordProblem', () => {
  it('takes a long enough password typed twice the same', () => {
    expect(passwordProblem('correct horse', 'correct horse')).toBeNull()
    expect(passwordProblem('ñandú-☕-пароль', 'ñandú-☕-пароль')).toBeNull()
  })

  it('counts characters, as the service does', () => {
    expect(passwordProblem('☕☕☕☕☕☕☕', '☕☕☕☕☕☕☕')).toBe('too_short')
    expect(passwordProblem('😀'.repeat(8), '😀'.repeat(8))).toBeNull()
    expect(passwordProblem('x'.repeat(129), 'x'.repeat(129))).toBe('too_long')
  })

  it("refuses QIDI's default, a colon, and control characters", () => {
    expect(passwordProblem('qiditech', 'qiditech')).toBe('default')
    for (const next of ['has:colon-in-it', 'line\nbreak-it', 'tab\there-it', 'zero​width', 'nbsp space'])
      expect(passwordProblem(next, next)).toBe('characters')
  })

  it('needs the password typed the same twice', () => {
    expect(passwordProblem('correct horse', 'correct house')).toBe('mismatch')
  })
})
