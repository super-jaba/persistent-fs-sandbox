import { openStream, request } from './client'
import type { Turn } from './types'

/** Send a message; the agent works on it in the returned turn (status `starting`). */
export function sendMessage(conversationId: string, prompt: string): Promise<Turn> {
  return request(`/conversations/${encodeURIComponent(conversationId)}/turns`, {
    method: 'POST',
    json: { prompt },
  })
}

/** Stop a turn in progress; it is `stopping` until the agent's work has stopped. */
export function stopTurn(id: string): Promise<Turn> {
  return request(`/turns/${encodeURIComponent(id)}/stop`, { method: 'POST' })
}

export function getTurn(id: string, signal?: AbortSignal): Promise<Turn> {
  return request(`/turns/${encodeURIComponent(id)}`, { signal })
}

/** Open the turn's live event stream, resuming after `lastEventId` when given. */
export function openTurnEvents(
  id: string,
  lastEventId: string | null,
  signal?: AbortSignal,
): Promise<Response> {
  return openStream(`/turns/${encodeURIComponent(id)}/events`, {
    headers: lastEventId ? { 'Last-Event-ID': lastEventId } : undefined,
    signal,
  })
}
