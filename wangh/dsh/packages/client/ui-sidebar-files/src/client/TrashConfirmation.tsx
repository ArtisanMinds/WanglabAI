import type { ReactNode } from 'react'
import type { TranslateNS } from '@deepseek-ai/dsh-client-ui-slots'
import { Button, Modal, StateDot } from '@deepseek-ai/dsh-client-ui-primitives'

/**
 * Shared confirmation for the file menu and the selected file batch.
 * @param props - localized target description and the existing operation's busy/confirm/close callbacks.
 * @returns the shared Modal with the file manager's existing confirmation actions.
 */
export function TrashConfirmation({ open, busy, description, onClose, onConfirm, children, t }: {
  open: boolean
  busy: boolean
  description: string
  onClose: () => void
  onConfirm: () => void
  children?: ReactNode
  t: TranslateNS<'sidebarFiles'>
}): ReactNode {
  return <Modal open={open} title={t('file.trash')} description={description} closeLabel={t('file.cancel')}
    onClose={() => { if (!busy) onClose() }} footer={<>
      <Button variant="outline" disabled={busy} onClick={onClose}>{t('file.cancel')}</Button>
      <Button variant="primary" disabled={busy} icon={busy ? <StateDot state="ongoing" /> : undefined}
        onClick={onConfirm}>{busy ? t('file.movingToTrash') : t('file.confirm')}</Button>
    </>}>{children}</Modal>
}
