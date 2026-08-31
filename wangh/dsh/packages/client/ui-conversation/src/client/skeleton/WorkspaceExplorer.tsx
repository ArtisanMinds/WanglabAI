import { useState } from 'react'
import type { SessionId } from '@deepseek-ai/dsh-client-runtime/client'
import type { WorkspaceExplorerSlotProps } from '../contract/slots.ts'
import { WorkspaceFilePanel } from './WorkspaceFilePanel.tsx'
import css from './WorkspaceExplorer.module.css'

type WorkspaceExplorerProps = Pick<
  WorkspaceExplorerSlotProps,
  'sessionId' | 'useSessions' | 'useStore' | 'actions' | 'workspaces' | 'uploadFile' | 't'
>

/**
 * Session-scoped DSH Workspace view. It deliberately owns no filesystem
 * protocol: the reused panel sends every browse/create/read operation through
 * the session-scoped Host service, where WangH pins it to the project root.
 */
export function WorkspaceExplorer({
  sessionId,
  useSessions,
  useStore,
  actions,
  workspaces,
  uploadFile,
  t,
}: WorkspaceExplorerProps) {
  const cwd = useSessions(s => s.byId[sessionId]?.cwd)
  const storedDirectory = useStore(s => s.workspaceDirectory ?? null)
  const [selection, setSelection] = useState<{
    sessionId: SessionId
    cwd: string | undefined
    path: string
  } | null>(null)
  // ConversationRoot keeps this surface mounted while the bound chat changes.
  // Scope the selection to both identities so a new project never renders or
  // attempts to read the previous project's file on its first frame.
  const selectedPath = selection?.sessionId === sessionId && selection.cwd === cwd
    ? selection.path
    : undefined

  return (
    <main
      className={css.root}
      data-workspace-explorer=""
      data-conversation-composer-overlay=""
    >
      <WorkspaceFilePanel
        sessionId={sessionId}
        cwd={cwd}
        {...(storedDirectory === null ? {} : { initialDirectory: storedDirectory })}
        {...(selectedPath === undefined ? {} : { path: selectedPath })}
        workspaces={workspaces}
        {...(uploadFile === undefined ? {} : { uploadFile })}
        onOpenFile={(path) => { setSelection({ sessionId, cwd, path }) }}
        onDirectoryChange={(path) => { actions.setWorkspaceDirectory(path) }}
        layout="workspace"
        t={t}
      />
    </main>
  )
}
