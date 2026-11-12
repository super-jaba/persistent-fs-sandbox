import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'
import { useNavigate } from 'react-router'

import { createConversation } from '../../api/conversations'
import { conversationQuery } from '../../api/queries'
import { queryKeys } from '../../api/queryKeys'
import type { Conversation } from '../../api/types'
import type { WorkspaceLocationState } from './WorkspaceRoute'

/**
 * Returns `ensure()`, which resolves to the page's conversation, creating it on
 * first use when the page is /w/new. Concurrent calls share one creation, so a
 * drop and a send at the same moment make one conversation. On creation the URL
 * becomes /w/{id} without remounting the page.
 */
export function useEnsureConversation(
  conversationId: string | null,
  instanceKey: string,
): () => Promise<Conversation> {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const creating = useRef<Promise<Conversation> | null>(null)

  return useCallback(() => {
    if (conversationId) return queryClient.ensureQueryData(conversationQuery(conversationId))
    creating.current ??= createConversation().then(
      (conversation) => {
        queryClient.setQueryData(queryKeys.conversation(conversation.id), conversation)
        void queryClient.invalidateQueries({ queryKey: queryKeys.workspaces })
        const state: WorkspaceLocationState = { instanceKey }
        navigate(`/w/${conversation.id}`, { replace: true, state })
        return conversation
      },
      (error: unknown) => {
        creating.current = null
        throw error
      },
    )
    return creating.current
  }, [conversationId, instanceKey, navigate, queryClient])
}
