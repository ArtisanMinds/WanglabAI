/**
 * `model` namespace dictionaries.
 *
 * `trigger.selectAria` reads identically to `trigger.fallback` today and is
 * still a separate key: the visible fallback label and the accessible name of
 * an unset trigger are free to diverge per locale, and folding it into
 * `trigger.aria` would announce the degenerate "Select model, current Select
 * model".
 */

/** Simplified Chinese dictionary (the key-set source of truth). */
export const zh = {
  'command.description': '选择本会话使用的模型',
  'option.loadError': '目录加载失败：{message}',
  'trigger.fallback': '选择模型',
  'trigger.selectAria': '选择模型',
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
  'image.aspectRatio': '比例',
  'image.auto': '自动',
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
  'action.reload': '重新加载',
  'warning.groupLoad': '{name} 加载失败：{message}',
  'empty.models': '没有可用的模型。',
  'blocked.composer': '当前模型不可用，请先选择模型',
  'empty.efforts': '当前模型未提供推理等级。',
} satisfies Record<string, string>

/** The model namespace key union. */
export type ModelKey = keyof typeof zh

/** English dictionary, checked complete against the zh key set. */
export const en = {
  'command.description': 'Select the model for this conversation',
  'option.loadError': 'Catalog failed to load: {message}',
  'trigger.fallback': 'Select model',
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
  'image.aspectRatio': 'Aspect ratio',
  'image.auto': 'Auto',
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
  'action.reload': 'Reload',
  'warning.groupLoad': '{name} failed to load: {message}',
  'empty.models': 'No models available.',
  'blocked.composer': 'This model is unavailable — select one to continue',
  'empty.efforts': 'This model provides no reasoning effort levels.',
} satisfies Record<ModelKey, string>
