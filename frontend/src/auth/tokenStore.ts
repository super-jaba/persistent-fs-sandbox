/** A signed-in session: the access token and when it stops being accepted (ms since epoch). */
export interface Session {
  token: string
  expiresAt: number
}

// sessionStorage: survives a reload, not a new tab.
const STORAGE_KEY = 'agent-workspace.session'

let current: Session | null = read()

function read(): Session | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY)
    if (!raw) return null
    const parsed = JSON.parse(raw) as Partial<Session>
    if (typeof parsed.token !== 'string' || typeof parsed.expiresAt !== 'number') return null
    return parsed.expiresAt > Date.now()
      ? { token: parsed.token, expiresAt: parsed.expiresAt }
      : null
  } catch {
    return null
  }
}

/** The stored session, or null if there is none or it has expired. */
export function getSession(): Session | null {
  if (current && current.expiresAt <= Date.now()) current = null
  return current
}

/** The token to send with API requests, if signed in. */
export function getSessionToken(): string | null {
  return getSession()?.token ?? null
}

export function setSession(session: Session | null): void {
  current = session
  try {
    if (session) window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(session))
    else window.sessionStorage.removeItem(STORAGE_KEY)
  } catch {
    // Storage blocked (private mode, policy): the session lives in memory only.
  }
}
