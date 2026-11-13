import { describe, expect, it } from 'vitest'

import type { Message, Turn } from '../../../../api/types'
import { conversationItems } from './conversationItems'
import { applyBatch, initialLive } from './liveReducer'

const OLD = 'turn-old'
const ACTIVE = 'turn-active'

function message(seq: number, kind: Message['kind'], turnId: string, content: unknown): Message {
  return {
    seq,
    kind,
    turn_id: turnId,
    turn_status: turnId === ACTIVE ? 'running' : 'completed',
    created_at: '2026-11-10T17:08:00Z',
    data: { message: { role: kind === 'assistant' ? 'assistant' : 'user', content } },
    payload_omitted: false,
  }
}

const history: Message[] = [
  message(1, 'user', OLD, 'First question'),
  message(2, 'assistant', OLD, [{ type: 'text', text: 'First answer' }]),
  // Saved so far by the active turn, before a reload.
  message(3, 'user', ACTIVE, 'Second question'),
  message(4, 'assistant', ACTIVE, [{ type: 'tool_use', id: 't1', name: 'Bash', input: {} }]),
]

const activeTurn: Turn = {
  id: ACTIVE,
  conversation_id: 'c',
  status: 'running',
  prompt: 'Second question',
  stop_reason: null,
  result_subtype: null,
  usage: null,
  started_at: '2026-11-10T17:09:00Z',
  finished_at: null,
}

describe('conversationItems', () => {
  it('shows a reloaded turn once: earlier history, its prompt, then the live replay', () => {
    const live = applyBatch(initialLive('running'), [
      { seq: 0, type: 'tool_start', tool_use_id: 't1', name: 'Bash' },
      { seq: 1, type: 'text_delta', text: 'Still going' },
    ])
    const items = conversationItems(history, activeTurn, live, true)
    expect(items.map((i) => [i.kind, i.id])).toEqual([
      ['user', 'user:1'],
      ['text', 'text:2:0'],
      ['user', `prompt:${ACTIVE}`],
      ['tool', 't1'],
      ['text', 'live-text:1'],
    ])
  })

  it('falls back to the saved entries of the active turn when the stream is incomplete', () => {
    const items = conversationItems(history, activeTurn, initialLive('running'), false)
    expect(items.map((i) => i.id)).toEqual(['user:1', 'text:2:0', `prompt:${ACTIVE}`, 't1'])
    expect(items.at(-1)).toMatchObject({ status: 'running' })
  })

  it('is plain history without an active turn', () => {
    expect(conversationItems(history, null, null, true)).toHaveLength(4)
  })
})
