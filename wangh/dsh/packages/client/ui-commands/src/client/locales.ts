/** `command` namespace dictionaries (the popupSelect shell's copy). */

/** Simplified Chinese dictionary (the key-set source of truth). */
export const zh = {
  'search.placeholder': '搜索…',
  'search.aria': '筛选选项',
  'status.loading': '正在加载选项…',
  'status.applying': '正在应用…',
  'status.empty': '无选项',
  'overlay.aria': '/{command} 选项',
  'listbox.aria': '/{command} 匹配项',
  'notice.imagesUnsupported': '/{command} 不接受图片附件，请先移除图片',
  'catalog.compact': '压缩较早的对话上下文',
  'catalog.export': '将当前对话日志下载为 ZIP 文件',
  'catalog.goal': '设置或查看长期任务目标',
  'catalog.plan': '进入或退出计划模式',
} satisfies Record<string, string>

/** The command namespace key union. */
export type CommandKey = keyof typeof zh

/** English dictionary, checked complete against the zh key set. */
export const en = {
  'search.placeholder': 'Search…',
  'search.aria': 'Filter options',
  'status.loading': 'Loading options…',
  'status.applying': 'Applying…',
  'status.empty': 'No options',
  'overlay.aria': '/{command} options',
  'listbox.aria': '/{command} matches',
  'notice.imagesUnsupported': '/{command} does not accept image attachments; remove them first',
  'catalog.compact': 'Compact older conversation history',
  'catalog.export': 'Download this conversation log as a ZIP archive',
  'catalog.goal': 'Set or view a long-running task goal',
  'catalog.plan': 'Enter or leave plan mode',
} satisfies Record<CommandKey, string>
