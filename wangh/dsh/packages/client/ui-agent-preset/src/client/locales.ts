/** Locale bundles for the agent-preset settings row, hero chip, header label, and management section. */

/** Locale keys these surfaces render. */
export type AgentPresetSettingsKey =
  | 'title' | 'description' | 'loading' | 'error' | 'userTrust' | 'customCapability' | 'seatHint' | 'headerHint'
  | 'nav' | 'sectionIntro' | 'builtIn' | 'setDefault' | 'view'
  | 'presetStandardName' | 'presetStandardDescription'
  | 'presetMinimalName' | 'presetMinimalDescription'
  | 'presetStandardTagline' | 'presetMinimalTagline'
  | 'duplicate' | 'duplicateUnavailable' | 'delete' | 'presetId' | 'presetIdPlaceholder' | 'copyOf'
  | 'displayName' | 'displayNamePlaceholder'
  | 'inUse' | 'noDescription' | 'builtInGroup' | 'customGroup'
  | 'brokenBadge' | 'brokenNoCopy'
  | 'composition' | 'cancel' | 'close' | 'retry'
  | 'copyTitle' | 'copyIntro' | 'create' | 'creating'
  | 'idRequired' | 'idInvalid' | 'idTaken'
  | 'deleteTitle' | 'deleteDescription' | 'deleteConfirm' | 'deleting'

/** English copy. */
export const en: Record<AgentPresetSettingsKey, string> = {
  title: 'Default mode',
  description: 'Chat provides fast development tools. Work provides the complete workflow and all capabilities.',
  loading: 'Loading modes…',
  error: 'Could not load modes.',
  userTrust: 'Custom',
  customCapability: 'A user-defined tool and extension configuration copied from Chat or Work.',
  seatHint: 'Mode for the conversation you are about to start',
  headerHint: 'The mode this conversation started with',
  nav: 'Modes',
  sectionIntro:
    'Choose Chat for direct tasks or Work for planning and multi-step workflows before a new conversation starts. Extensions add capabilities to that conversation. '
    + 'A custom mode saves a named Chat or Work configuration with its own extension and tool choices.',
  builtIn: 'Built-in',
  setDefault: 'Set as default',
  view: 'View',
  presetStandardName: 'Work',
  presetStandardDescription:
    'Complete workflow — Planning, tasks, background jobs, team collaboration, and all capabilities',
  presetStandardTagline: 'Enterprise Suite',
  presetMinimalName: 'Chat',
  presetMinimalDescription: 'Instant execution — Shell, files, code, web search',
  presetMinimalTagline: 'Quick Development',
  duplicate: 'Duplicate',
  duplicateUnavailable: 'Custom mode storage is unavailable',
  delete: 'Delete',
  presetId: 'Identifier',
  presetIdPlaceholder: 'my-agent',
  displayName: 'Name',
  displayNamePlaceholder: 'Shown in the picker; defaults to the identifier',
  inUse: 'In use',
  builtInGroup: 'Built-in',
  customGroup: 'Custom modes',
  noDescription: 'No description.',
  brokenBadge: 'Failed to load',
  brokenNoCopy: 'A preset that failed to load cannot be duplicated',
  copyOf: 'Copied from',
  composition: 'Base mode configuration',
  cancel: 'Cancel',
  close: 'Close',
  retry: 'Retry',
  copyTitle: 'Create custom mode',
  copyIntro: 'Choose Chat or Work as the base. After creating the mode, select it before the first message and use Extensions to configure its saved capabilities.',
  create: 'Create',
  creating: 'Creating…',
  idRequired: 'Give the preset an identifier.',
  idInvalid: 'Use lowercase letters, digits, and hyphens, starting with a letter or digit.',
  idTaken: 'A preset with this identifier already exists.',
  deleteTitle: 'Delete this preset?',
  deleteDescription: 'The custom mode is deleted. Existing conversations keep their current configuration.',
  deleteConfirm: 'Delete',
  deleting: 'Deleting…',
}

