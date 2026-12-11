// @vitest-environment jsdom

import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render } from '@testing-library/react'
import { makeTranslate } from '@deepseek-ai/dsh-client-test-runtime'
import { createDocumentPortal } from '@deepseek-ai/dsh-client-ui-renderer/src/client/document-portal.tsx'
import { en as commonEn, zh as commonZh } from '@deepseek-ai/dsh-client-locale/src/locales/index.ts'
import { ContextMeter, type ContextMeterProps } from '../src/client/skeleton/ContextMeter.tsx'
import { contextOccupancy } from '../src/client/context-occupancy.ts'
import css from '../src/client/skeleton/ContextMeter.module.css'
import { en, zh } from '../src/client/locales.ts'

afterEach(cleanup)

/** The renderer's portal into this test document, as a mounted Slot receives it. */
const Portal = createDocumentPortal(document)

const t = makeTranslate(zh, commonZh) as ContextMeterProps['t']
const tEn = makeTranslate(en, commonEn) as ContextMeterProps['t']

const BREAKDOWN = { systemTokens: 120, toolsTokens: 21_500, messageTokens: 477_000 }

const segmentClass = css.segment
if (segmentClass === undefined) throw new Error('segment class missing from ContextMeter.module.css')

function projections(values: Record<string, unknown>): ContextMeterProps['useProjection'] {
  return (key: string) => values[key]
}

function meter(values: Record<string, unknown>, translate: ContextMeterProps['t'] = t) {
  return render(<ContextMeter useProjection={projections(values)} t={translate} Portal={Portal} />)
}

