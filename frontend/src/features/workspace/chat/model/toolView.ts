export interface CodeBlock {
  label?: string
  text: string
}

/** How a tool call is shown: a one-line summary for the header and the code it carries. */
export interface ToolView {
  summary: string
  /** Mono summary (commands, paths) rather than prose. */
  monoSummary: boolean
  blocks: CodeBlock[]
}

function field(input: unknown, key: string): string | undefined {
  if (typeof input !== 'object' || input === null) return undefined
  const value = (input as Record<string, unknown>)[key]
  return typeof value === 'string' ? value : undefined
}

function firstLine(text: string | undefined): string {
  return text?.split('\n', 1)[0]?.trim() ?? ''
}

function firstStringField(input: unknown): string {
  if (typeof input !== 'object' || input === null) return ''
  const value = Object.values(input).find((v): v is string => typeof v === 'string' && v !== '')
  return firstLine(value)
}

function pretty(input: unknown): CodeBlock[] {
  if (input === undefined || input === null) return []
  if (typeof input === 'object' && Object.keys(input).length === 0) return []
  return [{ text: JSON.stringify(input, null, 2) }]
}

function blocksOf(...blocks: (CodeBlock | undefined)[]): CodeBlock[] {
  return blocks.filter((b): b is CodeBlock => b !== undefined && b.text !== '')
}

function code(text: string | undefined, label?: string): CodeBlock | undefined {
  return text === undefined ? undefined : { label, text }
}

/**
 * Describe a tool call for its card. `input` may be partial or missing (while
 * its arguments stream in), so every field is optional here.
 */
export function toolView(name: string, input: unknown): ToolView {
  switch (name) {
    case 'Bash': {
      const command = field(input, 'command')
      return { summary: firstLine(command), monoSummary: true, blocks: blocksOf(code(command)) }
    }
    case 'Read': {
      const path = field(input, 'file_path') ?? ''
      const pages = field(input, 'pages')
      return { summary: pages ? `${path} · pages ${pages}` : path, monoSummary: true, blocks: [] }
    }
    case 'Write':
      return {
        summary: field(input, 'file_path') ?? '',
        monoSummary: true,
        blocks: blocksOf(code(field(input, 'content'))),
      }
    case 'Edit':
      return {
        summary: field(input, 'file_path') ?? '',
        monoSummary: true,
        blocks: blocksOf(
          code(field(input, 'old_string'), 'Replace'),
          code(field(input, 'new_string'), 'With'),
        ),
      }
    case 'NotebookEdit':
      return {
        summary: field(input, 'notebook_path') ?? '',
        monoSummary: true,
        blocks: blocksOf(code(field(input, 'new_source'))),
      }
    case 'Glob':
    case 'Grep': {
      const pattern = field(input, 'pattern') ?? ''
      const path = field(input, 'path')
      return { summary: path ? `${pattern} in ${path}` : pattern, monoSummary: true, blocks: [] }
    }
    case 'WebFetch':
      return { summary: field(input, 'url') ?? '', monoSummary: true, blocks: [] }
    case 'WebSearch':
      return { summary: field(input, 'query') ?? '', monoSummary: false, blocks: [] }
  }
  // Unknown tools: a `code` argument shows as code, anything else as JSON.
  const source = field(input, 'code')
  return {
    summary: firstStringField(input),
    monoSummary: false,
    blocks: source !== undefined ? blocksOf(code(source)) : pretty(input),
  }
}
