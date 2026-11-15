import { request } from './client'
import type { Conversation, Message } from './types'

/** Most entries one messages request returns. */
export const MESSAGES_PAGE_SIZE = 500

/** Create a conversation with its own empty workspace. */
export function createConversation(): Promise<Conversation> {
  return request('/conversations', { method: 'POST' })
}

export function getConversation(id: string, signal?: AbortSignal): Promise<Conversation> {
  return request(`/conversations/${encodeURIComponent(id)}`, { signal })
}

/** Hint that a message is coming, so its turn starts sooner. */
export function prewarmConversation(id: string): Promise<void> {
  return request(`/conversations/${encodeURIComponent(id)}/prewarm`, { method: 'POST' })
}

/** One page of history after `afterSeq`, oldest first. */
export function listMessages(id: string, afterSeq = 0, signal?: AbortSignal): Promise<Message[]> {
  return request(`/conversations/${encodeURIComponent(id)}/messages`, {
    query: { after_seq: afterSeq, limit: MESSAGES_PAGE_SIZE },
    signal,
  })
}

/** Every saved entry after `afterSeq`, following pages until a short one. */
export async function listAllMessages(
  id: string,
  afterSeq = 0,
  signal?: AbortSignal,
): Promise<Message[]> {
  const all: Message[] = []
  let cursor = afterSeq
  for (;;) {
    const page = await listMessages(id, cursor, signal)
    all.push(...page)
    const last = page.at(-1)
    if (page.length < MESSAGES_PAGE_SIZE || !last) return all
    cursor = last.seq
  }
}
