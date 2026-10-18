import { useLayoutEffect } from 'react'
import type { ConversationWidthControlsProps } from '../contract/slots.ts'

/** Measure the shared width axis; user width is owned by General settings. */
export function ConversationWidthControls({ container }: ConversationWidthControlsProps) {
  useLayoutEffect(() => {
    if (container === null) return
    const target = container.parentElement ?? container
    let publishedWidth: number | undefined
    const publishWidth = (): void => {
      const width = container.offsetWidth
      if (width === publishedWidth) return
      target.style.setProperty('--dsh-conversation-column-width', `${width}px`)
      publishedWidth = width
    }
    const observer = new ResizeObserver(publishWidth)
    observer.observe(container)
    publishWidth()
    return () => { observer.disconnect() }
  }, [container])
  return null
}
