import { useState } from 'react'

import { errorMessage } from '../../../api/client'
import type { FileEntry } from '../../../api/types'
import { formatBytes } from '../../../lib/format'
import { DownloadIcon } from '../../../lib/icons'
import { downloadFile } from './download'
import styles from './FileBrowser.module.css'
import { indent } from './tree'

interface FileRowProps {
  workspaceId: string
  /** Full path from the workspace root. */
  path: string
  entry: FileEntry
  depth: number
  /** Modified during the current or last turn. */
  changed: boolean
}

export function FileRow({ workspaceId, path, entry, depth, changed }: FileRowProps) {
  const [downloading, setDownloading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function onDownload() {
    setDownloading(true)
    setError(null)
    try {
      await downloadFile(workspaceId, path, entry.size)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setDownloading(false)
    }
  }

  return (
    <li>
      <div
        className={`${styles.fileRow} ${changed ? styles.changed : ''}`}
        style={{ paddingLeft: indent(depth) }}
      >
        <span className={styles.name} title={path}>
          {entry.path}
        </span>
        {changed && (
          <span className={styles.changedBadge} title="Changed by the agent in the latest turn">
            CHANGED
          </span>
        )}
        {entry.size !== null && <span className={styles.size}>{formatBytes(entry.size)}</span>}
        <button
          type="button"
          className={styles.rowButton}
          aria-label={`Download ${entry.path}`}
          title="Download"
          disabled={downloading}
          onClick={onDownload}
        >
          {downloading ? <span className="spinner" /> : <DownloadIcon size={14} />}
        </button>
      </div>
      {error && (
        <div role="alert" className={styles.rowError} style={{ paddingLeft: indent(depth) }}>
          {error}
        </div>
      )}
    </li>
  )
}
