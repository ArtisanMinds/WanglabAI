/** Presentation of known built-in context carried by current and historical session records. */

type HistoryContextKey = `historyContext.${
  | 'runtime' | 'directory' | 'access' | 'approval' | 'time' | 'catalog' | 'officialPlugins'
  | 'implementation' | 'implementationDetails' | 'webInterface' | 'webInterfaceValue' | 'entriesMore'
  | 'cleared' | 'directoryValue' | 'readOnly' | 'readOnlyLegacy' | 'workspaceWrite' | 'workspaceWriteLegacy'
  | 'extraRoots' | 'temporary' | 'fullAccess' | 'fullAccessLegacy' | 'approvalAsk' | 'approvalNever'
  | 'sampled' | 'date' | 'zone' | 'zoneMixed' | 'zoneUnavailable' | 'elapsedMessage' | 'elapsedStep'
  | 'durationUnavailable' | 'day' | 'hour' | 'minute' | 'second'
  | 'officialPluginsDescription' | 'officialPluginsWithConnectors'
}`

type Translate = (key: HistoryContextKey, params?: Record<string, unknown>) => string

export interface HistorySection {
  name: string
  text: string
}

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined
}

function readEntries(source: unknown, key: string, field: 'text' | 'description'): HistorySection[] | undefined {
  const items: unknown = record(source)?.[key]
  if (!Array.isArray(items)) return undefined
  const entries: HistorySection[] = []
  for (const item of items as unknown[]) {
    const value = record(item)
    const name = value?.['name']
    const text = value?.[field]
    if (typeof name !== 'string' || name === '' || typeof text !== 'string') return undefined
    entries.push({ name, text })
  }
  return entries
}

export function historySnapshotSections(source: unknown): HistorySection[] | undefined {
  return readEntries(source, 'sections', 'text')
}

export function historyCatalogEntries(source: unknown): HistorySection[] | undefined {
  return readEntries(source, 'entries', 'description')
}

export function historyContextKind(source: unknown): 'runtime-context' | 'time-context' | 'skill-catalog' | undefined {
  const value = record(source)
  switch (value?.['kind']) {
    case 'runtime-context': return 'runtime-context'
    case 'time-context': return 'time-context'
    case 'skill-catalog': return 'skill-catalog'
    case 'plugin': return value['plugin'] === '@deepseek-ai/dsh-system-prompt' ? 'runtime-context' : undefined
    default: return undefined
  }
}

export function historyProducerLabel(source: unknown, label: string | null, t: Translate): string | null {
  switch (historyContextKind(source)) {
    case 'runtime-context': return t('historyContext.runtime')
    case 'time-context': return t('historyContext.time')
    case 'skill-catalog': return t('historyContext.catalog')
    default: {
      const value = record(source)
      return value?.['kind'] === 'skill-invocation' && value['name'] === 'official-plugins'
        ? t('historyContext.officialPlugins')
        : label
    }
  }
}

export function historySectionLabel(name: string, t: Translate): string {
  switch (name) {
    case 'working-directory:current': return t('historyContext.directory')
    case 'sandbox:policy': return t('historyContext.access')
    case 'approval:policy': return t('historyContext.approval')
    case 'time-context': return t('historyContext.time')
    case 'harness:identity': return 'WangH'
    case 'harness:source': return t('historyContext.implementation')
    case 'app:web-surface': return t('historyContext.webInterface')
    default: return name
  }
}

// Runtime producers quote path values with JSON, including embedded quotes and backslashes.
const QUOTED_PATH = /"(?:[^"\\]|\\.)*"/.source
const PATH_LIST = `\\[(?:${QUOTED_PATH}(?:,${QUOTED_PATH})*)?\\]`
const WORKING_DIRECTORY = new RegExp(`^Current working directory: (${QUOTED_PATH})\\.$`)
const IMPLEMENTATION_CHECKOUT = new RegExp(`^Current DeepSeek Harness implementation checkout: ${QUOTED_PATH}\\.$`)
const WEB_GUI = new RegExp(`^Current DeepSeek Harness Web GUI URL: (${QUOTED_PATH})\\.$`)
const IMPLEMENTATION_GUIDANCE = 'Use this checkout only to inspect or extend DSH itself.'
const MANAGED_WORKSPACE = /^\/home\/user\/workspace\/\.wangh\/chats\/[0-9a-f]{64}(?=\/|$)/

