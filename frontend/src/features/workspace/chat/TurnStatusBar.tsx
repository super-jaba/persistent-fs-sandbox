import { useEffect, useState } from 'react'

import { formatDuration } from '../../../lib/format'
import styles from './Chat.module.css'
import type { Connection } from './followTurn'
import type { TurnSummary } from './useConversation'

const STATUS_LABEL = {
  starting: 'Starting',
  running: 'Running',
  stopping: 'Stopping…',
  completed: 'Completed',
  failed: 'Failed',
} as const

// All the user is told while the agent is silent, or a failed turn is being cleaned up.
const SLOW_LABEL = 'Taking longer than usual…'

// TurnResponse.stop_reason values, for people.
const STOP_REASON: Record<string, string> = {
  timeout: 'ran past the time limit',
  lost: 'the agent stopped responding',
  log_unavailable: "its progress couldn't be saved",
  history_unavailable: "the earlier conversation couldn't be loaded",
  cancelled: 'stopped by you',
  error: 'something went wrong',
}

const CONNECTION_LABEL: Record<Connection, string> = {
  connecting: 'Connecting…',
  live: 'Live · reconnects on reload',
  reconnecting: 'Reconnecting…',
  polling: 'Polling for updates',
}

/** Re-render every second while `active`, for the elapsed time. */
function useNow(active: boolean): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

function stopRequested(turn: TurnSummary['turn']): boolean {
  return turn.stop_reason === 'cancelled'
}

function tokens(usage: Record<string, unknown> | null | undefined, key: string): number | null {
  const value = usage?.[key]
  return typeof value === 'number' ? value : null
}

interface TurnStatusBarProps {
  summary: TurnSummary
  /** Stop the turn in progress. */
  onStop?: () => void
  /** Carry on after a failed turn. */
  onContinue?: () => void
}

export function TurnStatusBar({ summary, onStop, onContinue }: TurnStatusBarProps) {
  const { turn, status, toolCount, streamedChars, connection, responsive } = summary
  const active = status === 'starting' || status === 'running' || status === 'stopping'
  const now = useNow(active)
  const end = turn.finished_at ? Date.parse(turn.finished_at) : now
  const elapsed = Math.max(0, end - Date.parse(turn.started_at))
  const input = tokens(turn.usage, 'input_tokens')
  const output = tokens(turn.usage, 'output_tokens')

  let label: string = STATUS_LABEL[status]
  if (status === 'failed' && turn.stop_reason) {
    label += `: ${STOP_REASON[turn.stop_reason] ?? turn.stop_reason}`
  }
  // A turn the user stopped says so; any other stopping turn just looks slow.
  if ((status === 'running' && !responsive) || (status === 'stopping' && !stopRequested(turn))) {
    label = SLOW_LABEL
  }

  return (
    <div className={styles.statusBar} role="status" aria-live="polite">
      <span className={styles.statusLabel} data-status={status}>
        <span className={styles.statusDot} aria-hidden="true" />
        {label}
      </span>
      <span>{formatDuration(elapsed)}</span>
      <span>
        {toolCount} tool {toolCount === 1 ? 'call' : 'calls'}
      </span>
      {input !== null && output !== null ? (
        <span>
          {input.toLocaleString()} input · {output.toLocaleString()} output tokens
        </span>
      ) : (
        active &&
        streamedChars > 0 && (
          <span>≈ {Math.round(streamedChars / 4).toLocaleString()} output tokens</span>
        )
      )}
      {connection && (
        <span className={styles.statusConnection}>{CONNECTION_LABEL[connection]}</span>
      )}
      {onStop && (status === 'starting' || status === 'running') && (
        <button type="button" className={`btn ${styles.statusAction}`} onClick={onStop}>
          Stop
        </button>
      )}
      {onContinue && status === 'failed' && (
        <button type="button" className={`btn ${styles.statusAction}`} onClick={onContinue}>
          Continue
        </button>
      )}
    </div>
  )
}
