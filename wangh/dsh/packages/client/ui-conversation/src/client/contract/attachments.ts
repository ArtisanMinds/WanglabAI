/** Pending files shared by draft persistence and attachment presentation. */
import type { ReferenceInsert } from '@deepseek-ai/dsh-client-ui-input-trigger/client'

/** A staged upload or existing workspace reference kept outside the draft text. */
export interface DraftFileAttachment {
  /** Stable draft identity, or the path of an already-uploaded workspace file. */
  readonly path: string
  /** User-owned cache entry; copied into the selected workspace only on send. */
  readonly attachmentId?: string
  /** Compact paste preview; original text lives in the owned staged file. */
  readonly pastedText?: { readonly lines: number; readonly preview: string }
  /** Existing reference-owner metadata, serialized only when the prompt is submitted. */
  readonly reference: ReferenceInsert
}
