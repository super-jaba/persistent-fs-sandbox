import { queryOptions } from '@tanstack/react-query'

import { getConversation, listAllMessages } from './conversations'
import { listFiles } from './files'
import { queryKeys } from './queryKeys'
import { getTurn } from './turns'

export function conversationQuery(id: string) {
  return queryOptions({
    queryKey: queryKeys.conversation(id),
    queryFn: ({ signal }) => getConversation(id, signal),
  })
}

export function messagesQuery(conversationId: string) {
  return queryOptions({
    queryKey: queryKeys.messages(conversationId),
    queryFn: ({ signal }) => listAllMessages(conversationId, 0, signal),
  })
}

export function turnQuery(id: string) {
  return queryOptions({
    queryKey: queryKeys.turn(id),
    queryFn: ({ signal }) => getTurn(id, signal),
  })
}

export function filesQuery(workspaceId: string, path: string) {
  return queryOptions({
    queryKey: queryKeys.files(workspaceId, path),
    queryFn: ({ signal }) => listFiles(workspaceId, path, signal),
  })
}
