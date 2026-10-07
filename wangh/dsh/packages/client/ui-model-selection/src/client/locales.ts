/**
 * `model` namespace dictionaries.
 *
 * `trigger.selectAria` intentionally matches `trigger.fallback` but remains a
 * separate key: the visible fallback label and the accessible name of
 * an unset trigger are free to diverge per locale, and folding it into
 * `trigger.aria` would announce the degenerate "Select model, current Select
 * model".
 */

/** Simplified Chinese dictionary (the key-set source of truth). */
export const zh = {
  'provider.account': 'DeepSeek 账号',
  'command.label': '模型',
  'command.description': '选择本会话使用的模型',
  'option.loadError': '目录加载失败：{message}',
  'trigger.fallback': '请选择模型',
  'trigger.loading': '正在加载模型…',
  'trigger.selectAria': '请选择模型',
  'trigger.aria': '选择模型，当前 {model}',
  'trigger.ariaEffort': '选择模型，当前 {model}，推理等级 {effort}',
  'trigger.ariaImage': '选择模型，当前 {model}，图像尺寸 {size}',
  'menu.aria': '模型设置',
  'menu.model': '模型',
  'menu.pinned': '置顶',
  'menu.search': '搜索模型',
  'menu.preferences': '管理模型',
  'menu.effort': '推理等级',
  'image.resolution': '质量',
  'image.aspectRatio': '尺寸',
  'image.auto': '自动',
  'image.adjustable': '可调尺寸',
  'image.highDefinition': '高清输出',
  'image.autoDescription': '由模型和参考图片确定比例',
  'modality.input': '输入',
  'modality.output': '输出',
  'modality.text': '文本',
  'modality.image': '图片',
  'modality.unsupported': '不支持',
  'price.input': '输入',
  'price.output': '输出',
  'price.tokens': '每百万 tokens',
  'price.request': '每次',
  'price.unavailable': '价格暂不可用',
  'status.loading': '正在刷新模型列表…',
  'error.action': '模型操作失败：{message}',
  'error.sessionInUse': '当前会话已被占用，可能是其他正在运行的 DSH 导致的（如其他 dsh web、桌面端），请退出其他正在运行的 DSH 后重试。',
  'action.reload': '重新加载',
  'warning.groupLoad': '{name} 加载失败：{message}',
  'search.placeholder': '搜索模型…',
  'search.clear': '清除搜索',
  'search.empty': '没有匹配的模型。',
  'empty.models': '没有可用的模型。',
  'empty.efforts': '当前模型未提供推理等级。',

  'effort.providerDefault': '默认',
} satisfies Record<string, string>

/** The model namespace key union. */
export type ModelKey = keyof typeof zh

/** English dictionary, checked complete against the zh key set. */
export const en = {
  'provider.account': 'DeepSeek Account',
  'command.label': 'Model',
  'command.description': 'Select the model for this conversation',
  'option.loadError': 'Catalog failed to load: {message}',
  'trigger.fallback': 'Select model',
  'trigger.loading': 'Loading models…',
  'trigger.selectAria': 'Select model',
  'trigger.aria': 'Select model, current {model}',
  'trigger.ariaEffort': 'Select model, current {model}, reasoning effort {effort}',
  'trigger.ariaImage': 'Select model, current {model}, image size {size}',
  'menu.aria': 'Model settings',
  'menu.model': 'Model',
  'menu.pinned': 'Pinned',
  'menu.search': 'Search models',
  'menu.preferences': 'Manage models',
  'menu.effort': 'Effort',
  'image.resolution': 'Quality',
  'image.aspectRatio': 'Size',
  'image.auto': 'Auto',
  'image.adjustable': 'Adjustable size',
  'image.highDefinition': 'High-resolution output',
  'image.autoDescription': 'Use the model and reference image aspect ratio',
  'modality.input': 'Input',
  'modality.output': 'Output',
  'modality.text': 'Text',
  'modality.image': 'Image',
  'modality.unsupported': 'Not supported',
  'price.input': 'Input',
  'price.output': 'Output',
  'price.tokens': 'per million tokens',
  'price.request': 'per request',
  'price.unavailable': 'Price unavailable',
  'status.loading': 'Refreshing model list…',
  'error.action': 'Model operation failed: {message}',
  'error.sessionInUse': 'This session is already in use, possibly by another running DSH instance (such as dsh web or the desktop app). Quit other running DSH instances and try again.',
  'action.reload': 'Reload',
  'warning.groupLoad': '{name} failed to load: {message}',
  'search.placeholder': 'Search models…',
  'search.clear': 'Clear search',
  'search.empty': 'No matching models.',
  'empty.models': 'No models available.',
  'empty.efforts': 'This model provides no reasoning effort levels.',

  'effort.providerDefault': 'Default',
} satisfies Record<ModelKey, string>
