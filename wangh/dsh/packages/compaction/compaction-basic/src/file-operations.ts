/** File-operation checkpointing adapted from Pi; see PI_LICENSE. */
import type { Message } from '@deepseek-ai/dsh-llm'

/** Preserve exact paths independently of the model-written summary. */
export function fileOperations(messages: readonly Message[]): string {
  const read = new Set<string>()
  const modified = new Set<string>()
  const failed = new Set(messages.flatMap(message => message.content.flatMap(block =>
    block.type === 'tool-result' && block.isError === true ? [block.toolCallId] : [])))
  for (const message of messages) for (const block of message.content) {
    if (block.type === 'text' && message.source.kind === 'plugin' && message.source.plugin === 'compact') {
      for (const [tag, paths] of [['read-files', read], ['modified-files', modified]] as const) {
        const value = new RegExp(`<${tag}>\\n([\\s\\S]*?)\\n</${tag}>`).exec(block.text)?.[1]
        if (value !== undefined) for (const path of value.split('\n').filter(Boolean)) paths.add(path)
      }
    }
    if (block.type !== 'tool-call' || failed.has(block.id)) continue
    let args: Record<string, unknown>
    try { args = JSON.parse(block.arguments) as Record<string, unknown> } catch { continue }
    if (typeof args !== 'object' || args === null) continue
    const path = args.path ?? args.file_path ?? args.filePath
    if (typeof path === 'string' && path.length > 0) {
      if (['read', 'read_file', 'fs_read'].includes(block.name)
        || block.name === 'str_replace_editor' && args.command === 'view') read.add(path)
      else if (['write', 'write_file', 'fs_write', 'edit', 'edit_file', 'str_replace_editor'].includes(block.name)) modified.add(path)
    }
    if (block.name === 'apply_patch') {
      const patch = args.patch ?? args.input
      if (typeof patch === 'string') for (const match of patch.matchAll(/^\*\*\* (?:Add|Update|Delete) File: (.+)$/gm)) modified.add(match[1]!)
    }
  }
  const readOnly = [...read].filter(path => !modified.has(path)).sort()
  return [
    ...readOnly.length === 0 ? [] : [`<read-files>\n${readOnly.join('\n')}\n</read-files>`],
    ...modified.size === 0 ? [] : [`<modified-files>\n${[...modified].sort().join('\n')}\n</modified-files>`],
  ].join('\n\n')
}
