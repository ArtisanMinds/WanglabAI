/** Render shipped and Wanglab overlay personas against the native variable set. */
import { readdirSync } from 'node:fs'
import { dirname } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { loadOverlayPatches } from '@deepseek-ai/dsh-app-boot'
import { renderPrompt } from '@deepseek-ai/dsh-system-prompt'
import { expect, it } from 'vitest'

interface Template {
  name: string
  text: string
}

function templates(value: unknown, path = 'root'): Template[] {
  if (Array.isArray(value)) return value.flatMap((entry, index) => templates(entry, `${path}[${index}]`))
  if (value === null || typeof value !== 'object') return []
  const found: Template[] = []
  const persona = ('name' in value && value.name === '@deepseek-ai/dsh-persona')
    || ('id' in value && value.id === 'persona')
  if (persona && 'config' in value && value.config !== null && typeof value.config === 'object') {
    for (const [field, text] of Object.entries(value.config)) {
      if ((field === 'prefix' || field === 'suffix') && typeof text === 'string') {
        found.push({ name: `${path}.config.${field}`, text })
      }
    }
  }
  for (const [key, child] of Object.entries(value)) {
    if ((key === 'personaPrefix' || key === 'personaSuffix') && typeof child === 'string') {
      found.push({ name: `${path}.${key}`, text: child })
    } else {
      found.push(...templates(child, `${path}.${key}`))
    }
  }
  return found
}

const presetDirectory = new URL('../presets/', import.meta.url)
const runtimePatch = process.env.DSH_RUNTIME_PATCH_PATH ?? fileURLToPath(new URL('../../../../../runtime/wanglab.patch.yml', import.meta.url))
const runtimeDirectory = pathToFileURL(`${dirname(runtimePatch)}/`)
const overlays = [
  new URL('../cordis.patch.yml', import.meta.url),
  ...readdirSync(presetDirectory).filter(name => name.endsWith('.patch.yml')).map(name => new URL(name, presetDirectory)),
  ...readdirSync(runtimeDirectory).filter(name => name.endsWith('.patch.yml')).map(name => new URL(name, runtimeDirectory)),
].map(url => ({ label: url.pathname.split('/').slice(-3).join('/'), file: fileURLToPath(url) }))

it.each(overlays)('renders $label personas without removed or unregistered variables', ({ file }) => {
  const contributions = templates(loadOverlayPatches('persona-templates', file))
  expect(contributions.length).toBeGreaterThan(0)
  for (const section of contributions) {
    expect(() => renderPrompt({
      sections: [{ ...section, order: 0 }],
      contexts: [],
      systemUpdates: () => [],
      variables: { provider: 'fixture-provider', model: 'fixture-model' },
      tools: [],
    }), section.name).not.toThrow()
  }
})
