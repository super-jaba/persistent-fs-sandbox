import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useLayoutEffect, useMemo, useState, type ReactNode } from 'react'

import { signIn, signUp } from '../api/auth'
import { setUnauthorizedHandler } from '../api/client'
import { AuthContext, type AuthMode, type AuthState } from './authContext'
import { getSession, setSession as storeSession, type Session } from './tokenStore'

// setTimeout fires at once for delays past this (about 24.8 days).
const MAX_TIMEOUT_MS = 2 ** 31 - 1

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [session, setSession] = useState<Session | null>(getSession)

  const signOut = useCallback(() => {
    storeSession(null)
    setSession(null)
    queryClient.clear()
  }, [queryClient])

  const authenticate = useCallback(
    async (mode: AuthMode, username: string, password: string) => {
      const response = await (mode === 'sign-up' ? signUp : signIn)(username, password)
      const next = {
        token: response.access_token,
        expiresAt: Date.now() + response.expires_in * 1000,
      }
      queryClient.clear()
      storeSession(next)
      setSession(next)
    },
    [queryClient],
  )

  // Any 401 on a request that carried the token ends the session.
  useLayoutEffect(() => setUnauthorizedHandler(signOut), [signOut])

  useEffect(() => {
    if (!session) return
    const timer = window.setTimeout(
      signOut,
      Math.min(Math.max(session.expiresAt - Date.now(), 0), MAX_TIMEOUT_MS),
    )
    return () => window.clearTimeout(timer)
  }, [session, signOut])

  const value = useMemo<AuthState>(
    () => ({ session, authenticate, signOut }),
    [session, authenticate, signOut],
  )
  return <AuthContext value={value}>{children}</AuthContext>
}
