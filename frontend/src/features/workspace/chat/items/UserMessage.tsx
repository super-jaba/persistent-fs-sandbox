import styles from '../Chat.module.css'

export function UserMessage({ text }: { text: string }) {
  return <div className={styles.user}>{text}</div>
}
