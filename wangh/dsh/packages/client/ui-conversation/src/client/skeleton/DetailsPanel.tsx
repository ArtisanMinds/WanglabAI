// DetailsPanel: close button + the selected call's args and
// result — args as JSON, the result raw except for a terminal-card call, whose
// Output section is the command's terminal card. Reads the
// selection from the shared chat
// store (conversation writes, this panel reads — the cross-registration
// share the store seat exists for) and derives the call material from the
// session snapshot — no data of its own.

import { Fragment } from 'react'
import { CodeBlock } from '@deepseek-ai/dsh-client-ui-primitives'
import { shallowEqual } from '@deepseek-ai/dsh-client-runtime/client'
import type { ConversationSnapshot, RunningToolCall, ToolCallBlock, ToolResultNode } from '@deepseek-ai/dsh-client-runtime/client'
import type { DetailsSlotProps, WorkspaceBindingState } from '../contract/slots.ts'
import { findToolCall } from '../chat/tool-node-reader.ts'
import { WorkspaceFilePanel } from './WorkspaceFilePanel.tsx'
import css from './DetailsPanel.module.css'

/** Full props composed by reference from the contract (automatic shares & injected share). */
type HostDetailsKeys = 'useWorkspaceBinding'
export type DetailsPanelProps = Omit<DetailsSlotProps, HostDetailsKeys>
  & Partial<Pick<DetailsSlotProps, HostDetailsKeys>>

const unavailableWorkspaceBinding = <T,>(
  selector: (state: WorkspaceBindingState | null) => T,
): T => selector(null)
/**
 * Selected call material: the call's display name and args plus the frozen
 * block slice it came from. `block` is a snapshot-cached reference, so the
 * wrapper stays shallow-equal across unrelated snapshot frames; the settled /
 * running split is read off it with the `'kind' in block` discrimination
 * instead of duplicated as flags.
 */
interface CallMaterial {
  name: string
  argsRaw: string | null
  block: ToolCallBlock
}

/** Material of a settled result node (native call or run_code sub-dispatch). */
function settledMaterial(node: ToolResultNode, callId: string): CallMaterial {
  return { name: node.call?.name ?? callId, argsRaw: node.call?.argsRaw ?? null, block: node }
}

/** Material of an in-flight call (native call or run_code sub-dispatch). */
function runningMaterial(call: RunningToolCall): CallMaterial {
  return { name: call.name, argsRaw: call.argsRaw, block: call }
}

function materialFor(s: ConversationSnapshot, callId: string): CallMaterial | null {
  const found = findToolCall(s, callId)
  if (found === undefined) return null
  return 'kind' in found ? settledMaterial(found, callId) : runningMaterial(found)
}

function pretty(raw: string): string {
  try {
    return JSON.stringify(JSON.parse(raw), null, 2)
  } catch {
    // Not JSON (streaming fragment or plain text): show verbatim.
    return raw
  }
}

/** Flatten a settled result for the no-ui-tool fallback. */
function rawResultText(block: ToolCallBlock): string {
  if (!('kind' in block)) return ''
  const parts = block.content.map(item => item.type === 'text' ? item.text : JSON.stringify(item, null, 2))
  if (parts.length === 0 && block.error !== undefined) parts.push(`${block.error.name}: ${block.error.code}`)
  return parts.join('\n')
}

function inside(root: string | undefined, path: string): boolean {
  if (root === undefined) return true
  const normalize = (value: string): string =>
    value.replaceAll('\\', '/').replace(/\/+$/u, '') || '/'
  const cleanRoot = normalize(root)
  const cleanPath = normalize(path)
  return cleanRoot === '/' ? cleanPath.startsWith('/') :
    cleanPath === cleanRoot || cleanPath.startsWith(`${cleanRoot}/`)
}

