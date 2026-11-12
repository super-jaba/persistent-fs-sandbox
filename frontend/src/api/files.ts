import { request } from './client'
import type { FileEntry, SignedUrl } from './types'

function filesPath(workspaceId: string): string {
  return `/workspaces/${encodeURIComponent(workspaceId)}/files`
}

/** Folders, then files, directly inside `path` ('' is the root). */
export function listFiles(
  workspaceId: string,
  path: string,
  signal?: AbortSignal,
): Promise<FileEntry[]> {
  return request(filesPath(workspaceId), { query: { path }, signal })
}

export function getUploadUrl(workspaceId: string, path: string): Promise<SignedUrl> {
  return request(`${filesPath(workspaceId)}/upload-url`, { method: 'POST', json: { path } })
}

export function getDownloadUrl(workspaceId: string, path: string): Promise<SignedUrl> {
  return request(`${filesPath(workspaceId)}/download-url`, { method: 'POST', json: { path } })
}

/** Raised when a signed upload is rejected by storage. */
export class UploadError extends Error {
  readonly status: number

  constructor(status: number) {
    super(status === 0 ? "Can't reach file storage." : `Upload failed (${status}).`)
    this.name = 'UploadError'
    this.status = status
  }
}

/**
 * PUT a file to a signed link with every header it requires. Uses XMLHttpRequest
 * because fetch reports no upload progress.
 */
export function putSignedUrl(
  link: SignedUrl,
  file: Blob,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open(link.method, link.url)
    for (const [name, value] of Object.entries(link.headers)) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total)
    }
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve()
      else reject(new UploadError(xhr.status))
    }
    xhr.onerror = () => reject(new UploadError(0))
    xhr.onabort = () => reject(new DOMException('Upload aborted', 'AbortError'))
    signal?.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.send(file)
  })
}
