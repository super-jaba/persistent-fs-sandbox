import { request } from './client'
import type { TokenResponse, User } from './types'

export function signIn(username: string, password: string): Promise<TokenResponse> {
  return request('/auth/sign-in', { method: 'POST', form: { username, password } })
}

export function signUp(username: string, password: string): Promise<TokenResponse> {
  return request('/auth/sign-up', { method: 'POST', form: { username, password } })
}

export function getMe(signal?: AbortSignal): Promise<User> {
  return request('/me', { signal })
}
