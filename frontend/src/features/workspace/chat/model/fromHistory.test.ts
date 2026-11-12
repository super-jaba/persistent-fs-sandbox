import { describe, expect, it } from 'vitest'

import type { Message } from '../../../../api/types'
import { fromHistory } from './fromHistory'

const TURN_1 = '0196f7a2-0000-7000-8000-000000000001'
const TURN_2 = '0196f7a2-0000-7000-8000-000000000002'

let seq = 0
function entry(kind: Message['kind'], data: Message['data'], turnId = TURN_1): Message {
  seq += 1
  return {
    seq,
    kind,
    turn_id: turnId,
    created_at: '2026-11-10T17:08:00Z',
    data,
    payload_omitted: data === null,
  }
}

const user = (content: unknown, turnId?: string) =>
  entry('user', { type: 'user', message: { role: 'user', content } }, turnId)
const assistant = (content: unknown[], turnId?: string) =>
  entry('assistant', { type: 'assistant', message: { role: 'assistant', content } }, turnId)
const toolResult = (toolUseId: string, content: unknown, isError = false, turnId?: string) =>
  entry(
    'tool_result',
    {
      type: 'user',
      message: {
        role: 'user',
        content: [{ type: 'tool_result', tool_use_id: toolUseId, content, is_error: isError }],
      },
    },
    turnId,
  )

describe('fromHistory', () => {
  it('maps a turn with tool calls, results, compaction and omitted payloads', () => {
    const messages = [
      user('Read uploads/q3-report.pdf'),
      assistant([
        { type: 'thinking', thinking: 'hidden' },
        { type: 'text', text: "I'll read the report first." },
        {
          type: 'tool_use',
          id: 'toolu_read',
          name: 'Read',
          input: { file_path: 'uploads/q3.pdf' },
        },
      ]),
      entry('tool_result', null),
      assistant([
        {
          type: 'tool_use',
          id: 'toolu_bash',
          name: 'Bash',
          input: { command: 'python x.py' },
        },
      ]),
      toolResult('toolu_bash', [{ type: 'text', text: 'ok' }]),
      assistant([
        { type: 'tool_use', id: 'toolu_fail', name: 'Bash', input: { command: 'false' } },
      ]),
      toolResult('toolu_fail', 'exit 1', true),
      entry('compact_boundary', { type: 'system', subtype: 'compact_boundary' }),
      entry('compact_summary', {
        type: 'user',
        isCompactSummary: true,
        message: { role: 'user', content: 'Summary of the conversation so far' },
      }),
      user([{ type: 'text', text: 'Now add a totals row' }], TURN_2),
    ]

    expect(fromHistory(messages)).toEqual([
      { kind: 'user', id: 'user:1', text: 'Read uploads/q3-report.pdf' },
      { kind: 'text', id: 'text:2:1', text: "I'll read the report first." },
      {
        kind: 'tool',
        id: 'toolu_read',
        name: 'Read',
        input: { file_path: 'uploads/q3.pdf' },
        inputJson: '{"file_path":"uploads/q3.pdf"}',
        // Its result was omitted, and the turn is over.
        status: 'done',
      },
      { kind: 'omitted', id: 'omitted:3' },
      expect.objectContaining({ id: 'toolu_bash', status: 'done', result: 'ok' }),
      expect.objectContaining({ id: 'toolu_fail', status: 'error', result: 'exit 1' }),
      { kind: 'compact', id: 'compact:8' },
      { kind: 'user', id: 'user:10', text: 'Now add a totals row' },
    ])
  })

  it('keeps tool calls of the active turn running until their result is saved', () => {
    const messages = [
      assistant([{ type: 'tool_use', id: 'toolu_old', name: 'Bash', input: {} }], TURN_1),
      assistant([{ type: 'tool_use', id: 'toolu_live', name: 'Bash', input: {} }], TURN_2),
    ]
    const items = fromHistory(messages, { activeTurnId: TURN_2 })
    expect(items.map((i) => i.kind === 'tool' && i.status)).toEqual(['done', 'running'])
  })

  it('skips empty user text and tolerates malformed entries', () => {
    const messages = [
      user(''),
      entry('assistant', { type: 'assistant' }),
      entry('assistant', { type: 'assistant', message: { content: 'plain string' } }),
      toolResult('toolu_unknown', 'orphan'),
      user([{ type: 'image', source: {} }]),
    ]
    expect(fromHistory(messages).map((i) => i.kind)).toEqual(['text', 'user'])
  })
})
