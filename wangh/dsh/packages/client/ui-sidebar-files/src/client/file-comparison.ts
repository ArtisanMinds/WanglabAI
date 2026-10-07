/** Read-only document comparison returned by the authorized workspace service. */
export interface FileComparison {
  original: { name: string; notices: string[] }
  revised: { name: string; notices: string[] }
  additions: number
  deletions: number
  hunks: { header: string; lines: {
    type: 'context' | 'added' | 'removed'
    oldNumber: number | null
    newNumber: number | null
    content: string
  }[] }[]
}

/** Compare two paths after reauthorizing the active conversation. */
export type CompareWorkspaceFiles = (
  original: string, revised: string, ignoreWhitespace: boolean, signal: AbortSignal,
) => Promise<FileComparison>

const record = (value: unknown): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value)
const count = (value: unknown): value is number =>
  typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const lineNumber = (value: unknown): boolean => value === null || (count(value) && value > 0)
const fileInfo = (value: unknown): boolean => record(value) && typeof value.name === 'string'
  && Array.isArray(value.notices) && value.notices.every(notice => typeof notice === 'string')

/**
 * Validate executor JSON before the comparison view reads it.
 * @param value - decoded workspace-service response.
 * @returns the comparison, or null for an incompatible response.
 */
function isComparison(value: unknown): value is FileComparison {
  if (!record(value) || !fileInfo(value.original) || !fileInfo(value.revised)
    || !count(value.additions) || !count(value.deletions) || !Array.isArray(value.hunks)) return false
  for (const hunk of value.hunks) {
    if (!record(hunk) || typeof hunk.header !== 'string' || !Array.isArray(hunk.lines)) return false
    for (const line of hunk.lines) {
      if (!record(line) || (line.type !== 'context' && line.type !== 'added' && line.type !== 'removed')
        || !lineNumber(line.oldNumber) || !lineNumber(line.newNumber) || typeof line.content !== 'string') return false
    }
  }
  return true
}

/** Decode only validated comparison responses. */
export function parseFileComparison(value: unknown): FileComparison | null {
  return isComparison(value) ? value : null
}
