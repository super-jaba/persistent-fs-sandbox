import { useId, useState, type FormEvent, type KeyboardEvent } from 'react'

import styles from './Chat.module.css'

// MAX_PROMPT_LENGTH in core.conversations.
export const MAX_PROMPT_LENGTH = 100_000

interface ComposerProps {
  /** Without it the composer can be typed in but not sent. */
  onSend?: (prompt: string) => Promise<void>
  disabled?: boolean
  placeholder: string
  /** Shown under the box, e.g. why sending failed. */
  error?: string | null
}

export function Composer({ onSend, disabled = false, placeholder, error }: ComposerProps) {
  const id = useId()
  const [prompt, setPrompt] = useState('')
  const [sending, setSending] = useState(false)
  const canSend = onSend !== undefined && !disabled && !sending && prompt.trim() !== ''

  async function send() {
    if (!canSend) return
    setSending(true)
    try {
      await onSend(prompt)
      setPrompt('')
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

  const hint =
    onSend === undefined
      ? "Sending messages isn't connected yet."
      : 'Enter to send · Shift+Enter for a new line'

  return (
    <div className={styles.composerWrap}>
      <form className={styles.composer} onSubmit={onSubmit}>
        <label htmlFor={id} className="visually-hidden">
          Message
        </label>
        <textarea
          id={id}
          className={styles.textarea}
          rows={3}
          maxLength={MAX_PROMPT_LENGTH}
          placeholder={placeholder}
          disabled={disabled}
          value={prompt}
          onChange={(event) => setPrompt(event.target.value)}
          onKeyDown={onKeyDown}
        />
        <div className={styles.composerBar}>
          <span className={styles.composerHint}>{hint}</span>
          <button type="submit" className="btn-primary" disabled={!canSend}>
            Send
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
