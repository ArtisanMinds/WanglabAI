/** Node-half coverage for the model guidance paired with Web file references. */

import { readFile } from 'node:fs/promises'
import type { Context } from '@deepseek-ai/cordis'
import { assembleContextFor } from '@deepseek-ai/dsh-agent'
import { SessionId } from '@deepseek-ai/dsh-session'
import * as Present from '@deepseek-ai/dsh-tool-present'
import { afterEach, describe, expect, it } from 'vitest'
import { renderPrompt } from '@deepseek-ai/dsh-system-prompt'
import { harness } from '../../../preset/agent-preset-registry/tests/harness.ts'
import { apply, inject } from '../src/index.ts'
import { apply as applyCards, inject as injectCards } from '../../../client/ui-deliverables/src/index.ts'

let ctx: Context | undefined

afterEach(async () => {
  await ctx?.fiber.dispose()
  ctx = undefined
})

async function mount(): Promise<Context> {
  ctx = await harness({ systemPrompt: { personaPrefix: '' } })
  ctx.provide('connection', { fetch: { register: () => () => {} } } as never)
  ctx.provide('sessionQuery', {} as never)
  ctx.provide('sessionController', {} as never)
  ctx.provide('workspaceFiles', {} as never)
  ctx.provide('fs', {} as never)
  ctx.provide('workingDirectory', { ensure: () => Promise.resolve('/workspace') } as never)
  ctx.provide('sandboxPolicy', {} as never)
  ctx.provide('workspaceChanges', {} as never)
  ctx.loader.builtins['deliverable-file-references'] = { apply, inject }
  ctx.loader.builtins['ui-deliverables'] = { apply: applyCards, inject: injectCards }
  await ctx.loader.root.update([{ id: 'deliverable-file-references', name: 'cordis:deliverable-file-references' }, { id: 'ui-deliverables', name: 'cordis:ui-deliverables' }])
  await ctx.loader.await()
  return ctx
}

describe('ui-deliverables node plugin', () => {
  it('registers final-response file-reference guidance only while mounted', async () => {
    const ctx = await mount()
    await ctx.plugin(Present, { maxFiles: 8 }).await()

    const assembly = await ctx.systemPrompt.assemble()
    const section = assembly.sections
      .find(entry => entry.name === 'ui:deliverable-file-references')
    expect(section?.text).toMatchInlineSnapshot('"Prefer showing the primary results within your final response alongside a brief explanation. Use ![Description](<path/to/image.png>) when an image supports an explanation or comparison. Use [Description](<path/to/image.png>) when referring to an image or listing files. Enclose Markdown file destinations in angle brackets, especially paths containing spaces. Avoid repeating results already shown inline unless the separate card adds useful access. For file links, prefer the exact absolute path confirmed by a successful tool result. Relative destinations must resolve from the current working directory, not a guessed workspace root; keep the leading slash of absolute paths. Do not invent download URLs; preserve access links returned by tools. Only claim a file was saved after a successful write. Outside commands, configuration expressions, and code blocks, link every mention of an existing file, including repeats and tables, to its full path relative to the working directory or absolute; append #L24 or #L24-L30 to the target for known lines. Use the filename or a clear alias as the label, adding only enough parent directories to distinguish files; keep full paths out of labels. Default to the name alone; when precise locations matter, append :24 or :24–30, with no # or L in the line suffix."')

    const cards = assembly.sections
      .find(entry => entry.name === 'ui:delivery-cards')
    expect(cards?.text).toMatchInlineSnapshot(`"Use present when a separate file card helps the user open the complete deliverable, including images, Office documents, spreadsheets, and slide decks. Do not call it just to list edited source files, or run commands to check whether a diff view will appear. Each presented file adds a card below the reply, with preview and opening actions where supported."`)
    // Only live request pins track current guidance; seeded sessions retain their recorded prompt.
    for (const scenario of ['fresh-round-trip', 'ptc-round']) {
      const sidecar = await readFile(new URL(`../../../../snapshots/web/${scenario}/system-prompt.expected.md`, import.meta.url), 'utf8')
      expect(sidecar, scenario).toContain(section!.text)
      expect(sidecar, scenario).toContain(cards!.text)
    }

    await ctx.loader.root.update([])
    await ctx.loader.await()
    expect((await ctx.systemPrompt.assemble()).sections
      .some(entry => entry.name === 'ui:deliverable-file-references' || entry.name === 'ui:delivery-cards')).toBe(false)
  })

  it('follows each agent tool scope and removes card instructions when present is unloaded', async () => {
    const ctx = await mount()
    const chat = (await ctx.agents.create({ sessionId: SessionId('delivery-chat') })).agent
    const work = (await ctx.agents.create({ sessionId: SessionId('delivery-work') })).agent
    const present = await work.ctx.plugin(Present, { maxFiles: 8 }).await()
    const prompt = async (agent: typeof chat) => renderPrompt(await ctx.systemPrompt.assemble(assembleContextFor(agent)))
    const chatPrompt = await prompt(chat)
    const workPrompt = await prompt(work)
    expect(chatPrompt).not.toContain('Use present')
    expect(chatPrompt).toContain('prefer the exact absolute path confirmed by a successful tool result')
    expect(workPrompt).toContain('Use present')
    expect(await prompt(work)).toBe(workPrompt)

    const restoreSelection = work.ctx.tools.select([])
    expect(await prompt(work)).toBe(chatPrompt)
    restoreSelection()
    expect(await prompt(work)).toBe(workPrompt)

    await present.dispose()
    expect(await prompt(work)).toBe(chatPrompt)
    expect(await prompt(chat)).toBe(chatPrompt)
    await work.ctx.plugin(Present, { maxFiles: 8 }).await()
    expect(await prompt(work)).toBe(workPrompt)
  })
})
