import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useMemo, useRef, useState } from 'react'

import { ApiError, errorMessage } from '../../../api/client'
import { prewarmConversation } from '../../../api/conversations'
import type { TurnEvent } from '../../../api/events'
import { messagesQuery, turnQuery } from '../../../api/queries'
import { queryKeys } from '../../../api/queryKeys'
import { sendMessage, stopTurn } from '../../../api/turns'
import type { Conversation, Turn } from '../../../api/types'
import type { Connection } from './followTurn'
import { conversationItems } from './model/conversationItems'
import type { LiveState } from './model/liveReducer'
import { useTurnStream } from './useTurnStream'

// Tools that can change workspace files; their results refresh the file browser.
const FILE_TOOLS = new Set(['Write', 'Edit', 'MultiEdit', 'Bash', 'NotebookEdit'])
const FILE_REFRESH_MS = 1500
// While the user types, tell the API a message is coming at most this often.
const PREWARM_MS = 30_000
// Sent by Continue after a failed turn.
export const CONTINUE_PROMPT =
  'Continue where you left off. The previous turn was interrupted, so check the ' +
  'workspace before relying on its last steps.'

// Turn statuses in the order they happen; a turn never goes back.
const STATUS_ORDER: Turn['status'][] = ['starting', 'running', 'stopping', 'completed', 'failed']

/** The later of two views of a turn's status (the live stream and the API can lag each other). */
function laterStatus(a: Turn['status'], b: Turn['status']): Turn['status'] {
  return STATUS_ORDER.indexOf(a) >= STATUS_ORDER.indexOf(b) ? a : b
}

/** A turn as the status bar shows it. */
export interface TurnSummary {
  turn: Turn
  status: Turn['status']
  toolCount: number
  /** Characters streamed live; 0 once only the saved history is known. */
  streamedChars: number
  /** Null for a finished turn. */
  connection: Connection | null
  /** False while the agent has been silent for a while. */
  responsive: boolean
}

interface UseConversationArgs {
  /** Null on /w/new and while it loads. */
  conversation: Conversation | null
  ensureConversation: () => Promise<Conversation>
}

/**
 * The conversation's history, its turn in progress followed live, and sending.
 * When a turn ends, the saved history is fetched first and only then does the
 * live view go away, so the swap shows no gap or duplicate.
 */