function displayWorkspacePath(path: string): string {
  let decoded: unknown
  try { decoded = JSON.parse(path) } catch { return path }
  if (typeof decoded !== 'string' || !MANAGED_WORKSPACE.test(decoded)) return path
  return decoded.replace(MANAGED_WORKSPACE, '~')
}

const WORKSPACE_WRITE = new RegExp(
  `^Current DSH file policy: workspace-write\\. Any available operation enforced by the DSH file sandbox may modify files under the session workspace: (${QUOTED_PATH})\\.`
  + `(?: Additional writable directories: (${PATH_LIST})\\. On Windows, these additional grants apply to file tools only, not sandboxed processes\\.)?`
  + ' Some platform temporary areas may also be writable\\.$',
)
const WORKSPACE_WRITE_LEGACY = new RegExp(
  `^Workspace access: workspace-write\\. Available file and shell operations may modify files under the assigned workspace: (${QUOTED_PATH})\\.`
  + ' Some runtime temporary areas may also be writable\\.$',
)
const FIXED_CONTEXT = new Map<string, HistoryContextKey>([
  ['Current DSH file policy: read-only. Any available operation enforced by the DSH file sandbox cannot modify files in the standing mode. Do not refuse a required modification from this policy alone: try an available tool normally and follow any denial and escalation guidance it returns.', 'historyContext.readOnly'],
  ['Workspace access: read-only. Available file and shell operations may inspect the assigned runtime, but they cannot modify files in this mode. Try the available operation normally and follow any denial it returns.', 'historyContext.readOnlyLegacy'],
  ['Workspace access: full. Available file and shell operations may modify any path exposed by the assigned runtime.', 'historyContext.fullAccess'],
  ['Current DSH file policy: danger-full-access. The DSH file sandbox does not restrict file modifications by available operations.', 'historyContext.fullAccessLegacy'],
  ['Approvals: disabled for this session. Operations that require approval are rejected automatically; use only the capabilities currently available.', 'historyContext.approvalNever'],
  ['Approval prompts are enabled in this session: operations that require approval may ask through the configured answerers; without an available answerer, the request fails closed.', 'historyContext.approvalAsk'],
])

function localizeTimeZone(text: string, t: Translate): string {
  const match = /^Browser time zone for this request: ([^\n]+)\. (Interpret otherwise-unqualified dates and times in this zone\.|Ask the user to clarify otherwise-unqualified dates and times\.)$/.exec(text)
  if (!match) return text
  const [, zone, advice] = match
  if (advice?.startsWith('Interpret ')) return t('historyContext.zone', { zone })
  if (zone === 'unavailable') return t('historyContext.zoneUnavailable')
  if (zone?.startsWith('mixed ')) return t('historyContext.zoneMixed', { zones: zone.slice('mixed '.length) })
  return text
}

function localizeTime(text: string, t: Translate): string {
  const date = /^Today's date: (\d{4}-\d{2}-\d{2}) \(([^\n]+)\)\.\n(Browser time zone for this request: [^\n]+)$/.exec(text)
  if (date) return `${t('historyContext.date', { date: date[1], zone: date[2] })}\n${localizeTimeZone(date[3]!, t)}`

  const match = /^Time sampled while preparing turn (\d+), step (\d+): ([^\n]+)\n(Browser time zone for this request: [^\n]+)\nElapsed since the preceding (model-visible message|step context): (unavailable|(?:\d+d )?(?:\d+h )?(?:\d+m )?\d+s)\.$/.exec(text)
  if (!match) return text
  const [, turn, step, timestamp, zone, baseline, elapsed] = match

  const durationUnits = {
    d: 'historyContext.day', h: 'historyContext.hour', m: 'historyContext.minute', s: 'historyContext.second',
  } as const
  const duration = elapsed === 'unavailable'
    ? t('historyContext.durationUnavailable')
    : elapsed?.split(' ').map(part => {
      const unit = part.slice(-1) as keyof typeof durationUnits
      return t(durationUnits[unit], { value: part.slice(0, -1) })
    }).join(' ')
  return [
    t('historyContext.sampled', { turn, step, timestamp }),
    localizeTimeZone(zone!, t),
    t(baseline === 'step context' ? 'historyContext.elapsedStep' : 'historyContext.elapsedMessage', { duration }),
  ].join('\n')
}

