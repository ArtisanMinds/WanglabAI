/** Hand an original file to the browser without buffering its bytes in JavaScript. */
export function requestBrowserDownload(url: string, name: string): void {
  const anchor = document.createElement('a')
  anchor.href = url; anchor.download = name
  document.body.append(anchor); anchor.click(); anchor.remove()
}

/** Check the existing authenticated download route before the browser takes over. */
export async function downloadFile(
  url: string, name: string, signal: AbortSignal, checkCurrent: () => void, failed: string,
): Promise<void> {
  checkCurrent(); signal.throwIfAborted()
  const response = await fetch(url, { method: 'HEAD', credentials: 'same-origin', signal })
  checkCurrent(); signal.throwIfAborted()
  if (!response.ok) throw new Error(failed)
  requestBrowserDownload(url, name)
}
