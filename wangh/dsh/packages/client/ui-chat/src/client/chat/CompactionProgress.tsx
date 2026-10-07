/** The same compact progress row serves automatic and manual compaction. */
import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import css from './MessageItem.module.css'

export function CompactionProgress({ t }: { t: ChatViewSlotProps['t'] }) {
  return <div className={css.compactionProgress} role="status" data-state="running">
    <IconCompactOutlineRegular />
    <span>{t('message.compaction.running')}</span>
  </div>
}
