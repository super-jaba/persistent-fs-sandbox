import { Link } from 'react-router'

import { Plus } from '../../lib/icons'
import styles from './WorkspacesPage.module.css'

export function NewWorkspaceCard() {
  return (
    <Link to="/w/new" className={styles.newCard}>
      <Plus size={28} strokeWidth={1.8} />
      <span className={styles.newTitle}>New workspace</span>
      <span className={styles.newHint}>Created on first upload or message</span>
    </Link>
  )
}
