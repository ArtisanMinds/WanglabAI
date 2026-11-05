/**
 * Public file-reference discovery records. This module contains types only so
 * generated Remote clients can consume it without Host runtime code.
 * @module @deepseek-ai/dsh-file-reference/types
 */

/** One path-only completion candidate inside the target session cwd. */
export interface FileReferenceCandidate {
  /** User-facing path accepted by normal prompts and filesystem tools. */
  path: string
  /**
   * User-facing location shown instead of `path`, such as `notes.md` for a
   * host address the user should not read; `path` stays the mention text.
   */
  label?: string
  /** Directories keep completion open; files finish the mention. */
  kind: 'file' | 'directory'
}