/** Simplified Chinese copy. */
export const zh: Record<AgentPresetSettingsKey, string> = {
  title: '默认模式',
  description: 'Chat 用于快速开发；Work 提供完整工作流和全部能力。',
  loading: '正在加载模式…',
  error: '无法加载模式。',
  userTrust: '自定义',
  customCapability: '从 Chat 或 Work 复制并由用户定义工具与拓展组合。',
  seatHint: '即将开始的对话所用的模式',
  headerHint: '本对话开始时采用的模式',
  nav: '模式',
  sectionIntro: '新对话开始前，直接任务选择 Chat，需要计划与多步工作流时选择 Work；拓展为当前对话增加能力。自定义模式以 Chat 或 Work 为基础，保存用户命名的拓展与工具组合。',
  builtIn: '内置',
  setDefault: '设为默认',
  view: '查看',
  presetStandardName: 'Work',
  presetStandardDescription:
    '完整工作流 - 规划、任务、后台作业、团队协作及全部技能\nComplete workflow — Planning, tasks, background jobs, team collaboration, and all capabilities',
  presetStandardTagline: '企业协作 · Enterprise Suite',
  presetMinimalName: 'Chat',
  presetMinimalDescription:
    '即时执行 - Shell、文件、代码、网络搜索\nInstant execution — Shell, files, code, web search',
  presetMinimalTagline: '快速开发 · Quick Development',
  duplicate: '复制',
  duplicateUnavailable: '自定义模式存储当前不可用',
  delete: '删除',
  presetId: '标识符',
  presetIdPlaceholder: 'my-agent',
  displayName: '名称',
  displayNamePlaceholder: '选择器中显示的名字，缺省用标识符',
  inUse: '当前使用',
  builtInGroup: '内置',
  customGroup: '自定义模式',
  noDescription: '暂无描述。',
  brokenBadge: '加载失败',
  brokenNoCopy: '预设加载失败，不能复制',
  copyOf: '复制自',
  composition: '基础模式配置',
  cancel: '取消',
  close: '关闭',
  retry: '重试',
  copyTitle: '创建自定义模式',
  copyIntro: '以 Chat 或 Work 为基础创建模式。创建后在首条消息前选择该模式，再通过拓展配置并保存它的能力组合。',
  create: '创建',
  creating: '正在创建…',
  idRequired: '请填写标识符。',
  idInvalid: '只能使用小写字母、数字与连字符，且以字母或数字开头。',
  idTaken: '该标识符已被占用。',
  deleteTitle: '删除该预设？',
  deleteDescription: '该自定义模式将被删除；已经开始的对话保持当前配置。',
  deleteConfirm: '删除',
  deleting: '正在删除…',
}

/** Preset roster fields needed to resolve Web display copy. */
export interface PresetDisplaySource {
  /** Stable preset id. */
  readonly id: string
  /** Whether the deployment ships the preset or the user owns it. */
  readonly trust: 'system' | 'user'
  /** Unlocalized name published by the preset. */
  readonly name?: string
  /** Unlocalized description published by the preset. */
  readonly description?: string
}

/** Display copy resolved for the active Web locale. */
export interface PresetDisplayText {
  /** Localized built-in name or the preset's own fallback name. */
  readonly name: string
  /** Localized built-in description or the preset's own description. */
  readonly description?: string
  /** Short mode tagline shown in the hero picker. */
  readonly tagline?: string
}

/** The two product modes WangH exposes. */
export type WanghPresetMode = 'minimal' | 'standard'

/**
 * Resolve a public preset id to its visual mode.
 * @param id - host preset id.
 * @returns the visible WangH mode, or `undefined` for hidden and user presets.
 */
export function wanghPresetMode(id: string): WanghPresetMode | undefined {
  if (id === 'minimal' || id === 'standard') return id
  return undefined
}

interface PresetLocaleKeys {
  readonly name: AgentPresetSettingsKey
  readonly description: AgentPresetSettingsKey
  readonly tagline: AgentPresetSettingsKey
}

const BUILT_IN_PRESET_KEYS: Readonly<Record<WanghPresetMode, PresetLocaleKeys>> = {
  standard: {
    name: 'presetStandardName', description: 'presetStandardDescription', tagline: 'presetStandardTagline',
  },
  minimal: {
    name: 'presetMinimalName', description: 'presetMinimalDescription', tagline: 'presetMinimalTagline',
  },
}

/**
 * Resolve preset display copy without making user-authored metadata translatable.
 * @param preset - roster row whose copy is being rendered.
 * @param t - active Web locale lookup.
 * @returns localized copy for a known shipped preset, otherwise file metadata.
 */
export function presetDisplayText(
  preset: PresetDisplaySource,
  t: (key: AgentPresetSettingsKey) => string,
): PresetDisplayText {
  const mode = preset.trust === 'system' ? wanghPresetMode(preset.id) : undefined
  const keys = mode === undefined ? undefined : BUILT_IN_PRESET_KEYS[mode]
  if (keys !== undefined) {
    return {
      name: t(keys.name),
      description: t(keys.description),
      tagline: t(keys.tagline),
    }
  }
  return {
    name: preset.name ?? preset.id,
    ...preset.description === undefined ? {} : { description: preset.description },
  }
}