export function useConversation({ conversation, ensureConversation }: UseConversationArgs) {
  const queryClient = useQueryClient()
  const conversationId = conversation?.id ?? null
  const workspaceId = conversation?.workspace_id ?? null
  const history = useQuery({
    ...messagesQuery(conversationId ?? ''),
    enabled: conversationId !== null,
  })
  const activeTurn = conversation?.active_turn ?? null
  const [lastTurn, setLastTurn] = useState<{ turn: Turn; toolCount: number } | null>(null)
  const [sendError, setSendError] = useState<string | null>(null)

  // Refresh the file browser at most every FILE_REFRESH_MS while the agent works.
  const lastFileRefresh = useRef(0)
  const refreshFiles = useCallback(
    (force = false) => {
      if (!workspaceId) return
      const now = Date.now()
      if (!force && now - lastFileRefresh.current < FILE_REFRESH_MS) return
      lastFileRefresh.current = now
      void queryClient.invalidateQueries({ queryKey: queryKeys.files(workspaceId) })
    },
    [queryClient, workspaceId],
  )

  const toolNames = useRef(new Map<string, string>())
  const onEvents = useCallback(
    (events: TurnEvent[]) => {
      for (const event of events) {
        if (event.type === 'tool_start') toolNames.current.set(event.tool_use_id, event.name)
        if (event.type === 'tool_result') {
          const name = toolNames.current.get(event.tool_use_id)
          if (name === undefined || FILE_TOOLS.has(name)) refreshFiles()
        }
      }
    },
    [refreshFiles],
  )

  const poll = useCallback(
    async (turnId: string) => {
      const turn = await queryClient.fetchQuery({ ...turnQuery(turnId), staleTime: 0 })
      if (conversationId) {
        void queryClient.invalidateQueries({ queryKey: queryKeys.messages(conversationId) })
      }
      refreshFiles()
      return turn.status
    },
    [conversationId, queryClient, refreshFiles],
  )

  const onEnd = useCallback(
    async (turnId: string, _outcome: unknown, live: LiveState) => {
      if (!conversationId) return
      const [turn] = await Promise.all([
        queryClient.fetchQuery({ ...turnQuery(turnId), staleTime: 0 }).catch(() => null),
        queryClient.refetchQueries({ queryKey: queryKeys.messages(conversationId) }),
      ])
      if (turn) setLastTurn({ turn, toolCount: live.toolCount })
      // History is in place: now drop the active turn, which removes the live view.
      await queryClient.refetchQueries({ queryKey: queryKeys.conversation(conversationId) })
      refreshFiles(true)
      void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces })
    },
    [conversationId, queryClient, refreshFiles],
  )

  const { live, connection } = useTurnStream(activeTurn, { onEvents, poll, onEnd })
  const useLive = connection !== 'polling' && !live?.hadGap

  const items = useMemo(
    () => conversationItems(history.data ?? [], activeTurn, live, useLive),
    [history.data, activeTurn, live, useLive],
  )

  const summary = useMemo<TurnSummary | null>(() => {
    if (activeTurn) {
      // Without the live count, count the turn's tool cards (those after its prompt).
      const promptIndex = items.findIndex((i) => i.id === `prompt:${activeTurn.id}`)
      const savedTools = items.slice(promptIndex + 1).filter((i) => i.kind === 'tool').length
      return {
        turn: activeTurn,
        status: live ? laterStatus(live.status, activeTurn.status) : activeTurn.status,
        toolCount: useLive ? (live?.toolCount ?? 0) : savedTools,
        streamedChars: live?.streamedChars ?? 0,
        connection,
        responsive: live?.responsive ?? true,
      }
    }
    if (lastTurn) {
      return {
        turn: lastTurn.turn,
        status: lastTurn.turn.status,
        toolCount: lastTurn.toolCount,
        streamedChars: 0,
        connection: null,
        responsive: true,
      }
    }
    return null
  }, [activeTurn, connection, items, lastTurn, live, useLive])

  // When the last hint went out, so typing sends one at most every PREWARM_MS.
  const lastPrewarm = useRef<{ conversationId: string; at: number } | null>(null)
  /** The user is typing: get the agent ready. Fire and forget; failures don't matter. */
  const prewarm = useCallback(() => {
    if (!conversationId || activeTurn) return
    const now = Date.now()
    const last = lastPrewarm.current
    if (last?.conversationId === conversationId && now - last.at < PREWARM_MS) return
    lastPrewarm.current = { conversationId, at: now }
    prewarmConversation(conversationId).catch(() => {})
  }, [activeTurn, conversationId])

  /** Send a message; throws (after setting `sendError`) so the composer keeps the text. */
  const send = useCallback(
    async (prompt: string) => {
      setSendError(null)
      let target: Conversation | null = null
      try {
        target = await ensureConversation()
        const turn = await sendMessage(target.id, prompt)
        // The next message gets its own hint as soon as the user types it.
        lastPrewarm.current = null
        toolNames.current.clear()
        queryClient.setQueryData(queryKeys.conversation(target.id), {
          ...target,
          active_turn: turn,
        })
      } catch (error) {
        if (error instanceof ApiError && error.status === 409 && target) {
          setSendError('A turn is already running. Your message was not sent.')
          // Attach to the running turn.
          void queryClient.invalidateQueries({ queryKey: queryKeys.conversation(target.id) })
        } else {
          setSendError(errorMessage(error))
        }
        throw error
      }
    },
    [ensureConversation, queryClient],
  )

  /** Stop the turn in progress; it stays active until the agent's work has stopped. */
  const stop = useCallback(async () => {
    if (!activeTurn || !conversation) return
    setSendError(null)
    try {
      const turn = await stopTurn(activeTurn.id)
      queryClient.setQueryData(queryKeys.conversation(conversation.id), {
        ...conversation,
        active_turn: turn.status === 'completed' || turn.status === 'failed' ? null : turn,
      })
    } catch (error) {
      setSendError(`Couldn't stop the agent: ${errorMessage(error)}`)
    }
  }, [activeTurn, conversation, queryClient])

  /** Carry on after a failed turn, with a message telling the agent to check its work. */
  const continueTurn = useCallback(async () => {
    try {
      await send(CONTINUE_PROMPT)
    } catch {
      // send has set sendError.
    }
  }, [send])

  return {
    history,
    items,
    activeTurn,
    summary,
    stop,
    continueTurn,
    /** When the last or current turn started; files changed after it are marked. */
    changedSince: (activeTurn ?? lastTurn?.turn)?.started_at ?? null,
    send,
    sendError,
    prewarm,
  }
}

export type ConversationState = ReturnType<typeof useConversation>
