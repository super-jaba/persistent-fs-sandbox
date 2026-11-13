import { describe, expect, it } from 'vitest'

import type { TurnEvent } from '../../../../api/events'
import { applyBatch, initialLive, parsePartial } from './liveReducer'
import { toolView } from './toolView'
import type { ToolItem } from './types'

const running: TurnEvent = { seq: 0, type: 'turn_status', status: 'running' }
const completed: TurnEvent = { seq: 0, type: 'turn_status', status: 'completed' }

describe('liveReducer', () => {
  it('interleaves streamed text and tool calls', () => {
    const state = applyBatch(initialLive(), [
      running,
      { seq: 0, type: 'text_delta', text: "I'll read " },
      { seq: 1, type: 'text_delta', text: 'the report.' },
      { seq: 2, type: 'tool_start', tool_use_id: 't1', name: 'Bash' },
      { seq: 3, type: 'tool_input_delta', tool_use_id: 't1', partial_json: '{"command":"ls' },
      { seq: 4, type: 'tool_input_delta', tool_use_id: 't1', partial_json: ' -la"}' },
      {
        seq: 5,
        type: 'tool_result',
        tool_use_id: 't1',
        content: 'a.csv',
        is_error: false,
        truncated: false,
      },
      { seq: 6, type: 'text_delta', text: 'Done.' },
    ])

    expect(state.status).toBe('running')
    expect(state.toolCount).toBe(1)
    expect(state.items).toEqual([
      { kind: 'text', id: 'live-text:0', text: "I'll read the report.", streaming: false },
      {
        kind: 'tool',
        id: 't1',
        name: 'Bash',
        inputJson: '{"command":"ls -la"}',
        input: { command: 'ls -la' },
        status: 'done',
        result: 'a.csv',
        truncated: false,
      },
      { kind: 'text', id: 'live-text:6', text: 'Done.', streaming: true },
    ])
    expect(state.streamedChars).toBe("I'll read the report.".length + 20 + 'Done.'.length)
  })

  it('keeps a tool in input while it is written, running once the next block starts', () => {
    let state = applyBatch(initialLive('running'), [
      { seq: 0, type: 'tool_start', tool_use_id: 't1', name: 'Write' },
      { seq: 1, type: 'tool_input_delta', tool_use_id: 't1', partial_json: '{"file_path":"a.py"' },
    ])
    expect((state.items[0] as ToolItem).status).toBe('input')
    expect((state.items[0] as ToolItem).input).toEqual({ file_path: 'a.py' })

    state = applyBatch(state, [{ seq: 2, type: 'tool_start', tool_use_id: 't2', name: 'Bash' }])
    expect(state.items.map((i) => i.kind === 'tool' && i.status)).toEqual(['running', 'input'])
  })

  it('drops resent and out-of-order runner events, but never turn_status', () => {
    const first = applyBatch(initialLive(), [
      { seq: 0, type: 'text_delta', text: 'a' },
      { seq: 1, type: 'text_delta', text: 'b' },
    ])
    const again = applyBatch(first, [
      { seq: 1, type: 'text_delta', text: 'b' },
      { seq: 0, type: 'text_delta', text: 'a' },
      { seq: 2, type: 'text_delta', text: 'c' },
      completed,
    ])
    expect(again.items).toEqual([
      { kind: 'text', id: 'live-text:0', text: 'abc', streaming: false },
    ])
    expect(again.status).toBe('completed')
    expect(again.lastSeq).toBe(2)
  })

  it('records a gap and shows a result whose start was dropped', () => {
    const state = applyBatch(initialLive('running'), [
      { seq: 0, type: 'gap', dropped: 12 },
      {
        seq: 13,
        type: 'tool_result',
        tool_use_id: 'lost',
        content: 'boom',
        is_error: true,
        truncated: true,
      },
    ])
    expect(state.hadGap).toBe(true)
    expect(state.items[0]).toMatchObject({
      id: 'lost',
      status: 'error',
      result: 'boom',
      truncated: true,
    })
  })

  it('settles everything when the turn ends', () => {
    const state = applyBatch(initialLive('running'), [
      { seq: 0, type: 'text_delta', text: 'Working' },
      { seq: 1, type: 'tool_start', tool_use_id: 't1', name: 'Bash' },
      { seq: 0, type: 'turn_status', status: 'failed' },
    ])
    expect(state.status).toBe('failed')
    expect(
      state.items.map((i) => (i.kind === 'tool' ? i.status : i.kind === 'text' && i.streaming)),
    ).toEqual([false, 'done'])
  })

  it('keeps the turn active while it is stopping', () => {
    const state = applyBatch(initialLive('running'), [
      { seq: 0, type: 'tool_start', tool_use_id: 't1', name: 'Bash' },
      { seq: 1, type: 'tool_input_delta', tool_use_id: 't1', partial_json: '{}' },
      { seq: 0, type: 'turn_status', status: 'stopping' },
    ])
    expect(state.status).toBe('stopping')
    expect(state.items[0]).toMatchObject({ id: 't1', status: 'input' })
  })

  it('follows liveness, which carries seq 0 like turn_status', () => {
    const quiet = applyBatch(initialLive('running'), [
      { seq: 5, type: 'text_delta', text: 'a' },
      { seq: 0, type: 'liveness', responsive: false },
    ])
    const back = applyBatch(quiet, [{ seq: 0, type: 'liveness', responsive: true }])
    expect(quiet.responsive).toBe(false)
    expect(quiet.lastSeq).toBe(5)
    expect(back.responsive).toBe(true)
  })

  it('ignores input for an unknown tool call', () => {
    const before = initialLive('running')
    const after = applyBatch(before, [
      { seq: 0, type: 'tool_input_delta', tool_use_id: 'nope', partial_json: '{}' },
    ])
    expect(after.items).toEqual([])
    expect(after.lastSeq).toBe(0)
  })
})

describe('parsePartial', () => {
  it('renders a Write card at every prefix of its input', () => {
    // With a \u escape, so prefixes also cut through one.
    const json = JSON.stringify({
      file_path: 'scripts/extract_tables.py',
      content: 'import pdfplumber\nfor page in pdf.pages:\n    print("é", page)\n',
    }).replace('é', '\\u00e9')
    let lastContent = ''
    for (let end = 0; end <= json.length; end += 1) {
      const view = toolView('Write', parsePartial(json.slice(0, end)))
      expect(typeof view.summary).toBe('string')
      const content = view.blocks[0]?.text ?? ''
      // The code only ever grows as more input arrives.
      expect(content.startsWith(lastContent.slice(0, -1))).toBe(true)
      lastContent = content
    }
    expect(lastContent).toContain('print("é", page)')
  })

  it('returns undefined for empty or unparseable input', () => {
    expect(parsePartial('')).toBeUndefined()
    expect(parsePartial('not json')).toBeUndefined()
  })
})
