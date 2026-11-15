import { useId, useState, type FormEvent, type KeyboardEvent, type ReactNode } from 'react'

import styles from './Chat.module.css'

// MAX_PROMPT_LENGTH in core.conversations.
export const MAX_PROMPT_LENGTH = 100_000

interface ComposerProps {
  /** Rejects when the message wasn't sent; the text is then kept. */
  onSend: (prompt: string) => Promise<void>
  /** While a turn runs: one turn at a time per conversation. */
  disabled?: boolean
  placeholder: string
  /** Shown under the box, e.g. why sending failed. */
  error?: string | null
  /** Shown above the box: the turn status bar. */
  status?: ReactNode
  /** Called on every edit that leaves text in the box, while it is enabled. */
  onTyping?: () => void
}

export function Composer({
  onSend,
  disabled = false,
  placeholder,
  error,
  status,
  onTyping,
}: ComposerProps) {
  const id = useId()
  const [prompt, setPrompt] = useState('')
  const [sending, setSending] = useState(false)
  const canSend = !disabled && !sending && prompt.trim() !== ''

  async function send() {
    if (!canSend) return
    setSending(true)
    try {
      await onSend(prompt)
      setPrompt('')
    } catch {
      // The caller shows why; keep the text so it can be sent again.
    } finally {
      setSending(false)
    }
  }

  function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void send()
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault()
      void send()
    }
  }

  return (
    <div className={styles.composerWrap}>
      {status}
      <form className={styles.composer} onSubmit={onSubmit}>
        <label htmlFor={id} className="visually-hidden">
          Message
        </label>
        <textarea
          id={id}
          className={styles.textarea}
          rows={disabled ? 2 : 3}
          maxLength={MAX_PROMPT_LENGTH}
          placeholder={placeholder}
          disabled={disabled}
          value={prompt}
          onChange={(event) => {
            setPrompt(event.target.value)
            if (!disabled && event.target.value.trim() !== '') onTyping?.()
          }}
          onKeyDown={onKeyDown}
        />
        <div className={styles.composerBar}>
          <span className={styles.composerHint}>
            {disabled ? '' : 'Enter to send · Shift+Enter for a new line'}
          </span>
          <button type="submit" className="btn-primary" disabled={!canSend}>
            {sending ? 'Sending…' : 'Send'}
          </button>
        </div>
      </form>
      {error && (
        <div role="alert" className={styles.composerError}>
          {error}
        </div>
      )}
    </div>
  )
}
