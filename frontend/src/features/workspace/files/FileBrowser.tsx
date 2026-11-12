import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useRef, useState } from 'react'

import { filesQuery } from '../../../api/queries'
import { queryKeys } from '../../../api/queryKeys'
import { CloseIcon, FileIcon, RefreshIcon, UploadIcon } from '../../../lib/icons'
import { DropZone } from './DropZone'
import styles from './FileBrowser.module.css'
import { FolderContents } from './FolderNode'
import { UPLOAD_FOLDER, useUpload, type PendingUpload } from './useUpload'

interface FileBrowserProps {
  /** Null until the conversation exists (/w/new). */
  workspaceId: string | null
  /** Creates the workspace if needed and resolves to its id. */
  ensureWorkspace: () => Promise<string>
  loading: boolean
  /** Files modified after this (the current or last turn's start) are marked CHANGED. */
  changedSince: string | null
}

export function FileBrowser({
  workspaceId,
  ensureWorkspace,
  loading,
  changedSince,
}: FileBrowserProps) {
  const queryClient = useQueryClient()
  const inputRef = useRef<HTMLInputElement>(null)
  const [expanded, setExpanded] = useState<ReadonlySet<string>>(() => new Set([UPLOAD_FOLDER]))
  const { uploads, upload, dismiss } = useUpload(workspaceId, ensureWorkspace)
  const root = useQuery({
    ...filesQuery(workspaceId ?? '', ''),
    enabled: workspaceId !== null,
  })

  const toggle = useCallback((path: string) => {
    setExpanded((current) => {
      const next = new Set(current)
      if (!next.delete(path)) next.add(path)
      return next
    })
  }, [])

  const onFiles = useCallback(
    (files: File[]) => {
      // Show the folder the files land in.
      setExpanded((current) =>
        current.has(UPLOAD_FOLDER) ? current : new Set(current).add(UPLOAD_FOLDER),
      )
      void upload(files)
    },
    [upload],
  )

  const empty =
    !loading && uploads.length === 0 && (workspaceId === null || root.data?.length === 0)

  return (
    <DropZone onFiles={onFiles} className={styles.browser} activeClassName={styles.dragging}>
      <aside className={styles.inner} aria-label="Files">
        <div className={styles.toolbar}>
          <h2 className={styles.heading}>Files</h2>
          <div className={styles.actions}>
            {workspaceId && (
              <button
                type="button"
                className="btn btn-icon"
                aria-label="Refresh files"
                title="Refresh"
                onClick={() =>
                  void queryClient.invalidateQueries({ queryKey: queryKeys.files(workspaceId) })
                }
              >
                <RefreshIcon size={14} />
              </button>
            )}
            <button type="button" className="btn" onClick={() => inputRef.current?.click()}>
              <UploadIcon size={14} />
              Upload
            </button>
            <input
              ref={inputRef}
              type="file"
              multiple
              hidden
              onChange={(event) => {
                onFiles(Array.from(event.target.files ?? []))
                event.target.value = ''
              }}
            />
          </div>
        </div>

        {empty ? (
          <div className={styles.emptyDrop}>
            <FileIcon size={28} className={styles.emptyIcon} />
            <div className={styles.emptyTitle}>Drop PDF, DOCX, XLSX, CSV or images</div>
            <div className={styles.emptyHint}>
              Files go to {UPLOAD_FOLDER}/.
              {workspaceId === null && ' The workspace is created when the first file lands.'}
            </div>
          </div>
        ) : (
          <>
            <div className={styles.tree}>
              {workspaceId && (
                <FolderContents
                  workspaceId={workspaceId}
                  path=""
                  depth={0}
                  expanded={expanded}
                  onToggle={toggle}
                  changedSince={changedSince}
                />
              )}
              {loading && <div className={styles.status}>Loading…</div>}
              {uploads.length > 0 && <UploadList uploads={uploads} onDismiss={dismiss} />}
            </div>
            <div className={styles.dropHint}>Drop files here to upload into {UPLOAD_FOLDER}/</div>
          </>
        )}
      </aside>
    </DropZone>
  )
}

function UploadList({
  uploads,
  onDismiss,
}: {
  uploads: PendingUpload[]
  onDismiss: (id: string) => void
}) {
  return (
    <ul className={styles.list} aria-label="Uploads">
      {uploads.map((u) => (
        <li key={u.id} className={styles.uploadRow}>
          <span className={styles.name} title={u.path}>
            {u.name}
          </span>
          {u.status === 'failed' ? (
            <>
              <span className={styles.uploadError} title={u.error}>
                failed
              </span>
              <button
                type="button"
                className={styles.rowButton}
                aria-label={`Dismiss ${u.name}`}
                onClick={() => onDismiss(u.id)}
              >
                <CloseIcon size={14} />
              </button>
            </>
          ) : (
            <span className={styles.size}>
              {u.status === 'queued' ? 'queued' : `uploading ${Math.round(u.progress * 100)}%`}
            </span>
          )}
        </li>
      ))}
    </ul>
  )
}