export function DetailsPanel({
  useSession, useSessions, sessionId, useStore, actions, renderSlot, closeDetails, workspaces,
  uploadFile,
  saveFile,
  useWorkspaceBinding = unavailableWorkspaceBinding,
  t,
}: DetailsPanelProps) {
  const selection = useStore(s => s.selection)
  const file = useStore(s => s.file ?? null)
  const workspaceDirectory = useStore(s => s.workspaceDirectory ?? null)
  const detailsMode = useStore(s => s.detailsMode ?? 'details')
  const liveWorkspaceBinding = useWorkspaceBinding(state => state)
  // Session workspace root: an omitted or relative terminal cwd resolves
  // against it, which the pure presenter cannot see.
  const sessionCwd = useSessions(list => list.byId[sessionId]?.cwd)
  const callId = selection?.callId
  // materialFor builds a fresh wrapper; shallowEqual short-circuits on its
  // stable members (result node reference rides the snapshot's structural sharing).
  const material = useSession(
    s => (callId === undefined ? null : materialFor(s, callId)),
    (a, b) => shallowEqual(a, b))

  const detailsBody = (() => {
    if (detailsMode === 'workspace') {
      const workspaceCwd = liveWorkspaceBinding?.root ?? sessionCwd
      const workspaceFile = file !== null && inside(workspaceCwd, file.path) ? file : null
      const initialDirectory = workspaceDirectory !== null && inside(workspaceCwd, workspaceDirectory)
        ? workspaceDirectory
        : null
      return (
        <WorkspaceFilePanel
          sessionId={sessionId}
          cwd={workspaceCwd}
          rootLabel={liveWorkspaceBinding?.label ?? t('workspace.conversation')}
          {...(workspaceFile === null ? {} : { path: workspaceFile.path })}
          {...(initialDirectory === null ? {} : { initialDirectory })}
          workspaces={workspaces}
          {...(uploadFile === undefined ? {} : { uploadFile })}
          {...(saveFile === undefined ? {} : { saveFile })}
          onOpenFile={(path) => { actions.setFile({ path }) }}
          onDirectoryChange={(path) => { actions.setWorkspaceDirectory(path) }}
          layout="workspace"
          t={t}
        />
      )
    }
    if (file !== null) {
      return (
        <WorkspaceFilePanel
          sessionId={sessionId}
          cwd={sessionCwd}
          path={file.path}
          workspaces={workspaces}
          {...(saveFile === undefined ? {} : { saveFile })}
          onOpenFile={(path) => { actions.setFile({ path }) }}
          t={t}
        />
      )
    }
    if (selection === null || callId === undefined) {
      return <div className={css.empty}>{t('details.empty')}</div>
    }
    if (material === null) {
      return <div className={css.empty}>{t('details.notInWindow')}</div>
    }
    return (
      <>
        {material.argsRaw !== null && (
          <section className={css.section}>
            <div className={css.sectionLabel}>{t('details.input')}</div>
            <CodeBlock code={pretty(material.argsRaw)} lang="json" copyLabel={t('copy')} copiedLabel={t('copied')} />
          </section>
        )}
        <section className={css.section}>
          <div className={css.sectionLabel}>{t('details.output')}</div>
          {/* Keyed by the selected call: the body owns per-call view state
              (the terminal card's expand and copy), which React would
              otherwise carry into the next selection because the panel does
              not unmount between calls. */}
          <Fragment key={callId}>
            {renderSlot('conversation.details.tool', { block: material.block, cwd: sessionCwd }, {
              fallback: 'kind' in material.block
                ? (
                  <pre className={css.code} data-error={material.block.isError || undefined}>
                    {rawResultText(material.block)}
                  </pre>
                )
                : <div className={css.empty}>{t('details.running')}</div>,
            })}
          </Fragment>
        </section>
      </>
    )
  })()

  return (
    <div className={css.root}>
      <div className={css.header}>
        <div className={css.title}>
          {detailsMode === 'workspace'
            ? t('tools.files')
            : file === null
              ? material?.name ?? selection?.toolName ?? t('details.title')
              : file.path}
        </div>
        <button
          type="button" className={css.close} aria-label={t('details.close')}
          onClick={() => {
            actions.setDetailsMode('details')
            actions.setFile(null)
            actions.select(null)
            closeDetails()
          }}
        >
          <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden>
            <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
          </svg>
        </button>
      </div>
      <div className={css.body} data-mode={detailsMode}>{detailsBody}</div>
    </div>
  )
}
