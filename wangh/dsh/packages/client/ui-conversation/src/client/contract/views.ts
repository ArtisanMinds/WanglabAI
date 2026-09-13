/** Shared conversation view, selection, and store-state contracts. */
import type { DraftFileAttachment } from './attachments.ts'

/** Tool call identity as carried on the wire (branded upstream in connection). */
export type CallId = string

/** Selection target for the details linkage channel (toolcall is the step special case). */
export interface SelectionTarget { turnSeq: number; stepSeq?: number; callId?: CallId; toolName?: string }

/**
 * One conversation view tab, projected from a 'conversation.view' slot
 * entry's registration options (label falls back to the entry id).
 */
export interface ViewTab { id: string; label: string }

/** One file target opened in the native DSH details surface. */
export interface OpenFileTarget { path: string; attachmentId?: string }

/** Resident right-panel surfaces owned by the conversation session. */
export type DetailsMode = 'workspace' | 'details'

/**
 * Per-session state shared by conversation, chat-view, and details slots.
 * Unknown persisted view ids fall back to the stable Chat view.
 */
export interface ChatStoreState {
  /** Expanded process details addressed by turn and closing event sequence. */
  turnProcessOpen?: Record<string, number>
  /** Details-linkage channel (conversation writes, details reads). */
  selection: SelectionTarget | null
  /** Composer draft (persisted; survives session switches and reloads). */
  draft: string
  /** Uploaded draft references; older persisted stores omit this field. */
  draftFiles?: readonly DraftFileAttachment[]
  /** Active conversation view id ('conversation.view' entry id); null falls back to Chat. */
  view: string | null
  /**
   * One-shot inspect handoff: chat writes the call to reveal, the trajectory
   * view consumes it and acknowledges by clearing. Read with `?? null` —
   * persisted snapshots from before this field rehydrate without it.
   */
  inspect: { callId: CallId } | null
  /** Current workspace file preview, or null when the details panel shows a tool. */
  file: OpenFileTarget | null
  /** Last directory opened in the native Workspace view. Missing on older persisted snapshots. */
  workspaceDirectory?: string | null
  /** Explorer column width as a percentage of the Files panel. */
  workspaceTreeWidth?: number
  /** Active resident right-panel surface. Missing snapshots default to workspace. */
  detailsMode?: DetailsMode
}
