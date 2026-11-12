import styles from '../Chat.module.css'

export function CompactDivider() {
  return (
    <div className={styles.divider} role="separator">
      <span>Context compacted · the agent continues from a summary</span>
    </div>
  )
}
