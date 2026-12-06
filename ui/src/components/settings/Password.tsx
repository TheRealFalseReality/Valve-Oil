// Settings → Password: changes the printer user's (qidi's) password through Valve Oil's status service (POST
// api/password), which checks the current password first. Valve Oil's own work needs no password, so the operator can
// move off QIDI's public default. The passwords stay in this form until it's sent, and are cleared after.
import { useState, type FormEvent } from 'react'
import { KeyRound } from 'lucide-react'
import { Notice, Spinner } from '../ui'
import { statusRequest } from '../../state/valve-oil'
import { errorText } from '../../lib/browser'
import { VoStatusRequestError } from '../../qidi/vo-status'
import { passwordProblem, PASSWORD_MAX, PASSWORD_MIN } from './password-rules'
import { Row, SettingsCard } from './common'
import { t, type MessageKey } from '../../i18n'

export function PasswordSettings() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [working, setWorking] = useState(false)
  const [error, setError] = useState('')
  const [changed, setChanged] = useState(false)
  const [tried, setTried] = useState(false)

  const problem = passwordProblem(next, confirm)
  // Each rule is said once there's something to say it about: the new password typed, or the form sent.
  const shown = problem && (tried || (problem === 'mismatch' ? confirm !== '' : next !== '')) ? problem : null

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setTried(true)
    setChanged(false)
    setError('')
    if (!current || problem) return
    setWorking(true)
    try {
      await statusRequest('/password', 'POST', undefined, { current, new: next })
      setCurrent('')
      setNext('')
      setConfirm('')
      setTried(false)
      setChanged(true)
    } catch (e) {
      if (e instanceof VoStatusRequestError && e.status === 403) setError(t('settings.password.wrong_current'))
      else if (e instanceof VoStatusRequestError && e.status === 404) setError(t('settings.password.needs_newer'))
      else setError(t('settings.password.failed', { error: errorText(e) }))
    } finally {
      setWorking(false)
    }
  }

  return (
    <SettingsCard title={t('settings.password.title')} icon={<KeyRound size={14} />} footer={t('settings.password.footer')}>
      <form className="grid divide-y divide-line" onSubmit={submit} noValidate>
        <Row title={t('settings.password.current')} wide>
          <input className="field w-full" type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} aria-label={t('settings.password.current')} aria-invalid={tried && !current} />
        </Row>
        <Row title={t('settings.password.new')} sub={t('settings.password.rules', { min: PASSWORD_MIN })} wide>
          <input className="field w-full" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX * 2} value={next} onChange={(e) => setNext(e.target.value)} aria-label={t('settings.password.new')} aria-invalid={shown != null && shown !== 'mismatch'} />
        </Row>
        <Row title={t('settings.password.confirm')} wide>
          <input className="field w-full" type="password" autoComplete="new-password" maxLength={PASSWORD_MAX * 2} value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-label={t('settings.password.confirm')} aria-invalid={shown === 'mismatch'} />
        </Row>
        <div className="grid gap-2.5 py-3 last:pb-0">
          {tried && !current && <Notice tone="warn">{t('settings.password.enter_current')}</Notice>}
          {shown && <Notice tone="warn">{t(`settings.password.problem.${shown}` as MessageKey, { min: PASSWORD_MIN, max: PASSWORD_MAX })}</Notice>}
          {error && (
            <Notice tone="bad" onClose={() => setError('')}>
              {error}
            </Notice>
          )}
          {changed && (
            <Notice tone="good" onClose={() => setChanged(false)}>
              {t('settings.password.changed')}
            </Notice>
          )}
          <div className="flex justify-end">
            <button type="submit" className="btn btn-primary" disabled={working}>
              {working && <Spinner size={13} />} {t('settings.password.change')}
            </button>
          </div>
        </div>
      </form>
    </SettingsCard>
  )
}
