/** Local Markdown image destinations served by the authenticated file route. */
import { fileMediaUrl, isAbsoluteWorkspacePath, pathPartsOf } from '@deepseek-ai/dsh-util-workspace-path'

/**
 * Convert an authored `file:` URL to the native path understood by the Host.
 * The scheme itself is never handed to the browser renderer: it is routed
 * through the same authenticated `api/file` endpoint as relative images.
 *
 * A non-empty host is a UNC path (`file://server/share/a.png`), except for
 * `localhost` which is the local machine. Credentials and malformed percent
 * escapes are refused; filesystem resolution remains with the Host.
 * @param destination - Authored image destination.
 * @returns The decoded native path, or undefined for a malformed/non-file URL.
 */
export function fileUrlToLocalPath(destination: string): string | undefined {
  if (!/^file:/iu.test(destination.trim())) return undefined
  let url: URL
  try {
    url = new URL(destination.trim())
  } catch (_error) {
    return undefined
  }
  if (url.protocol !== 'file:' || url.username !== '' || url.password !== '') return undefined
  let pathname: string
  try {
    pathname = decodeURIComponent(url.pathname)
  } catch (_error) {
    return undefined
  }
  if (pathname === '' || pathname === '/' || pathname.includes('\0')) return undefined
  const host = url.hostname
  if (host !== '' && host.toLowerCase() !== 'localhost') {
    return `//${host}${pathname}`
  }
  return /^\/[A-Za-z]:[\\/]/u.test(pathname) ? pathname.slice(1).replaceAll('/', '\\') : pathname
}

/** A self-contained image data URI accepted by the Markdown image vocabulary. */
function imageDataUrl(destination: string): string | undefined {
  const trimmed = destination.trim()
  return /^data:image\//iu.test(trimmed) ? trimmed : undefined
}

/**
 * Build a file URL, resolving relative destinations beside the previewed file.
 * @param base - document base URI, including any deployment prefix.
 * @param documentPath - absolute source path reported by the Host, when available.
 * @param destination - authored Markdown image URL; query and fragment are not filename components.
 * @returns a Web or Desktop file URL, or undefined for unsupported or malformed destinations.
 */
export function markdownImageUrl(base: string, documentPath: string | undefined, destination: string): string | undefined {
  const dataUrl = imageDataUrl(destination)
  if (dataUrl !== undefined) return dataUrl
  const filePath = fileUrlToLocalPath(destination)
  if (filePath !== undefined) return fileMediaUrl(base, filePath)
  const suffix = destination.search(/[?#]/u)
  let path: string
  try {
    path = decodeURIComponent(suffix === -1 ? destination : destination.slice(0, suffix))
  } catch (_error) {
    // Malformed percent escapes do not identify a local file.
    return undefined
  }
  if (path.length === 0) return undefined
  const windowsDrive = /^[a-z]:[/\\]/iu.test(path)
  if (!windowsDrive && /^[a-z][a-z\d+.-]*:/iu.test(path)) return undefined
  if (!isAbsoluteWorkspacePath(path)) {
    if (documentPath === undefined) return undefined
    path = pathPartsOf(documentPath).directory + path
  }
  return fileMediaUrl(base, path)
}
