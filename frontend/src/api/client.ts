import { getSessionToken } from '../auth/tokenStore'
import type { components } from './schema'

type ValidationIssue = components['schemas']['ValidationIssue']

/** Base URL of the API: VITE_API_URL, or the dev proxy at /api. */
export const API_URL = (import.meta.env.VITE_API_URL ?? '/api').replace(/\/$/, '')

/** A non-2xx answer from the API. `detail` is a message or a list of validation issues. */
export class ApiError extends Error {
  readonly status: number
  readonly detail: string | ValidationIssue[] | undefined

  constructor(status: number, detail: string | ValidationIssue[] | undefined) {
    super(typeof detail === 'string' ? detail : `Request failed with status ${status}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
  }
}

let onUnauthorized: () => void = () => {}

/** Set what happens when a request that carried a token is answered with 401. */
export function setUnauthorizedHandler(handler: () => void): void {
  onUnauthorized = handler
}

export interface RequestOptions {
  method?: 'GET' | 'POST' | 'PUT' | 'DELETE'
  query?: Record<string, string | number | undefined>
  /** Sent as JSON. */
  json?: unknown
  /** Sent as application/x-www-form-urlencoded. */
  form?: Record<string, string>
  /** Extra request headers. */
  headers?: Record<string, string>
  signal?: AbortSignal
}

/** Call the API and parse its JSON answer; throws ApiError on a non-2xx status. */
export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const response = await send(path, options, 'application/json')
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

/**
 * Open a streaming response (server-sent events) and return it unread; throws
 * ApiError on a non-2xx status, like `request`.
 */
export function openStream(path: string, options: RequestOptions = {}): Promise<Response> {
  return send(path, options, 'text/event-stream')
}

async function send(path: string, options: RequestOptions, accept: string): Promise<Response> {
  const { method = 'GET', query, json, form, signal } = options
  const url = new URL(API_URL + path, window.location.origin)
  for (const [name, value] of Object.entries(query ?? {})) {
    if (value !== undefined) url.searchParams.set(name, String(value))
  }

  const headers: Record<string, string> = { Accept: accept, ...options.headers }
  const token = getSessionToken()
  if (token) headers.Authorization = `Bearer ${token}`
  let body: BodyInit | undefined
  if (json !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(json)
  } else if (form) {
    body = new URLSearchParams(form)
  }

  const response = await fetch(url, { method, headers, body, signal })
  if (!response.ok) {
    if (response.status === 401 && token) onUnauthorized()
    throw new ApiError(response.status, await readDetail(response))
  }
  return response
}

async function readDetail(response: Response): Promise<ApiError['detail']> {
  try {
    const body = (await response.json()) as { detail?: ApiError['detail'] }
    return body.detail
  } catch {
    return undefined
  }
}

/** One readable line for any error a request can throw. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    const { detail } = error
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((issue) => {
          const field = issue.loc.filter((part) => part !== 'body' && part !== 'query').join('.')
          return field ? `${field}: ${issue.msg}` : issue.msg
        })
        .join('; ')
    }
    return error.message
  }
  if (error instanceof TypeError) return "Can't reach the server. Check your connection."
  if (error instanceof Error) return error.message
  return 'Something went wrong.'
}
