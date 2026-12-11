/** The LaTeX parser runs in one shared browser worker, independently of UI rendering. */
import { latexPreviewMarkdown } from './latex-preview.ts'

export type PreviewWorkerResult = { id: number } & ({ markdown: string } | { error: string })

self.onmessage = (event: MessageEvent<unknown>) => {
  const data = event.data
  if (typeof data !== 'object' || data === null || !('id' in data)
    || typeof data.id !== 'number' || !Number.isSafeInteger(data.id)) return
  const id = data.id
  let result: PreviewWorkerResult
  try {
    if (!('source' in data) || typeof data.source !== 'string' || data.source.length > 128_000) {
      throw new Error('Invalid LaTeX preview source')
    }
    result = { id, markdown: latexPreviewMarkdown(data.source) }
  } catch (error) {
    result = { id, error: error instanceof Error ? error.message : 'LaTeX preview failed' }
  }
  self.postMessage(result)
}
