/** Published/source Loader composition preserves old projection plugins and bounded diagnostics. */
import { fileURLToPath } from 'node:url'
import { expect, it } from 'vitest'
import { LOADER_SMOKE_TEST_TIMEOUT_MS, runLoaderSmoke } from '@deepseek-ai/dsh-loader-smoke'

// Wanglab: keyed stateOf() stays silent (see src/index.ts stateOf).
it('loads a legacy projection plugin and reads Session state without a keyed-read warning', async () => {
  const driver = fileURLToPath(new URL('./fixtures/driver.ts', import.meta.url))
  const { stdout } = await runLoaderSmoke({
    label: 'legacy projection registration',
    tempDirPrefix: 'dsh-projection-compatibility-',
    binScript: driver,
    libBinScript: driver,
    configPath: fileURLToPath(new URL('./fixtures/cordis.yml', import.meta.url)),
    tsconfigPath: fileURLToPath(new URL('../../../../tsconfig.json', import.meta.url)),
  })
  expect(stdout.trim()).toBe(JSON.stringify({
    first: 1,
    second: 2,
    values: { 'fixture/legacy-projection': 2 },
    released: null,
    warnings: [],
  }))
}, LOADER_SMOKE_TEST_TIMEOUT_MS)
