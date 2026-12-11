/** Compact token quantities shared by usage and context displays. */

/**
 * Format a token count with the existing DSH K/M precision.
 * @param value - Non-negative token quantity, including per-request averages.
 * @param formatUnit - Localized thousand or million template.
 * @returns Compact count, promoting rounded thousands to millions.
 */
export function compactTokenCount(
  value: number,
  formatUnit: (unit: 'thousand' | 'million', value: string) => string,
): string {
  const scaled = (candidate: number): string => candidate >= 100
    ? String(Math.round(candidate))
    : String(Math.round(candidate * 10) / 10)
  const count = Math.round(value)
  if (count < 1_000) return String(count)
  if (count < 999_500) return formatUnit('thousand', scaled(count / 1_000))
  return formatUnit('million', scaled(count / 1_000_000))
}
