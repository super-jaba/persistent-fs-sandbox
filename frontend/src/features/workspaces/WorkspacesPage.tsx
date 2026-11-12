import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router'

import { errorMessage } from '../../api/client'
import { queryKeys } from '../../api/queryKeys'
import { listWorkspaces } from '../../api/workspaces'
import { useAuth } from '../../auth/authContext'
import { useMe } from '../../auth/useMe'
import header from '../../components/Header.module.css'
import { NewWorkspaceCard } from './NewWorkspaceCard'
import { WorkspaceCard } from './WorkspaceCard'
import styles from './WorkspacesPage.module.css'

export function WorkspacesPage() {
  const { signOut } = useAuth()
  const navigate = useNavigate()
  const me = useMe()
  const workspaces = useQuery({
    queryKey: queryKeys.workspaces,
    queryFn: ({ signal }) => listWorkspaces(signal),
  })

  function onSignOut() {
    signOut()
    navigate('/sign-in', { replace: true })
  }

  return (
    <div className={styles.page}>
      <header className={header.header}>
        <div className={header.brand}>agent workspace</div>
        <div className={header.spacer} />
        <div className={header.user}>
          {me.data && <span>{me.data.username}</span>}
          <button type="button" className="btn" onClick={onSignOut}>
            Sign out
          </button>
        </div>
      </header>
      <main className={styles.main}>
        <div className={styles.heading}>
          <h1 className={styles.title}>Workspaces</h1>
          <span className={styles.subtitle}>
            Newest first · each has its own files and conversation
          </span>
        </div>
        {workspaces.isError && (
          <div role="alert" className={styles.error}>
            Couldn't load workspaces: {errorMessage(workspaces.error)}{' '}
            <button type="button" className="btn" onClick={() => workspaces.refetch()}>
              Try again
            </button>
          </div>
        )}
        <div className={styles.grid}>
          <NewWorkspaceCard />
          {workspaces.isPending &&
            Array.from({ length: 3 }, (_, i) => (
              <div key={i} className={styles.placeholder} aria-hidden="true" />
            ))}
          {workspaces.data?.map((workspace) => (
            <WorkspaceCard key={workspace.id} workspace={workspace} />
          ))}
        </div>
        {workspaces.data?.length === 0 && (
          <p className={styles.empty}>
            No workspaces yet. Start one, upload a file and ask the agent to work on it.
          </p>
        )}
      </main>
    </div>
  )
}
