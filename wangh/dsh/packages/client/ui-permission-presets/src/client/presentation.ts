import type { PermissionSettingsKey } from './locales.ts'

/** Machine value of the preset that requires an explicit GUI risk gate. */
export const FULL_ACCESS_PRESET = 'danger-full-access'

/**
 * Localize built-in presets at render time; custom labels remain host-owned.
 * @param value - preset machine value.
 * @param name - host-supplied preset name.
 * @param t - the current settings locale.
 * @returns the localized built-in name or unchanged custom name.
 */
export function displayPermissionPreset(
  value: string,
  name: string,
  t: (key: PermissionSettingsKey) => string,
): string {
  switch (value) {
    case 'read-only': return t('preset.readOnly')
    case 'workspace-write': return t('preset.workspaceWrite')
    case FULL_ACCESS_PRESET: return t('preset.fullAccess')
    default: return name
  }
}
