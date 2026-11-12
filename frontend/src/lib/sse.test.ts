import { describe, expect, it } from 'vitest'

import { readSse, type SseMessage } from './sse'

function body(...chunks: string[]): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder()
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk))
      controller.close()
    },
  })
}

async function collect(stream: ReadableStream<Uint8Array>): Promise<SseMessage[]> {
  const messages: SseMessage[] = []
  for await (const message of readSse(stream)) messages.push(message)
  return messages
}

describe('readSse', () => {
  it('parses messages with ids and event names, skipping retry and comments', async () => {
    const messages = await collect(
      body(
        'retry: 1000\n\n',
        'id: 0-1\nevent: events\ndata: {"events":[]}\n\n',
        ': keep-alive\n\n',
        'id: 4-0\nevent: events\ndata: {"a":1}\n\n',
      ),
    )
    expect(messages).toEqual([
      { id: '0-1', event: 'events', data: '{"events":[]}' },
      { id: '4-0', event: 'events', data: '{"a":1}' },
    ])
  })

  it('reassembles lines split across chunks, including a split CRLF', async () => {
    const messages = await collect(body('id: 7', '-0\r', '\ndata: hel', 'lo\r\n\r', '\n'))
    expect(messages).toEqual([{ id: '7-0', event: 'message', data: 'hello' }])
  })

  it('joins multi-line data and handles CR-only line ends', async () => {
    const messages = await collect(body('data: one\rdata: two\r\rdata:three\n\n'))
    expect(messages.map((m) => m.data)).toEqual(['one\ntwo', 'three'])
  })

  it('drops a message that never got its blank line', async () => {
    expect(await collect(body('data: complete\n\ndata: cut off'))).toHaveLength(1)
  })

  it('decodes a multi-byte character split across chunks', async () => {
    const bytes = new TextEncoder().encode('data: ≈ ok\n\n')
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(bytes.slice(0, 7))
        controller.enqueue(bytes.slice(7))
        controller.close()
      },
    })
    expect((await collect(stream))[0]?.data).toBe('≈ ok')
  })
})
