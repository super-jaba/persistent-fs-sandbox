import { request } from './client'
import type { Workspace } from './types'

/** The current user's workspaces, newest first. */
export function listWorkspaces(signal?: AbortSignal): Promise<Workspace[]> {
  return request('/workspaces', { signal })
}
