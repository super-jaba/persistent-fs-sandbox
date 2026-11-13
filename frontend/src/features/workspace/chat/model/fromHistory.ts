import type { Message } from '../../../../api/types'
import type { ChatItem, ToolItem } from './types'

type Block = Record<string, unknown>

function isBlock(value: unknown): value is Block {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** The content of a transcript entry's `message`: a string or a list of blocks. */
function contentOf(data: Message['data']): string | Block[] {
  const message = data?.message
  if (!isBlock(message)) return []
  const { content } = message
  if (typeof content === 'string') return content
  return Array.isArray(content) ? content.filter(isBlock) : []
}

/** Text of a user message or tool result: text blocks joined, other blocks as a marker. */
function textOf(content: unknown): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content
    .filter(isBlock)
    .map((block) => {
      if (block.type === 'text' && typeof block.text === 'string') return block.text
      if (block.type === 'image') return '[image]'
      if (block.type === 'document') return '[document]'
      return ''
    })
    .filter(Boolean)
    .join('\n')
}

interface FromHistoryOptions {
  /** The turn still in progress: its tool calls without a result are still running. */
  activeTurnId?: string | null
}

/** The agent's own placeholder after an interrupted turn ("No response requested."). */
function isPlaceholder(data: Message['data']): boolean {
  const message = data?.message
  return isBlock(message) && message.model === '<synthetic>'
}

/**
 * Map saved transcript entries to chat items. Tool results attach to the tool call
 * with the same tool_use_id; compact summaries are hidden; entries too large to
 * return become an `omitted` line. A call is 'interrupted' when its turn failed before
 * it returned, or when the result the agent recorded on resuming says so; its result
 * text, written for the agent, is not kept.
 */
export function fromHistory(messages: Message[], options: FromHistoryOptions = {}): ChatItem[] {
  const items: ChatItem[] = []
  const tools = new Map<
    string,
    { item: ToolItem; turn: Pick<Message, 'turn_id' | 'turn_status'> }
  >()

  for (const message of messages) {
    if (message.kind === 'compact_summary') continue
    if (message.payload_omitted || !message.data) {
      items.push({ kind: 'omitted', id: `omitted:${message.seq}` })
      continue
    }
    const content = contentOf(message.data)

    switch (message.kind) {
      case 'user': {
        const text = textOf(content).trim()
        if (text) items.push({ kind: 'user', id: `user:${message.seq}`, text })
        break
      }
      case 'assistant': {
        if (isPlaceholder(message.data)) break
        if (typeof content === 'string') {
          if (content.trim()) items.push({ kind: 'text', id: `text:${message.seq}`, text: content })
          break
        }
        content.forEach((block, index) => {
          if (block.type === 'text' && typeof block.text === 'string' && block.text.trim()) {
            items.push({ kind: 'text', id: `text:${message.seq}:${index}`, text: block.text })
          } else if (block.type === 'tool_use' && typeof block.id === 'string') {
            const item: ToolItem = {
              kind: 'tool',
              id: block.id,
              name: typeof block.name === 'string' ? block.name : 'tool',
              input: block.input,
              inputJson: JSON.stringify(block.input ?? {}),
              status: 'running',
            }
            items.push(item)
            tools.set(block.id, { item, turn: message })
          }
        })
        break
      }
      case 'tool_result': {
        if (typeof content === 'string') break
        for (const block of content) {
          if (block.type !== 'tool_result' || typeof block.tool_use_id !== 'string') continue
          const tool = tools.get(block.tool_use_id)
          if (!tool) continue
          if (message.data.toolDenialKind === 'interrupted') {
            tool.item.status = 'interrupted'
            delete tool.item.result
            continue
          }
          tool.item.status = block.is_error === true ? 'error' : 'done'
          tool.item.result = textOf(block.content)
        }
        break
      }
      case 'compact_boundary':
        items.push({ kind: 'compact', id: `compact:${message.seq}` })
        break
    }
  }

  // A finished turn's tool call with no saved result: in a failed turn it never
  // returned; in a completed one its result was too large to list.
  for (const { item, turn } of tools.values()) {
    if (item.status !== 'running' || turn.turn_id === options.activeTurnId) continue
    item.status = turn.turn_status === 'failed' ? 'interrupted' : 'done'
  }
  return items
}
