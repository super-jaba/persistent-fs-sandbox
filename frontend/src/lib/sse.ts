/** One server-sent event message. */
export interface SseMessage {
  /** The `id:` of this message, if it had one. */
  id?: string
  /** The `event:` name; 'message' when absent. */
  event: string
  data: string
}

/**
 * Parse a text/event-stream body into messages, as the HTML spec describes:
 * lines end in LF, CR or CRLF; a blank line dispatches; `:` lines are comments;
 * `retry:` is ignored (the caller owns reconnecting).
 */
export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseMessage> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  let data: string[] = []
  let event = ''
  let id: string | undefined

  // A CR at the very end may be the first half of a CRLF split across chunks.
  const lineEnd = /\r\n|\r(?!$)|\n/

  try {
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      let match: RegExpExecArray | null
      while ((match = lineEnd.exec(buffer)) !== null) {
        const line = buffer.slice(0, match.index)
        buffer = buffer.slice(match.index + match[0].length)

        if (line === '') {
          if (data.length > 0) yield { id, event: event || 'message', data: data.join('\n') }
          data = []
          event = ''
          id = undefined
          continue
        }
        if (line.startsWith(':')) continue
        const colon = line.indexOf(':')
        const field = colon === -1 ? line : line.slice(0, colon)
        let fieldValue = colon === -1 ? '' : line.slice(colon + 1)
        if (fieldValue.startsWith(' ')) fieldValue = fieldValue.slice(1)
        if (field === 'data') data.push(fieldValue)
        else if (field === 'event') event = fieldValue
        else if (field === 'id' && !fieldValue.includes('\0')) id = fieldValue
      }
    }
  } finally {
    // Closes the connection when the consumer stops early.
    await reader.cancel().catch(() => {})
  }
}
