import { useRef, useState, type DragEvent, type ReactNode } from 'react'

function hasFiles(event: DragEvent): boolean {
  return Array.from(event.dataTransfer.types).includes('Files')
}

interface DropZoneProps {
  onFiles: (files: File[]) => void
  className?: string
  activeClassName?: string
  children: ReactNode
}

/** A region that accepts dropped files; `activeClassName` applies while files hover over it. */
export function DropZone({ onFiles, className, activeClassName, children }: DropZoneProps) {
  const [active, setActive] = useState(false)
  // dragenter/dragleave fire for every child; count them to know when the drag really left.
  const depth = useRef(0)

  return (
    <div
      className={[className, active ? activeClassName : undefined].filter(Boolean).join(' ')}
      onDragEnter={(event) => {
        if (!hasFiles(event)) return
        event.preventDefault()
        depth.current += 1
        setActive(true)
      }}
      onDragOver={(event) => {
        if (!hasFiles(event)) return
        event.preventDefault()
        event.dataTransfer.dropEffect = 'copy'
      }}
      onDragLeave={(event) => {
        if (!hasFiles(event)) return
        depth.current = Math.max(0, depth.current - 1)
        if (depth.current === 0) setActive(false)
      }}
      onDrop={(event) => {
        if (!hasFiles(event)) return
        event.preventDefault()
        depth.current = 0
        setActive(false)
        onFiles(Array.from(event.dataTransfer.files))
      }}
    >
      {children}
    </div>
  )
}
