/**
 * The preset picker both surfaces render: a menu of presets over a button
 * naming the current one.
 *
 * The settings row and the composer seat differ in where they sit, what they
 * call the current value, and when they refuse a pick — not in how the picker
 * itself behaves. Trust is the one thing the list always says: a locally
 * authored preset is exactly as privileged as the plugins it names, so the
 * label marks it rather than presenting every preset as shipped and vetted.
 */

import { IconChevronDownOutline14, Menu } from '@deepseek-ai/dsh-client-ui-primitives'
import type { AgentPresetOption } from './settings-store.ts'
import { presetDisplayText, wanghPresetMode, type AgentPresetSettingsKey } from './locales.ts'
import css from './PresetMenu.module.css'

/** What one surface passes to the shared picker. */
export interface PresetMenuProps {
  /** Presets to offer, in roster order. */
  options: readonly AgentPresetOption[]
  /** The preset the button names and the menu marks selected. */
  selectedId: string
  /** Text on the button; the surfaces word a pending roster differently. */
  label: string
  /** Active Web locale lookup. */
  t: (key: AgentPresetSettingsKey) => string
  /** Class for the trigger button, owned by the calling surface. */
  buttonClassName: string | undefined
  /** Class for the chevron, owned by the calling surface. */
  chevronClassName: string | undefined
  /** Whether the trigger refuses interaction. */
  disabled: boolean
  /** Whether the menu is open — the surface owns this so it can force it shut. */
  open: boolean
  /** Report the menu's next open state. */
  onOpenChange: (open: boolean) => void
  /** Called with the picked preset once the menu has closed. */
  onSelect: (id: string) => void
}

/**
 * Render the preset picker.
 * @param props - the calling surface's copy, styling, and handlers.
 * @returns the menu and its trigger.
 */
export function PresetMenu({
  options, selectedId, label, t, buttonClassName, chevronClassName,
  disabled, open, onOpenChange, onSelect,
}: PresetMenuProps) {
  const selectedOption = options.find(option => option.id === selectedId)
  const selectedMode = selectedOption?.trust === 'system'
    ? wanghPresetMode(selectedOption.id)
    : undefined
  const selectedLabel = selectedOption?.trust === 'user'
    ? `${label} · ${t('userTrust')}`
    : label
  return (
    <Menu
      open={open}
      onClose={() => { onOpenChange(false) }}
      items={options.map((option) => {
        const name = presetDisplayText(option, t).name
        const mode = option.trust === 'system' ? wanghPresetMode(option.id) : undefined
        return {
          id: option.id,
          // All preset surfaces resolve copy the same way; the id is addressing,
          // not a label, except where no display name exists.
          label: (
            <span className={css.option} data-mode={mode}>
              {mode !== undefined && <span className={css.mark} aria-hidden="true" />}
              <span>{option.trust === 'user' ? `${name} · ${t('userTrust')}` : name}</span>
            </span>
          ),
        }
      })}
      selectedId={selectedId}
      onSelect={(id) => {
        onOpenChange(false)
        onSelect(id)
      }}
      align="end"
      portal
      anchor={(
        <button
          type="button"
          className={buttonClassName}
          aria-haspopup="menu"
          aria-expanded={open}
          disabled={disabled}
          data-mode={selectedMode}
          onClick={() => { onOpenChange(!open) }}
        >
          {selectedMode !== undefined && (
            <span className={css.mark} data-mode={selectedMode} aria-hidden="true" />
          )}
          {selectedLabel}
          <IconChevronDownOutline14 className={chevronClassName} />
        </button>
      )}
    />
  )
}