describe('ContextMeter', () => {
  it('computes occupancy only when both a numerator and capacity are known', () => {
    expect(contextOccupancy({ pressureTokens: 32_000, projectedTokens: 6_000, contextWindow: 128_000 }))
      .toEqual({ percent: 4.7, usedTokens: 6_000, contextWindow: 128_000 })
    expect(contextOccupancy({ pressureTokens: 32_000, contextWindow: 128_000 }))
      .toEqual({ percent: 25, usedTokens: 32_000, contextWindow: 128_000 })
    expect(contextOccupancy({ pressureTokens: 32_000 })).toBeNull()
    expect(contextOccupancy({ contextWindow: 128_000 })).toBeNull()
    expect(contextOccupancy(undefined)).toBeNull()
    expect(contextOccupancy({ pressureTokens: 300_000, contextWindow: 128_000 })?.percent).toBe(100)
  })

  it('preserves small occupancy rather than rounding it to an empty context', () => {
    const view = meter({ contextPressure: { projectedTokens: 1_000, contextWindow: 1_000_000 } })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 0.1%' }))
    const panel = view.getByRole('dialog')
    expect(panel.textContent).toContain('~1K / 1M')
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(1)
  })

  it.each([0, -1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY])(
    'hides a context reading with invalid capacity %s', (contextWindow) => {
      expect(contextOccupancy({ projectedTokens: 1_000, contextWindow })).toBeNull()
      expect(meter({ contextPressure: { projectedTokens: 1_000, contextWindow } }).container.textContent).toBe('')
    },
  )

  it.each([-1, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY])(
    'hides invalid token reading %s instead of falling back to a stale sample', (projectedTokens) => {
      expect(contextOccupancy({ projectedTokens, pressureTokens: 32_000, contextWindow: 128_000 })).toBeNull()
      expect(contextOccupancy({ pressureTokens: projectedTokens, contextWindow: 128_000 })).toBeNull()
    },
  )

  it('renders nothing until both pressure and capacity are known', () => {
    expect(meter({}).container.textContent).toBe('')
    expect(meter({ contextPressure: { pressureTokens: 32_000 } }).container.textContent).toBe('')
    expect(meter({ contextPressure: { contextWindow: 128_000 } }).container.textContent).toBe('')
  })

  it('shows the occupancy ring and opens the breakdown panel on click', () => {
    const view = meter({
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 25%' })
    expect(view.queryByRole('dialog')).toBeNull()
    fireEvent.click(trigger)
    const panel = view.queryByRole('dialog')!
    // The panel leaves the composer subtree, so its overflow clips cannot crop it.
    expect(view.container.contains(panel)).toBe(false)
    expect(document.body.contains(panel)).toBe(true)
    expect(panel.textContent).toContain('~32K / 128K')
    expect(panel.textContent).toContain('25%')
    expect(panel.textContent).toContain('上下文已用')
    expect(panel.textContent).toContain('系统提示词~120')
    expect(panel.textContent).toContain('工具定义~21.5K')
    expect(panel.textContent).toContain('对话消息~477K')
    // Occupancy is a separate neutral segment; the three composition segments
    // share their own estimate total, matching the displayed legend values.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(4)
    // Clicking the trigger again toggles the panel shut.
    fireEvent.click(trigger)
    expect(view.queryByRole('dialog')).toBeNull()
  })

  it('lets each locale own the headline word order around the reading', () => {
    const values = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    const zhView = meter(values)
    fireEvent.click(zhView.getByRole('button', { name: '上下文已用 25%' }))
    // The reading follows the label in Chinese and leads it in English; both
    // headers read as one sentence rather than a concatenated fragment.
    expect(zhView.queryByRole('dialog')!.textContent)
      .toMatch(/^上下文已用25%/)
    const enView = meter(values, tEn)
    fireEvent.click(enView.getByRole('button', { name: '25% of context used' }))
    expect(enView.queryByRole('dialog', { name: 'of context used' })!.textContent)
      .toMatch(/^25%of context used/)
  })

  it('separates provider-anchored occupancy from the original composition estimates', () => {
    const view = meter({
      contextPressure: { projectedTokens: 22_300, contextWindow: 256_000 },
      contextBreakdown: { systemTokens: 752, toolsTokens: 2_000, messageTokens: 22_600 },
    })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 8.7%' }))
    const panel = view.getByRole('dialog')
    expect(panel.textContent).toContain('~22.3K / 256K')
    expect(panel.textContent).toContain('组成估算')
    expect(panel.textContent).toContain('~25.4K toks')
    expect(panel.textContent).toContain('系统提示词~752')
    expect(panel.textContent).toContain('工具定义~2K')
    expect(panel.textContent).toContain('对话消息~22.6K')
    const segments = Array.from(panel.getElementsByClassName(segmentClass)) as HTMLElement[]
    expect(segments[0]!.style.width).toBe('8.7%')
    const estimates = [752, 2_000, 22_600]
    estimates.forEach((tokens, index) => {
      expect(Number.parseFloat(segments[index + 1]!.style.width)).toBeCloseTo(tokens / 25_352 * 100)
    })
  })

  it('keeps the ongoing feedback through local submission and host compaction settlement', () => {
    const onCompact = vi.fn()
    let values: Record<string, unknown> = {
      contextPressure: { projectedTokens: 22_300, contextWindow: 256_000 },
    }
    const useProjection: ContextMeterProps['useProjection'] = (key: string) => values[key]
    const view = render(<ContextMeter Portal={Portal} useProjection={useProjection} t={t} onCompact={onCompact} compacting />)
    const trigger = view.getByRole('button', { name: '上下文已用 8.7%' })
    expect(trigger.getAttribute('aria-busy')).toBe('true')
    expect(view.getByRole('status').textContent).toBe('正在压缩对话历史')
    fireEvent.click(trigger)
    expect(view.getByRole('dialog').querySelector('[role="status"]')?.textContent).toBe('正在压缩对话历史')
    const compact = view.getByRole('button', { name: '压缩对话历史' }) as HTMLButtonElement
    expect(compact.disabled).toBe(true)
    fireEvent.click(compact)
    expect(onCompact).not.toHaveBeenCalled()

    values = { contextPressure: { projectedTokens: 22_300, contextWindow: 256_000, compacting: true } }
    view.rerender(<ContextMeter Portal={Portal} useProjection={useProjection} t={t} onCompact={onCompact} />)
    expect(trigger.getAttribute('aria-busy')).toBe('true')
    expect(view.getByRole('dialog').querySelector('[role="status"]')?.textContent).toBe('正在压缩对话历史')

    values = { contextPressure: { projectedTokens: 3_000, contextWindow: 256_000 } }
    view.rerender(<ContextMeter Portal={Portal} useProjection={useProjection} t={t} onCompact={onCompact} />)
    expect(trigger.getAttribute('aria-busy')).toBe('false')
    expect(view.queryByRole('status')?.textContent).toBe('')
    expect(compact.disabled).toBe(false)
    expect(view.getByRole('dialog').textContent).toContain('~3K / 256K')
  })

  it('draws no occupancy segment at zero occupancy while retaining composition', () => {
    const view = meter({
      contextPressure: { pressureTokens: 0, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 0%' }))
    const panel = view.queryByRole('dialog')!
    // A nonzero independent composition remains visible even when occupancy
    // is zero; its segments belong only to the composition estimate.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(3)
    expect(panel.textContent).toContain('~0 / 128K')
  })

  it('does not invent category shares when all composition estimates are zero', () => {
    const view = meter({ contextPressure: { projectedTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: { systemTokens: 0, toolsTokens: 0, messageTokens: 0 } })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 25%' }))
    const panel = view.getByRole('dialog')
    const segments = Array.from(panel.getElementsByClassName(segmentClass)) as HTMLElement[]
    expect(segments).toHaveLength(1)
    expect(segments[0]!.style.width).toBe('25%')
    expect(panel.textContent).toContain('组成估算~0 toks')
    expect(panel.textContent).toContain('系统提示词~0')
    expect(panel.textContent).toContain('工具定义~0')
    expect(panel.textContent).toContain('对话消息~0')
  })

  it('reads the ring from the projected figure so a compaction shows at once', () => {
    // Same provider sample, a surface a compaction just shrank: the ring must
    // follow the projection rather than the sample it is anchored to.
    const view = meter({
      contextPressure: { pressureTokens: 32_000, projectedTokens: 3_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 2.3%' })
    fireEvent.click(trigger)
    expect(view.queryByRole('dialog')!.textContent).toContain('~3K / 128K')
  })

  it('uses the current route capacity while cumulative billed usage stays independent', () => {
    let values: Record<string, unknown> = {
      contextPressure: { pressureTokens: 300_000, projectedTokens: 300_000, contextWindow: 1_000_000 },
      tokenUsage: { uncachedInputTokens: 2_000_000, cacheReadTokens: 8_000_000, cacheWriteTokens: 0, outputTokens: 500_000 },
      contextBreakdown: BREAKDOWN,
    }
    const useProjection: ContextMeterProps['useProjection'] = (key: string) => values[key]
    const view = render(<ContextMeter Portal={Portal} useProjection={useProjection} t={t} />)
    fireEvent.click(view.getByRole('button', { name: '上下文已用 30%' }))
    expect(view.getByRole('dialog').getAttribute('data-tone')).toBe('normal')
    expect(view.getByRole('dialog').textContent).toContain('~300K / 1M')
    expect(view.getByRole('dialog').textContent).toContain('剩余容量~700K toks')
    expect(view.getByRole('dialog').textContent).toContain('toks')

    values = { ...values, contextPressure: { projectedTokens: 22_000, contextWindow: 128_000 } }
    view.rerender(<ContextMeter Portal={Portal} useProjection={useProjection} t={t} />)
    expect(view.getByRole('button', { name: '上下文已用 17.2%' })).toBeTruthy()
    expect(view.getByRole('dialog').textContent).toContain('~22K / 128K')
    expect(view.getByRole('dialog').textContent).toContain('剩余容量~106K toks')
  })

  it.each([
    [t, '上下文已用 75.8%', '剩余容量~62K toks', '最近完成的压缩', '减少~172K toks'],
    [tEn, '75.8% of context used', 'Remaining capacity~62K toks', 'Last completed compaction', 'Reduced by~172K toks'],
  ])('updates remaining space and the last successful compaction while open (%s)', (translate, name, remaining, title, saved) => {
    let values: Record<string, unknown> = { contextPressure: { projectedTokens: 194_000, contextWindow: 256_000 } }
    const useProjection: ContextMeterProps['useProjection'] = (key: string) => values[key]
    const view = render(<ContextMeter Portal={Portal} useProjection={useProjection} t={translate} />)
    fireEvent.click(view.getByRole('button', { name }))
    expect(view.getByRole('dialog').textContent).toContain(remaining)
    expect(view.queryByRole('region', { name: title })).toBeNull()

    values = { contextPressure: {
      projectedTokens: 22_000, pressureTokens: 194_000, contextWindow: 256_000,
      lastCompaction: { beforeTokens: 194_000, afterTokens: 22_000 },
    } }
    view.rerender(<ContextMeter Portal={Portal} useProjection={useProjection} t={translate} />)
    const panel = view.getByRole('dialog')
    expect(panel.textContent).toContain('~22K / 256K')
    expect(panel.textContent).toContain(translate('context.tokenCount', { count: '~234K' }))
    const result = view.getByRole('region', { name: title })
    expect(result.textContent).toContain('~194K → ~22K')
    expect(result.textContent).toContain(saved)
  })

  it('never reports negative remaining space or claims savings when a summary grew', () => {
    const view = meter({ contextPressure: {
      projectedTokens: 300_000, contextWindow: 256_000,
      lastCompaction: { beforeTokens: 1_000, afterTokens: 1_500 },
    } })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 100%' }))
    expect(view.getByRole('dialog').textContent).toContain('剩余容量~0 toks')
    const result = view.getByRole('region', { name: '最近完成的压缩' })
    expect(result.textContent).toContain('增加~500 toks')
    expect(result.textContent).not.toContain('减少')
  })

  it.each([
    [128_000, 100_000, 110_000],
    [256_000, 200_000, 220_000],
    [1_000_000, 781_250, 859_375],
  ])('updates ring and portaled panel pressure tones for a %i-token route', (contextWindow, warning, critical) => {
    const values = { contextPressure: { pressureTokens: critical, projectedTokens: warning - 1, contextWindow } }
    const view = meter(values)
    expect(view.container.firstElementChild?.getAttribute('data-tone')).toBe('normal')
    fireEvent.click(view.getByRole('button'))
    expect(view.getByRole('dialog').getAttribute('data-tone')).toBe('normal')

    values.contextPressure.projectedTokens = warning
    view.rerender(<ContextMeter Portal={Portal} useProjection={projections(values)} t={t} />)
    expect(view.container.firstElementChild?.getAttribute('data-tone')).toBe('warning')
    expect(view.getByRole('dialog').getAttribute('data-tone')).toBe('warning')

    values.contextPressure.projectedTokens = critical
    view.rerender(<ContextMeter Portal={Portal} useProjection={projections(values)} t={t} />)
    expect(view.container.firstElementChild?.getAttribute('data-tone')).toBe('critical')
    expect(view.getByRole('dialog').getAttribute('data-tone')).toBe('critical')

    // A smaller projected surface clears the warning even while the last
    // provider sample still describes the pre-compaction request.
    values.contextPressure.projectedTokens = 3_000
    view.rerender(<ContextMeter Portal={Portal} useProjection={projections(values)} t={t} />)
    expect(view.container.firstElementChild?.getAttribute('data-tone')).toBe('normal')
    expect(view.getByRole('dialog').getAttribute('data-tone')).toBe('normal')
    expect(view.getByRole('dialog').textContent).toContain('~3K /')
  })

  it('omits the composition rows while the contextBreakdown projection is absent', () => {
    const view = meter({ contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 } })
    fireEvent.click(view.getByRole('button', { name: '上下文已用 25%' }))
    const panel = view.queryByRole('dialog')!
    expect(panel.textContent).toContain('~32K / 128K')
    expect(panel.textContent).not.toContain('系统提示词')
    expect(panel.textContent).not.toContain('对话消息')
    // Without composition shares, the bar falls back to one plain segment.
    expect(panel.getElementsByClassName(segmentClass)).toHaveLength(1)
  })

  it('closes when capacity disappears and stays closed when it returns', () => {
    let values: Record<string, unknown> = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    const view = render(<ContextMeter useProjection={(key: string) => values[key]} t={t} Portal={Portal} />)
    fireEvent.click(view.getByRole('button', { name: '上下文已用 25%' }))
    expect(view.queryByRole('dialog')).not.toBeNull()

    values = { contextPressure: { pressureTokens: 32_000 }, contextBreakdown: BREAKDOWN }
    view.rerender(<ContextMeter useProjection={(key: string) => values[key]} t={t} Portal={Portal} />)
    expect(view.container.textContent).toBe('')

    values = {
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    }
    view.rerender(<ContextMeter useProjection={(key: string) => values[key]} t={t} Portal={Portal} />)
    expect(view.getByRole('button', { name: '上下文已用 25%' }).getAttribute('aria-expanded')).toBe('false')
    expect(view.queryByRole('dialog')).toBeNull()
  })

  it('closes on outside pointerdown and Escape — but not inside clicks', () => {
    const view = meter({
      contextPressure: { pressureTokens: 32_000, contextWindow: 128_000 },
      contextBreakdown: BREAKDOWN,
    })
    const trigger = view.getByRole('button', { name: '上下文已用 25%' })
    const openPanel = () => {
      fireEvent.click(trigger)
      return view.queryByRole('dialog')!
    }
    // A pointerdown inside the panel keeps it open; outside closes it.
    const again = openPanel()
    fireEvent.pointerDown(again)
    expect(view.queryByRole('dialog')).not.toBeNull()
    fireEvent.pointerDown(document.body)
    expect(view.queryByRole('dialog')).toBeNull()
    // Escape.
    openPanel()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(view.queryByRole('dialog')).toBeNull()
  })
})
