/** Controlled native checkbox with a caller-owned visible and accessible label. */

import clsx from 'clsx'
import { IconCheckOutlineRegular } from './icons/index.tsx'
import css from './Checkbox.module.css'

/**
 * Render a labeled checkbox with native keyboard and form semantics.
 * @param props.checked - current checked state.
 * @param props.onChange - receives the requested checked state.
 * @param props.label - localized visible and accessible label.
 * @param props.disabled - whether the control refuses changes.
 * @param props.indeterminate - whether only part of the controlled group is selected.
 * @param props.hideLabel - keep the localized label accessible without drawing its text.
 * @param props.title - optional localized hover text.
 * @param props.className - extra class for the label's placement.
 * @param props.modalAutofocus - designate the input for the owning Modal's initial focus without React autoFocus.
 * @returns the label containing its checkbox.
 */
export function Checkbox({ checked, onChange, label, disabled = false, indeterminate = false, hideLabel = false, title, className, modalAutofocus = false }: {
  checked: boolean
  onChange: (next: boolean) => void
  label: string
  disabled?: boolean
  indeterminate?: boolean
  hideLabel?: boolean
  title?: string | undefined
  className?: string | undefined
  modalAutofocus?: boolean
}) {
  return (
    <label className={clsx(css.checkbox, className)} title={title}>
      <input type="checkbox" checked={checked} disabled={disabled} data-modal-autofocus={modalAutofocus || undefined} aria-checked={indeterminate ? 'mixed' : checked}
        ref={(input) => { if (input !== null) input.indeterminate = indeterminate }}
        onChange={(event) => { onChange(event.target.checked) }} />
      <span className={css.control} aria-hidden="true">
        {indeterminate ? <span className={css.mixed} /> : <IconCheckOutlineRegular size={12} />}
      </span>
      <span className={hideLabel ? css.hiddenLabel : undefined}>{label}</span>
    </label>
  )
}
