import { clientShell, staticLinked } from '../tsdown.client.ts'

const primitives = staticLinked(import.meta.dirname, ['lib/types/index.js'])
const previewWorker = clientShell(import.meta.dirname, ['lib/types/markdown/document-preview-worker.js'])

export default (options: Parameters<typeof primitives>[0]) => [
  ...primitives(options).map(config => ({
    ...config,
    outputOptions: { ...config.outputOptions, inlineDynamicImports: true },
  })),
  ...previewWorker(options),
]
