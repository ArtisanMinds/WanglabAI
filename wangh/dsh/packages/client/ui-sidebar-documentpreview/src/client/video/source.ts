/** Authorized metadata and server-owned media limits for native video playback. */
import type { RemoteResult } from '@deepseek-ai/dsh-api-remotes/client'
import type { WorkspaceFileStat } from '@deepseek-ai/dsh-api-workspace-files/types'
import { fileMediaUrl } from '@deepseek-ai/dsh-util-workspace-path'
import type { SessionFile } from '../rpc.ts'

/** Video failures rendered by the local dictionary. */
export type VideoFailure = 'forbidden' | 'missing' | 'tooLarge' | 'network' | 'unsupported' | 'decode'

/** A media URL and the metadata version it represents, or a localized failure key. */
export type VideoSource = { readonly url: string; readonly version: string } | { readonly failure: VideoFailure }

/**
 * Prepare one source without reading its content into JavaScript memory.
 * @param file - addressed Session and workspace path.
 * @param signal - cancelled on revision replacement, hiding, or tab closure.
 * @returns authorized source URL or a server/media failure.
 */
export type LoadVideoSource = (file: SessionFile, signal: AbortSignal) => Promise<VideoSource>

/**
 * Bind metadata authorization and a HEAD preflight to the existing media route.
 * @param stat - Session-authorized workspace metadata lookup.
 * @param base - application URL used by the existing file media helper.
 * @param head - HTTP fetch used only for HEAD; native video owns content requests.
 * @returns an abortable source loader that preserves the server's configured size limit.
 */
export function createVideoSourceLoader(
  stat: (file: SessionFile, signal: AbortSignal) => Promise<RemoteResult<WorkspaceFileStat>>,
  base: () => string,
  head: typeof fetch,
): LoadVideoSource {
  return async (file, signal) => {
    signal.throwIfAborted()
    const metadata = await stat(file, signal)
    signal.throwIfAborted()
    if (!metadata.ok) {
      const code = metadata.error.code
      return { failure: code === 'workspace-file/not-found' ? 'missing'
        : code === 'workspace-file/too-large' ? 'tooLarge'
          : code === 'workspace-file/not-regular-file' ? 'unsupported'
            : code === 'workspace-file/outside-workspace' || /permission|forbidden|denied/.test(code) ? 'forbidden' : 'network' }
    }
    const url = fileMediaUrl(base(), metadata.value.absolutePath)
    if (url === undefined) return { failure: 'unsupported' }
    const response = await head(url, { method: 'HEAD', credentials: 'same-origin', signal })
    signal.throwIfAborted()
    if (!response.ok) return { failure: response.status === 413 ? 'tooLarge'
      : response.status === 401 || response.status === 403 ? 'forbidden'
        : response.status === 404 ? 'missing' : 'network' }
    return { url, version: metadata.value.version }
  }
}
