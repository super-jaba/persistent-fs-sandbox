import { memo, useId, useState } from 'react'

import { CheckIcon, ChevronDown, ChevronRight, ErrorIcon } from '../../../../lib/icons'
import { formatBytes } from '../../../../lib/format'
import styles from '../Chat.module.css'
import { toolView } from '../model/toolView'
import type { ToolItem } from '../model/types'

function StatusIcon({ status }: { status: ToolItem['status'] }) {
  switch (status) {
    case 'input':
    case 'running':
      return <span className="spinner" role="img" aria-label="Running" />
    case 'done':
      return <CheckIcon className={styles.ok} role="img" aria-label="Done" aria-hidden={false} />
    case 'error':
      return (
        <ErrorIcon className={styles.failed} role="img" aria-label="Failed" aria-hidden={false} />
      )
    case 'interrupted':
      return (
        <ErrorIcon
          className={styles.interrupted}
          role="img"
          aria-label="Interrupted"
          aria-hidden={false}
        />
      )
  }
}

/**
 * One tool call. Calls in progress are open so their input is visible as it
 * streams; finished ones collapse to the header and expand on click.
 */
export const ToolCard = memo(function ToolCard({ item }: { item: ToolItem }) {
  const bodyId = useId()
  const live = item.status === 'input' || item.status === 'running'
  const [toggled, setToggled] = useState<boolean | null>(null)
  const open = toggled ?? live
  const view = toolView(item.name, item.input)

  return (
    <div className={`${styles.tool} ${live ? styles.toolLive : ''}`}>
      <button
        type="button"
        className={styles.toolHeader}
        aria-expanded={open}
        aria-controls={bodyId}
        onClick={() => setToggled(!open)}
      >
        <StatusIcon status={item.status} />
        <span className={styles.toolName}>{item.name}</span>
        <span className={`${styles.toolSummary} ${view.monoSummary ? styles.mono : ''}`}>
          {view.summary}
        </span>
        {item.status === 'input' && (
          <span className={styles.toolMetaLive}>
            writing input · {formatBytes(item.inputJson.length)}
          </span>
        )}
        {item.status === 'error' && <span className={styles.toolMetaError}>error</span>}
        {item.status === 'interrupted' && (
          <span className={styles.toolMetaInterrupted}>interrupted</span>
        )}
        {open ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
      </button>
      {open && (
        <div id={bodyId} className={styles.toolBody}>
          {view.blocks.map((block, index) => (
            <div key={index}>
              {block.label && <div className={styles.codeLabel}>{block.label}</div>}
              <pre className={styles.code}>{block.text}</pre>
            </div>
          ))}
          {!live && <ToolResult item={item} />}
        </div>
      )}
    </div>
  )
})

function ToolResult({ item }: { item: ToolItem }) {
  if (item.status === 'interrupted') {
    return <div className={styles.resultEmpty}>The tool was interrupted.</div>
  }
  if (item.result === undefined) {
    return <div className={styles.resultEmpty}>No output saved.</div>
  }
  return (
    <div>
      <div className={styles.codeLabel}>
        {item.status === 'error' ? 'Error' : 'Output'}
        {item.truncated && <span className={styles.badge}>truncated</span>}
      </div>
      <pre className={styles.result}>{item.result || '(no output)'}</pre>
    </div>
  )
}
