import type { CodeBlockProps, ReadBlockLabels } from '../src/index.ts'

export const markdownLabels: { code: Pick<CodeBlockProps, 'copyLabel' | 'copiedLabel'> } = {
  code: { copyLabel: '复制', copiedLabel: '复制成功' },
}

export const readBlockLabels: ReadBlockLabels = {
  showing: (shown, total) => `显示 ${shown} / ${total} 行`,
  copy: '复制', copied: '复制成功', collapseAria: '收起内容',
  expandAria: hidden => `展开其余 ${hidden} 行`,
  collapse: '收起', expand: hidden => `… 其余 ${hidden} 行`,
}
