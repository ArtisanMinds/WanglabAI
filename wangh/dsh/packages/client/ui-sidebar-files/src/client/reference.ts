/** File-tree references use the same grammar and scoped input event as @ completion. */
import type { Context } from '@deepseek-ai/cordis'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { TokenSpan } from '@deepseek-ai/dsh-client-ui-conversation/client'
import { formatFileMention } from '@deepseek-ai/dsh-file-reference/grammar'
import { relativizeToCwd, workspaceTitleOf } from '@deepseek-ai/dsh-util-workspace-path'

/**
 * Insert at the captured editor selection in the tree's Session.
 * @param ctx - client services.
 * @param sessionId - tree owner.
 * @param path - listed absolute path.
 * @param directory - folder appearance and trailing slash.
 * @param span - current editor selection and revision.
 * @param displayName - listed name when the path names a shared virtual directory.
 * @returns whether the live input accepted the reference.
 */
export function insertWorkspaceReference(
  ctx: Context, sessionId: SessionId, path: string, directory: boolean, span: TokenSpan, displayName?: string,
  workspaceRoot?: string,
): boolean {
  const binding = ctx.sessions.binding(sessionId)
  const cwd = ctx.sessions.list.getSnapshot().byId[sessionId]?.cwd ?? workspaceRoot
  if (binding === undefined || cwd === undefined || path.trim() === '') return false
  const relative = relativizeToCwd(path, cwd)
  const mention = formatFileMention({ path: directory ? `${relative.replace(/[/\\]+$/, '')}/` : relative, kind: 'file' }, false)
  if (mention === undefined) return false
  const label = displayName ?? workspaceTitleOf(path)
  const accepted = binding.ctx.bail(binding.ctx, 'slash/input-insert-reference', { span, reference: {
    source: 'reference', ref: mention, label: directory ? `${label}/` : label,
    appearance: directory ? 'folder' : 'file', clipboardText: mention,
  } }) === true
  if (accepted) ctx.get('conversation')?.input.for(binding.ctx).focus()
  return accepted
}
