import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '../../../api/client'
import type { TurnEvent } from '../../../api/events'
import { followTurn, type Connection } from './followTurn'

// A plain function rather than vi.fn: Vitest 5 fails a test whose vi.fn threw
// when a hook has touched the mock, even though the code under test caught it.
type Open = (id: string, lastEventId: string | null) => Promise<Response>
let open: Open
const calls: [string, string | null][] = []
vi.mock('../../../api/turns', () => ({
  openTurnEvents: (id: string, lastEventId: string | null) => {
    calls.push([id, lastEventId])
    return open(id, lastEventId)
  },
}))

/** Answer each connection in turn with these, then keep failing. */
function respond(...answers: (Response | Error)[]) {
  open = async () => {
    const answer = answers.shift() ?? new TypeError('Failed to fetch')
    if (answer instanceof Error) throw answer
    return answer
  }
}

/** One SSE response; a message without an id (liveness) has no `id:` line. */
function sse(...messages: { id?: string; events: TurnEvent[] }[]): Response {
  const text = messages
    .map(
      (m) =>
        `${m.id ? `id: ${m.id}\n` : ''}event: events\ndata: ${JSON.stringify({ events: m.events })}\n\n`,
    )
    .join('')
  return new Response(text, { headers: { 'Content-Type': 'text/event-stream' } })
}

const text = (seq: number): TurnEvent => ({ seq, type: 'text_delta', text: `t${seq}` })
const done: TurnEvent = { seq: 0, type: 'turn_status', status: 'completed' }
const fast = { backoffMs: [0, 0, 0], pollMs: 0 }

function callbacks(pollStatuses: ('running' | 'completed')[] = []) {
  const events: TurnEvent[] = []
  const connections: Connection[] = []
  const polls: string[] = []
  return {
    events,
    connections,
    polls,
    value: {
      onEvents: (batch: TurnEvent[]) => events.push(...batch),
      onConnection: (c: Connection) => connections.push(c),
      poll: async () => {
        const status = pollStatuses.shift() ?? 'completed'
        polls.push(status)
        return status
      },
    },
  }
}

describe('followTurn', () => {
  beforeEach(() => {
    calls.length = 0
  })

  it('resumes after a clean close with Last-Event-ID and stops on the final status', async () => {
    respond(
      sse({ id: '1-0', events: [text(0)] }),
      sse({ id: '2-0', events: [text(1)] }, { id: '9-1', events: [done] }),
    )
    const cb = callbacks()

    const outcome = await followTurn('turn', new AbortController().signal, cb.value, fast)

    expect(outcome).toBe('finished')
    expect(calls).toEqual([
      ['turn', null],
      ['turn', '1-0'],
    ])
    expect(cb.events).toEqual([text(0), text(1), done])
    expect(cb.polls).toEqual([])
  })

  it('follows a stopping turn to its end, resuming after the last message with an id', async () => {
    const quiet: TurnEvent = { seq: 0, type: 'liveness', responsive: false }
    const stopping: TurnEvent = { seq: 0, type: 'turn_status', status: 'stopping' }
    const failed: TurnEvent = { seq: 0, type: 'turn_status', status: 'failed' }
    respond(
      sse({ id: '1-0', events: [text(0)] }, { events: [quiet] }),
      sse({ id: '9-1', events: [stopping] }, { id: '9-2', events: [failed] }),
    )
    const cb = callbacks()

    const outcome = await followTurn('turn', new AbortController().signal, cb.value, fast)

    expect(outcome).toBe('finished')
    expect(calls).toEqual([
      ['turn', null],
      ['turn', '1-0'],
    ])
    expect(cb.events).toEqual([text(0), quiet, stopping, failed])
  })

  it('polls the turn after three failed connections in a row', async () => {
    respond()
    const cb = callbacks(['running', 'completed'])

    const outcome = await followTurn('turn', new AbortController().signal, cb.value, fast)

    expect(outcome).toBe('finished')
    expect(calls).toHaveLength(3)
    expect(cb.polls).toEqual(['running', 'completed'])
    expect(cb.connections).toEqual(['connecting', 'reconnecting', 'reconnecting', 'polling'])
  })

  it('polls at once when the stream route answers 404', async () => {
    respond(new ApiError(404, 'Not Found'))
    const cb = callbacks()
    expect(await followTurn('turn', new AbortController().signal, cb.value, fast)).toBe('finished')
    expect(calls).toHaveLength(1)
  })

  it('treats a stream that closes at once without messages as a failure', async () => {
    respond(new Response('retry: 1000\n\n'), new Response(''), new Response(''))
    const cb = callbacks()
    await followTurn('turn', new AbortController().signal, cb.value, fast)
    expect(calls).toHaveLength(3)
    expect(cb.polls).toEqual(['completed'])
  })

  it('gives up on a 403 and stops when aborted', async () => {
    respond(new ApiError(403, 'Forbidden'))
    expect(await followTurn('turn', new AbortController().signal, callbacks().value, fast)).toBe(
      'gone',
    )

    const controller = new AbortController()
    controller.abort()
    expect(await followTurn('turn', controller.signal, callbacks().value, fast)).toBe('aborted')
  })
})
