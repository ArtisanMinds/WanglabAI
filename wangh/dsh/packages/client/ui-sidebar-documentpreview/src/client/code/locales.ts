/** Locale-owned code renderer name and CodeBlock controls. */
import type {} from '@deepseek-ai/dsh-client-ui-slots/client'

declare module '@deepseek-ai/dsh-client-ui-slots/client' {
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

/** Japanese copy, checked against the English keys. */
export const ja = {
  ...en,
  'title': 'コード',
  'copy': 'コピー',
  'copied': 'コピーしました',
} satisfies Record<keyof typeof en, string>

/** Spanish dictionary, checked against the English keys. */
export const es = {
  ...en,
  title: 'Código',
  copy: 'Copiar',
  copied: 'Copiado',
} satisfies Record<keyof typeof en, string>

/** French dictionary, checked against the English keys. */
export const fr = {
  ...en,
  title: 'Coder',
  copy: 'Copier',
  copied: 'Copié',
} satisfies Record<keyof typeof en, string>

/** German dictionary, checked against the English keys. */
export const de = {
  ...en,
  title: 'Code',
  copy: 'Kopieren',
  copied: 'Kopiert',
} satisfies Record<keyof typeof en, string>

/** Russian dictionary, checked against the English keys. */
export const ru = {
  ...en,
  title: 'Код',
  copy: 'Копировать',
  copied: 'Скопировано',
} satisfies Record<keyof typeof en, string>

/** Portuguese dictionary, checked against the English keys. */
export const pt = {
  ...en,
  title: 'Código',
  copy: 'Copiar',
  copied: 'Copiado',
} satisfies Record<keyof typeof en, string>
