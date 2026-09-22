/** Open WebUI table action layout adapted to the existing DSH renderer and controls. */
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button } from '../Button.tsx'
import { Tooltip } from '../Tooltip.tsx'
import { IconCheckOutline16, IconCopyOutline16, IconDownloadOutline16 } from '../icons/index.tsx'
import { copyTable, tableCsvBlob } from './table-export.ts'
import css from './MarkdownText.module.css'

/**
 * A locally scrollable table with keyboard/touch-accessible copy and CSV controls.
 * @param props - The already-rendered table and its owner's localized action labels.
 * @returns A table viewport and compact action row; export work runs only on click.
 */
export function TableBlock({ children, copyLabel = '复制', copiedLabel = '复制成功', downloadLabel = '下载' }: {
  children: ReactNode
  copyLabel?: string | undefined
  copiedLabel?: string | undefined
  downloadLabel?: string | undefined
}) {
  const viewport = useRef<HTMLDivElement>(null)
  const pending = useRef(false)
  const generation = useRef(0)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const [copied, setCopied] = useState(false)
  useEffect(() => () => {
    generation.current += 1
    if (timer.current !== undefined) clearTimeout(timer.current)
  }, [])
  const copy = () => {
    const table = viewport.current?.querySelector('table')
    if (table == null || pending.current || copied) return
    pending.current = true
    const epoch = generation.current
    void copyTable(table).then(ok => {
      if (epoch !== generation.current) return
      pending.current = false
      if (!ok) return
      setCopied(true)
      timer.current = setTimeout(() => { setCopied(false) }, 1000)
    })
  }
  const download = () => {
    const table = viewport.current?.querySelector('table')
    if (table == null) return
    const url = URL.createObjectURL(tableCsvBlob(table))
    const link = table.ownerDocument.createElement('a')
    link.href = url
    link.download = 'table.csv'
    link.click()
    // Allow the browser to acquire the download before releasing its object URL.
    setTimeout(() => { URL.revokeObjectURL(url) }, 1000)
  }
  return <div className={css.tableBlock}>
    <div ref={viewport} className={css.tableScroll} tabIndex={0}>{children}</div>
    <div className={css.tableActions} data-copy-ignore="">
      <Tooltip label={copied ? copiedLabel : copyLabel} side="top"><span>
        <Button size="sm" className={css.tableAction} aria-label={copied ? copiedLabel : copyLabel} onClick={copy}>
          {copied ? <IconCheckOutline16 /> : <IconCopyOutline16 />}
        </Button>
      </span></Tooltip>
      <Tooltip label={`${downloadLabel} CSV`} side="top"><span>
        <Button size="sm" className={css.tableAction} aria-label={`${downloadLabel} CSV`} onClick={download}>
          <IconDownloadOutline16 />
        </Button>
      </span></Tooltip>
    </div>
  </div>
}
