import { useLocation, useParams } from 'react-router'

import { WorkspacePage } from './WorkspacePage'

/** Router state that carries a page instance from /w/new to the /w/:id it created. */
export interface WorkspaceLocationState {
  instanceKey?: string
}

/**
 * /w/new and /w/:conversationId. The page is keyed so that opening another
 * workspace starts fresh, while the replace from /w/new to the id it just created
 * keeps the same instance and its uploads in flight.
 */
export function WorkspaceRoute() {
  const { conversationId = 'new' } = useParams()
  const location = useLocation()
  const carried = (location.state as WorkspaceLocationState | null)?.instanceKey
  const isNew = conversationId === 'new'
  const instanceKey = carried ?? (isNew ? `new:${location.key}` : conversationId)

  return (
    <WorkspacePage
      key={instanceKey}
      instanceKey={instanceKey}
      conversationId={isNew ? null : conversationId}
    />
  )
}
