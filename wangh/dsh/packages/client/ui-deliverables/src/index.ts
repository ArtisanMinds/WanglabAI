/**
 * Deliverables plugin, node half. Serves authenticated native opens of declared files. The browser
 * half ships via exports["./client"], discovered through the package.json
 * dsh.client declaration.
 */

import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-system-prompt'
import type {} from '@deepseek-ai/dsh-tools'
import type {} from '@deepseek-ai/dsh-workspace-changes/types'
import { registerPresentOpen } from './present-open.ts'

/** Services required for tool-scoped card guidance, change summaries, and authenticated native opens. */
export const inject = ['systemPrompt', 'tools', 'connection', 'sessionQuery', 'desktopFiles', 'workspaceFiles', 'fs', 'sandboxPolicy', 'workspaceChanges']

/** File-card guidance rendered only while the current scope can reach present. */
const PRESENT_PROMPT = 'Use present when a separate file card helps the user open the complete deliverable, including images, Office documents, spreadsheets, and slide decks. '
  + 'Do not call it just to list edited source files, or run commands to check whether a diff view will appear. '
  + 'Each presented file adds a card below the reply, with preview and opening actions where supported.'

/**
 * Register native opens for declared files.
 * @param ctx - host context carrying file and connection services.
 */
export function apply(ctx: Context): void {
  registerPresentOpen(ctx)
  ctx.systemPrompt.section({
    name: 'ui:delivery-cards',
    order: ctx.systemPrompt.getSectionOrder('DELIVERABLE_FILE_REFERENCES'),
    text: ({ scope, toolStep }) => {
      const present = ctx.tools.get('present', scope)
      return present !== undefined && (toolStep?.declares(present) ?? true) ? PRESENT_PROMPT : ''
    },
  })
}
