import type { Message, Turn } from '../../../../api/types'
import { fromHistory } from './fromHistory'
import type { LiveState } from './liveReducer'
import type { ChatItem } from './types'

/**
 * Everything to render: saved history, plus the active turn.
 *
 * The live stream replays the active turn from its start, so the active turn's
 * saved entries are left out in favour of its prompt and live items. When the
 * stream can't be trusted to be complete (`useLive` false: a gap, or polling),
 * the active turn's saved entries are shown instead.
 */
export function conversationItems(
  messages: Message[],
  activeTurn: Turn | null,
  live: LiveState | null,
  useLive: boolean,
): ChatItem[] {
  if (!activeTurn) return fromHistory(messages)

  const earlier = messages.filter((m) => m.turn_id !== activeTurn.id)
  const prompt: ChatItem = { kind: 'user', id: `prompt:${activeTurn.id}`, text: activeTurn.prompt }
  let current: ChatItem[]
  if (useLive) {
    current = live?.items ?? []
  } else {
    // The turn's saved user entry is the prompt, already shown.
    const saved = messages.filter((m) => m.turn_id === activeTurn.id && m.kind !== 'user')
    current = fromHistory(saved, { activeTurnId: activeTurn.id })
  }
  return [...fromHistory(earlier), prompt, ...current]
}
