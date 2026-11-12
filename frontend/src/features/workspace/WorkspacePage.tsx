import { useQuery } from '@tanstack/react-query'
import { useCallback } from 'react'
import { Link } from 'react-router'

import { ApiError, errorMessage } from '../../api/client'
import { conversationQuery } from '../../api/queries'
import header from '../../components/Header.module.css'
import { ChevronLeft } from '../../lib/icons'
import { shortWorkspaceId } from '../../lib/format'
import { Chat } from './chat/Chat'
import { useConversation } from './chat/useConversation'
import { FileBrowser } from './files/FileBrowser'
import { useEnsureConversation } from './useEnsureConversation'
import styles from './WorkspacePage.module.css'

interface WorkspacePageProps {
  /** Null on /w/new, until the first upload or message creates the conversation. */
  conversationId: string | null
  instanceKey: string
}

export function WorkspacePage({ conversationId, instanceKey }: WorkspacePageProps) {
  const conversation = useQuery({
    ...conversationQuery(conversationId ?? ''),
    enabled: conversationId !== null,
  })
  const ensureConversation = useEnsureConversation(conversationId, instanceKey)
  const ensureWorkspace = useCallback(
    async () => (await ensureConversation()).workspace_id,
    [ensureConversation],
  )

  const chat = useConversation({ conversation: conversation.data ?? null, ensureConversation })

  const workspaceId = conversation.data?.workspace_id ?? null
  const notFound =
    conversation.error instanceof ApiError && [404, 422].includes(conversation.error.status)
  // Named after its first message, until the API has titles.
  const firstMessage = chat.items.find((item) => item.kind === 'user')
  const title = firstMessage?.kind === 'user' ? firstMessage.text.split('\n', 1)[0] : undefined

  return (
    <div className={styles.page}>
      <header className={header.header}>
        <Link to="/" className={header.back}>
          <ChevronLeft />
          Workspaces
        </Link>
        <span className={header.separator}>/</span>
        {conversationId === null ? (
          <>
            <span className={header.title}>New workspace</span>
            <span className={header.pill}>not created yet</span>
          </>
        ) : (
          <>
            <span className={header.title} title={title}>
              {title || 'Untitled workspace'}
            </span>
            {workspaceId && <span className={header.mono}>{shortWorkspaceId(workspaceId)}</span>}
          </>
        )}
      </header>

      {notFound ? (
        <main className={styles.message}>
          <h1>Workspace not found</h1>
          <p>It may have been deleted, or it belongs to another account.</p>
          <Link to="/">Back to workspaces</Link>
        </main>
      ) : conversation.isError ? (
        <main className={styles.message} role="alert">
          <h1>Couldn't open this workspace</h1>
          <p>{errorMessage(conversation.error)}</p>
          <button type="button" className="btn" onClick={() => conversation.refetch()}>
            Try again
          </button>
        </main>
      ) : (
        <div className={styles.body}>
          <FileBrowser
            workspaceId={workspaceId}
            ensureWorkspace={ensureWorkspace}
            loading={conversationId !== null && conversation.isPending}
            changedSince={chat.changedSince}
          />
          <Chat chat={chat} loading={conversationId !== null && conversation.isPending} />
        </div>
      )}
    </div>
  )
}
