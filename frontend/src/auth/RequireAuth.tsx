import { Navigate, Outlet, useLocation } from 'react-router'

import { useAuth } from './authContext'
import { useMe } from './useMe'

/** Renders the child routes when signed in, else sends the user to sign in and back. */
export function RequireAuth() {
  const { session } = useAuth()
  const location = useLocation()
  // Validates a token restored from storage: a 401 here signs out.
  useMe()

  if (!session) {
    const next = location.pathname + location.search
    return <Navigate to={`/sign-in?next=${encodeURIComponent(next)}`} replace />
  }
  return <Outlet />
}
