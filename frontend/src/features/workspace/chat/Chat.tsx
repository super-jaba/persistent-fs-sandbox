import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'

import { errorMessage } from '../../../api/client'
import { messagesQuery } from '../../../api/queries'
import type { Conversation } from '../../../api/types'
import styles from './Chat.module.css'
import { Composer } from './Composer'
import { MessageList } from './MessageList'
import { fromHistory } from './model/fromHistory'

interface ChatProps {
  /** Null on /w/new and while the conversation loads. */
  conversation: Conversation | null
  isNew: boolean
}

/** The conversation's saved history and the composer. */
export function Chat({ conversation, isNew }: ChatProps) {
  const history = useQuery({
    ...messagesQuery(conversation?.id ?? ''),
    enabled: conversation !== null,
  })
  const activeTurnId = conversation?.active_turn?.id ?? null
  const items = useMemo(
    () => (history.data ? fromHistory(history.data, { activeTurnId }) : []),
    [history.data, activeTurnId],
  )

  const loading = !isNew && (conversation === null || history.isPending)
  const showIntro = !loading && !history.isError && items.length === 0

  return (
    <section className={styles.chat} aria-label="Conversation">
      {showIntro ? (
        <div className={styles.intro}>
          <h1 className={styles.introTitle}>What should the agent work on?</h1>
          <p className={styles.introText}>
            Upload a file on the left, then refer to it by path. The agent can run Bash and Python
            against everything in this workspace.
          </p>
        </div>
      ) : (
        <MessageList items={items}>
          {loading && <div className={styles.status}>Loading conversation…</div>}
          {history.isError && (
            <div role="alert" className={styles.error}>
              Couldn't load the conversation: {errorMessage(history.error)}{' '}
              <button type="button" className="btn" onClick={() => history.refetch()}>
                Try again
              </button>
            </div>
          )}
        </MessageList>
      )}
      <Composer
        placeholder={
          items.length === 0
            ? 'e.g. Read uploads/report.pdf and build an Excel workbook with one sheet per table'
            : 'Message the agent'
        }
      />
    </section>
  )
}
