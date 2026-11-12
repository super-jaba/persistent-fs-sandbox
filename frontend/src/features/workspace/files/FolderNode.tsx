import { useQuery } from '@tanstack/react-query'

import { errorMessage } from '../../../api/client'
import { filesQuery } from '../../../api/queries'
import { ChevronDown, ChevronRight, FolderIcon } from '../../../lib/icons'
import styles from './FileBrowser.module.css'
import { FileRow } from './FileRow'
import { indent, joinPath } from './tree'

interface FolderContentsProps {
  workspaceId: string
  /** Folder to list, from the workspace root ('' is the root). */
  path: string
  depth: number
  expanded: ReadonlySet<string>
  onToggle: (path: string) => void
  changedSince: string | null
}

/** The entries of one folder; subfolders load when expanded. */
export function FolderContents({
  workspaceId,
  path,
  depth,
  expanded,
  onToggle,
  changedSince,
}: FolderContentsProps) {
  const listing = useQuery(filesQuery(workspaceId, path))

  if (listing.isPending) {
    return (
      <div className={styles.status} style={{ paddingLeft: indent(depth) }}>
        Loading…
      </div>
    )
  }
  if (listing.isError) {
    return (
      <div role="alert" className={styles.rowError} style={{ paddingLeft: indent(depth) }}>
        {errorMessage(listing.error)}{' '}
        <button type="button" className={styles.linkButton} onClick={() => listing.refetch()}>
          Retry
        </button>
      </div>
    )
  }
  if (listing.data.length === 0 && depth > 0) {
    return (
      <div className={styles.status} style={{ paddingLeft: indent(depth) }}>
        Empty
      </div>
    )
  }

  return (
    <ul className={styles.list}>
      {listing.data.map((entry) => {
        const entryPath = joinPath(path, entry.path)
        if (entry.kind === 'file') {
          return (
            <FileRow
              key={entryPath}
              workspaceId={workspaceId}
              path={entryPath}
              entry={entry}
              depth={depth}
              changed={
                changedSince !== null &&
                entry.modified_at !== null &&
                Date.parse(entry.modified_at) > Date.parse(changedSince)
              }
            />
          )
        }
        const open = expanded.has(entryPath)
        return (
          <li key={entryPath}>
            <button
              type="button"
              className={styles.folderRow}
              style={{ paddingLeft: indent(depth) }}
              aria-expanded={open}
              onClick={() => onToggle(entryPath)}
            >
              {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
              <FolderIcon className={styles.folderIcon} />
              <span className={styles.name}>{entry.path}</span>
            </button>
            {open && (
              <FolderContents
                workspaceId={workspaceId}
                path={entryPath}
                depth={depth + 1}
                expanded={expanded}
                onToggle={onToggle}
                changedSince={changedSince}
              />
            )}
          </li>
        )
      })}
    </ul>
  )
}
