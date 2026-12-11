import { clientBundle, clientShell } from '../tsdown.client.ts'

// The Host entry is hand-written JavaScript and emits no TypeScript output.
const primitives = clientBundle(import.meta.dirname, ['src/index.js'])
const previewWorker = clientShell(import.meta.dirname, ['lib/types/client/markdown/document-preview-worker.js'])

export default (options: Parameters<typeof primitives>[0]) => [
  ...primitives(options),
  ...previewWorker(options),
]
