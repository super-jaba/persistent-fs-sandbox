import { useState, type FormEvent } from 'react'
import { Navigate, useSearchParams } from 'react-router'

import { errorMessage } from '../../api/client'
import { useAuth, type AuthMode } from '../../auth/authContext'
import styles from './SignInPage.module.css'

/** Only same-app paths, so ?next= can't send the user to another site. */
function safeNext(next: string | null): string {
  return next && next.startsWith('/') && !next.startsWith('//') ? next : '/'
}

export function SignInPage() {
  const { session, authenticate } = useAuth()
  const [params] = useSearchParams()
  const [mode, setMode] = useState<AuthMode>('sign-in')
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)

  if (session) return <Navigate to={safeNext(params.get('next'))} replace />

  const creating = mode === 'sign-up'

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setPending(true)
    setError(null)
    try {
      await authenticate(mode, username, password)
    } catch (err) {
      setError(errorMessage(err))
      setPending(false)
    }
  }

  function switchMode(next: AuthMode) {
    setMode(next)
    setError(null)
  }

  return (
    <main className={styles.page}>
      <div className={styles.card}>
        <div className={styles.heading}>
          <div className={styles.brand}>agent workspace</div>
          <h1 className={styles.title}>{creating ? 'Create account' : 'Sign in'}</h1>
        </div>

        <div className={styles.tabs} role="group" aria-label="Account">
          <button
            type="button"
            className={styles.tab}
            aria-pressed={!creating}
            onClick={() => switchMode('sign-in')}
          >
            Sign in
          </button>
          <button
            type="button"
            className={styles.tab}
            aria-pressed={creating}
            onClick={() => switchMode('sign-up')}
          >
            Create account
          </button>
        </div>

        <form className={styles.form} onSubmit={onSubmit}>
          <div className={styles.field}>
            <label htmlFor="username" className={styles.label}>
              Username
            </label>
            <input
              id="username"
              className={styles.input}
              type="text"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              required
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              aria-describedby={creating ? 'username-hint' : undefined}
            />
            {creating && (
              <div id="username-hint" className={styles.hint}>
                3–32 letters, digits, _ . or -
              </div>
            )}
          </div>
          <div className={styles.field}>
            <label htmlFor="password" className={styles.label}>
              Password
            </label>
            <input
              id="password"
              className={styles.input}
              type="password"
              autoComplete={creating ? 'new-password' : 'current-password'}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              aria-describedby={creating ? 'password-hint' : undefined}
            />
            {creating && (
              <div id="password-hint" className={styles.hint}>
                8–128 characters
              </div>
            )}
          </div>
          {error && (
            <div role="alert" className={styles.error}>
              {error}
            </div>
          )}
          <button type="submit" className={styles.submit} disabled={pending}>
            {pending ? 'Please wait…' : creating ? 'Create account' : 'Sign in'}
          </button>
        </form>
      </div>
    </main>
  )
}
