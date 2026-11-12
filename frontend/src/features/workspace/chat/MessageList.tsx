import type { ReactNode } from 'react'

import { ArrowDown } from '../../../lib/icons'
import { useStickToBottom } from '../../../lib/useStickToBottom'
import styles from './Chat.module.css'
import { AssistantText } from './items/AssistantText'
import { CompactDivider } from './items/CompactDivider'
import { OmittedNote } from './items/OmittedNote'
import { ToolCard } from './items/ToolCard'
import { UserMessage } from './items/UserMessage'
import type { ChatItem } from './model/types'

function renderItem(item: ChatItem) {
  switch (item.kind) {
    case 'user':
      return <UserMessage key={item.id} text={item.text} />
    case 'text':
      return <AssistantText key={item.id} text={item.text} streaming={item.streaming} />
    case 'tool':
      return <ToolCard key={item.id} item={item} />
    case 'compact':
      return <CompactDivider key={item.id} />
    case 'omitted':
      return <OmittedNote key={item.id} />
  }
}

export function MessageList({ items, children }: { items: ChatItem[]; children?: ReactNode }) {
  const { ref, onScroll, atBottom, scrollToBottom } = useStickToBottom<HTMLDivElement>(items)

  return (
    <div className={styles.scrollArea}>
      <div ref={ref} className={styles.scroller} onScroll={onScroll}>
        <div className={styles.items}>
          {items.map(renderItem)}
          {children}
        </div>
      </div>
      {!atBottom && (
        <button type="button" className={styles.jump} onClick={scrollToBottom}>
          <ArrowDown size={14} />
          Jump to latest
        </button>
      )}
    </div>
  )
}
