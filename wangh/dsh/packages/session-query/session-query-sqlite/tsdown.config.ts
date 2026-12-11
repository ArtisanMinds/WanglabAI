import { defineConfig } from 'tsdown'
import { createRequire } from 'node:module'

// Only the document projection's pure surface and error dependencies belong in
// this private bundle; aggregate exports also mount unrelated Host services.
const documentLeaves = {
  name: 'session-search-document-leaves',
  resolveId(source: string, importer: string | undefined): string | undefined {
    if (importer === undefined) return
    if (source === '@deepseek-ai/dsh-session-store' && /[\\/]documents\.[jt]s$/.test(importer)) {
      return createRequire(importer).resolve(`${source}/src/surface.ts`)
    }
    if (source === '@deepseek-ai/dsh-llm' && /[\\/]session-query[\\/]src[\\/]config\.[jt]s$/.test(importer)) {
      return createRequire(importer).resolve(`${source}/src/error.ts`)
    }
    return undefined
  },
}

/** Build the service and its isolated database owner as separate artifacts. */
export default defineConfig(({ env }) => env?.DSH_BUILD_FACE === 'client' ? [] : [
  {
    entry: ['lib/types/index.js'], outDir: 'lib', format: ['esm'], platform: 'node',
    target: 'es2024', fixedExtension: false, dts: false, clean: false,
  },
  {
    entry: ['lib/types/worker.js'], outDir: 'lib', format: ['cjs'], platform: 'node',
    plugins: [documentLeaves],
    deps: { alwaysBundle: [/^@deepseek-ai\/(?!node-addon-system)/] },
    target: 'es2024', fixedExtension: false, dts: false, clean: false,
  },
])
