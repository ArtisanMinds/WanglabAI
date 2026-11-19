/*!
 * Sent-text recall adapted from LiveAgent components/chat/promptHistory.ts.
 * MIT License
 *
 * Copyright (c) 2026 Stack-Cairn
 *
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 *
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 *
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
import { persistenceName } from '@deepseek-ai/dsh-client-store'
import { dshStorageNamespace } from '@deepseek-ai/dsh-client-connection/embed'

export type PromptHistorySession<TDraft> = {
  /** Recallable prompts, oldest → newest, frozen at session entry. */
  entries: readonly string[]
  /** Index into entries of the prompt currently shown in the editor. */
  cursor: number
  /** Draft to restore when ↓ walks past the newest entry. */
  stash: TDraft
}

export type PromptHistoryStep<TDraft> =
  /** Not a history move — let the browser handle the key. */
  | { type: 'pass' }
  /** A history move with nowhere to go (already at the oldest entry). */
  | { type: 'consume' }
  | { type: 'apply'; text: string; session: PromptHistorySession<TDraft> }
  | { type: 'restore'; stash: TDraft }

const PROMPT_HISTORY_MAX_ENTRIES = 200

/**
 * Drops blank prompts, keeps only the most recent occurrence of duplicates,
 * and caps the list at PROMPT_HISTORY_MAX_ENTRIES (newest win). Order stays
 * oldest → newest.
 * @param raw - text in send order.
 * @returns the bounded, deduplicated history.
 */
export function normalizePromptHistoryEntries(raw: readonly string[]): string[] {
  const newestFirst: string[] = []
  const seen = new Set<string>()
  for (let index = raw.length - 1; index >= 0; index -= 1) {
    const entry = raw[index]
    if (!entry || entry.trim().length === 0 || seen.has(entry)) continue
    seen.add(entry)
    newestFirst.push(entry)
    if (newestFirst.length >= PROMPT_HISTORY_MAX_ENTRIES) break
  }
  return newestFirst.reverse()
}

/**
 * Step through accepted text while retaining the caller's complete draft.
 * @param args - navigation direction, caret boundaries, and lazy history/draft readers.
 * @returns native movement, a recalled entry, or the saved draft.
 */
export function stepPromptHistory<TDraft>(args: {
  direction: 'prev' | 'next'
  session: PromptHistorySession<TDraft> | null
  caretOnFirstLine: boolean
  caretOnLastLine: boolean
  /** Called lazily, only when ↑ actually enters a recall session. */
  loadEntries: () => readonly string[]
  /** Called lazily, only when ↑ actually enters a recall session. */
  makeStash: () => TDraft
}): PromptHistoryStep<TDraft> {
  const { direction, session } = args

  if (direction === 'prev') {
    if (!args.caretOnFirstLine) return { type: 'pass' }
    if (session) {
      if (session.cursor <= 0) return { type: 'consume' }
      const next = { ...session, cursor: session.cursor - 1 }
      return { type: 'apply', text: next.entries[next.cursor]!, session: next }
    }
    const entries = normalizePromptHistoryEntries(args.loadEntries())
    if (entries.length === 0) return { type: 'pass' }
    const entered: PromptHistorySession<TDraft> = {
      entries,
      cursor: entries.length - 1,
      stash: args.makeStash(),
    }
    return { type: 'apply', text: entries[entered.cursor]!, session: entered }
  }

  if (!session || !args.caretOnLastLine) return { type: 'pass' }
  if (session.cursor >= session.entries.length - 1) {
    return { type: 'restore', stash: session.stash }
  }
  const next = { ...session, cursor: session.cursor + 1 }
  return { type: 'apply', text: next.entries[next.cursor]!, session: next }
}

const STORAGE_KEY = 'dsh.composer.sent-text.v1'

function storageKey(): string {
  // The host scopes drafts as wangh:<userId>:<chatId>; sent text belongs to the account.
  const account = /^wangh:([^:]+):.+$/u.exec(dshStorageNamespace() ?? '')?.[1]
  return account === undefined ? persistenceName(STORAGE_KEY) : `dsh.wangh:${account}.${STORAGE_KEY.slice(4)}`
}

/**
 * Read at recall time so other tabs' accepted sends are visible without replacing a draft.
 * @param fallback - this session's history when browser storage is unavailable.
 * @returns accepted text from this account's browser history.
 */
export function loadPromptHistory(fallback: readonly string[] = []): readonly string[] {
  try {
    const raw = localStorage.getItem(storageKey())
    if (raw === null) return fallback
    const entries: unknown = JSON.parse(raw)
    return Array.isArray(entries)
      ? normalizePromptHistoryEntries(entries.filter((entry): entry is string => typeof entry === 'string'))
      : fallback
  } catch (_error) {
    // An unavailable browser store leaves the current session's history usable.
    return fallback
  }
}

/**
 * Save accepted composer text only; file contents and model-facing expansions never enter history.
 * @param text - the accepted draft's text before attachment serialization.
 * @param fallback - current in-memory history.
 * @returns updated history, including when storage is unavailable.
 */
export function rememberPrompt(text: string, fallback: readonly string[]): readonly string[] {
  const entries = normalizePromptHistoryEntries([...loadPromptHistory(fallback), text])
  try {
    localStorage.setItem(storageKey(), JSON.stringify(entries))
  } catch (_error) {
    // Storage quota or private mode must not interrupt an accepted message.
  }
  return entries
}
