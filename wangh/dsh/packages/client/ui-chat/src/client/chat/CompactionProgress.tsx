/** The same compact progress row serves automatic and manual compaction. */
import { IconCompactOutlineRegular } from '@deepseek-ai/dsh-client-ui-primitives'
import type { ChatViewSlotProps } from '../contract/slots.ts'
import css from './MessageItem.module.css'

export function CompactionProgress({ t }: { t: ChatViewSlotProps['t'] }) {
  return <div className={css.compactionProgress} role="status" data-state="running">
    <span className={css.compactionLeading} aria-hidden data-compaction-icon="context">
      <IconCompactOutlineRegular size={14} />
    </span>
    <span>{t('message.compaction.running')}<span className={css.compactionDots} aria-hidden="true">
      <span>.</span><span className={css.compactionSecondDot}>.</span><span className={css.compactionThirdDot}>.</span>
    </span></span>
  </div>
}
