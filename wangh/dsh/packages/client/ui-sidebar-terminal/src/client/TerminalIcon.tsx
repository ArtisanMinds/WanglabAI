/** Terminal glyph for sidebar tab titles. */
import type { ReactNode } from 'react'
import { IconTerminalOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives/client'

/**
 * Render the tab title's terminal prompt in the surrounding text color.
 * @returns a decorative sixteen-pixel line glyph.
 */
export function TerminalIcon(): ReactNode {
  return <IconTerminalOutlineRegular />
}
