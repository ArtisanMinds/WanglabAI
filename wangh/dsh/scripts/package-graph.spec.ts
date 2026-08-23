/** Tests for workspace package graph discovery. */

import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterEach, describe, expect, it } from 'vitest'
import { collectPackageGraph } from './package-graph.ts'

const roots: string[] = []

afterEach(() => {
  for (const root of roots.splice(0)) rmSync(root, { recursive: true, force: true })
})

function writePackage(root: string, rel: string, manifest: object): void {
  const directory = join(root, 'packages', rel)
  mkdirSync(directory, { recursive: true })
  writeFileSync(join(directory, 'package.json'), `${JSON.stringify(manifest)}\n`)
}

describe('collectPackageGraph', () => {
  it('keeps WangH-owned packages and cross-prefix peer dependencies', () => {
    const root = mkdtempSync(join(tmpdir(), 'dsh-package-graph-'))
    roots.push(root)
    writePackage(root, 'core/system-prompt', {
      name: '@wanglab-ai/wangh-system-prompt',
    })
    writePackage(root, 'core/agent', {
      name: '@deepseek-ai/dsh-agent',
      peerDependencies: {
        '@wanglab-ai/wangh-system-prompt': 'workspace:^',
      },
    })

    expect(collectPackageGraph(root, ['core'], 'test')).toEqual([
      expect.objectContaining({ short: 'system-prompt', deps: [] }),
      expect.objectContaining({ short: 'agent', deps: ['system-prompt'] }),
    ])
  })
})