export function historySectionText(name: string, text: string, t: Translate): string {
  if (name === 'working-directory:current') {
    const match = WORKING_DIRECTORY.exec(text)
    return match === null ? text : t('historyContext.directoryValue', { path: displayWorkspacePath(match[1]!) })
  }
  if (name === 'harness:source') {
    const known = IMPLEMENTATION_CHECKOUT.test(text)
      || (text.endsWith(IMPLEMENTATION_GUIDANCE) && (
        text.startsWith('The DeepSeek Harness implementation checkout is at ')
        || text.startsWith('The runtime context names the DeepSeek Harness implementation checkout. ')
      ))
    return known ? t('historyContext.implementationDetails') : text
  }
  if (name === 'app:web-surface') {
    const match = WEB_GUI.exec(text)
    return match === null ? text : t('historyContext.webInterfaceValue', { url: match[1] })
  }
  if (name === 'time-context') return localizeTime(text, t)
  if (name !== 'sandbox:policy' && name !== 'approval:policy') return text

  const fixed = FIXED_CONTEXT.get(text)
  if (fixed !== undefined) return t(fixed)
  if (name !== 'sandbox:policy') return text
  const workspace = WORKSPACE_WRITE.exec(text)
  if (workspace !== null) {
    const [, path, paths] = workspace
    const lines = [t('historyContext.workspaceWrite', { path: displayWorkspacePath(path!) })]
    if (paths !== undefined) {
      const displayed = paths.replace(new RegExp(QUOTED_PATH, 'g'), path => displayWorkspacePath(path))
      lines.push(t('historyContext.extraRoots', { paths: displayed }))
    }
    lines.push(t('historyContext.temporary'))
    return lines.join('\n')
  }
  const legacy = WORKSPACE_WRITE_LEGACY.exec(text)
  return legacy === null ? text : t('historyContext.workspaceWriteLegacy', { path: displayWorkspacePath(legacy[1]!) })
}

const CLEARED = '<system-reminder>\nCurrent runtime context: none. Earlier runtime-context snapshots no longer apply.\n</system-reminder>'
const LEGACY_CONTEXT_FRAME = /^(?:<system-reminder>\n)?(?:Current runtime context\. This snapshot supersedes earlier runtime-context snapshots\.|The following information describes your current session:|The following information describes your current session\. It replaces earlier versions of this context, including any retained in conversation summaries\.)\n\n([\s\S]*?)(?:\n<\/system-reminder>)?$/

export function historyContextText(source: unknown, text: string, t: Translate): string {
  const kind = historyContextKind(source)
  if (kind === 'time-context') {
    const match = /^<system-reminder>\n([\s\S]*)\n<\/system-reminder>$/.exec(text)
    const inner = match?.[1] ?? text
    const translated = localizeTime(inner, t)
    return translated === inner ? text : translated
  }
  if (kind !== 'runtime-context') return text
  if (text === CLEARED) return t('historyContext.cleared')
  const frame = LEGACY_CONTEXT_FRAME.exec(text)
  if (frame?.[1] === undefined) return text
  const sections = frame[1].split('\n\n')
  const translated = sections.map(part => {
    for (const name of ['working-directory:current', 'sandbox:policy', 'approval:policy', 'harness:source', 'app:web-surface']) {
      const localized = historySectionText(name, part, t)
      if (localized !== part) return localized
    }
    return part
  })
  if (translated.every((part, index) => part === sections[index])) return text
  return [t('historyContext.runtime'), ...translated].join('\n\n')
}

const OFFICIAL_DESCRIPTION = /^Check DSH’s plugins when the user asks how to do something in this app, whether it can, or says a capability is missing or should change: input, thinking or title display, session search, terminals, worktrees, desktop control, automation, access, approvals, badges or signatures, plugin sources(?:; or a task needs ([^\n]+))?\. Not a request to develop DSH, even in its repo: load before reading files\. Not for other tasks or quoted wishes\.$/

export function historyCatalogEntry(entry: HistorySection, t: Translate): HistorySection {
  if (entry.name !== 'official-plugins') return entry
  const match = OFFICIAL_DESCRIPTION.exec(entry.text)
  if (match === null) return entry
  return {
    name: t('historyContext.officialPlugins'),
    text: match[1] === undefined
      ? t('historyContext.officialPluginsDescription')
      : t('historyContext.officialPluginsWithConnectors', { apps: match[1] }),
  }
}
