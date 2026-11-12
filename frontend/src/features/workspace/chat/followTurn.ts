import { ApiError } from '../../../api/client'
import type { EventBatch, TurnEvent } from '../../../api/events'
import { openTurnEvents } from '../../../api/turns'
import type { Turn } from '../../../api/types'
import { readSse } from '../../../lib/sse'
import { isFinished } from './model/liveReducer'

export type Connection = 'connecting' | 'live' | 'reconnecting' | 'polling'

/** How following ended: the turn finished, it can't be followed, or the caller stopped. */
export type FollowOutcome = 'finished' | 'gone' | 'aborted'

export interface FollowCallbacks {
  /** One SSE message's events, in order. */
  onEvents: (events: TurnEvent[]) => void
  onConnection: (connection: Connection) => void
  /** Polling fallback: fetch the turn (and refresh what it saved); return its status. */
  poll: () => Promise<Turn['status']>
}

export interface FollowOptions {
  /** Consecutive failed connections before falling back to polling. */
  maxFailures?: number
  /** Waits before each retry, by failure count. */
  backoffMs?: readonly number[]
  pollMs?: number
}

// A connection that closes this fast without a message counts as a failure, so a
// broken stream can't spin in a tight reconnect loop.
const MIN_HEALTHY_MS = 2000

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    const timer = setTimeout(resolve, ms)
    signal.addEventListener(
      'abort',
      () => {
        clearTimeout(timer)
        resolve()
      },
      { once: true },
    )
  })
}

function isFinalBatch(events: TurnEvent[]): boolean {
  return events.some((e) => e.type === 'turn_status' && isFinished(e.status))
}

/** Client errors other than 404 mean the turn can't be followed at all. */
function isFatal(error: unknown): boolean {
  return (
    error instanceof ApiError &&
    error.status >= 400 &&
    error.status < 500 &&
    error.status !== 404 &&
    error.status !== 408 &&
    error.status !== 429
  )
}

/**
 * Follow a turn's live events until it finishes. The server closes each
 * connection after a few minutes; this reconnects with Last-Event-ID so nothing is
 * missed or repeated. After `maxFailures` failed connections in a row (or a 404
 * from the stream), it polls the turn instead, so the UI still progresses from
 * the saved history.
 */
export async function followTurn(
  turnId: string,
  signal: AbortSignal,
  callbacks: FollowCallbacks,
  { maxFailures = 3, backoffMs = [1000, 2000, 4000], pollMs = 2000 }: FollowOptions = {},
): Promise<FollowOutcome> {
  let lastEventId: string | null = null
  let failures = 0
  callbacks.onConnection('connecting')

  while (!signal.aborted) {
    const openedAt = Date.now()
    let received = false
    try {
      const response = await openTurnEvents(turnId, lastEventId, signal)
      if (!response.body) throw new Error('The event stream has no body.')
      callbacks.onConnection('live')
      for await (const message of readSse(response.body)) {
        if (message.id !== undefined) lastEventId = message.id
        if (message.event !== 'events') continue
        let batch: EventBatch
        try {
          batch = JSON.parse(message.data) as EventBatch
        } catch {
          continue
        }
        received = true
        failures = 0
        callbacks.onEvents(batch.events)
        if (isFinalBatch(batch.events)) return 'finished'
      }
      if (signal.aborted) return 'aborted'
      // Closed without the final status: the server's time limit. Resume at once,
      // unless it closed straight away, which counts as a failure.
      if (received || Date.now() - openedAt >= MIN_HEALTHY_MS) {
        failures = 0
        continue
      }
      throw new Error('The event stream closed right away.')
    } catch (error) {
      if (signal.aborted) return 'aborted'
      if (error instanceof ApiError && error.status === 401) return 'aborted'
      if (isFatal(error)) return 'gone'
      failures += 1
      if (failures >= maxFailures || (error instanceof ApiError && error.status === 404)) break
      callbacks.onConnection('reconnecting')
      await sleep(backoffMs[Math.min(failures, backoffMs.length) - 1] ?? 1000, signal)
    }
  }

  if (signal.aborted) return 'aborted'
  callbacks.onConnection('polling')
  while (!signal.aborted) {
    try {
      if (isFinished(await callbacks.poll())) return 'finished'
    } catch (error) {
      if (signal.aborted) return 'aborted'
      if (error instanceof ApiError && error.status < 500) return 'gone'
    }
    await sleep(pollMs, signal)
  }
  return 'aborted'
}
