/** Locale-owned code renderer name and CodeBlock controls. */
import type {} from '@deepseek-ai/dsh-client-ui-slots'

declare module '@deepseek-ai/dsh-client-ui-slots' {
  interface LocaleNamespaceMap {
    /** Code document implementation name and copy controls. */
    sidebarCodePreview: keyof typeof zh
  }
}

/** Simplified Chinese dictionary and key source. */
export const zh = {
  title: '源码',
  copy: '复制',
  copied: '已复制',
  edit: '编辑', save: '保存', cancel: '取消', saving: '保存中', failed: '保存失败',
}

/** English dictionary with the same keys. */
export const en = {
  title: 'Source code',
  copy: 'Copy',
  copied: 'Copied',
  edit: 'Edit', save: 'Save', cancel: 'Cancel', saving: 'Saving', failed: 'Could not save file',
} satisfies Record<keyof typeof zh, string>
