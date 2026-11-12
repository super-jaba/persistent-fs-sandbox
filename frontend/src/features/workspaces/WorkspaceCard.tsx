import { Link } from 'react-router'

import type { Workspace } from '../../api/types'
import { formatRelativeDay, shortWorkspaceId } from '../../lib/format'
import styles from './WorkspacesPage.module.css'

/**
 * The list response has only ids and created_at today. The optional fields fill
 * in once the API returns them.
 */
export type WorkspaceCardData = Workspace & {
  title?: string | null
  files_summary?: string | null
  last_activity_at?: string | null
  has_active_turn?: boolean
}

export function WorkspaceCard({ workspace }: { workspace: WorkspaceCardData }) {
  const when = workspace.last_activity_at
    ? `Active ${formatRelativeDay(workspace.last_activity_at)}`
    : `Created ${formatRelativeDay(workspace.created_at)}`
  return (
    <Link to={`/w/${workspace.conversation_id}`} className={styles.card}>
      <div className={styles.cardTop}>
        <span className={styles.cardId}>{shortWorkspaceId(workspace.id)}</span>
        {workspace.has_active_turn && (
          <span className={styles.running}>
            <span className={styles.dot} />
            Running
          </span>
        )}
      </div>
      <div className={styles.cardTitle}>{workspace.title || 'Untitled workspace'}</div>
      <div className={styles.cardFiles}>{workspace.files_summary}</div>
      <div className={styles.cardWhen}>{when}</div>
    </Link>
  )
}
