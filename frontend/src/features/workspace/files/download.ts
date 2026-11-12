import { getDownloadUrl } from '../../../api/files'

// Up to this size the file is fetched into memory, so it saves under its own name
// (the signed link has no Content-Disposition). Larger ones open the link directly.
const IN_MEMORY_LIMIT = 100 * 1024 * 1024

function clickLink(href: string, filename: string, newTab: boolean): void {
  const anchor = document.createElement('a')
  anchor.href = href
  anchor.download = filename
  if (newTab) {
    anchor.target = '_blank'
    anchor.rel = 'noopener'
  }
  document.body.append(anchor)
  anchor.click()
  anchor.remove()
}

/**
 * Download one workspace file. The signed link lasts five minutes, so a fresh one
 * is requested on every click.
 */
export async function downloadFile(
  workspaceId: string,
  path: string,
  size: number | null,
): Promise<void> {
  const link = await getDownloadUrl(workspaceId, path)
  const filename = path.split('/').pop() ?? path
  if (size !== null && size <= IN_MEMORY_LIMIT) {
    try {
      const response = await fetch(link.url, { headers: link.headers })
      if (response.ok) {
        const url = URL.createObjectURL(await response.blob())
        clickLink(url, filename, false)
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000)
        return
      }
    } catch {
      // Storage CORS or network trouble: fall back to opening the link.
    }
  }
  clickLink(link.url, filename, true)
}
