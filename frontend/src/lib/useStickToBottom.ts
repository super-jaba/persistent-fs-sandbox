import { useCallback, useLayoutEffect, useRef, useState } from 'react'

// Within this distance of the bottom, new content keeps the view pinned there.
const STICK_THRESHOLD_PX = 80

/**
 * Follow new content at the bottom of a scroll container, but only while the
 * user is already near the bottom. `contentVersion` changes whenever content is
 * added.
 */
export function useStickToBottom<T extends HTMLElement>(contentVersion: unknown) {
  const ref = useRef<T>(null)
  const pinned = useRef(true)
  const [atBottom, setAtBottom] = useState(true)

  const onScroll = useCallback(() => {
    const el = ref.current
    if (!el) return
    const near = el.scrollHeight - el.scrollTop - el.clientHeight <= STICK_THRESHOLD_PX
    pinned.current = near
    setAtBottom(near)
  }, [])

  useLayoutEffect(() => {
    const el = ref.current
    if (el && pinned.current) el.scrollTop = el.scrollHeight
  }, [contentVersion])

  const scrollToBottom = useCallback(() => {
    const el = ref.current
    if (!el) return
    pinned.current = true
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' })
  }, [])

  return { ref, onScroll, atBottom, scrollToBottom }
}
