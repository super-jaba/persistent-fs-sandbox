import { memo } from 'react'
import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'

import styles from '../Chat.module.css'

const remarkPlugins = [remarkGfm]

export const AssistantText = memo(function AssistantText({
  text,
  streaming = false,
}: {
  text: string
  streaming?: boolean
}) {
  return (
    <div className={styles.assistant}>
      <Markdown remarkPlugins={remarkPlugins}>{text}</Markdown>
      {streaming && <span className={styles.caret} aria-hidden="true" />}
    </div>
  )
})
