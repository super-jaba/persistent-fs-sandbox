import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'

import { errorMessage } from '../../../api/client'
import { getUploadUrl, putSignedUrl } from '../../../api/files'
import { filesQuery } from '../../../api/queries'
import { queryKeys } from '../../../api/queryKeys'

/** Folder every upload goes into. */
export const UPLOAD_FOLDER = 'uploads'
const MAX_PARALLEL = 3

export interface PendingUpload {
  id: string
  name: string
  path: string
  /** 0..1 */
  progress: number
  status: 'queued' | 'uploading' | 'failed'
  error?: string
}

interface Job {
  id: string
  path: string
  file: File
}

/**
 * Uploads files into uploads/, at most three at a time, with progress. Asks before
 * replacing a file that is already there (the API replaces silently). Uploads in
 * flight are aborted when the page unmounts.
 */
export function useUpload(workspaceId: string | null, ensureWorkspace: () => Promise<string>) {
  const queryClient = useQueryClient()
  const [uploads, setUploads] = useState<PendingUpload[]>([])
  const pendingPaths = useRef(new Set<string>())
  const queue = useRef<Job[]>([])
  const active = useRef(0)
  const controllers = useRef(new Set<AbortController>())
  const ensureRef = useRef(ensureWorkspace)
  useEffect(() => {
    ensureRef.current = ensureWorkspace
  }, [ensureWorkspace])

  useEffect(() => {
    const running = controllers.current
    return () => running.forEach((controller) => controller.abort())
  }, [])

  const patch = useCallback((id: string, change: Partial<PendingUpload>) => {
    setUploads((list) => list.map((u) => (u.id === id ? { ...u, ...change } : u)))
  }, [])

  const run = useCallback(
    async (job: Job) => {
      const controller = new AbortController()
      controllers.current.add(controller)
      patch(job.id, { status: 'uploading', progress: 0 })
      try {
        const wsId = await ensureRef.current()
        const link = await getUploadUrl(wsId, job.path)
        await putSignedUrl(
          link,
          job.file,
          (progress) => patch(job.id, { progress }),
          controller.signal,
        )
        pendingPaths.current.delete(job.path)
        setUploads((list) => list.filter((u) => u.id !== job.id))
        void queryClient.invalidateQueries({ queryKey: queryKeys.files(wsId) })
      } catch (error) {
        if (controller.signal.aborted) return
        patch(job.id, { status: 'failed', error: errorMessage(error) })
      } finally {
        controllers.current.delete(controller)
      }
    },
    [patch, queryClient],
  )

  const pump = useCallback(
    function next() {
      while (active.current < MAX_PARALLEL && queue.current.length > 0) {
        const job = queue.current.shift()!
        active.current += 1
        void run(job).finally(() => {
          active.current -= 1
          next()
        })
      }
    },
    [run],
  )

  const upload = useCallback(
    async (files: File[]) => {
      if (files.length === 0) return
      let existing = new Set<string>()
      if (workspaceId) {
        try {
          const entries = await queryClient.ensureQueryData(filesQuery(workspaceId, UPLOAD_FOLDER))
          existing = new Set(entries.filter((e) => e.kind === 'file').map((e) => e.path))
        } catch {
          // Can't tell what's there; upload without asking.
        }
      }
      const conflicts = files.filter(
        (f) => existing.has(f.name) || pendingPaths.current.has(`${UPLOAD_FOLDER}/${f.name}`),
      )
      let accepted = files
      if (conflicts.length > 0) {
        const names = conflicts.map((f) => f.name).join(', ')
        const replace = window.confirm(
          `${UPLOAD_FOLDER}/ already has ${names}. Replace ${conflicts.length === 1 ? 'it' : 'them'}?`,
        )
        if (!replace) accepted = files.filter((f) => !conflicts.includes(f))
      }

      const jobs = accepted.map((file) => ({
        id: crypto.randomUUID(),
        path: `${UPLOAD_FOLDER}/${file.name}`,
        file,
      }))
      if (jobs.length === 0) return
      jobs.forEach((job) => pendingPaths.current.add(job.path))
      setUploads((list) => [
        ...list,
        ...jobs.map((job) => ({
          id: job.id,
          name: job.file.name,
          path: job.path,
          progress: 0,
          status: 'queued' as const,
        })),
      ])
      queue.current.push(...jobs)
      pump()
    },
    [pump, queryClient, workspaceId],
  )

  const dismiss = useCallback((id: string) => {
    setUploads((list) => {
      const gone = list.find((u) => u.id === id)
      if (gone) pendingPaths.current.delete(gone.path)
      return list.filter((u) => u.id !== id)
    })
  }, [])

  return { uploads, upload, dismiss }
}
