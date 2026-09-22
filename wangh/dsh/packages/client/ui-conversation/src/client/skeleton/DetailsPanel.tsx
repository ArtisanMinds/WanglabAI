// DetailsPanel: close button + the selected call's args and
// result — args as JSON, the result raw except for a terminal-card call, whose
// Output section is the command's terminal card. Reads the
// selection from the shared chat
// store (conversation writes, this panel reads — the cross-registration
// share the store seat exists for) and derives the call material from the
// session snapshot — no data of its own.

import { Fragment, useCallback, useMemo } from 'react'
import { CodeBlock, IconCloseOutline16, IconPanelLeftOutline16 } from '@deepseek-ai/dsh-client-ui-primitives'
import { shallowEqual } from '@deepseek-ai/dsh-client-runtime/client'
import type { ConversationSnapshot, RunningToolCall, ToolCallBlock, ToolResultNode } from '@deepseek-ai/dsh-client-runtime/client'
import type { DetailsSlotProps, WorkspaceBindingState, WorkspaceManualFileChange } from '../contract/slots.ts'
import { findToolCall } from '../chat/tool-node-reader.ts'
import { WorkspaceFilePanel } from './WorkspaceFilePanel.tsx'
import { fileChangeVersion } from './file-changes.ts'
import css from './DetailsPanel.module.css'

/** Full props composed by reference from the contract (automatic shares & injected share). */
type HostDetailsKeys = 'useWorkspaceBinding' | 'useManualFileChanges'
export type DetailsPanelProps = Omit<DetailsSlotProps, HostDetailsKeys>
  & Partial<Pick<DetailsSlotProps, HostDetailsKeys>>

const unavailableWorkspaceBinding = <T,>(
  selector: (state: WorkspaceBindingState | null) => T,
): T => selector(null)
const emptyManualChanges: readonly WorkspaceManualFileChange[] = []
const unavailableManualChanges = <T,>(selector: (changes: readonly WorkspaceManualFileChange[]) => T): T => selector(emptyManualChanges)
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
  readAttachment,
  downloadAttachmentUrl,
  saveFile,
  downloadUrl,
  changeEntry,
  listFileChanges,
  compareFiles,
  quoteFile,
  conversationHidden,
  toggleConversation,
  useWorkspaceBinding = unavailableWorkspaceBinding,
  useManualFileChanges = unavailableManualChanges,
  t,
}: DetailsPanelProps) {
  const selection = useStore(s => s.selection)
  const file = useStore(s => s.file ?? null)
  const workspaceDirectory = useStore(s => s.workspaceDirectory ?? null)
  const treeWidth = useStore(s => s.workspaceTreeWidth ?? 34)
  const detailsMode = useStore(s => s.detailsMode ?? 'details')
  const liveWorkspaceBinding = useWorkspaceBinding(state => state)
  const manualChanges = useManualFileChanges(changes => changes)
  const settledNodes = useSession(snapshot => snapshot.chat.legacy.nodes)
  const changeVersion = useMemo(() => fileChangeVersion(settledNodes), [settledNodes])
  // Session workspace root: an omitted or relative terminal cwd resolves
  // against it, which the pure presenter cannot see.
  const sessionCwd = useSessions(list => list.byId[sessionId]?.cwd)
  const callId = selection?.callId
  // materialFor builds a fresh wrapper; shallowEqual short-circuits on its
  // stable members (result node reference rides the snapshot's structural sharing).
  const material = useSession(
    s => (callId === undefined ? null : materialFor(s, callId)),
    (a, b) => shallowEqual(a, b))
  const attachmentId = file?.attachmentId
  const quoteSelection = useCallback((path: string, text: string, isDirectory?: boolean): boolean => {
    if (quoteFile === undefined) return false
    const accepted = quoteFile(path, text, isDirectory)
    if (accepted && conversationHidden) toggleConversation?.()
    return accepted
  }, [quoteFile, conversationHidden, toggleConversation])
  const previewWorkspaces = useMemo(() => {
    if (attachmentId === undefined) return workspaces
    return {
      readFile: (_sessionId: typeof sessionId, _path: string, signal?: AbortSignal) => {
        if (readAttachment === undefined) return Promise.reject(new Error(t('file.loadFailed')))
        return readAttachment(attachmentId, signal)
      },
      listDirectory: workspaces.listDirectory.bind(workspaces),
    }
  }, [attachmentId, readAttachment, workspaces, t])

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
          changeVersion={changeVersion}
          manualChanges={manualChanges}
          {...(uploadFile === undefined ? {} : { uploadFile })}
          {...(saveFile === undefined ? {} : { saveFile })}
          {...(downloadUrl === undefined ? {} : { downloadUrl })}
          {...(changeEntry === undefined ? {} : { changeEntry })}
          {...(listFileChanges === undefined ? {} : { listChanges: listFileChanges })}
          {...(compareFiles === undefined ? {} : { compareFiles })}
          onOpenChange={(change) => {
            actions.setFile(null)
            actions.select(change.target)
            actions.setDetailsMode('details')
          }}
          {...(quoteFile === undefined ? {} : { onReference: quoteSelection })}
          onOpenFile={(path) => { actions.setFile({ path }) }}
          onCloseFile={() => { actions.setFile(null) }}
          onDirectoryChange={(path) => { actions.setWorkspaceDirectory(path) }}
          treeWidth={treeWidth}
          onTreeWidthChange={(width) => { actions.setWorkspaceTreeWidth(width) }}
          layout="workspace"
          t={t}
        />
      )
    }
    if (file !== null) {
      const staged = attachmentId !== undefined
      return (
        <WorkspaceFilePanel
          sessionId={sessionId}
          cwd={staged ? liveWorkspaceBinding?.root ?? sessionCwd : sessionCwd}
          path={file.path}
          workspaces={previewWorkspaces}
          previewOnly={staged}
          {...(staged || quoteFile === undefined ? {} : { onReference: quoteSelection })}
          {...(attachmentId === undefined ? {} : { attachmentId })}
          {...(staged || saveFile === undefined ? {} : { saveFile })}
          {...(staged && downloadAttachmentUrl !== undefined
            ? { downloadUrl: () => downloadAttachmentUrl(attachmentId) }
            : downloadUrl === undefined ? {} : { downloadUrl })}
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
            <CodeBlock code={pretty(material.argsRaw)} lang="json" copyLabel={t('copy')} copiedLabel={t('copied')}
              wrapLabel={t('code.wrap')} unwrapLabel={t('code.unwrap')}
              expandLabel={t('code.expand')} collapseLabel={t('code.collapse')} />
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
        {toggleConversation !== undefined && <button
          type="button" className={css.close}
          aria-label={t(conversationHidden ? 'details.showConversation' : 'details.expand')}
          title={t(conversationHidden ? 'details.showConversation' : 'details.expand')}
          aria-pressed={conversationHidden}
          onClick={toggleConversation}
        >
          <IconPanelLeftOutline16 size={16} />
        </button>}
        <button
          type="button" className={css.close} aria-label={t('details.close')}
          onClick={closeDetails}
        >
          <IconCloseOutline16 size={14} />
        </button>
      </div>
      <div className={css.body} data-mode={detailsMode}>{detailsBody}</div>
    </div>
  )
}
