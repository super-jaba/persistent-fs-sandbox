import { errorMessage } from '../../../api/client'
import styles from './Chat.module.css'
import { Composer } from './Composer'
import { MessageList } from './MessageList'
import { TurnStatusBar } from './TurnStatusBar'
import type { ConversationState } from './useConversation'

interface ChatProps {
  chat: ConversationState
  /** The conversation itself is still loading. */
  loading: boolean
}

/** The conversation: history and the live turn, the turn status and the composer. */
export function Chat({ chat, loading: conversationLoading }: ChatProps) {
  const { history, items, activeTurn, summary, send, sendError, stop, continueTurn, prewarm } = chat
  const loading = conversationLoading || (history.isPending && history.fetchStatus !== 'idle')
  const showIntro = !loading && !history.isError && items.length === 0
  // From the live status, so a finished turn frees the composer even before the
  // conversation is refetched.
  const busy =
    activeTurn !== null &&
    (summary?.status === 'starting' ||
      summary?.status === 'running' ||
      summary?.status === 'stopping')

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
        onSend={send}
        onTyping={prewarm}
        disabled={busy}
        error={sendError}
        status={
          summary && (
            <TurnStatusBar
              summary={summary}
              onStop={() => void stop()}
              onContinue={() => void continueTurn()}
            />
          )
        }
        placeholder={
          busy
            ? 'The agent is working. You can type your next message once it finishes.'
            : items.length === 0
              ? 'e.g. Read uploads/report.pdf and build an Excel workbook with one sheet per table'
              : 'Message the agent'
        }
      />
    </section>
  )
}
