import { describe, expect, it } from 'vitest'

import { toolView } from './toolView'

describe('toolView', () => {
  it('summarises Bash by the first line of its command', () => {
    const view = toolView('Bash', { command: 'cd outputs\nls -la' })
    expect(view.summary).toBe('cd outputs')
    expect(view.blocks).toEqual([{ label: undefined, text: 'cd outputs\nls -la' }])
  })

  it('shows Write content and Edit old/new strings', () => {
    expect(toolView('Write', { file_path: 'a.py', content: 'print(1)' })).toEqual({
      summary: 'a.py',
      monoSummary: true,
      blocks: [{ label: undefined, text: 'print(1)' }],
    })
    expect(
      toolView('Edit', { file_path: 'a.py', old_string: 'x = 1', new_string: 'x = 2' }).blocks,
    ).toEqual([
      { label: 'Replace', text: 'x = 1' },
      { label: 'With', text: 'x = 2' },
    ])
  })

  it('adds pages to a Read summary', () => {
    expect(toolView('Read', { file_path: 'r.pdf', pages: '1-6' }).summary).toBe('r.pdf · pages 1-6')
  })

  it('renders partial and missing input without throwing', () => {
    // Arguments still streaming: some fields absent, others of the wrong type.
    const partials: unknown[] = [undefined, null, {}, { file_path: 'a' }, { file_path: 3 }, 'x']
    for (const input of partials) {
      for (const name of ['Bash', 'Read', 'Write', 'Edit', 'NotebookEdit', 'Grep', 'Custom']) {
        const view = toolView(name, input)
        expect(typeof view.summary).toBe('string')
        expect(Array.isArray(view.blocks)).toBe(true)
      }
    }
    expect(toolView('Write', { file_path: 'a' }).blocks).toEqual([])
  })

  it('falls back to a code argument or JSON for unknown tools', () => {
    expect(toolView('python', { code: 'import x' }).blocks).toEqual([
      { label: undefined, text: 'import x' },
    ])
    const view = toolView('mcp__search', { query: 'tables', limit: 3 })
    expect(view.summary).toBe('tables')
    expect(view.blocks[0]?.text).toBe('{\n  "query": "tables",\n  "limit": 3\n}')
    expect(toolView('mcp__noop', {}).blocks).toEqual([])
  })
})
