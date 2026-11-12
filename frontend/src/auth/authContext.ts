import { createContext, useContext } from 'react'

import type { Session } from './tokenStore'

export type AuthMode = 'sign-in' | 'sign-up'

export interface AuthState {
  session: Session | null
  /** Sign in, or create the account and sign in; throws ApiError on failure. */
  authenticate: (mode: AuthMode, username: string, password: string) => Promise<void>
  signOut: () => void
}

export const AuthContext = createContext<AuthState | null>(null)

export function useAuth(): AuthState {
  const auth = useContext(AuthContext)
  if (!auth) throw new Error('useAuth must be used inside <AuthProvider>')
  return auth
}
