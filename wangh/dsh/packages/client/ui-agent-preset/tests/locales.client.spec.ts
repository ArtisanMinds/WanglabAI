/** Web-localized copy for the two WangH modes and file copy for every other row. */

import { describe, expect, it } from 'vitest'
import { en, presetDisplayText, wanghPresetMode, zh } from '../src/client/locales.ts'

const translate = (bundle: typeof en) => (key: keyof typeof en): string => bundle[key]

describe('preset display copy', () => {
  it.each([
    ['standard', 'presetStandardName', 'presetStandardDescription', 'presetStandardTagline'],
    ['minimal', 'presetMinimalName', 'presetMinimalDescription', 'presetMinimalTagline'],
  ] as const)('localizes the shipped %s preset in English and Chinese', (id, nameKey, descriptionKey, taglineKey) => {
    const preset = { id, trust: 'system' as const, name: 'file name', description: 'file description' }

    expect(presetDisplayText(preset, translate(en)))
      .toEqual({ name: en[nameKey], description: en[descriptionKey], tagline: en[taglineKey] })
    expect(presetDisplayText(preset, translate(zh)))
      .toEqual({ name: zh[nameKey], description: zh[descriptionKey], tagline: zh[taglineKey] })
  })

  it('keeps file metadata for user and unknown system presets', () => {
    const fileCopy = { name: '我的标准', description: '团队自己的 preset。' }

    expect(presetDisplayText({ id: 'standard', trust: 'user', ...fileCopy }, translate(en)))
      .toEqual(fileCopy)
    expect(presetDisplayText({ id: 'deployment-extra', trust: 'system', ...fileCopy }, translate(en)))
      .toEqual(fileCopy)
    expect(presetDisplayText({ id: 'bare', trust: 'user' }, translate(en)))
      .toEqual({ name: 'bare' })
  })

  it('does not turn native cordis or the former creator alias into product modes', () => {
    expect(wanghPresetMode('cordis')).toBeUndefined()
    expect(wanghPresetMode('creator')).toBeUndefined()
  })
})
