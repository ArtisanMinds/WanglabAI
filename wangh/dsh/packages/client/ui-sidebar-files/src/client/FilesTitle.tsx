/**
 * The files type's chip title: the workspace folder glyph before the type's label.
 * Registered under `sidebar.right.pane.tab.title`; without it the chip would
 * show the bare label. After the foreground conversation opens, the title
 * prepares its root listing even when the dock panel is collapsed.
 */
import { useEffect, type ReactNode } from 'react'
import { IconFolderCloseRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'
import type { InjectFace, PropsRuntime, PropsStore } from '@deepseek-ai/dsh-client-ui-slots/client'
import type { ObservableSnapshot } from '@deepseek-ai/dsh-client-store'
import type { SessionId } from '@deepseek-ai/dsh-session/types'
import type { FilesInjected } from './face.ts'
import type { createFilesStore } from './store.ts'
import type { installWorkspaceLabels } from './workspace-labels.ts'
import css from './FilesBody.module.css'

type FilesTitleProps = PropsRuntime<'sidebar.right.pane.tab.title'>
  & PropsStore<ReturnType<typeof createFilesStore>>
  & Pick<FilesInjected, 'prepare'>
  & InjectFace<{ hooks: {
    workspaceLabels: ReturnType<typeof installWorkspaceLabels>
    onScreen: ObservableSnapshot<SessionId | undefined>
  } }>

/**
 * The title as the chip and a floating panel's header show it.
 * @param props - tab information, foreground identity, workspace labels, and root preparation.
 * @returns the workspace folder glyph followed by the tab's title text.
 */
export function FilesTitle({ useTabInfo, sessionId, useSessions, useWorkspaceLabels, useOnScreen, prepare }: FilesTitleProps): ReactNode {
  const { tab, sidebar, panel } = useTabInfo()
  const sessionCwd = useSessions(sessions => sessions.byId[sessionId]?.cwd)
  const workspace = useWorkspaceLabels(labels => labels.bySession[sessionId])
  const cwd = sessionCwd ?? workspace?.root
  const scope = workspace?.scope
  const onScreen = useOnScreen(value => value)
  useEffect(() => {
    if (!sidebar.ready || onScreen !== sessionId || cwd === undefined || tab.signal.aborted) return
    const controller = new AbortController()
    prepare(panel.id, cwd, tab.signal, controller.signal, scope)
    return () => { controller.abort() }
  }, [panel.id, tab.id, sidebar.ready, tab.signal, sessionId, cwd, scope, onScreen, prepare])
  return (
    <>
      <IconFolderCloseRegular size={16} className={css.titleIcon} />
      {tab.title}
    </>
  )
}
