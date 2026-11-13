import { Allow, parse } from 'partial-json'

import type { TurnEvent } from '../../../../api/events'
import type { Turn } from '../../../../api/types'
import type { ChatItem, ToolItem } from './types'

/** What the live stream has shown of the active turn so far. */
export interface LiveState {
  /** Items of the active turn only (its prompt is rendered separately). */
  items: ChatItem[]
  /** Highest runner `seq` applied; events at or below it are resends. */
  lastSeq: number
  status: Turn['status']
  /** Events were dropped: the saved history is the only complete record. */
  hadGap: boolean
  /** Characters of text and tool input streamed, for the "≈ tokens" estimate. */
  streamedChars: number
  toolCount: number
  /** False while the agent has been silent for a while. */
  responsive: boolean
}

export function initialLive(status: Turn['status'] = 'starting'): LiveState {
  return {
    items: [],
    lastSeq: -1,
    status,
    hadGap: false,
    streamedChars: 0,
    toolCount: 0,
    responsive: true,
  }
}

/** Parse a possibly half-written JSON object; undefined while nothing parses yet. */
export function parsePartial(json: string): unknown {
  if (json.trim() === '') return undefined
  try {
    return parse(json, Allow.ALL) as unknown
  } catch {
    return undefined
  }
}

/**
 * A new content block has begun, so the previous one is complete: stop the text
 * caret, and a tool whose input was being written is now running.
 */
function settle(items: ChatItem[]): ChatItem[] {
  const last = items.at(-1)
  if (last?.kind === 'text' && last.streaming) {
    return [...items.slice(0, -1), { ...last, streaming: false }]
  }
  if (last?.kind === 'tool' && last.status === 'input') {
    return [...items.slice(0, -1), { ...last, status: 'running' }]
  }
  return items
}

function updateTool(
  items: ChatItem[],
  id: string,
  change: (tool: ToolItem) => ToolItem,
): ChatItem[] | null {
  const index = items.findIndex((item) => item.kind === 'tool' && item.id === id)
  if (index === -1) return null
  const next = [...items]
  next[index] = change(items[index] as ToolItem)
  return next
}

/** Apply one live event. Pure: returns a new state, or the same one if nothing changed. */
export function liveReducer(state: LiveState, event: TurnEvent): LiveState {
  if (event.type !== 'turn_status' && event.type !== 'liveness') {
    // The API's own events all carry seq 0; only runner events are numbered.
    if (event.seq <= state.lastSeq) return state
    state = { ...state, lastSeq: event.seq }
  }

  switch (event.type) {
    case 'text_delta': {
      const last = state.items.at(-1)
      const items =
        last?.kind === 'text' && last.streaming
          ? [...state.items.slice(0, -1), { ...last, text: last.text + event.text }]
          : [
              ...settle(state.items),
              {
                kind: 'text' as const,
                id: `live-text:${event.seq}`,
                text: event.text,
                streaming: true,
              },
            ]
      return { ...state, items, streamedChars: state.streamedChars + event.text.length }
    }
    case 'tool_start': {
      const tool: ToolItem = {
        kind: 'tool',
        id: event.tool_use_id,
        name: event.name,
        inputJson: '',
        status: 'input',
      }
      return { ...state, items: [...settle(state.items), tool], toolCount: state.toolCount + 1 }
    }
    case 'tool_input_delta': {
      const items = updateTool(state.items, event.tool_use_id, (tool) => {
        const inputJson = tool.inputJson + event.partial_json
        return { ...tool, inputJson, input: parsePartial(inputJson) ?? tool.input }
      })
      if (!items) return state
      return { ...state, items, streamedChars: state.streamedChars + event.partial_json.length }
    }
    case 'tool_result': {
      const result = (tool: ToolItem): ToolItem => ({
        ...tool,
        status: event.is_error ? 'error' : 'done',
        result: event.content,
        truncated: event.truncated,
      })
      const items = updateTool(state.items, event.tool_use_id, result)
      if (items) return { ...state, items }
      // The start was never seen (e.g. dropped in a gap): show the result anyway.
      const orphan = result({
        kind: 'tool',
        id: event.tool_use_id,
        name: 'tool',
        inputJson: '',
        status: 'running',
      })
      return { ...state, items: [...settle(state.items), orphan] }
    }
    case 'turn_status': {
      if (event.status === 'running') return { ...state, status: 'running' }
      // The agent's work is being stopped: the turn is still active.
      if (event.status === 'stopping') return { ...state, status: 'stopping' }
      // The turn is over: nothing is still streaming or running.
      const items = settle(state.items).map((item) =>
        item.kind === 'tool' && (item.status === 'input' || item.status === 'running')
          ? { ...item, status: 'done' as const }
          : item,
      )
      return { ...state, status: event.status, items }
    }
    case 'liveness':
      return event.responsive === state.responsive
        ? state
        : { ...state, responsive: event.responsive }
    case 'gap':
      return { ...state, hadGap: true }
  }
}

/** Apply one SSE message's batch of events in order. */
export function applyBatch(state: LiveState, events: TurnEvent[]): LiveState {
  return events.reduce(liveReducer, state)
}

/** True for a status after which nothing more happens in the turn. */
export function isFinished(status: Turn['status']): boolean {
  return status === 'completed' || status === 'failed'
}
