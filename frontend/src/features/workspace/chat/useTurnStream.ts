import { useEffect, useRef, useState } from 'react'

import type { TurnEvent } from '../../../api/events'
import type { Turn } from '../../../api/types'
import { followTurn, type Connection, type FollowOutcome } from './followTurn'
import { applyBatch, initialLive, type LiveState } from './model/liveReducer'

interface StreamState {
  turnId: string
  live: LiveState
  connection: Connection
}

interface TurnStreamCallbacks {
  onEvents?: (events: TurnEvent[]) => void
  /** Polling fallback; see FollowCallbacks.poll. */
  poll: (turnId: string) => Promise<Turn['status']>
  /** The turn finished (or can't be followed). `live` is its final live state. */
  onEnd: (turnId: string, outcome: Exclude<FollowOutcome, 'aborted'>, live: LiveState) => void
}

/**
 * Follow the active turn's live events. The stream belongs to the component:
 * it is aborted on unmount and when the active turn changes.
 */
export function useTurnStream(turn: Turn | null, callbacks: TurnStreamCallbacks) {
  const [state, setState] = useState<StreamState | null>(null)
  const callbacksRef = useRef(callbacks)
  useEffect(() => {
    callbacksRef.current = callbacks
  })

  const turnId = turn?.id ?? null
  const startStatus = useRef<Turn['status']>('starting')
  // Declared before the stream effect, so it has run when that one reads it.
  useEffect(() => {
    startStatus.current = turn?.status ?? 'starting'
  })

  useEffect(() => {
    if (!turnId) return
    const controller = new AbortController()
    const fresh = (): StreamState => ({
      turnId,
      live: initialLive(startStatus.current),
      connection: 'connecting',
    })
    // Kept outside React state too, so onEnd gets the final value synchronously.
    let latest = fresh()
    const update = (change: (s: StreamState) => StreamState) => {
      latest = change(latest)
      const next = latest
      setState(next)
    }

    void followTurn(turnId, controller.signal, {
      onEvents: (events) => {
        update((s) => ({ ...s, live: applyBatch(s.live, events) }))
        callbacksRef.current.onEvents?.(events)
      },
      onConnection: (connection) => update((s) => ({ ...s, connection })),
      poll: () => callbacksRef.current.poll(turnId),
    }).then((outcome) => {
      if (outcome !== 'aborted') callbacksRef.current.onEnd(turnId, outcome, latest.live)
    })
    return () => controller.abort()
  }, [turnId])

  const current = state !== null && state.turnId === turnId ? state : null
  return {
    live: turnId ? (current?.live ?? initialLive(turn?.status)) : null,
    connection: turnId ? (current?.connection ?? 'connecting') : null,
  }
}
