/** Web-localized copy for the two WangH modes and file copy for every other row. */

import { describe, expect, it } from 'vitest'
import { en, presetDisplayText, wanghPresetMode, zh } from '../src/client/locales.ts'

const translate = (bundle: typeof en) => (key: keyof typeof en): string => bundle[key]

describe('preset display copy', () => {
  it('keeps the published Chat tagline exact in both locales', () => {
    expect(en.presetMinimalTagline).toBe('Quick Development')
    expect(zh.presetMinimalTagline).toBe('快速开发')
  })

  it('uses one language per locale and describes the actual built-in tools', () => {
    expect(en.presetMinimalDescription)
      .toBe('Shell, files, and code')
    expect(en.presetStandardTagline).toBe('Multi-step work')
    expect(en.presetStandardDescription)
      .toBe('Tasks, goals, and background jobs')
    expect(zh.presetMinimalDescription).toBe(
      '终端、文件和代码',
    )
    expect(zh.presetStandardTagline).toBe('多步任务')
    expect(zh.presetStandardDescription).toBe(
      '任务跟踪、目标和后台作业',
    )
  })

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
